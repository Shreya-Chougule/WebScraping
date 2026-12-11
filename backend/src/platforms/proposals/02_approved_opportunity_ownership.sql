-- PROPOSAL ONLY: approved shared-canonical / private-intake opportunity model.
-- Do not execute until staging schema, organization status, and role contracts
-- have been verified by the database owner.
--
-- Approved decisions:
--   - public.projects is the canonical opportunity record.
--   - organization_opportunity_associations isolates organization workflow state.
--   - manual_opportunity_intakes remains private until explicit Admin approval.
--   - unlinked intake expires after 90 days.
--   - client_name, personal email, phone, and contact_info are excluded.
--   - expired payload deletion preserves only minimal non-sensitive audit metadata.

BEGIN;

DO $preflight$
BEGIN
    IF pg_catalog.to_regclass('public.organizations') IS NULL
       OR pg_catalog.to_regclass('public.organization_memberships') IS NULL
       OR pg_catalog.to_regclass('public.projects') IS NULL THEN
        RAISE EXCEPTION 'opportunity_schema_dependencies_required';
    END IF;

    IF pg_catalog.to_regclass('public.manual_opportunity_intakes') IS NOT NULL
       OR pg_catalog.to_regclass('public.organization_opportunity_associations') IS NOT NULL
       OR pg_catalog.to_regclass('public.manual_opportunity_audit_events') IS NOT NULL THEN
        RAISE EXCEPTION 'opportunity_object_name_collision';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_catalog.pg_roles
        WHERE rolname = 'service_role'
    ) THEN
        RAISE EXCEPTION 'supabase_service_role_required';
    END IF;
END;
$preflight$;

CREATE TABLE public.manual_opportunity_intakes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES public.organizations(id) ON DELETE RESTRICT,
    submitted_by UUID NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('pending_review', 'linked', 'published', 'expired')
    ),
    submitted_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    canonical_url_hash TEXT NOT NULL CHECK (
        length(canonical_url_hash) = 64
        AND canonical_url_hash ~ '^[0-9a-f]+$'
    ),
    payload JSONB NOT NULL,
    linked_canonical_project_id UUID,
    CONSTRAINT fk_manual_intake_actor_membership
        FOREIGN KEY (organization_id, submitted_by)
        REFERENCES public.organization_memberships(organization_id, user_id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_manual_intake_canonical_project
        FOREIGN KEY (linked_canonical_project_id)
        REFERENCES public.projects(id)
        ON DELETE RESTRICT,
    CONSTRAINT chk_manual_intake_expiry
        CHECK (expires_at = submitted_at + INTERVAL '90 days'),
    CONSTRAINT chk_manual_intake_sensitive_payload_exclusion
        CHECK (
            NOT payload ? 'client_name'
            AND NOT payload ? 'contact_info'
            AND NOT payload ? 'personal_email'
            AND NOT payload ? 'phone'
        )
);

CREATE INDEX idx_manual_intake_org_status_expiry
    ON public.manual_opportunity_intakes (
        organization_id,
        status,
        expires_at
    );

CREATE UNIQUE INDEX uq_manual_intake_canonical_hash
    ON public.manual_opportunity_intakes (
        organization_id,
        canonical_url_hash,
        submitted_at
    );

CREATE TABLE public.organization_opportunity_associations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES public.organizations(id) ON DELETE RESTRICT,
    canonical_project_id UUID NOT NULL REFERENCES public.projects(id) ON DELETE RESTRICT,
    linked_by UUID,
    qualifying_status TEXT NOT NULL
        CHECK (qualifying_status IN ('pending', 'approved', 'rejected')),
    qualification_score INTEGER CHECK (qualification_score BETWEEN 0 AND 100),
    workflow_status TEXT,
    idempotency_key TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT fk_org_opportunity_link_actor_membership
        FOREIGN KEY (organization_id, linked_by)
        REFERENCES public.organization_memberships(organization_id, user_id)
        ON DELETE RESTRICT,
    CONSTRAINT uq_organization_opportunity_association
        UNIQUE (organization_id, canonical_project_id),
    CONSTRAINT uq_organization_opportunity_idempotency
        UNIQUE (organization_id, idempotency_key)
);

CREATE INDEX idx_org_opportunity_association_org_status
    ON public.organization_opportunity_associations (
        organization_id,
        qualifying_status
    );

CREATE TABLE public.manual_opportunity_audit_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES public.organizations(id) ON DELETE RESTRICT,
    manual_intake_id UUID NOT NULL,
    actor_id UUID NOT NULL,
    action TEXT NOT NULL CHECK (
        action IN (
            'submitted',
            'linked_to_canonical',
            'published_canonical',
            'deleted_after_retention'
        )
    ),
    canonical_project_id UUID REFERENCES public.projects(id) ON DELETE RESTRICT,
    deleted_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT fk_manual_audit_actor_membership
        FOREIGN KEY (organization_id, actor_id)
        REFERENCES public.organization_memberships(organization_id, user_id)
        ON DELETE RESTRICT,
    CONSTRAINT chk_manual_audit_retention_action
        CHECK (
            (action = 'deleted_after_retention' AND deleted_at IS NOT NULL
             AND canonical_project_id IS NULL)
            OR
            (action <> 'deleted_after_retention')
        )
);

CREATE INDEX idx_manual_audit_org_created
    ON public.manual_opportunity_audit_events (
        organization_id,
        created_at DESC
    );

ALTER TABLE public.manual_opportunity_intakes ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.organization_opportunity_associations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.manual_opportunity_audit_events ENABLE ROW LEVEL SECURITY;

CREATE POLICY deny_direct_manual_intake_api
    ON public.manual_opportunity_intakes
    FOR ALL TO anon, authenticated
    USING (FALSE)
    WITH CHECK (FALSE);

CREATE POLICY deny_direct_opportunity_association_api
    ON public.organization_opportunity_associations
    FOR ALL TO anon, authenticated
    USING (FALSE)
    WITH CHECK (FALSE);

CREATE POLICY deny_direct_manual_audit_api
    ON public.manual_opportunity_audit_events
    FOR ALL TO anon, authenticated
    USING (FALSE)
    WITH CHECK (FALSE);

REVOKE ALL ON TABLE public.manual_opportunity_intakes,
                  public.organization_opportunity_associations,
                  public.manual_opportunity_audit_events
    FROM PUBLIC, anon, authenticated, service_role;

GRANT SELECT, INSERT, UPDATE, DELETE
    ON TABLE public.manual_opportunity_intakes
    TO service_role;
GRANT SELECT, INSERT, UPDATE
    ON TABLE public.organization_opportunity_associations
    TO service_role;
GRANT SELECT, INSERT
    ON TABLE public.manual_opportunity_audit_events
    TO service_role;

COMMIT;

-- Rollback guidance:
--   Run only after verifying application dependencies are disabled and the
--   proposal tables are empty. A forward migration is required if any private
--   intake or audit record exists. Preserve audit history; never use broad
--   cascading DELETE on linked canonical projects or organization records.
