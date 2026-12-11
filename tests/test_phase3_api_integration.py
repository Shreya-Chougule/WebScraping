"""Isolated multi-router integration using only synthetic, scoped dependencies.

This app is deliberately test-only. It does not install the production
middleware, create a Supabase client, or register routes in backend.main.
"""

from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.auth import CurrentUser, require_authenticated
from backend.src.business_ops.assignment_service import AssignmentService
from backend.src.business_ops.communication_service import CommunicationService
from backend.src.business_ops.context import TrustedBusinessContext
from backend.src.business_ops.contracts import MockPlatformCapabilityProvider
from backend.src.business_ops.follow_up_service import FollowUpService
from backend.src.business_ops.models import AvailabilityStatus, QualifiedOpportunityInfo, TeamMemberInfo
from backend.src.business_ops.repository import (
    OrgScopedInMemoryAssignmentRepository,
    OrgScopedInMemoryCommunicationRepository,
)
from backend.src.business_ops.runtime import build_scoped_business_operations
from backend.src.business_ops.template_service import TemplateService
from backend.src.chat.knowledge_adapter import KnowledgeBaseChatRetriever
from backend.src.chat.provider import LocalTestProvider
from backend.src.chat.repository import InMemoryChatRepository
from backend.src.chat.router import get_chat_service, router as chat_router
from backend.src.chat.service import ChatService, LocalTestKnowledgeRetriever
from backend.src.knowledge.router import get_knowledge_service, router as knowledge_router
from backend.src.platforms.router import router as platforms_router
from backend.src.teams.router import router as teams_router
from backend.src.business_ops.router import (
    business_ops_router,
    get_business_operations_runtime,
    get_trusted_business_context,
)


ORG = "10000000-0000-0000-0000-000000000001"
USER = "30000000-0000-0000-0000-000000000003"
MEMBERSHIP = "40000000-0000-0000-0000-000000000004"


class ScopedOpportunityProvider:
    def __init__(self, context):
        self.context = context

    def get_opportunity(self, association_id):
        if self.context.organization_id != ORG or association_id != "opportunity-a":
            return None
        return QualifiedOpportunityInfo(
            opportunity_association_id=association_id,
            title="Synthetic approved opportunity",
            qualifying_status="approved",
            is_qualified=True,
        )


class ScopedTeamProvider:
    def __init__(self, context):
        self.context = context

    def list_members(self):
        return [
            TeamMemberInfo(
                id="employee-a",
                name="Synthetic Employee",
                role="employee",
                availability=AvailabilityStatus.AVAILABLE,
                is_eligible=True,
                current_workload=0,
                max_workload=2,
            )
        ]

    def get_member(self, user_id):
        return next((m for m in self.list_members() if m.id == user_id), None)

    def adjust_workload(self, user_id, delta):
        return None


class ScopedKnowledgeProvider:
    def __init__(self, context):
        self.context = context

    def list_approved_knowledge(self):
        return []

    def get_company_profile_context(self):
        return {}


class EmptyKnowledgeService:
    """Minimal tenant-aware Knowledge Base fake for router serialization."""

    def list_documents(self, organization_id, **kwargs):
        assert organization_id == ORG
        return []


def _app_for_user(user: CurrentUser) -> TestClient:
    context = TrustedBusinessContext.from_current_user(user)
    assignments = OrgScopedInMemoryAssignmentRepository.for_organization(ORG)
    communications = OrgScopedInMemoryCommunicationRepository.for_organization(ORG)
    assignments.reset_for_tests(ORG)
    communications.reset_for_tests(ORG)
    opportunity_provider = ScopedOpportunityProvider(context)
    team_provider = ScopedTeamProvider(context)
    templates = TemplateService(
        communications,
        ScopedKnowledgeProvider(context),
        opportunity_provider,
        team_provider,
        context=context,
    )
    assignment = AssignmentService(
        assignments,
        team_provider,
        opportunity_provider,
        context=context,
    )
    communication = CommunicationService(
        communications,
        assignments,
        opportunity_provider,
        MockPlatformCapabilityProvider(),
        templates,
        team_provider=team_provider,
        context=context,
    )
    follow_up = FollowUpService(
        communications,
        communication,
        opportunity_provider,
        context=context,
    )

    def factories(_context):
        return {
            "assignment": lambda ctx: assignment,
            "communication": lambda ctx: communication,
            "follow_up": lambda ctx: follow_up,
            "template": lambda ctx: templates,
        }

    runtime = build_scoped_business_operations(context=context, factories=factories(context))
    chat_repository = InMemoryChatRepository.for_organization(ORG)
    chat = ChatService(
        repository=chat_repository,
        knowledge_retriever=LocalTestKnowledgeRetriever([]),
        provider=LocalTestProvider(),
        context=context,
    )

    app = FastAPI()
    app.include_router(teams_router)
    app.include_router(platforms_router)
    app.include_router(knowledge_router)
    app.include_router(chat_router)
    app.include_router(business_ops_router)
    app.dependency_overrides[require_authenticated] = lambda: user
    app.dependency_overrides[get_knowledge_service] = EmptyKnowledgeService
    app.dependency_overrides[get_chat_service] = lambda: chat

    def runtime_for_request(
        request_context: TrustedBusinessContext = Depends(
            # Use the router's actual trusted-context dependency, not a body value.
            get_trusted_business_context
        ),
    ):
        if request_context != context:
            raise HTTPException(status_code=503, detail="Scoped test runtime unavailable.")
        return runtime

    app.dependency_overrides[get_business_operations_runtime] = runtime_for_request
    return TestClient(app)


