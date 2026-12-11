"""Explicit local-only ScrapeScout demo application.

This module is not imported by ``backend.main`` or deployment configuration.
It is intended to be launched only through ``python -m backend.run_demo``.
All data and identities are synthetic and process-local.
"""

from __future__ import annotations

import os
import hashlib
from datetime import datetime, timezone
from typing import Any
from uuid import UUID
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse


DEMO_ORG = "10000000-0000-0000-0000-000000000001"
OTHER_ORG = "20000000-0000-0000-0000-000000000002"
TEAM_ID = "30000000-0000-0000-0000-000000000003"
DEMO_MEMBERSHIP = "40000000-0000-0000-0000-000000000004"


def _require_demo_environment() -> None:
    if (os.getenv("APP_ENV", "").strip().lower() != "test" or
            os.getenv("ENVIRONMENT", "").strip().lower() != "test"):
        raise RuntimeError("The isolated demo requires APP_ENV=test and ENVIRONMENT=test.")


def _demo_cors_origins() -> list[str]:
    """Allow explicitly configured loopback browser origins only."""
    raw = os.getenv(
        "DEMO_FRONTEND_ORIGINS",
        "http://localhost:3000,http://127.0.0.1:3000",
    )
    origins = [origin.strip() for origin in raw.split(",") if origin.strip()]
    if not origins or "*" in origins:
        raise RuntimeError("Demo CORS requires exact loopback frontend origins.")
    for origin in origins:
        parsed = urlsplit(origin)
        if (parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
                or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment):
            raise RuntimeError("The synthetic demo only permits exact HTTP loopback CORS origins.")
    return origins


