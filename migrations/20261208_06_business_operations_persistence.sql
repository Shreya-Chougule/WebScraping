-- Tenant-scoped durable business operations candidate schema.
-- Depends on 20261207_04_opportunity_qualification.sql and
-- 20261207_05_company_knowledge_base.sql. Never execute via the application.
-- External delivery and schedule execution remain disabled.

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17
       OR to_regclass('public.organization_opportunity_associations') IS NULL
       OR to_regclass('public.organization_memberships') IS NULL THEN
        RAISE EXCEPTION 'Business operations dependencies or PostgreSQL version mismatch';
    END IF;
    IF EXISTS (
        SELECT 1 FROM unnest(ARRAY[
            'organization_member_capabilities','organization_workforce_settings',
            'organization_assignment_cursors','opportunity_assignments',
            'opportunity_assignment_collaborators','opportunity_assignment_history',
            'business_contacts','business_templates','business_template_versions',
            'business_conversations','business_messages','business_follow_ups',
            'business_reminders','business_escalations','business_deals',
            'business_deal_history','business_deal_activities','business_deal_notes',
            'business_proposals','business_proposal_versions','business_pricing_lines',
            'business_pricing_approvals','business_negotiations','business_counteroffers',
            'business_proposal_audit','organization_automation_settings',
            'opportunity_automation_overrides','business_follow_up_configs',
            'business_configuration_history'
        ]) AS target(name)
        WHERE to_regclass(format('public.%I', target.name)) IS NOT NULL
    ) THEN RAISE EXCEPTION 'Business operations target relation collision'; END IF;
END;
$preflight$;

CREATE TABLE public.organization_member_capabilities (
    organization_id uuid NOT NULL,
    user_id uuid NOT NULL,
    capability text NOT NULL CHECK (capability IN (
        'pricing_approval_review','escalation_recipient','assignment_queue_review',
        'assignment_recipient','follow_up_recipient','deal_update_recipient'
    )),
    granted_by uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    PRIMARY KEY (organization_id, user_id, capability),
    FOREIGN KEY (organization_id, user_id)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, granted_by)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);

CREATE TABLE public.organization_workforce_settings (
    organization_id uuid NOT NULL,
    user_id uuid NOT NULL,
    availability text NOT NULL DEFAULT 'available'
        CHECK (availability IN ('available', 'unavailable')),
    capacity integer NOT NULL DEFAULT 0 CHECK (capacity >= 0),
    current_workload integer NOT NULL DEFAULT 0
        CHECK (current_workload >= 0 AND current_workload <= capacity),
    updated_by uuid NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    PRIMARY KEY (organization_id, user_id),
    FOREIGN KEY (organization_id, user_id)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, updated_by)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);

CREATE TABLE public.organization_automation_settings (
    organization_id uuid PRIMARY KEY REFERENCES public.organizations(id) ON DELETE RESTRICT,
    communication_mode text NOT NULL DEFAULT 'manual' CHECK (communication_mode IN ('manual','automatic')),
    enabled boolean NOT NULL DEFAULT false,
    daily_limit integer NOT NULL DEFAULT 0 CHECK (daily_limit >= 0),
    minimum_interval_minutes integer NOT NULL DEFAULT 0 CHECK (minimum_interval_minutes >= 0),
    settings jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (pg_catalog.jsonb_typeof(settings)='object'),
    updated_by uuid NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    FOREIGN KEY (organization_id, updated_by)
        REFERENCES public.organization_memberships(organization_id,user_id) ON DELETE RESTRICT
);

CREATE TABLE public.organization_assignment_cursors (
    organization_id uuid PRIMARY KEY REFERENCES public.organizations(id) ON DELETE RESTRICT,
    last_assigned_user_id uuid,
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    FOREIGN KEY (organization_id, last_assigned_user_id)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);

CREATE TABLE public.opportunity_assignments (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    assigned_to uuid,
    assigned_by uuid NOT NULL,
    assignment_mode text NOT NULL CHECK (assignment_mode IN ('automatic', 'manual')),
    status text NOT NULL CHECK (status IN ('active', 'queued', 'released', 'reassigned')),
    is_current boolean NOT NULL DEFAULT true,
    reason text,
    assigned_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    ended_at timestamptz,
    details jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (pg_catalog.jsonb_typeof(details) = 'object'),
    idempotency_key text NOT NULL,
    CONSTRAINT opportunity_assignment_org_id_unique UNIQUE (organization_id, id),
    CONSTRAINT opportunity_assignment_opportunity_fk FOREIGN KEY (organization_id, opportunity_id)
        REFERENCES public.organization_opportunity_associations(organization_id, id) ON DELETE RESTRICT,
    CONSTRAINT opportunity_assignment_owner_fk FOREIGN KEY (organization_id, assigned_to)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    CONSTRAINT opportunity_assignment_actor_fk FOREIGN KEY (organization_id, assigned_by)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    CONSTRAINT opportunity_assignment_org_idempotency_unique UNIQUE (organization_id, idempotency_key),
    CHECK ((is_current AND ended_at IS NULL) OR (NOT is_current AND ended_at IS NOT NULL))
);
CREATE UNIQUE INDEX opportunity_assignments_one_current_idx
    ON public.opportunity_assignments (organization_id, opportunity_id) WHERE is_current;
CREATE INDEX opportunity_assignments_owner_idx
    ON public.opportunity_assignments (organization_id, assigned_to, status, assigned_at DESC);

CREATE TABLE public.opportunity_assignment_collaborators (
    organization_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    user_id uuid NOT NULL,
    added_by uuid NOT NULL,
    added_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    PRIMARY KEY (organization_id, opportunity_id, user_id),
    FOREIGN KEY (organization_id, opportunity_id)
        REFERENCES public.organization_opportunity_associations(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, user_id)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, added_by)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);

CREATE TABLE public.opportunity_assignment_history (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    assignment_id uuid,
    actor_id uuid NOT NULL,
    action text NOT NULL,
    before_state jsonb,
    after_state jsonb NOT NULL DEFAULT '{}'::jsonb,
    idempotency_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, idempotency_key),
    FOREIGN KEY (organization_id, opportunity_id)
        REFERENCES public.organization_opportunity_associations(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, assignment_id)
        REFERENCES public.opportunity_assignments(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, actor_id)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);
CREATE INDEX opportunity_assignment_history_scope_idx
    ON public.opportunity_assignment_history (organization_id, opportunity_id, created_at DESC);

