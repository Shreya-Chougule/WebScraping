from backend.src.business_ops.context import TrustedBusinessContext
from backend.src.business_ops.providers import (
    ContextualQualifiedOpportunityProvider,
    SupabaseQualifiedOpportunitySource,
)


class _OpportunityRepository:
    def __init__(self, organization_id: str):
        self.context = None
        self.organization_id = organization_id
        self.associations = [
            {"id": "assoc-approved", "organization_id": organization_id,
             "canonical_project_id": "canonical-1", "eligibility_status": "eligible",
             "qualifying_status": "approved", "qualification_score": 82.5},
            {"id": "assoc-pending", "organization_id": organization_id,
             "canonical_project_id": "canonical-2", "eligibility_status": "pending",
             "qualifying_status": "pending", "qualification_score": None},
            {"id": "assoc-other-tenant", "organization_id": "other-org",
             "canonical_project_id": "canonical-3", "eligibility_status": "eligible",
             "qualifying_status": "approved", "qualification_score": 90},
        ]

    def list_associations(self):
        return list(self.associations)

    def get_canonical_projects(self, project_ids):
        return [{"id": value, "title": "Synthetic opportunity"} for value in project_ids]


def test_qualified_provider_exposes_only_approved_same_tenant_associations():
    context = TrustedBusinessContext(
        user_id="admin-1", organization_id="org-1", membership_id="membership-1",
        role="admin", team_ids=frozenset(), organization_team_ids=frozenset(),
    )
    repository = _OpportunityRepository(context.organization_id)
    source = SupabaseQualifiedOpportunitySource(repository, context)
    provider = ContextualQualifiedOpportunityProvider(
        context=context, association_reader=source, details_reader=source,
    )

    opportunities = provider.list_qualified_opportunities()

    assert [item.opportunity_association_id for item in opportunities] == ["assoc-approved"]
    assert opportunities[0].source_project_id == "canonical-1"
    assert opportunities[0].commercial_fit_score == 82.5
    assert provider.get_opportunity("assoc-pending") is None
    assert provider.get_opportunity("assoc-other-tenant") is None


def test_qualified_provider_rejects_a_different_trusted_context():
    context = TrustedBusinessContext(
        user_id="admin-1", organization_id="org-1", membership_id="membership-1",
        role="admin", team_ids=frozenset(), organization_team_ids=frozenset(),
    )
    other = TrustedBusinessContext(
        user_id="admin-2", organization_id="org-2", membership_id="membership-2",
        role="admin", team_ids=frozenset(), organization_team_ids=frozenset(),
    )
    source = SupabaseQualifiedOpportunitySource(_OpportunityRepository("org-1"), context)

    try:
        source.list_associations(context=other)
    except PermissionError:
        pass
    else:
        raise AssertionError("provider accepted a different organization context")


def test_manually_approved_opportunity_remains_assignment_eligible_without_a_score():
    context = TrustedBusinessContext(
        user_id="admin-1", organization_id="org-1", membership_id="membership-1",
        role="admin", team_ids=frozenset(), organization_team_ids=frozenset(),
    )
    repository = _OpportunityRepository(context.organization_id)
    repository.associations.append({
        "id": "assoc-manual", "organization_id": context.organization_id,
        "canonical_project_id": "canonical-manual", "eligibility_status": "eligible",
        "qualifying_status": "approved", "qualification_score": None,
        "qualification_method": "manual",
    })
    source = SupabaseQualifiedOpportunitySource(repository, context)
    provider = ContextualQualifiedOpportunityProvider(
        context=context, association_reader=source, details_reader=source,
    )

    manual = provider.get_opportunity("assoc-manual")

    assert manual is not None
    assert manual.qualifying_status == "approved"
    assert manual.is_qualified is True
    assert manual.commercial_fit_score is None
    assert manual.can_be_assigned is True