def test_isolated_application_exercises_member3_member4_team_and_chat_routers():
    user = CurrentUser(
        id=USER,
        email="admin@example.test",
        role="admin",
        organization_id=ORG,
        membership_id=MEMBERSHIP,
        team_ids=[],
        member_team_ids=[],
        organization_team_ids=[],
    )
    client = _app_for_user(user)

    assert client.get("/teams/my-membership").status_code == 200
    assert client.get("/platforms/capabilities").status_code == 200
    assert client.get("/knowledge/documents").json() == {"documents": []}
    assert client.get("/chat/conversations").json() == {"conversations": [], "total": 0}
    assert client.get("/assignments").status_code == 200


def test_isolated_business_operations_runtime_rejects_other_organization():
    user = CurrentUser(
        id=USER,
        email="employee@example.test",
        role="employee",
        organization_id=ORG,
        membership_id=MEMBERSHIP,
        team_ids=[],
        member_team_ids=[],
        organization_team_ids=[],
    )
    client = _app_for_user(user)
    other_user = CurrentUser(
        id="50000000-0000-0000-0000-000000000005",
        email="other@example.test",
        role="employee",
        organization_id="20000000-0000-0000-0000-000000000002",
        membership_id="60000000-0000-0000-0000-000000000006",
        team_ids=[],
        member_team_ids=[],
        organization_team_ids=[],
    )
    client.app.dependency_overrides[require_authenticated] = lambda: other_user
    response = client.get("/assignments")
    assert response.status_code == 503
    assert response.json()["detail"] == "Scoped test runtime unavailable."


def test_nested_proposal_route_uses_path_deal_id_and_accepts_compact_body():
    """The nested deal route owns the relationship; clients needn't repeat it."""
    from datetime import datetime, timezone

    from backend.src.business_ops.models import ProposalRecord
    from backend.src.business_ops.router import get_proposal_service

    user = CurrentUser(
        id=USER,
        email="admin@example.test",
        role="admin",
        organization_id=ORG,
        membership_id=MEMBERSHIP,
        team_ids=[],
        member_team_ids=[],
        organization_team_ids=[],
    )

    class CaptureProposalService:
        def __init__(self):
            self.deal_ids = []

        def create_proposal(self, payload, *, actor_user_id, actor_role):
            self.deal_ids.append(payload.deal_id)
            now = datetime.now(timezone.utc)
            return ProposalRecord(
                id=f"proposal-{len(self.deal_ids)}",
                deal_id=payload.deal_id,
                contact_id="synthetic-contact",
                project_id="opportunity-a",
                title=payload.title,
                currency=payload.currency,
                pricing_type=payload.pricing_type,
                created_by=actor_user_id,
                created_at=now,
                updated_at=now,
            )

    service = CaptureProposalService()
    client = _app_for_user(user)
    client.app.dependency_overrides[get_proposal_service] = lambda: service

    path_deal_id = "synthetic-deal-path-id"
    response = client.post(
        f"/deals/{path_deal_id}/proposals",
        json={"title": "Proposal without duplicated deal ID"},
    )
    assert response.status_code == 201
    assert response.json()["deal_id"] == path_deal_id

    # A stale or forged body identifier must never redirect the nested write.
    response = client.post(
        f"/deals/{path_deal_id}/proposals",
        json={"deal_id": "different-deal", "title": "Proposal path wins"},
    )
    assert response.status_code == 201
    assert response.json()["deal_id"] == path_deal_id
    assert service.deal_ids == [path_deal_id, path_deal_id]