CREATE TABLE public.business_contacts (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    owner_user_id uuid NOT NULL,
    email text,
    phone text,
    verified boolean NOT NULL DEFAULT false,
    opted_out boolean NOT NULL DEFAULT false,
    consent_source text,
    consented_at timestamptz,
    reconsented_at timestamptz,
    data jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (pg_catalog.jsonb_typeof(data) = 'object'),
    idempotency_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, id), UNIQUE (organization_id, idempotency_key),
    FOREIGN KEY (organization_id, opportunity_id)
        REFERENCES public.organization_opportunity_associations(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, owner_user_id)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    CHECK (NOT opted_out OR reconsented_at IS NULL),
    CHECK ((consented_at IS NULL) = (consent_source IS NULL))
);
CREATE INDEX business_contacts_scope_idx ON public.business_contacts (organization_id, opportunity_id);

CREATE TABLE public.business_templates (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES public.organizations(id) ON DELETE RESTRICT,
    name text NOT NULL,
    channel text NOT NULL,
    status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'retired')),
    current_version integer NOT NULL DEFAULT 1 CHECK (current_version > 0),
    requires_approved_knowledge boolean NOT NULL DEFAULT true,
    created_by uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, created_by)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);
CREATE TABLE public.business_template_versions (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    template_id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    body text NOT NULL,
    knowledge_version_ids uuid[] NOT NULL DEFAULT '{}',
    created_by uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, template_id, version),
    FOREIGN KEY (organization_id, template_id)
        REFERENCES public.business_templates(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, created_by)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);

CREATE TABLE public.business_conversations (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    owner_user_id uuid NOT NULL,
    channel text NOT NULL,
    status text NOT NULL DEFAULT 'open',
    data jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, opportunity_id)
        REFERENCES public.organization_opportunity_associations(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, contact_id)
        REFERENCES public.business_contacts(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, owner_user_id)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);
CREATE TABLE public.business_messages (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    actor_id uuid,
    direction text NOT NULL CHECK (direction IN ('inbound', 'outbound', 'internal')),
    kind text NOT NULL,
    delivery_status text NOT NULL,
    provider_message_id text,
    idempotency_key text NOT NULL,
    body text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, id), UNIQUE (organization_id, idempotency_key),
    FOREIGN KEY (organization_id, conversation_id)
        REFERENCES public.business_conversations(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, actor_id)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);
CREATE INDEX business_messages_conversation_idx ON public.business_messages (organization_id, conversation_id, created_at);

CREATE TABLE public.business_follow_ups (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    confirmed_outbound_message_id uuid NOT NULL,
    assigned_to uuid NOT NULL,
    status text NOT NULL CHECK (status IN ('pending', 'approved', 'cancelled', 'completed', 'failed')),
    due_at timestamptz NOT NULL,
    idempotency_key text NOT NULL,
    data jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, id), UNIQUE (organization_id, idempotency_key),
    FOREIGN KEY (organization_id, opportunity_id) REFERENCES public.organization_opportunity_associations(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, contact_id) REFERENCES public.business_contacts(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, conversation_id) REFERENCES public.business_conversations(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, confirmed_outbound_message_id) REFERENCES public.business_messages(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, assigned_to) REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);
CREATE INDEX business_follow_ups_due_idx ON public.business_follow_ups (organization_id, status, due_at);

CREATE TABLE public.opportunity_automation_overrides (
    organization_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    override jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (pg_catalog.jsonb_typeof(override)='object'),
    updated_by uuid NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    PRIMARY KEY (organization_id, opportunity_id),
    FOREIGN KEY (organization_id, opportunity_id)
        REFERENCES public.organization_opportunity_associations(organization_id,id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, updated_by)
        REFERENCES public.organization_memberships(organization_id,user_id) ON DELETE RESTRICT
);

CREATE TABLE public.business_follow_up_configs (
    organization_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    configuration jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (pg_catalog.jsonb_typeof(configuration)='object'),
    enabled boolean NOT NULL DEFAULT false,
    updated_by uuid NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    PRIMARY KEY (organization_id, opportunity_id),
    FOREIGN KEY (organization_id, opportunity_id)
        REFERENCES public.organization_opportunity_associations(organization_id,id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, updated_by)
        REFERENCES public.organization_memberships(organization_id,user_id) ON DELETE RESTRICT
);

CREATE TABLE public.business_configuration_history (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    configuration_kind text NOT NULL CHECK (configuration_kind IN ('automation','opportunity_override','follow_up')),
    opportunity_id uuid,
    before_state jsonb,
    after_state jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(after_state)='object'),
    idempotency_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id,idempotency_key),
    FOREIGN KEY (organization_id) REFERENCES public.organizations(id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id,actor_id) REFERENCES public.organization_memberships(organization_id,user_id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id,opportunity_id) REFERENCES public.organization_opportunity_associations(organization_id,id) ON DELETE RESTRICT
);

CREATE TABLE public.business_reminders (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    opportunity_id uuid,
    recipient_user_id uuid NOT NULL,
    created_by uuid NOT NULL,
    reminder_type text NOT NULL,
    status text NOT NULL DEFAULT 'pending',
    acknowledged_at timestamptz,
    data jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, opportunity_id) REFERENCES public.organization_opportunity_associations(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, recipient_user_id) REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, created_by) REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);

CREATE TABLE public.business_escalations (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    opportunity_id uuid,
    recipient_user_id uuid,
    created_by uuid NOT NULL,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'resolved', 'dismissed')),
    resolution text,
    data jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    resolved_at timestamptz,
    resolved_by uuid,
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, opportunity_id) REFERENCES public.organization_opportunity_associations(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, recipient_user_id) REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, created_by) REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, resolved_by) REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);

CREATE TABLE public.business_deals (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    owner_user_id uuid NOT NULL,
    stage text NOT NULL,
    status text NOT NULL CHECK (status IN ('open', 'won', 'lost', 'on_hold')),
    closure_reason text,
    closed_by uuid,
    closed_at timestamptz,
    idempotency_key text NOT NULL,
    data jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, id), UNIQUE (organization_id, idempotency_key),
    FOREIGN KEY (organization_id, opportunity_id) REFERENCES public.organization_opportunity_associations(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, contact_id) REFERENCES public.business_contacts(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, owner_user_id) REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, closed_by) REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    CHECK ((status IN ('won', 'lost') AND closed_at IS NOT NULL AND closed_by IS NOT NULL AND closure_reason IS NOT NULL)
       OR status NOT IN ('won', 'lost'))
);
CREATE UNIQUE INDEX business_deals_one_active_opportunity_idx
    ON public.business_deals (organization_id, opportunity_id) WHERE status IN ('open', 'on_hold');