def create_demo_app() -> FastAPI:
    """Build an isolated app with synthetic auth and scoped local adapters."""
    _require_demo_environment()

    from backend.auth import CurrentUser, get_current_user, require_authenticated
    from backend.src.business_ops.assignment_service import AssignmentService
    from backend.src.business_ops.communication_service import CommunicationService
    from backend.src.business_ops.context import TrustedBusinessContext
    from backend.src.business_ops.contracts import MockPlatformCapabilityProvider
    from backend.src.business_ops.deal_service import DealService
    from backend.src.business_ops.follow_up_service import FollowUpService
    from backend.src.business_ops.models import (
        AvailabilityStatus,
        ApprovedKnowledgeEntry,
        QualifiedOpportunityInfo,
        TeamMemberInfo,
    )
    from backend.src.business_ops.notification_recipients import NotificationRecipientResolver
    from backend.src.business_ops.proposal_service import ProposalService
    from backend.src.business_ops.repository import (
        OrgScopedInMemoryAssignmentRepository,
        OrgScopedInMemoryCommunicationRepository,
    )
    from backend.src.business_ops.router import (
        business_ops_router,
        get_business_operations_runtime,
        get_trusted_business_context,
    )
    from backend.src.business_ops.runtime import build_scoped_business_operations
    from backend.src.business_ops.template_service import TemplateService
    from backend.src.chat.provider import LocalTestProvider
    from backend.src.chat.repository import InMemoryChatRepository
    from backend.src.chat.router import get_chat_service, router as chat_router
    from backend.src.chat.service import ChatService, LocalTestKnowledgeRetriever
    from backend.src.chat.application_retriever import LocalOpportunityAssistantRetriever
    from backend.src.knowledge.models import (
        ApprovalStatus, DocumentStatus, KnowledgeDocument,
        KnowledgeDocumentVersion, ProcessingStatus,
    )
    from backend.src.knowledge.router import get_knowledge_service, router as knowledge_router
    from backend.src.platforms.router import router as platforms_router
    # Platform modules use the backend-root ``src`` package internally; keep
    # these model identities canonical so ManualOpportunityInput passes the
    # adapter's runtime type check.
    from src.platforms.models import ManualOpportunityInput
    from src.platforms.registry import build_default_platform_registry
    from src.normalization import canonicalize_generic_url
    from backend.src.teams.router import router as teams_router

    now = datetime.now(timezone.utc)
    demo_users = {
        "admin": CurrentUser(
            id="50000000-0000-0000-0000-000000000005", email="admin@demo.invalid",
            full_name="Demo Admin", role="admin", organization_id=DEMO_ORG,
            membership_id=DEMO_MEMBERSHIP, organization_team_ids=(TEAM_ID,),
        ),
        "manager": CurrentUser(
            id="60000000-0000-0000-0000-000000000006", email="manager@demo.invalid",
            full_name="Demo Team Manager", role="team_manager", organization_id=DEMO_ORG,
            membership_id="40000000-0000-0000-0000-000000000006", team_ids=(TEAM_ID,),
        ),
        "employee": CurrentUser(
            id="70000000-0000-0000-0000-000000000007", email="employee@demo.invalid",
            full_name="Demo Employee", role="employee", organization_id=DEMO_ORG,
            membership_id="40000000-0000-0000-0000-000000000007", member_team_ids=(TEAM_ID,),
        ),
        "viewer": CurrentUser(
            id="80000000-0000-0000-0000-000000000008", email="viewer@demo.invalid",
            full_name="Demo Viewer", role="viewer", organization_id=DEMO_ORG,
            membership_id="40000000-0000-0000-0000-000000000008",
        ),
        "reviewer": CurrentUser(
            id="90000000-0000-0000-0000-000000000009", email="reviewer@demo.invalid",
            full_name="Demo Pricing Reviewer", role="admin", organization_id=DEMO_ORG,
            membership_id="40000000-0000-0000-0000-000000000009",
            organization_team_ids=(TEAM_ID,),
        ),
        "other-admin": CurrentUser(
            id="a0000000-0000-0000-0000-00000000000a", email="other-admin@demo.invalid",
            full_name="Other Organization Admin", role="admin", organization_id=OTHER_ORG,
            membership_id="b0000000-0000-0000-0000-00000000000b",
        ),
    }
    token_users = {f"local-demo:{name}": user for name, user in demo_users.items()}

    source_id = "demo-source-truelancer"
    ist = ZoneInfo("Asia/Kolkata")
    now_ist = datetime.now(ist)
    project_records: dict[str, list[dict[str, Any]]] = {
        DEMO_ORG: [
            {
                "id": "demo-opportunity-1", "title": "Synthetic approved React and FastAPI dashboard",
                "description": "Organization-owned synthetic opportunity for local workflow verification.",
                "budget": "1500", "currency": "USD", "pricing_type": "fixed",
                "posted_date": now_ist.date().isoformat(), "deadline": None,
                "required_technologies": ["React", "FastAPI", "Python"],
                "project_type": "Web", "source_name": "Truelancer", "source_id": source_id,
                "original_url": "https://truelancer.example.invalid/demo/approved-dashboard",
                "client_name": "Synthetic Client", "location": "Remote", "category": "Web",
                "confidence_score": 0.75, "is_relevant": True, "is_duplicate": False,
                "created_at": now_ist.isoformat(), "organization_id": DEMO_ORG,
                "qualifying_status": "approved", "is_qualified": True,
            },
            {
                "id": "demo-opportunity-2", "title": "Historical synthetic mobile application",
                "description": "Synthetic historical record for date-filter and distribution demonstrations.",
                "budget": None, "currency": None, "pricing_type": None,
                "posted_date": (now_ist.date().replace(day=max(1, now_ist.day - 1))).isoformat(),
                "deadline": None, "required_technologies": ["Flutter", "Kotlin"],
                "project_type": "Mobile", "source_name": "Truelancer", "source_id": source_id,
                "original_url": "https://truelancer.example.invalid/demo/historical-mobile",
                "client_name": None, "location": "Remote", "category": "App",
                "confidence_score": 0.5, "is_relevant": True, "is_duplicate": False,
                "created_at": (now_ist.replace(day=max(1, now_ist.day - 1))).isoformat(),
                "organization_id": DEMO_ORG, "qualifying_status": "pending_review", "is_qualified": False,
            },
        ],
        OTHER_ORG: [],
    }
    scraping_runs: dict[str, list[dict[str, Any]]] = {
        DEMO_ORG: [{
            "id": "demo-run-history-1", "source_id": source_id, "status": "SUCCESS",
            "records_found": 1, "inserted": 1, "duplicate_skipped": 0,
            "started_at": now_ist.isoformat(),
            "completed_at": now_ist.isoformat(), "error_log": None,
            "run_type": "synthetic_seed",
        }],
        OTHER_ORG: [],
    }
    duplicate_events: dict[str, int] = {DEMO_ORG: 0, OTHER_ORG: 0}
    demo_registry = build_default_platform_registry()

    class Directory:
        def get_recipient(self, organization_id: str, user_id: str):
            user = next((item for item in demo_users.values()
                         if item.organization_id == organization_id and item.id == user_id), None)
            if user is None:
                return None
            return {
                "organization_id": organization_id, "user_id": user.id,
                "status": "active", "role": user.role,
                "team_ids": list(user.team_ids or user.member_team_ids or user.organization_team_ids),
                "capabilities": ["assignment_recipient", "follow_up_recipient", "escalation_recipient"]
                    + (["review_pricing"] if user.id == demo_users["reviewer"].id else []),
            }

        def list_recipients(self, organization_id: str):
            return [row for user in demo_users.values()
                    if (row := self.get_recipient(organization_id, user.id)) is not None]

    class Dispatcher:
        def __init__(self):
            self.events: list[dict[str, Any]] = []

        def create_notification(self, **event):
            self.events.append({**event, "id": f"demo-notification-{len(self.events) + 1}", "is_read": False})

    dispatcher = Dispatcher()
    resolver = NotificationRecipientResolver(Directory())
    repositories: dict[str, tuple[Any, Any]] = {}

    class TeamProvider:
        def __init__(self, context):
            self.context = context

        def list_members(self):
            return [TeamMemberInfo(
                id=demo_users["employee"].id, name="Demo Employee", role="employee",
                availability=AvailabilityStatus.AVAILABLE, is_eligible=True,
                current_workload=0, max_workload=3,
            )]

        def get_member(self, user_id):
            return next((member for member in self.list_members() if member.id == user_id), None)

        def adjust_workload(self, user_id, delta):
            return None

    class OpportunityProvider:
        def __init__(self, context):
            self.context = context
            self.bound_organization_id = context.organization_id

        def get_opportunity(self, association_id):
            project = next((item for item in project_records.get(self.context.organization_id, [])
                            if item["id"] == association_id and item.get("is_qualified") is True), None)
            if project is None:
                return None
            return QualifiedOpportunityInfo(
                opportunity_association_id=association_id,
                title=project["title"],
                qualifying_status="approved", eligibility_status="eligible", is_qualified=True,
            )

        def list_qualified_opportunities(self, **kwargs):
            return [item for project in project_records.get(self.context.organization_id, [])
                    if (item := self.get_opportunity(project["id"])) is not None]

    class KnowledgeProvider:
        def __init__(self, context):
            self.context = context

        def list_approved_knowledge(self):
            if self.context.organization_id != DEMO_ORG:
                return []
            return [ApprovedKnowledgeEntry(
                id="demo-kb-v1", document_id="demo-kb-doc-1", version_number=1,
                title="Synthetic service overview", category="service",
                content="Local demonstration data only. No real company commitments are represented.",
            )]

        def get_company_profile_context(self):
            return {"source": "synthetic local demo"}

    class PricingCapabilities:
        def permits(self, *, context, capability):
            return (capability == "review_pricing" and
                    context.user_id == demo_users["reviewer"].id)

    def runtime_for_context(context):
        if context.organization_id not in {DEMO_ORG, OTHER_ORG}:
            raise HTTPException(status_code=403, detail="Unknown synthetic organization.")
        if context.organization_id not in repositories:
            repositories[context.organization_id] = (
                OrgScopedInMemoryAssignmentRepository.for_organization(context.organization_id),
                OrgScopedInMemoryCommunicationRepository.for_organization(context.organization_id),
            )
            repositories[context.organization_id][0].reset_for_tests(context.organization_id)
            repositories[context.organization_id][1].reset_for_tests(context.organization_id)
        assignments, communications = repositories[context.organization_id]
        teams = TeamProvider(context)
        opportunities = OpportunityProvider(context)
        knowledge = KnowledgeProvider(context)
        templates = TemplateService(communications, knowledge, opportunities, teams, context=context)
        assignment = AssignmentService(
            assignments, teams, opportunities, context=context,
            recipient_resolver=resolver, notification_dispatcher=dispatcher,
        )
        communication = CommunicationService(
            communications, assignments, opportunities, MockPlatformCapabilityProvider(), templates,
            team_provider=teams, context=context,
        )
        follow_up = FollowUpService(
            communications, communication, opportunities, context=context,
            recipient_resolver=resolver, notification_dispatcher=dispatcher,
        )
        deal = DealService(
            communications, opportunities, teams, context=context,
            assignment_repository=assignments, recipient_resolver=resolver,
            notification_dispatcher=dispatcher,
        )
        proposal = ProposalService(
            communications, deal, context=context,
            pricing_capability_resolver=PricingCapabilities(),
            recipient_resolver=resolver, notification_dispatcher=dispatcher,
        )
        return build_scoped_business_operations(
            context=context,
            factories={name: (lambda _ctx, service=service: service) for name, service in {
                "assignment": assignment, "communication": communication,
                "follow_up": follow_up, "template": templates,
                "deal": deal, "proposal": proposal,
            }.items()},
        )

    class DemoKnowledgeService:
        document = KnowledgeDocument(
            id="demo-kb-doc-1", organization_id=DEMO_ORG,
            title="Synthetic service overview", created_by=demo_users["admin"].id,
            status=DocumentStatus.ACTIVE, description="Synthetic content for local UI verification.",
            category="service", created_at=now, updated_at=now,
        )
        version = KnowledgeDocumentVersion(
            id="demo-kb-v1", document_id="demo-kb-doc-1", organization_id=DEMO_ORG,
            version_number=1, storage_path=f"{DEMO_ORG}/demo-kb-doc-1/v1.txt",
            original_filename="synthetic-service-overview.txt", content_type="text/plain",
            file_size_bytes=87, sha256="synthetic-only", uploaded_by=demo_users["admin"].id,
            processing_status=ProcessingStatus.COMPLETED, approval_status=ApprovalStatus.APPROVED,
            extracted_data={"content": "Local demonstration data only; no company commitments."}, uploaded_at=now,
        )

        def list_documents(self, organization_id, **kwargs):
            return [self.document] if organization_id == DEMO_ORG else []

        def get_document(self, organization_id, document_id):
            return self.document if organization_id == DEMO_ORG and document_id == self.document.id else None

        def get_version_history(self, organization_id, document_id):
            return [self.version] if organization_id == DEMO_ORG and document_id == self.document.id else []

        def list_review_events(self, organization_id, **kwargs):
            return []

        def create_document_and_upload_version(self, **kwargs):
            raise HTTPException(status_code=503, detail="Demo Knowledge Base storage is read-only.")

        def approve_version(self, **kwargs):
            raise HTTPException(status_code=503, detail="Demo Knowledge Base review is read-only.")

        def reject_version(self, **kwargs):
            raise HTTPException(status_code=503, detail="Demo Knowledge Base review is read-only.")

        def retire_document(self, **kwargs):
            raise HTTPException(status_code=503, detail="Demo Knowledge Base review is read-only.")

        def download_version_file(self, organization_id, version_id):
            if organization_id != DEMO_ORG or version_id != self.version.id:
                raise HTTPException(status_code=404, detail="Knowledge item not found.")
            return self.version, b"Synthetic local demo knowledge only."

    app = FastAPI(title="ScrapeScout Local Demo", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_demo_cors_origins(),
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Accept", "Authorization", "Content-Type"],
        allow_credentials=False,
    )

    def current_demo_user(authorization: str | None = Header(default=None)):
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Demo bearer token required.")
        user = token_users.get(authorization.removeprefix("Bearer "))
        if user is None:
            raise HTTPException(status_code=401, detail="Invalid demo bearer token.")
        return user

    def require_demo_admin(user=Depends(current_demo_user)):
        if user.role != "admin":
            raise HTTPException(status_code=403, detail="Administrator access required.")
        return user

    def projects_for(user):
        return project_records.get(user.organization_id, [])

    def ingest_synthetic_opportunities(user, opportunities):
        adapter = demo_registry.get("truelancer")
        if adapter is None:
            raise HTTPException(status_code=503, detail="Local synthetic discovery is unavailable.")
        result = adapter.ingest_manual(opportunities)
        if result.skipped_invalid or not result.projects:
            if not result.projects:
                raise HTTPException(status_code=422, detail="No valid relevant synthetic opportunities were produced.")

        rows = projects_for(user)
        known_urls = {
            canonicalize_generic_url(project.get("original_url"))
            for project in rows
        }
        inserted = []
        duplicate_count = 0
        for project in result.projects:
            canonical = canonicalize_generic_url(project.original_url)
            if canonical is None:
                continue
            if canonical in known_urls:
                duplicate_count += 1
                continue
            key = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
            now = datetime.now(ist)
            row = {
                **project.to_dict(),
                "id": f"demo-opportunity-{key}",
                "required_technologies": list(project.technologies),
                "source_id": source_id,
                "created_at": now.isoformat(),
                "organization_id": user.organization_id,
                # Classifier relevance is not human commercial qualification.
                "qualifying_status": "pending_review",
                "is_qualified": False,
                "is_duplicate": False,
            }
            rows.append(row)
            known_urls.add(canonical)
            inserted.append(row)

        duplicate_events[user.organization_id] = duplicate_events.get(user.organization_id, 0) + duplicate_count
        run_rows = scraping_runs.setdefault(user.organization_id, [])
        run_rows.insert(0, {
            "id": f"demo-discovery-run-{len(run_rows) + 1}",
            "source_id": source_id, "status": "SUCCESS",
            "records_found": len(result.projects), "inserted": len(inserted),
            "duplicate_skipped": duplicate_count,
            "started_at": datetime.now(ist).isoformat(),
            "completed_at": datetime.now(ist).isoformat(), "error_log": None,
            "run_type": "synthetic_discovery",
        })
        return {
            "status": "SUCCESS", "mode": "synthetic_local",
            "records_found": len(result.projects), "inserted": len(inserted),
            "duplicate_skipped": duplicate_count,
            "irrelevant_skipped": 0 if result.projects else result.skipped_invalid,
            "invalid_skipped": result.skipped_invalid,
            "failed": 0, "opportunities": inserted,
            "qualification_status": "pending_review",
        }

    @app.get("/projects")
    def demo_list_projects(user=Depends(current_demo_user)):
        return [dict(row) for row in projects_for(user)]

    @app.get("/projects/search")
    def demo_search_projects(
        search: str | None = None,
        project_type: str | None = None,
        category: str | None = None,
        technology: str | None = None,
        location: str | None = None,
        source_id_filter: str | None = Query(default=None, alias="source_id"),
        posted_from: str | None = None,
        posted_to: str | None = None,
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        user=Depends(current_demo_user),
    ):
        rows = list(projects_for(user))
        for value, predicate in (
            (search, lambda row, text: text in " ".join(str(row.get(key) or "") for key in ("title", "description", "client_name", "category")).lower()),
            (project_type, lambda row, text: str(row.get("project_type") or "").lower() == text),
            (category, lambda row, text: str(row.get("category") or "").lower() == text),
            (technology, lambda row, text: text in " ".join(row.get("required_technologies") or []).lower()),
            (location, lambda row, text: text in str(row.get("location") or "").lower()),
            (source_id_filter, lambda row, text: str(row.get("source_id") or "") == text),
        ):
            if value:
                normalized = value.strip().lower()
                rows = [row for row in rows if predicate(row, normalized)]
        if posted_from:
            rows = [row for row in rows if str(row.get("posted_date") or "") >= posted_from[:10]]
        if posted_to:
            rows = [row for row in rows if str(row.get("posted_date") or "") <= posted_to[:10]]
        rows.sort(key=lambda row: row.get("created_at") or "", reverse=True)
        return [dict(row) for row in rows[offset:offset + limit]]

    @app.get("/projects/export")
    def demo_export_projects(
        format: str = "csv",
        search: str | None = None,
        project_type: str | None = None,
        category: str | None = None,
        technology: str | None = None,
        location: str | None = None,
        source_id_filter: str | None = Query(default=None, alias="source_id"),
        user=Depends(current_demo_user),
    ):
        import csv
        import io

        from backend.export_utils import generate_projects_xlsx
        from backend.security import sanitize_csv_cell

        rows = list(projects_for(user))
        filters = ((search, ("title", "description", "client_name", "category")),
                   (project_type, ("project_type",)), (category, ("category",)),
                   (technology, ("required_technologies",)), (location, ("location",)),
                   (source_id_filter, ("source_id",)))
        for value, fields in filters:
            if value:
                needle = value.strip().lower()
                rows = [row for row in rows if needle in " ".join(
                    " ".join(row.get(field) or []) if isinstance(row.get(field), list)
                    else str(row.get(field) or "") for field in fields
                ).lower()]
        columns = ["title", "description", "budget", "currency", "posted_date", "deadline",
                   "required_technologies", "project_type", "source_name", "original_url",
                   "client_name", "location", "category", "confidence_score"]
        if format.lower() in {"excel", "xlsx"}:
            content = generate_projects_xlsx(columns, rows)
            return StreamingResponse(iter([content]), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                     headers={"Content-Disposition": 'attachment; filename="scrapescout_demo_projects.xlsx"'})
        if format.lower() != "csv":
            raise HTTPException(status_code=422, detail="format must be csv or excel.")
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            safe = {key: sanitize_csv_cell(", ".join(row[key]) if isinstance(row.get(key), list) else row.get(key))
                    for key in columns}
            writer.writerow(safe)
        return StreamingResponse(iter([output.getvalue()]), media_type="text/csv",
                                 headers={"Content-Disposition": 'attachment; filename="scrapescout_demo_projects.csv"'})

    @app.get("/projects/{project_id}")
    def demo_get_project(project_id: str, user=Depends(current_demo_user)):
        row = next((row for row in projects_for(user) if row["id"] == project_id), None)
        if row is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        return dict(row)

    @app.patch("/projects/{project_id}")
    def demo_update_project(project_id: str, payload: dict[str, Any], user=Depends(require_demo_admin)):
        row = next((row for row in projects_for(user) if row["id"] == project_id), None)
        if row is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        allowed_fields = {
            "title", "original_url", "description", "source_id", "project_type",
            "required_technologies", "client_name", "location", "budget", "currency",
            "posted_date", "deadline", "contact_info", "category", "confidence_score",
        }
        if not payload or set(payload) - allowed_fields:
            raise HTTPException(status_code=422, detail="Only editable opportunity description fields are accepted.")
        row.update(payload)
        row["updated_at"] = datetime.now(ist).isoformat()
        return dict(row)

    @app.post("/projects", status_code=201)
    def demo_create_project(payload: dict[str, Any], user=Depends(require_demo_admin)):
        allowed_fields = set(ManualOpportunityInput.model_fields)
        if set(payload) - allowed_fields:
            raise HTTPException(status_code=422, detail="Only opportunity intake fields are accepted.")
        try:
            intake = ManualOpportunityInput.model_validate(payload)
        except Exception as exc:
            raise HTTPException(status_code=422, detail="Invalid synthetic opportunity intake.") from exc
        result = ingest_synthetic_opportunities(user, [intake])
        if result["inserted"] == 0:
            raise HTTPException(status_code=409, detail="This synthetic opportunity was already recorded.")
        return result["opportunities"][0]

    @app.post("/demo/discovery/run")
    def demo_discovery_run(user=Depends(require_demo_admin)):
        # This fixture is passed through the existing normalization/classifier
        # adapter. It performs no HTTP request and no external scraping.
        candidate = ManualOpportunityInput(
            title="Synthetic React and FastAPI opportunity discovery",
            description="Build a web dashboard with React, Python, and FastAPI.",
            original_url="https://truelancer.example.invalid/demo/synthetic-react-fastapi-opportunity",
            budget=None, technologies=[" React ", "Python", " FastAPI "],
            project_type="Web", location="Remote",
        )
        return ingest_synthetic_opportunities(user, [candidate])

    @app.get("/sources")
    def demo_list_sources(is_active: bool | None = None, user=Depends(current_demo_user)):
        sources = [{"id": source_id, "name": "Truelancer (synthetic fixture)",
                    "base_url": "https://truelancer.example.invalid", "scraping_type": "manual_fixture",
                    "frequency_minutes": None, "is_active": True,
                    "scraping_rules": {"demo_only": True}}] if user.organization_id == DEMO_ORG else []
        return [source for source in sources if is_active is None or source["is_active"] == is_active]

    @app.get("/keywords")
    def demo_list_keywords(user=Depends(current_demo_user)):
        if user.organization_id != DEMO_ORG:
            return []
        return [{"id": f"demo-keyword-{index}", "keyword": word, "phrase": word,
                 "category": "synthetic classifier fixture", "is_active": True}
                for index, word in enumerate(("React", "Python", "FastAPI", "Flutter"), start=1)]

    @app.get("/scraping-runs")
    def demo_list_runs(
        source_id_filter: str | None = Query(default=None, alias="source_id"),
        run_status: str | None = Query(default=None, alias="status"),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        user=Depends(current_demo_user),
    ):
        rows = list(scraping_runs.get(user.organization_id, []))
        if source_id_filter:
            rows = [row for row in rows if row["source_id"] == source_id_filter]
        if run_status:
            rows = [row for row in rows if row["status"] == run_status]
        return [dict(row) for row in rows[offset:offset + limit]]

    @app.get("/schedules")
    def demo_list_schedules(user=Depends(current_demo_user)):
        return []

    @app.get("/schedules/status")
    def demo_schedule_status(user=Depends(current_demo_user)):
        return {"scheduler_enabled": False, "running": False, "default_timezone": "Asia/Kolkata"}

    @app.get("/analytics/dashboard")
    def demo_dashboard_analytics(user=Depends(current_demo_user)):
        rows = projects_for(user)
        today = datetime.now(ist).date()
        today_rows = [row for row in rows if datetime.fromisoformat(row["created_at"]).astimezone(ist).date() == today]
        by_type = {name: sum(row.get("project_type") == name for row in rows)
                   for name in ("Web", "Mobile", "Both", "Unspecified")}
        source_counts: dict[str, int] = {}
        for row in rows:
            if row.get("source_id") == source_id:
                source_counts["Truelancer (synthetic fixture)"] = source_counts.get("Truelancer (synthetic fixture)", 0) + 1
        runs = scraping_runs.get(user.organization_id, [])
        return {
            "total_projects": len(rows),
            "projects_today": sum(run.get("records_found", 0) for run in runs
                                   if datetime.fromisoformat(run["started_at"]).astimezone(ist).date() == today),
            "inserted_today": len(today_rows),
            "duplicates_skipped": duplicate_events.get(user.organization_id, 0),
            "active_sources_count": len(source_counts),
            "projects_by_type": by_type,
            "projects_by_source": [{"source_name": key, "project_count": value}
                                    for key, value in source_counts.items()],
            "scraping_runs": {
                "total": len(runs),
                "successful": sum(row.get("status") == "SUCCESS" for row in runs),
                "failed": sum(row.get("status") == "FAILED" for row in runs),
                "running": sum(row.get("status") == "RUNNING" for row in runs),
            },
            "scheduler_enabled": False,
            "upcoming_schedules": [],
        }

    @app.get("/analytics/daily-opportunities")
    def demo_daily_opportunities(date: str | None = Query(default=None), user=Depends(current_demo_user)):
        selected_date = date or datetime.now(ist).date().isoformat()
        try:
            from datetime import date as date_type
            parsed_date = date_type.fromisoformat(selected_date)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="date must use YYYY-MM-DD format.") from exc
        rows = [row for row in projects_for(user)
                if datetime.fromisoformat(row["created_at"]).astimezone(ist).date() == parsed_date
                and row.get("is_duplicate") is not True]
        rows.sort(key=lambda row: row.get("created_at") or "", reverse=True)
        today = datetime.now(ist).date()
        return {
            "title": "Today's Project Opportunities" if parsed_date == today else f"Project Opportunities for {selected_date}",
            "date": selected_date, "timezone": "Asia/Kolkata", "total_projects": len(rows),
            "is_historical": parsed_date != today, "projects": [dict(row) for row in rows],
        }

    app.dependency_overrides[get_current_user] = current_demo_user
    app.dependency_overrides[require_authenticated] = current_demo_user
    app.dependency_overrides[get_knowledge_service] = DemoKnowledgeService

    def scoped_runtime(context=Depends(get_trusted_business_context)):
        return runtime_for_context(context)

    app.dependency_overrides[get_business_operations_runtime] = scoped_runtime

    chat_services = {}

    def chat_service(current_user=Depends(require_authenticated)):
        context = TrustedBusinessContext.from_current_user(current_user)
        cached = chat_services.get(context.organization_id)
        if cached is None or cached[0] != context:
            entries = [
                {**entry.model_dump(), "organization_id": context.organization_id}
                for entry in KnowledgeProvider(context).list_approved_knowledge()
            ]
            repository = InMemoryChatRepository.for_organization(context.organization_id)
            service = ChatService(
                repository=repository,
                knowledge_retriever=LocalTestKnowledgeRetriever(entries),
                provider=LocalTestProvider(), context=context,
                application_data_retriever=LocalOpportunityAssistantRetriever(
                    context=context,
                    records_for_organization=lambda organization_id: project_records.get(organization_id, []),
                ),
            )
            chat_services[context.organization_id] = (context, service)
            return service
        return cached[1]

    app.dependency_overrides[get_chat_service] = chat_service
    app.include_router(teams_router)
    app.include_router(platforms_router)
    app.include_router(knowledge_router)
    app.include_router(chat_router)
    app.include_router(business_ops_router)

    @app.post("/demo/auth/login")
    def demo_login(payload: dict[str, str]):
        username = payload.get("username", "")
        if username not in demo_users:
            raise HTTPException(status_code=401, detail="Choose a listed synthetic demo user.")
        return {"access_token": f"local-demo:{username}", "token_type": "bearer",
                "user": {"id": demo_users[username].id, "full_name": demo_users[username].full_name,
                         "role": demo_users[username].role, "organization_id": demo_users[username].organization_id,
                         "capabilities": ["review_pricing"] if username == "reviewer" else []}}

    @app.get("/demo/auth/me")
    def demo_me(user=Depends(require_authenticated)):
        return {"id": user.id, "email": user.email, "full_name": user.full_name,
                "role": user.role, "organization_id": user.organization_id, "demo": True,
                "capabilities": ["review_pricing"] if user.id == demo_users["reviewer"].id else []}

    @app.get("/demo/opportunities")
    def demo_opportunities(user=Depends(require_authenticated)):
        return {"opportunities": [
            {"id": row["id"], "title": row["title"],
             "qualifying_status": row["qualifying_status"], "synthetic": True}
            for row in projects_for(user)
        ]}

    @app.get("/demo/users")
    def demo_notification_recipients(user=Depends(require_authenticated)):
        if user.role != "admin":
            raise HTTPException(status_code=403, detail="Administrator access required.")
        return [
            {
                "id": member.id,
                "email": member.email,
                "full_name": member.full_name,
                "role": member.role,
            }
            for member in demo_users.values()
            if member.organization_id == user.organization_id
        ]

    @app.post("/demo/notifications")
    def demo_create_notification(payload: dict[str, Any], user=Depends(require_authenticated)):
        if user.role != "admin":
            raise HTTPException(status_code=403, detail="Administrator access required.")
        title = str(payload.get("title", "")).strip()
        message = str(payload.get("message", "")).strip()
        category = str(payload.get("type", "info")).strip()
        if not title or len(title) > 160 or not message or len(message) > 4000:
            raise HTTPException(status_code=422, detail="A valid title and message are required.")
        if category not in {"info", "success", "warning", "high_priority"}:
            raise HTTPException(status_code=422, detail="Unsupported notification type.")

        recipient_id = payload.get("user_id")
        if recipient_id:
            recipient = next((
                member for member in demo_users.values()
                if member.id == recipient_id and member.organization_id == user.organization_id
            ), None)
            if recipient is None:
                raise HTTPException(status_code=404, detail="Recipient was not found in this organization.")
            recipients = [recipient]
        else:
            recipients = [
                member for member in demo_users.values()
                if member.organization_id == user.organization_id
            ]

        created_at = datetime.now(timezone.utc).isoformat()
        for recipient in recipients:
            dispatcher.create_notification(
                organization_id=user.organization_id,
                recipient_user_id=recipient.id,
                title=title,
                message=message,
                category=category,
                type=category,
                link=payload.get("link"),
                created_at=created_at,
            )
        return {"created": len(recipients), "recipient_count": len(recipients)}

    @app.get("/demo/notifications")
    def demo_notifications(user=Depends(require_authenticated)):
        scoped = [event for event in dispatcher.events
                  if event.get("organization_id") == user.organization_id
                  and event.get("recipient_user_id") == user.id]
        notifications = [{
            **event,
            "user_id": event.get("recipient_user_id"),
            "type": event.get("type") or event.get("category") or "info",
        } for event in scoped]
        return {"notifications": notifications, "unread_count": sum(not item["is_read"] for item in notifications),
                "total": len(scoped)}

    @app.get("/demo/notifications/unread-count")
    def demo_unread_count(user=Depends(require_authenticated)):
        return {"unread_count": sum(
            not event["is_read"] for event in dispatcher.events
            if event.get("organization_id") == user.organization_id and event.get("recipient_user_id") == user.id
        )}

    @app.patch("/demo/notifications/{notification_id}/read")
    def demo_mark_notification_read(notification_id: str, user=Depends(require_authenticated)):
        event = next((item for item in dispatcher.events
                      if item.get("id") == notification_id
                      and item.get("organization_id") == user.organization_id
                      and item.get("recipient_user_id") == user.id), None)
        if event is None:
            raise HTTPException(status_code=404, detail="Notification not found.")
        event["is_read"] = True
        return {"notification": event}

    @app.get("/demo/roles")
    def demo_roles():
        return {"users": [{"username": name, "role": user.role,
                            "organization_id": user.organization_id,
                            "pricing_review": name == "reviewer"}
                           for name, user in demo_users.items()]}

    app.state.demo_users = demo_users
    app.state.demo_dispatcher = dispatcher
    app.state.demo_runtime_for_context = runtime_for_context
    return app