CREATE TABLE public.business_deal_history (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(), organization_id uuid NOT NULL,
    deal_id uuid NOT NULL, actor_id uuid NOT NULL, action text NOT NULL,
    before_state jsonb, after_state jsonb NOT NULL, idempotency_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, idempotency_key),
    FOREIGN KEY (organization_id, deal_id) REFERENCES public.business_deals(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, actor_id) REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);
CREATE TABLE public.business_deal_activities (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(), organization_id uuid NOT NULL,
    deal_id uuid NOT NULL, actor_id uuid NOT NULL, activity_type text NOT NULL,
    data jsonb NOT NULL DEFAULT '{}'::jsonb, created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    FOREIGN KEY (organization_id, deal_id) REFERENCES public.business_deals(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, actor_id) REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);
CREATE TABLE public.business_deal_notes (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(), organization_id uuid NOT NULL,
    deal_id uuid NOT NULL, actor_id uuid NOT NULL, body text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    FOREIGN KEY (organization_id, deal_id) REFERENCES public.business_deals(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, actor_id) REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);

CREATE TABLE public.business_proposals (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(), organization_id uuid NOT NULL,
    deal_id uuid NOT NULL, created_by uuid NOT NULL, current_version integer NOT NULL DEFAULT 1,
    status text NOT NULL, pricing_status text NOT NULL DEFAULT 'not_submitted',
    currency char(3) NOT NULL, idempotency_key text NOT NULL, data jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(), updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, id), UNIQUE (organization_id, idempotency_key),
    FOREIGN KEY (organization_id, deal_id) REFERENCES public.business_deals(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, created_by) REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);
CREATE TABLE public.business_proposal_versions (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(), organization_id uuid NOT NULL,
    proposal_id uuid NOT NULL, version integer NOT NULL CHECK (version > 0), snapshot jsonb NOT NULL,
    created_by uuid NOT NULL, idempotency_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, proposal_id, version),
    UNIQUE (organization_id, proposal_id, idempotency_key),
    FOREIGN KEY (organization_id, proposal_id) REFERENCES public.business_proposals(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, created_by) REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);
CREATE TABLE public.business_pricing_lines (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(), organization_id uuid NOT NULL,
    proposal_id uuid NOT NULL, version integer NOT NULL, item_name text NOT NULL,
    quantity numeric(18,4) NOT NULL CHECK (quantity > 0), unit_price numeric(18,4) NOT NULL CHECK (unit_price >= 0),
    discount_percent numeric(7,4) NOT NULL DEFAULT 0 CHECK (discount_percent BETWEEN 0 AND 100),
    tax_rate numeric(7,4) NOT NULL DEFAULT 0 CHECK (tax_rate BETWEEN 0 AND 100),
    line_data jsonb NOT NULL DEFAULT '{}'::jsonb,
    FOREIGN KEY (organization_id, proposal_id, version)
        REFERENCES public.business_proposal_versions(organization_id, proposal_id, version) ON DELETE RESTRICT
);
CREATE TABLE public.business_pricing_approvals (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(), organization_id uuid NOT NULL,
    proposal_id uuid NOT NULL, version integer NOT NULL, requested_by uuid NOT NULL,
    reviewer_id uuid, decision text NOT NULL CHECK (decision IN ('pending', 'approved', 'rejected')),
    reason text, idempotency_key text NOT NULL, created_at timestamptz NOT NULL DEFAULT pg_catalog.now(), decided_at timestamptz,
    UNIQUE (organization_id, idempotency_key),
    FOREIGN KEY (organization_id, proposal_id, version) REFERENCES public.business_proposal_versions(organization_id, proposal_id, version) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, requested_by) REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, reviewer_id) REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    CHECK (decision = 'pending' OR (reviewer_id IS NOT NULL AND decided_at IS NOT NULL AND reviewer_id <> requested_by))
);
CREATE TABLE public.business_negotiations (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(), organization_id uuid NOT NULL,
    proposal_id uuid NOT NULL, created_by uuid NOT NULL, status text NOT NULL,
    data jsonb NOT NULL DEFAULT '{}'::jsonb, idempotency_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(), updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, id), UNIQUE (organization_id, idempotency_key),
    FOREIGN KEY (organization_id, proposal_id) REFERENCES public.business_proposals(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, created_by) REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);
CREATE TABLE public.business_counteroffers (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(), organization_id uuid NOT NULL,
    negotiation_id uuid NOT NULL, created_by uuid NOT NULL, status text NOT NULL,
    data jsonb NOT NULL DEFAULT '{}'::jsonb, idempotency_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, idempotency_key),
    FOREIGN KEY (organization_id, negotiation_id) REFERENCES public.business_negotiations(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, created_by) REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);
CREATE TABLE public.business_proposal_audit (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(), organization_id uuid NOT NULL,
    proposal_id uuid NOT NULL, actor_id uuid NOT NULL, action text NOT NULL,
    before_state jsonb, after_state jsonb NOT NULL, idempotency_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(), UNIQUE (organization_id, idempotency_key),
    FOREIGN KEY (organization_id, proposal_id) REFERENCES public.business_proposals(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, actor_id) REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);

DO $lockdown$
DECLARE rel text;
BEGIN
    FOREACH rel IN ARRAY ARRAY[
        'organization_member_capabilities','organization_workforce_settings','organization_automation_settings',
        'opportunity_automation_overrides','business_follow_up_configs','business_configuration_history',
        'organization_assignment_cursors',
        'opportunity_assignments','opportunity_assignment_collaborators','opportunity_assignment_history',
        'business_contacts','business_templates','business_template_versions','business_conversations',
        'business_messages','business_follow_ups','business_reminders','business_escalations',
        'business_deals','business_deal_history','business_deal_activities','business_deal_notes',
        'business_proposals','business_proposal_versions','business_pricing_lines',
        'business_pricing_approvals','business_negotiations','business_counteroffers','business_proposal_audit'
    ] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', rel);
        EXECUTE format('CREATE POLICY deny_direct_api ON public.%I FOR ALL TO anon, authenticated USING (false) WITH CHECK (false)', rel);
        EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC, anon, authenticated, service_role', rel);
    END LOOP;
END;
$lockdown$;

-- The direct service_role grants are private backend-only and do not constitute
-- application authorization; all API route families remain gated. Audit/version
-- tables are append-only at the ACL layer. No TRUNCATE/REFERENCES/TRIGGER.
GRANT SELECT ON public.organization_member_capabilities,
    public.organization_workforce_settings, public.organization_automation_settings,
    public.opportunity_automation_overrides, public.business_follow_up_configs,
    public.business_configuration_history, public.organization_assignment_cursors,
    public.opportunity_assignments, public.opportunity_assignment_collaborators,
    public.opportunity_assignment_history, public.business_contacts, public.business_templates,
    public.business_template_versions, public.business_conversations, public.business_messages,
    public.business_follow_ups, public.business_reminders, public.business_escalations,
    public.business_deals, public.business_deal_history, public.business_deal_activities,
    public.business_deal_notes, public.business_proposals, public.business_proposal_versions,
    public.business_pricing_lines, public.business_pricing_approvals, public.business_negotiations,
    public.business_counteroffers, public.business_proposal_audit TO service_role;

CREATE FUNCTION public.transition_opportunity_assignment(
    p_organization_id uuid, p_actor_id uuid, p_opportunity_id uuid,
    p_target_user_id uuid, p_mode text, p_close_status text,
    p_reason text, p_idempotency_key text, p_details jsonb DEFAULT '{}'::jsonb
) RETURNS public.opportunity_assignments
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE selected_user uuid; current_row public.opportunity_assignments;
        new_row public.opportunity_assignments; target_settings public.organization_workforce_settings;
        last_user uuid;
BEGIN
    IF p_mode NOT IN ('manual', 'automatic') THEN RAISE EXCEPTION 'invalid_assignment_mode' USING ERRCODE='22023'; END IF;
    IF NOT EXISTS (SELECT 1 FROM public.organization_memberships m
        WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id
          AND m.status='active' AND m.role='admin') THEN
        RAISE EXCEPTION 'active_admin_required' USING ERRCODE='42501';
    END IF;
    PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(p_organization_id::text, 0));
    SELECT * INTO new_row FROM public.opportunity_assignments
      WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
    IF FOUND THEN
        IF new_row.opportunity_id <> p_opportunity_id OR new_row.assigned_by <> p_actor_id THEN
            RAISE EXCEPTION 'assignment_idempotency_conflict' USING ERRCODE='23505';
        END IF;
        RETURN new_row;
    END IF;
    PERFORM 1 FROM public.organization_opportunity_associations a
     WHERE a.organization_id=p_organization_id AND a.id=p_opportunity_id
       AND a.eligibility_status='eligible' AND a.qualifying_status='approved'
       AND a.workflow_status='open' FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'qualified_opportunity_required' USING ERRCODE='23514'; END IF;
    SELECT * INTO current_row FROM public.opportunity_assignments
     WHERE organization_id=p_organization_id AND opportunity_id=p_opportunity_id AND is_current FOR UPDATE;
    IF current_row.id IS NOT NULL AND p_close_status IS NULL THEN
        RAISE EXCEPTION 'active_assignment_already_exists' USING ERRCODE='23505';
    END IF;
    IF current_row.id IS NOT NULL AND p_close_status NOT IN ('released','reassigned') THEN
        RAISE EXCEPTION 'invalid_assignment_transition' USING ERRCODE='22023';
    END IF;
    IF p_mode='automatic' THEN
        INSERT INTO public.organization_assignment_cursors(organization_id)
            VALUES(p_organization_id) ON CONFLICT(organization_id) DO NOTHING;
        SELECT c.last_assigned_user_id INTO last_user FROM public.organization_assignment_cursors c
         WHERE c.organization_id=p_organization_id FOR UPDATE;
        IF p_target_user_id IS NOT NULL THEN
            selected_user := p_target_user_id;
        ELSE
            SELECT m.user_id INTO selected_user FROM public.organization_memberships m
            JOIN public.organization_workforce_settings w
              ON w.organization_id=m.organization_id AND w.user_id=m.user_id
            WHERE m.organization_id=p_organization_id AND m.status='active' AND m.role='employee'
              AND w.availability='available' AND w.current_workload < w.capacity
              AND (current_row.assigned_to IS NULL OR m.user_id <> current_row.assigned_to)
            ORDER BY CASE WHEN last_user IS NULL OR m.user_id::text > last_user::text THEN 0 ELSE 1 END,
                     m.user_id
            FOR UPDATE OF w SKIP LOCKED LIMIT 1;
        END IF;
        IF selected_user IS NULL THEN RAISE EXCEPTION 'no_eligible_employee_available' USING ERRCODE='P0002'; END IF;
    ELSE
        selected_user := p_target_user_id;
    END IF;
    SELECT * INTO target_settings FROM public.organization_workforce_settings w
     JOIN public.organization_memberships m ON m.organization_id=w.organization_id AND m.user_id=w.user_id
     WHERE w.organization_id=p_organization_id AND w.user_id=selected_user
       AND w.availability='available' AND w.current_workload < w.capacity
       AND m.status='active' AND m.role='employee' FOR UPDATE OF w;
    IF NOT FOUND THEN RAISE EXCEPTION 'target_employee_not_eligible' USING ERRCODE='42501'; END IF;
    IF current_row.id IS NOT NULL THEN
        UPDATE public.opportunity_assignments SET is_current=false, status=p_close_status,
               ended_at=pg_catalog.now()
         WHERE id=current_row.id AND organization_id=p_organization_id;
        UPDATE public.organization_workforce_settings SET current_workload=greatest(0,current_workload-1), updated_at=pg_catalog.now()
         WHERE organization_id=p_organization_id AND user_id=current_row.assigned_to;
    END IF;
    INSERT INTO public.opportunity_assignments(organization_id,opportunity_id,assigned_to,assigned_by,
        assignment_mode,status,is_current,reason,idempotency_key,details)
    VALUES(p_organization_id,p_opportunity_id,selected_user,p_actor_id,p_mode,'active',true,
           p_reason,p_idempotency_key,coalesce(p_details,'{}'::jsonb)) RETURNING * INTO new_row;
    UPDATE public.organization_workforce_settings SET current_workload=current_workload+1, updated_at=pg_catalog.now()
     WHERE organization_id=p_organization_id AND user_id=selected_user;
    INSERT INTO public.organization_assignment_cursors(organization_id,last_assigned_user_id,updated_at)
      VALUES(p_organization_id,selected_user,pg_catalog.now())
      ON CONFLICT(organization_id) DO UPDATE SET last_assigned_user_id=EXCLUDED.last_assigned_user_id,updated_at=EXCLUDED.updated_at;
    INSERT INTO public.opportunity_assignment_history(organization_id,opportunity_id,assignment_id,actor_id,
       action,before_state,after_state,idempotency_key)
    VALUES(p_organization_id,p_opportunity_id,new_row.id,p_actor_id,
       CASE WHEN current_row.id IS NULL AND p_mode='automatic' THEN 'auto_assigned'
            WHEN current_row.id IS NULL THEN 'manual_assigned' ELSE 'reassigned' END,
       CASE WHEN current_row.id IS NULL THEN NULL ELSE pg_catalog.to_jsonb(current_row) END,
       pg_catalog.to_jsonb(new_row),p_idempotency_key);
    RETURN new_row;
END;
$function$;

CREATE FUNCTION public.queue_opportunity_assignment(
    p_organization_id uuid, p_actor_id uuid, p_opportunity_id uuid,
    p_close_status text, p_reason text, p_idempotency_key text, p_details jsonb DEFAULT '{}'::jsonb
) RETURNS public.opportunity_assignments
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE current_row public.opportunity_assignments; new_row public.opportunity_assignments;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.organization_memberships m
        WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id
          AND m.status='active' AND m.role='admin') THEN
        RAISE EXCEPTION 'active_admin_required' USING ERRCODE='42501';
    END IF;
    PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(p_organization_id::text, 0));
    SELECT * INTO new_row FROM public.opportunity_assignments
      WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
    IF FOUND THEN RETURN new_row; END IF;
    PERFORM 1 FROM public.organization_opportunity_associations a
      WHERE a.organization_id=p_organization_id AND a.id=p_opportunity_id
        AND a.eligibility_status='eligible' AND a.qualifying_status='approved'
        AND a.workflow_status='open' FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'qualified_opportunity_required' USING ERRCODE='23514'; END IF;
    SELECT * INTO current_row FROM public.opportunity_assignments
      WHERE organization_id=p_organization_id AND opportunity_id=p_opportunity_id AND is_current FOR UPDATE;
    IF current_row.id IS NOT NULL THEN
        IF current_row.status='queued' THEN RAISE EXCEPTION 'already_queued' USING ERRCODE='23505'; END IF;
        IF p_close_status NOT IN ('released','reassigned') THEN RAISE EXCEPTION 'invalid_assignment_transition' USING ERRCODE='22023'; END IF;
        UPDATE public.opportunity_assignments SET is_current=false,status=p_close_status,ended_at=pg_catalog.now()
          WHERE organization_id=p_organization_id AND id=current_row.id;
        UPDATE public.organization_workforce_settings SET current_workload=greatest(0,current_workload-1),updated_at=pg_catalog.now()
          WHERE organization_id=p_organization_id AND user_id=current_row.assigned_to;
    END IF;
    INSERT INTO public.opportunity_assignments(organization_id,opportunity_id,assigned_to,assigned_by,
      assignment_mode,status,is_current,reason,idempotency_key,details)
      VALUES(p_organization_id,p_opportunity_id,NULL,p_actor_id,'manual','queued',true,p_reason,p_idempotency_key,
        coalesce(p_details,'{}'::jsonb)) RETURNING * INTO new_row;
    INSERT INTO public.opportunity_assignment_history(organization_id,opportunity_id,assignment_id,actor_id,
      action,before_state,after_state,idempotency_key)
      VALUES(p_organization_id,p_opportunity_id,new_row.id,p_actor_id,'queued',
        CASE WHEN current_row.id IS NULL THEN NULL ELSE pg_catalog.to_jsonb(current_row) END,
        pg_catalog.to_jsonb(new_row),p_idempotency_key);
    RETURN new_row;
END;
$function$;

CREATE FUNCTION public.set_organization_member_capability(
    p_organization_id uuid, p_actor_id uuid, p_user_id uuid,
    p_capability text, p_enabled boolean
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.organization_memberships m
        WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id
          AND m.status='active' AND m.role='admin') THEN
        RAISE EXCEPTION 'active_admin_required' USING ERRCODE='42501';
    END IF;
    IF p_capability NOT IN ('pricing_approval_review','escalation_recipient','assignment_queue_review',
       'assignment_recipient','follow_up_recipient','deal_update_recipient')
       OR NOT EXISTS (SELECT 1 FROM public.organization_memberships m
          WHERE m.organization_id=p_organization_id AND m.user_id=p_user_id AND m.status='active') THEN
        RAISE EXCEPTION 'active_target_and_supported_capability_required' USING ERRCODE='22023';
    END IF;
    IF p_enabled THEN
        INSERT INTO public.organization_member_capabilities(organization_id,user_id,capability,granted_by)
          VALUES(p_organization_id,p_user_id,p_capability,p_actor_id)
          ON CONFLICT(organization_id,user_id,capability) DO UPDATE SET granted_by=EXCLUDED.granted_by,created_at=pg_catalog.now();
    ELSE
        DELETE FROM public.organization_member_capabilities
         WHERE organization_id=p_organization_id AND user_id=p_user_id AND capability=p_capability;
    END IF;
    RETURN p_enabled;
END;
$function$;

CREATE FUNCTION public.set_organization_workforce_settings(
    p_organization_id uuid, p_actor_id uuid, p_user_id uuid,
    p_availability text, p_capacity integer
) RETURNS public.organization_workforce_settings
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE result_row public.organization_workforce_settings;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.organization_memberships m
        WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id
          AND m.status='active' AND m.role='admin') THEN
        RAISE EXCEPTION 'active_admin_required' USING ERRCODE='42501';
    END IF;
    IF p_availability NOT IN ('available','unavailable') OR p_capacity < 0
       OR NOT EXISTS (SELECT 1 FROM public.organization_memberships m
          WHERE m.organization_id=p_organization_id AND m.user_id=p_user_id
            AND m.status='active' AND m.role='employee') THEN
        RAISE EXCEPTION 'eligible_employee_and_valid_capacity_required' USING ERRCODE='22023';
    END IF;
    INSERT INTO public.organization_workforce_settings(organization_id,user_id,availability,capacity,current_workload,updated_by)
      VALUES(p_organization_id,p_user_id,p_availability,p_capacity,0,p_actor_id)
      ON CONFLICT(organization_id,user_id) DO UPDATE SET availability=EXCLUDED.availability,
        capacity=EXCLUDED.capacity,updated_by=EXCLUDED.updated_by,updated_at=pg_catalog.now()
      WHERE organization_workforce_settings.current_workload <= EXCLUDED.capacity
      RETURNING * INTO result_row;
    IF NOT FOUND THEN RAISE EXCEPTION 'capacity_below_current_workload' USING ERRCODE='23514'; END IF;
    RETURN result_row;
END;
$function$;

CREATE FUNCTION public.mutate_opportunity_collaborator(
    p_organization_id uuid, p_actor_id uuid, p_opportunity_id uuid,
    p_user_id uuid, p_add boolean
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE changed_user uuid; current_assignment_id uuid; action_key text;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.organization_memberships m
        WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id
          AND m.status='active' AND m.role='admin') THEN
        RAISE EXCEPTION 'active_admin_required' USING ERRCODE='42501';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.organization_opportunity_associations a
        WHERE a.organization_id=p_organization_id AND a.id=p_opportunity_id)
       OR NOT EXISTS (SELECT 1 FROM public.organization_memberships m
        WHERE m.organization_id=p_organization_id AND m.user_id=p_user_id AND m.status='active') THEN
        RAISE EXCEPTION 'same_organization_opportunity_and_member_required' USING ERRCODE='42501';
    END IF;
    IF p_add THEN
        INSERT INTO public.opportunity_assignment_collaborators(organization_id,opportunity_id,user_id,added_by)
        VALUES(p_organization_id,p_opportunity_id,p_user_id,p_actor_id)
        ON CONFLICT DO NOTHING RETURNING user_id INTO changed_user;
    ELSE
        DELETE FROM public.opportunity_assignment_collaborators
        WHERE organization_id=p_organization_id AND opportunity_id=p_opportunity_id AND user_id=p_user_id
        RETURNING user_id INTO changed_user;
    END IF;
    IF changed_user IS NOT NULL THEN
        SELECT id INTO current_assignment_id FROM public.opportunity_assignments
          WHERE organization_id=p_organization_id AND opportunity_id=p_opportunity_id AND is_current;
        action_key := pg_catalog.gen_random_uuid()::text;
        INSERT INTO public.opportunity_assignment_history(organization_id,opportunity_id,assignment_id,actor_id,
          action,after_state,idempotency_key)
          VALUES(p_organization_id,p_opportunity_id,current_assignment_id,p_actor_id,
            CASE WHEN p_add THEN 'collaborator_added' ELSE 'collaborator_removed' END,
            pg_catalog.jsonb_build_object('user_id',p_user_id),action_key);
    END IF;
    RETURN p_add;
END;
$function$;

CREATE FUNCTION public.save_business_operations_config(
    p_organization_id uuid, p_actor_id uuid, p_kind text, p_opportunity_id uuid,
    p_configuration jsonb, p_enabled boolean, p_idempotency_key text
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE before_state jsonb; after_state jsonb;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.organization_memberships m
        WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id
          AND m.status='active' AND m.role='admin') THEN
        RAISE EXCEPTION 'active_admin_required' USING ERRCODE='42501';
    END IF;
    IF p_kind NOT IN ('automation','opportunity_override','follow_up')
       OR pg_catalog.jsonb_typeof(p_configuration) <> 'object'
       OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
        RAISE EXCEPTION 'valid_configuration_and_idempotency_key_required' USING ERRCODE='22023';
    END IF;
    IF EXISTS(SELECT 1 FROM public.business_configuration_history h
      WHERE h.organization_id=p_organization_id AND h.idempotency_key=p_idempotency_key) THEN
      RETURN true;
    END IF;
    IF p_kind='automation' THEN
        IF p_opportunity_id IS NOT NULL THEN RAISE EXCEPTION 'organization_configuration_has_no_opportunity' USING ERRCODE='22023'; END IF;
        SELECT pg_catalog.to_jsonb(s) INTO before_state FROM public.organization_automation_settings s WHERE organization_id=p_organization_id FOR UPDATE;
        INSERT INTO public.organization_automation_settings(organization_id,communication_mode,enabled,daily_limit,minimum_interval_minutes,settings,updated_by)
          VALUES(p_organization_id,coalesce(p_configuration->>'communication_mode','manual'),coalesce(p_enabled,false),
            coalesce((p_configuration->>'daily_limit')::integer,0),coalesce((p_configuration->>'minimum_interval_minutes')::integer,0),p_configuration,p_actor_id)
          ON CONFLICT(organization_id) DO UPDATE SET communication_mode=EXCLUDED.communication_mode,
            enabled=EXCLUDED.enabled,daily_limit=EXCLUDED.daily_limit,minimum_interval_minutes=EXCLUDED.minimum_interval_minutes,
            settings=EXCLUDED.settings,updated_by=EXCLUDED.updated_by,updated_at=pg_catalog.now();
        SELECT pg_catalog.to_jsonb(s) INTO after_state FROM public.organization_automation_settings s WHERE organization_id=p_organization_id;
    ELSIF p_kind='opportunity_override' THEN
        IF p_opportunity_id IS NULL THEN RAISE EXCEPTION 'opportunity_required' USING ERRCODE='22023'; END IF;
        SELECT pg_catalog.to_jsonb(s) INTO before_state FROM public.opportunity_automation_overrides s
          WHERE organization_id=p_organization_id AND opportunity_id=p_opportunity_id FOR UPDATE;
        INSERT INTO public.opportunity_automation_overrides(organization_id,opportunity_id,override,updated_by)
          VALUES(p_organization_id,p_opportunity_id,p_configuration,p_actor_id)
          ON CONFLICT(organization_id,opportunity_id) DO UPDATE SET override=EXCLUDED.override,
            updated_by=EXCLUDED.updated_by,updated_at=pg_catalog.now();
        SELECT pg_catalog.to_jsonb(s) INTO after_state FROM public.opportunity_automation_overrides s
          WHERE organization_id=p_organization_id AND opportunity_id=p_opportunity_id;
    ELSE
        IF p_opportunity_id IS NULL THEN RAISE EXCEPTION 'opportunity_required' USING ERRCODE='22023'; END IF;
        SELECT pg_catalog.to_jsonb(s) INTO before_state FROM public.business_follow_up_configs s
          WHERE organization_id=p_organization_id AND opportunity_id=p_opportunity_id FOR UPDATE;
        INSERT INTO public.business_follow_up_configs(organization_id,opportunity_id,configuration,enabled,updated_by)
          VALUES(p_organization_id,p_opportunity_id,p_configuration,coalesce(p_enabled,false),p_actor_id)
          ON CONFLICT(organization_id,opportunity_id) DO UPDATE SET configuration=EXCLUDED.configuration,
            enabled=EXCLUDED.enabled,updated_by=EXCLUDED.updated_by,updated_at=pg_catalog.now();
        SELECT pg_catalog.to_jsonb(s) INTO after_state FROM public.business_follow_up_configs s
          WHERE organization_id=p_organization_id AND opportunity_id=p_opportunity_id;
    END IF;
    INSERT INTO public.business_configuration_history(organization_id,actor_id,configuration_kind,opportunity_id,
      before_state,after_state,idempotency_key)
      VALUES(p_organization_id,p_actor_id,p_kind,p_opportunity_id,before_state,after_state,p_idempotency_key);
    RETURN true;
END;
$function$;

CREATE FUNCTION public.close_business_deal(
    p_organization_id uuid, p_deal_id uuid, p_actor_id uuid,
    p_outcome text, p_reason text, p_idempotency_key text
) RETURNS public.business_deals
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE old_row public.business_deals; new_row public.business_deals;
BEGIN
    IF p_outcome NOT IN ('won','lost') OR length(btrim(coalesce(p_reason,'')))=0 THEN
        RAISE EXCEPTION 'explicit_closure_reason_required' USING ERRCODE='22023';
    END IF;
    SELECT * INTO old_row FROM public.business_deals WHERE organization_id=p_organization_id AND id=p_deal_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'deal_not_found' USING ERRCODE='P0002'; END IF;
    IF NOT EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id
      AND m.user_id=p_actor_id AND m.status='active'
      AND (m.role='admin' OR old_row.owner_user_id=p_actor_id)) THEN
      RAISE EXCEPTION 'deal_owner_or_admin_required' USING ERRCODE='42501'; END IF;
    IF EXISTS (SELECT 1 FROM public.business_deal_history h WHERE h.organization_id=p_organization_id
       AND h.deal_id=p_deal_id AND h.idempotency_key=p_idempotency_key) THEN
       RETURN old_row;
    END IF;
    IF old_row.status NOT IN ('open','on_hold') THEN RAISE EXCEPTION 'deal_not_closable' USING ERRCODE='23514'; END IF;
    UPDATE public.business_deals SET status=p_outcome, closure_reason=p_reason, closed_by=p_actor_id,
      closed_at=pg_catalog.now(),updated_at=pg_catalog.now()
      WHERE organization_id=p_organization_id AND id=p_deal_id RETURNING * INTO new_row;
    INSERT INTO public.business_deal_history(organization_id,deal_id,actor_id,action,before_state,after_state,idempotency_key)
      VALUES(p_organization_id,p_deal_id,p_actor_id,'closed',pg_catalog.to_jsonb(old_row),pg_catalog.to_jsonb(new_row),p_idempotency_key);
    RETURN new_row;
END;
$function$;

CREATE FUNCTION public.create_business_proposal_version(
    p_organization_id uuid, p_proposal_id uuid, p_actor_id uuid,
    p_snapshot jsonb, p_idempotency_key text
) RETURNS public.business_proposal_versions
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE proposal_row public.business_proposals; version_row public.business_proposal_versions;
BEGIN
    SELECT * INTO proposal_row FROM public.business_proposals
      WHERE organization_id=p_organization_id AND id=p_proposal_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'proposal_not_found' USING ERRCODE='P0002'; END IF;
    IF NOT EXISTS (
      SELECT 1
      FROM public.organization_memberships m
      JOIN public.business_deals d
        ON d.organization_id=m.organization_id AND d.id=proposal_row.deal_id
      WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active'
        AND (m.role='admin' OR d.owner_user_id=p_actor_id)
    ) THEN
      RAISE EXCEPTION 'proposal_owner_or_admin_required' USING ERRCODE='42501';
    END IF;
    IF proposal_row.status IN ('APPROVED','READY_FOR_CLIENT','SHARED','ACCEPTED','REJECTED','WITHDRAWN','EXPIRED') THEN
      RAISE EXCEPTION 'proposal_version_immutable' USING ERRCODE='23514'; END IF;
    SELECT * INTO version_row FROM public.business_proposal_versions
      WHERE organization_id=p_organization_id AND proposal_id=p_proposal_id
        AND idempotency_key=p_idempotency_key;
    IF FOUND THEN
      IF version_row.created_by <> p_actor_id OR version_row.snapshot <> p_snapshot THEN
        RAISE EXCEPTION 'proposal_version_idempotency_conflict' USING ERRCODE='23505';
      END IF;
      RETURN version_row;
    END IF;
    INSERT INTO public.business_proposal_versions(organization_id,proposal_id,version,snapshot,created_by,idempotency_key)
      VALUES(p_organization_id,p_proposal_id,proposal_row.current_version+1,p_snapshot,p_actor_id,p_idempotency_key)
      RETURNING * INTO version_row;
    UPDATE public.business_proposals SET current_version=version_row.version,updated_at=pg_catalog.now()
      WHERE organization_id=p_organization_id AND id=p_proposal_id;
    INSERT INTO public.business_proposal_audit(organization_id,proposal_id,actor_id,action,before_state,after_state,idempotency_key)
      VALUES(p_organization_id,p_proposal_id,p_actor_id,'version_created',pg_catalog.to_jsonb(proposal_row),pg_catalog.to_jsonb(version_row),p_idempotency_key);
    RETURN version_row;
END;
$function$;

CREATE FUNCTION public.request_business_pricing_approval(
    p_organization_id uuid, p_proposal_id uuid, p_actor_id uuid,
    p_reason text, p_idempotency_key text
) RETURNS public.business_pricing_approvals
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE proposal_row public.business_proposals; result_row public.business_pricing_approvals;
BEGIN
    IF p_idempotency_key IS NULL OR length(btrim(p_idempotency_key))=0 THEN
      RAISE EXCEPTION 'pricing_idempotency_key_required' USING ERRCODE='22023';
    END IF;
    SELECT * INTO result_row FROM public.business_pricing_approvals
      WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
    IF FOUND THEN
      IF result_row.proposal_id <> p_proposal_id OR result_row.requested_by <> p_actor_id THEN
        RAISE EXCEPTION 'pricing_idempotency_conflict' USING ERRCODE='23505';
      END IF;
      RETURN result_row;
    END IF;
    SELECT * INTO proposal_row FROM public.business_proposals
      WHERE organization_id=p_organization_id AND id=p_proposal_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'proposal_not_found' USING ERRCODE='P0002'; END IF;
    IF NOT EXISTS (
      SELECT 1 FROM public.organization_memberships m
      JOIN public.business_deals d ON d.organization_id=m.organization_id AND d.id=proposal_row.deal_id
      WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active'
        AND (m.role='admin' OR d.owner_user_id=p_actor_id)
    ) THEN RAISE EXCEPTION 'proposal_owner_or_admin_required' USING ERRCODE='42501'; END IF;
    IF proposal_row.current_version < 1 OR proposal_row.status IN ('ACCEPTED','REJECTED','WITHDRAWN','EXPIRED') THEN
      RAISE EXCEPTION 'proposal_not_reviewable' USING ERRCODE='23514';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.business_proposal_versions v
      WHERE v.organization_id=p_organization_id AND v.proposal_id=p_proposal_id
        AND v.version=proposal_row.current_version) THEN
      RAISE EXCEPTION 'proposal_version_required' USING ERRCODE='23514';
    END IF;
    INSERT INTO public.business_pricing_approvals(
      organization_id,proposal_id,version,requested_by,decision,reason,idempotency_key
    ) VALUES(p_organization_id,p_proposal_id,proposal_row.current_version,p_actor_id,'pending',p_reason,p_idempotency_key)
    RETURNING * INTO result_row;
    UPDATE public.business_proposals SET pricing_status='PENDING_APPROVAL',updated_at=pg_catalog.now()
      WHERE organization_id=p_organization_id AND id=p_proposal_id;
    INSERT INTO public.business_proposal_audit(organization_id,proposal_id,actor_id,action,before_state,after_state,idempotency_key)
      VALUES(p_organization_id,p_proposal_id,p_actor_id,'pricing_requested',pg_catalog.to_jsonb(proposal_row),
        pg_catalog.to_jsonb(result_row),p_idempotency_key);
    RETURN result_row;
END;
$function$;

CREATE FUNCTION public.decide_business_pricing(
    p_organization_id uuid, p_approval_id uuid, p_actor_id uuid,
    p_decision text, p_reason text
) RETURNS public.business_pricing_approvals
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE approval_row public.business_pricing_approvals; proposal_row public.business_proposals;
BEGIN
    p_decision := pg_catalog.lower(pg_catalog.btrim(p_decision));
    IF p_decision NOT IN ('approved','rejected') THEN RAISE EXCEPTION 'invalid_pricing_decision' USING ERRCODE='22023'; END IF;
    IF NOT EXISTS(SELECT 1 FROM public.organization_memberships m JOIN public.organization_member_capabilities c
       ON c.organization_id=m.organization_id AND c.user_id=m.user_id AND c.capability='pricing_approval_review'
       WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active') THEN
       RAISE EXCEPTION 'pricing_review_capability_required' USING ERRCODE='42501'; END IF;
    SELECT * INTO approval_row FROM public.business_pricing_approvals
      WHERE organization_id=p_organization_id AND id=p_approval_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'pricing_request_not_found' USING ERRCODE='P0002'; END IF;
    IF approval_row.decision=p_decision AND approval_row.reviewer_id=p_actor_id THEN RETURN approval_row; END IF;
    IF approval_row.decision <> 'pending' THEN RAISE EXCEPTION 'pending_pricing_request_required' USING ERRCODE='P0002'; END IF;
    IF approval_row.requested_by=p_actor_id THEN RAISE EXCEPTION 'self_approval_denied' USING ERRCODE='42501'; END IF;
    SELECT * INTO proposal_row FROM public.business_proposals
      WHERE organization_id=p_organization_id AND id=approval_row.proposal_id FOR UPDATE;
    IF proposal_row.current_version <> approval_row.version THEN RAISE EXCEPTION 'pricing_version_stale' USING ERRCODE='23514'; END IF;
    UPDATE public.business_pricing_approvals SET decision=p_decision,reviewer_id=p_actor_id,
      reason=p_reason,decided_at=pg_catalog.now()
      WHERE organization_id=p_organization_id AND id=p_approval_id RETURNING * INTO approval_row;
    UPDATE public.business_proposals SET pricing_status=pg_catalog.upper(p_decision),updated_at=pg_catalog.now()
      WHERE organization_id=p_organization_id AND id=approval_row.proposal_id;
    INSERT INTO public.business_proposal_audit(organization_id,proposal_id,actor_id,action,after_state,idempotency_key)
      VALUES(p_organization_id,approval_row.proposal_id,p_actor_id,'pricing_'||p_decision,
             pg_catalog.to_jsonb(approval_row),approval_row.idempotency_key||':'||p_decision);
    RETURN approval_row;
END;
$function$;

REVOKE ALL ON FUNCTION public.set_organization_member_capability(uuid,uuid,uuid,text,boolean) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.set_organization_workforce_settings(uuid,uuid,uuid,text,integer) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.mutate_opportunity_collaborator(uuid,uuid,uuid,uuid,boolean) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.save_business_operations_config(uuid,uuid,text,uuid,jsonb,boolean,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.transition_opportunity_assignment(uuid,uuid,uuid,uuid,text,text,text,text,jsonb) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.queue_opportunity_assignment(uuid,uuid,uuid,text,text,text,jsonb) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.close_business_deal(uuid,uuid,uuid,text,text,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.create_business_proposal_version(uuid,uuid,uuid,jsonb,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.decide_business_pricing(uuid,uuid,uuid,text,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.request_business_pricing_approval(uuid,uuid,uuid,text,text) FROM PUBLIC,anon,authenticated;
GRANT EXECUTE ON FUNCTION public.transition_opportunity_assignment(uuid,uuid,uuid,uuid,text,text,text,text,jsonb) TO service_role;
GRANT EXECUTE ON FUNCTION public.queue_opportunity_assignment(uuid,uuid,uuid,text,text,text,jsonb) TO service_role;
GRANT EXECUTE ON FUNCTION public.set_organization_member_capability(uuid,uuid,uuid,text,boolean) TO service_role;
GRANT EXECUTE ON FUNCTION public.set_organization_workforce_settings(uuid,uuid,uuid,text,integer) TO service_role;
GRANT EXECUTE ON FUNCTION public.mutate_opportunity_collaborator(uuid,uuid,uuid,uuid,boolean) TO service_role;
GRANT EXECUTE ON FUNCTION public.save_business_operations_config(uuid,uuid,text,uuid,jsonb,boolean,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.close_business_deal(uuid,uuid,uuid,text,text,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.create_business_proposal_version(uuid,uuid,uuid,jsonb,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.decide_business_pricing(uuid,uuid,uuid,text,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.request_business_pricing_approval(uuid,uuid,uuid,text,text) TO service_role;

COMMIT;
