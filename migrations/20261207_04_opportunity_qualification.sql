-- Organization opportunity ownership, private intake, and qualification.
-- Candidate only: requires owner-approved staging review before live use.
-- Depends on 20261207_01 and 20261207_03.  It performs no identity backfill,
-- Admin bootstrap, canonical-project publication, or external discovery.

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17 THEN
        RAISE EXCEPTION 'Expected PostgreSQL 17; review this candidate migration';
    END IF;
    IF to_regclass('public.projects') IS NULL
       OR to_regclass('public.organizations') IS NULL
       OR to_regclass('public.organization_memberships') IS NULL THEN
        RAISE EXCEPTION 'Opportunity migration dependencies are missing';
    END IF;
    IF EXISTS (
        SELECT 1 FROM unnest(ARRAY[
            'manual_opportunity_intakes', 'organization_opportunity_associations',
            'manual_opportunity_audit_events', 'organization_qualification_configs',
            'opportunity_qualification_history'
        ]) AS target(name)
        WHERE to_regclass(format('public.%I', target.name)) IS NOT NULL
    ) THEN
        RAISE EXCEPTION 'Opportunity target relation exists; reconcile before applying';
    END IF;
END;
$preflight$;

CREATE TABLE public.manual_opportunity_intakes (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES public.organizations(id) ON DELETE RESTRICT,
    submitted_by uuid NOT NULL,
    idempotency_key text NOT NULL CHECK (length(btrim(idempotency_key)) > 0),
    status text NOT NULL DEFAULT 'pending_review'
        CHECK (status IN ('pending_review', 'linked', 'published', 'expired')),
    submitted_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    expires_at timestamptz NOT NULL,
    canonical_url_hash text NOT NULL CHECK (canonical_url_hash ~ '^[0-9a-f]{64}$'),
    payload jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(payload) = 'object'),
    linked_canonical_project_id uuid REFERENCES public.projects(id) ON DELETE RESTRICT,
    CONSTRAINT manual_intake_actor_membership_fk
        FOREIGN KEY (organization_id, submitted_by)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    CONSTRAINT manual_intake_org_id_unique UNIQUE (organization_id, id),
    CONSTRAINT manual_intake_org_idempotency_unique UNIQUE (organization_id, idempotency_key),
    CONSTRAINT manual_intake_retention_window CHECK (expires_at = submitted_at + interval '90 days'),
    CONSTRAINT manual_intake_payload_allowlist CHECK (
        NOT (payload ?| ARRAY['client_name', 'contact_info', 'personal_email', 'phone', 'email'])
    )
);
CREATE INDEX manual_intakes_org_status_expiry_idx
    ON public.manual_opportunity_intakes (organization_id, status, expires_at);
CREATE INDEX manual_intakes_org_url_hash_idx
    ON public.manual_opportunity_intakes (organization_id, canonical_url_hash);

CREATE TABLE public.organization_opportunity_associations (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES public.organizations(id) ON DELETE RESTRICT,
    canonical_project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE RESTRICT,
    linked_by uuid,
    eligibility_status text NOT NULL DEFAULT 'pending'
        CHECK (eligibility_status IN ('pending', 'eligible', 'ineligible')),
    qualifying_status text NOT NULL DEFAULT 'pending'
        CHECK (qualifying_status IN ('pending', 'approved', 'rejected')),
    qualification_score numeric(5,2) CHECK (qualification_score BETWEEN 0 AND 100),
    qualification_config_version integer,
    qualification_reason text,
    workflow_status text NOT NULL DEFAULT 'open'
        CHECK (workflow_status IN ('open', 'on_hold', 'closed', 'disqualified')),
    idempotency_key text NOT NULL CHECK (length(btrim(idempotency_key)) > 0),
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    CONSTRAINT association_actor_membership_fk
        FOREIGN KEY (organization_id, linked_by)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    CONSTRAINT association_org_id_unique UNIQUE (organization_id, id),
    CONSTRAINT association_org_project_unique UNIQUE (organization_id, canonical_project_id),
    CONSTRAINT association_org_idempotency_unique UNIQUE (organization_id, idempotency_key),
    CONSTRAINT association_qualification_consistency CHECK (
        (qualifying_status = 'approved'
            AND eligibility_status = 'eligible'
            AND qualification_score IS NOT NULL
            AND qualification_config_version IS NOT NULL)
        OR qualifying_status <> 'approved'
    )
);
CREATE INDEX opportunity_associations_org_qualification_idx
    ON public.organization_opportunity_associations
       (organization_id, qualifying_status, eligibility_status, updated_at DESC);

CREATE TABLE public.organization_qualification_configs (
    organization_id uuid PRIMARY KEY REFERENCES public.organizations(id) ON DELETE RESTRICT,
    version integer NOT NULL CHECK (version > 0),
    mandatory_eligibility_rules jsonb NOT NULL
        CHECK (pg_catalog.jsonb_typeof(mandatory_eligibility_rules) = 'object'),
    commercial_scoring_weights jsonb,
    enabled boolean NOT NULL DEFAULT false,
    updated_by uuid NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    CONSTRAINT qualification_config_actor_membership_fk
        FOREIGN KEY (organization_id, updated_by)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    CONSTRAINT qualification_config_weights_object CHECK (
        commercial_scoring_weights IS NULL
        OR pg_catalog.jsonb_typeof(commercial_scoring_weights) = 'object'
    )
);

CREATE TABLE public.opportunity_qualification_history (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    association_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    action text NOT NULL CHECK (action IN ('eligibility_recorded', 'qualified', 'rejected', 'config_changed')),
    before_state jsonb,
    after_state jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(after_state) = 'object'),
    idempotency_key text NOT NULL CHECK (length(btrim(idempotency_key)) > 0),
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    CONSTRAINT qualification_history_association_fk
        FOREIGN KEY (organization_id, association_id)
        REFERENCES public.organization_opportunity_associations(organization_id, id) ON DELETE RESTRICT,
    CONSTRAINT qualification_history_actor_fk
        FOREIGN KEY (organization_id, actor_id)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    CONSTRAINT qualification_history_org_idempotency_unique UNIQUE (organization_id, idempotency_key)
);
CREATE INDEX qualification_history_org_association_idx
    ON public.opportunity_qualification_history (organization_id, association_id, created_at DESC);

ALTER TABLE public.manual_opportunity_intakes ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.organization_opportunity_associations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.organization_qualification_configs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.opportunity_qualification_history ENABLE ROW LEVEL SECURITY;
CREATE POLICY deny_direct_api ON public.manual_opportunity_intakes
    FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY deny_direct_api ON public.organization_opportunity_associations
    FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY deny_direct_api ON public.organization_qualification_configs
    FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY deny_direct_api ON public.opportunity_qualification_history
    FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);

REVOKE ALL ON TABLE public.manual_opportunity_intakes,
    public.organization_opportunity_associations,
    public.organization_qualification_configs,
    public.opportunity_qualification_history FROM PUBLIC, anon, authenticated, service_role;

-- Table access remains unavailable to the shared service role. The API uses
-- narrowly scoped SECURITY DEFINER functions which re-check active membership
-- and role. App-level authorization must still bind the verified JWT subject.
CREATE FUNCTION public.submit_manual_opportunity_intake(
    p_organization_id uuid, p_actor_id uuid, p_idempotency_key text,
    p_canonical_url_hash text, p_payload jsonb
) RETURNS public.manual_opportunity_intakes
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE result_row public.manual_opportunity_intakes;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM public.organizations o
        JOIN public.organization_memberships m ON m.organization_id = o.id
        WHERE o.id = p_organization_id AND o.status = 'active'
          AND m.user_id = p_actor_id AND m.status = 'active'
          AND m.role IN ('admin', 'employee', 'team_manager')
    ) THEN RAISE EXCEPTION 'active_membership_required' USING ERRCODE = '42501'; END IF;
    INSERT INTO public.manual_opportunity_intakes
        (organization_id, submitted_by, idempotency_key, expires_at, canonical_url_hash, payload)
    VALUES (p_organization_id, p_actor_id, p_idempotency_key,
            pg_catalog.now() + interval '90 days', p_canonical_url_hash, p_payload)
    ON CONFLICT (organization_id, idempotency_key) DO NOTHING;
    SELECT * INTO result_row FROM public.manual_opportunity_intakes
     WHERE organization_id = p_organization_id AND idempotency_key = p_idempotency_key
       AND submitted_by = p_actor_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'idempotency_key_conflict' USING ERRCODE = '23505'; END IF;
    INSERT INTO public.manual_opportunity_audit_events
        (organization_id, manual_intake_id, actor_id, action, idempotency_key)
    VALUES (p_organization_id, result_row.id, p_actor_id, 'submitted',
            'submitted:' || p_idempotency_key)
    ON CONFLICT DO NOTHING;
    RETURN result_row;
END;
$function$;

CREATE TABLE public.manual_opportunity_audit_events (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    manual_intake_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    action text NOT NULL CHECK (action IN ('submitted', 'linked_to_canonical', 'deleted_after_retention')),
    canonical_project_id uuid REFERENCES public.projects(id) ON DELETE RESTRICT,
    deleted_at timestamptz,
    idempotency_key text NOT NULL CHECK (length(btrim(idempotency_key)) > 0),
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    CONSTRAINT manual_audit_intake_fk FOREIGN KEY (organization_id, manual_intake_id)
        REFERENCES public.manual_opportunity_intakes(organization_id, id) ON DELETE RESTRICT,
    CONSTRAINT manual_audit_actor_fk FOREIGN KEY (organization_id, actor_id)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    CONSTRAINT manual_audit_org_idempotency_unique UNIQUE (organization_id, idempotency_key),
    CONSTRAINT manual_audit_retention_shape CHECK (
       (action = 'deleted_after_retention' AND deleted_at IS NOT NULL AND canonical_project_id IS NULL)
       OR (action <> 'deleted_after_retention' AND deleted_at IS NULL)
    )
);
CREATE INDEX manual_opportunity_audit_org_created_idx
    ON public.manual_opportunity_audit_events (organization_id, created_at DESC);
ALTER TABLE public.manual_opportunity_audit_events ENABLE ROW LEVEL SECURITY;
CREATE POLICY deny_direct_api ON public.manual_opportunity_audit_events
    FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
REVOKE ALL ON TABLE public.manual_opportunity_audit_events FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON TABLE public.manual_opportunity_intakes,
    public.organization_opportunity_associations,
    public.organization_qualification_configs,
    public.opportunity_qualification_history,
    public.manual_opportunity_audit_events TO service_role;

CREATE FUNCTION public.link_manual_opportunity_intake(
    p_organization_id uuid, p_actor_id uuid, p_intake_id uuid,
    p_canonical_project_id uuid, p_idempotency_key text
) RETURNS public.organization_opportunity_associations
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE intake_row public.manual_opportunity_intakes;
        association_row public.organization_opportunity_associations;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM public.organizations o
        JOIN public.organization_memberships m ON m.organization_id = o.id
        WHERE o.id = p_organization_id AND o.status = 'active'
          AND m.user_id = p_actor_id AND m.status = 'active' AND m.role = 'admin'
    ) THEN RAISE EXCEPTION 'active_admin_required' USING ERRCODE = '42501'; END IF;
    PERFORM 1 FROM public.projects p WHERE p.id = p_canonical_project_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'canonical_opportunity_not_found' USING ERRCODE = 'P0002'; END IF;
    SELECT * INTO intake_row FROM public.manual_opportunity_intakes
     WHERE id = p_intake_id AND organization_id = p_organization_id FOR UPDATE;
    IF NOT FOUND OR intake_row.expires_at <= pg_catalog.now()
       OR intake_row.status NOT IN ('pending_review', 'linked') THEN
        RAISE EXCEPTION 'manual_intake_not_linkable' USING ERRCODE = 'P0002';
    END IF;
    IF intake_row.status = 'linked' AND intake_row.linked_canonical_project_id <> p_canonical_project_id THEN
        RAISE EXCEPTION 'manual_intake_already_linked' USING ERRCODE = '23505';
    END IF;
    INSERT INTO public.organization_opportunity_associations
        (organization_id, canonical_project_id, linked_by, idempotency_key)
    VALUES (p_organization_id, p_canonical_project_id, p_actor_id, p_idempotency_key)
    ON CONFLICT (organization_id, canonical_project_id) DO NOTHING;
    SELECT * INTO association_row FROM public.organization_opportunity_associations
     WHERE organization_id = p_organization_id AND canonical_project_id = p_canonical_project_id;
    UPDATE public.manual_opportunity_intakes SET status = 'linked',
        linked_canonical_project_id = p_canonical_project_id
     WHERE id = p_intake_id AND organization_id = p_organization_id;
    INSERT INTO public.manual_opportunity_audit_events
        (organization_id, manual_intake_id, actor_id, action, canonical_project_id, idempotency_key)
    VALUES (p_organization_id, p_intake_id, p_actor_id, 'linked_to_canonical',
            p_canonical_project_id, p_idempotency_key)
    ON CONFLICT (organization_id, idempotency_key) DO NOTHING;
    RETURN association_row;
END;
$function$;

CREATE FUNCTION public.record_opportunity_eligibility(
    p_organization_id uuid, p_actor_id uuid, p_association_id uuid,
    p_eligibility_status text, p_reason text, p_idempotency_key text
) RETURNS public.organization_opportunity_associations
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE row_before public.organization_opportunity_associations;
        row_after public.organization_opportunity_associations;
BEGIN
    IF p_eligibility_status NOT IN ('eligible', 'ineligible') THEN
        RAISE EXCEPTION 'invalid_eligibility_status' USING ERRCODE = '22023';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.organization_memberships m
        WHERE m.organization_id = p_organization_id AND m.user_id = p_actor_id
          AND m.status = 'active' AND m.role = 'admin'
    ) THEN RAISE EXCEPTION 'active_authorized_membership_required' USING ERRCODE = '42501'; END IF;
    SELECT * INTO row_before FROM public.organization_opportunity_associations
     WHERE id = p_association_id AND organization_id = p_organization_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'association_not_found' USING ERRCODE = 'P0002'; END IF;
    UPDATE public.organization_opportunity_associations SET
        eligibility_status = p_eligibility_status,
        qualifying_status = CASE WHEN p_eligibility_status = 'ineligible' THEN 'rejected' ELSE 'pending' END,
        qualification_score = NULL, qualification_config_version = NULL,
        qualification_reason = p_reason, updated_at = pg_catalog.now()
     WHERE id = p_association_id AND organization_id = p_organization_id
     RETURNING * INTO row_after;
    INSERT INTO public.opportunity_qualification_history
        (organization_id, association_id, actor_id, action, before_state, after_state, idempotency_key)
    VALUES (p_organization_id, p_association_id, p_actor_id, 'eligibility_recorded',
            pg_catalog.to_jsonb(row_before), pg_catalog.to_jsonb(row_after), p_idempotency_key);
    RETURN row_after;
END;
$function$;

CREATE FUNCTION public.record_opportunity_qualification(
    p_organization_id uuid, p_actor_id uuid, p_association_id uuid,
    p_status text, p_score numeric, p_reason text, p_idempotency_key text
) RETURNS public.organization_opportunity_associations
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE row_before public.organization_opportunity_associations;
        row_after public.organization_opportunity_associations;
        config_row public.organization_qualification_configs;
BEGIN
    IF p_status NOT IN ('approved', 'rejected', 'pending') THEN
        RAISE EXCEPTION 'invalid_qualification_status' USING ERRCODE = '22023';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.organization_memberships m
        WHERE m.organization_id = p_organization_id AND m.user_id = p_actor_id
          AND m.status = 'active' AND m.role = 'admin'
    ) THEN RAISE EXCEPTION 'active_admin_required' USING ERRCODE = '42501'; END IF;
    SELECT * INTO row_before FROM public.organization_opportunity_associations
     WHERE id = p_association_id AND organization_id = p_organization_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'association_not_found' USING ERRCODE = 'P0002'; END IF;
    SELECT * INTO config_row FROM public.organization_qualification_configs
     WHERE organization_id = p_organization_id AND enabled FOR SHARE;
    IF p_status = 'approved' AND (row_before.eligibility_status <> 'eligible'
       OR config_row.organization_id IS NULL OR config_row.commercial_scoring_weights IS NULL
       OR p_score IS NULL) THEN
        RAISE EXCEPTION 'eligibility_and_scoring_configuration_required' USING ERRCODE = '23514';
    END IF;
    UPDATE public.organization_opportunity_associations SET
        qualifying_status = p_status,
        qualification_score = CASE WHEN p_status = 'approved' THEN p_score ELSE NULL END,
        qualification_config_version = CASE WHEN p_status = 'approved' THEN config_row.version ELSE NULL END,
        qualification_reason = p_reason, updated_at = pg_catalog.now()
     WHERE id = p_association_id AND organization_id = p_organization_id
     RETURNING * INTO row_after;
    INSERT INTO public.opportunity_qualification_history
        (organization_id, association_id, actor_id, action, before_state, after_state, idempotency_key)
    VALUES (p_organization_id, p_association_id, p_actor_id,
            CASE p_status WHEN 'approved' THEN 'qualified' WHEN 'rejected' THEN 'rejected' ELSE 'eligibility_recorded' END,
            pg_catalog.to_jsonb(row_before), pg_catalog.to_jsonb(row_after), p_idempotency_key);
    RETURN row_after;
END;
$function$;

CREATE FUNCTION public.save_organization_qualification_config(
    p_organization_id uuid, p_actor_id uuid, p_version integer,
    p_mandatory_eligibility_rules jsonb, p_commercial_scoring_weights jsonb,
    p_enabled boolean
) RETURNS public.organization_qualification_configs
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE result_row public.organization_qualification_configs;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM public.organization_memberships m
        WHERE m.organization_id = p_organization_id AND m.user_id = p_actor_id
          AND m.status = 'active' AND m.role = 'admin'
    ) THEN RAISE EXCEPTION 'active_admin_required' USING ERRCODE = '42501'; END IF;
    IF p_version < 1 OR pg_catalog.jsonb_typeof(p_mandatory_eligibility_rules) <> 'object'
       OR (p_commercial_scoring_weights IS NOT NULL
           AND pg_catalog.jsonb_typeof(p_commercial_scoring_weights) <> 'object') THEN
        RAISE EXCEPTION 'invalid_qualification_configuration' USING ERRCODE = '22023';
    END IF;
    INSERT INTO public.organization_qualification_configs (
        organization_id, version, mandatory_eligibility_rules,
        commercial_scoring_weights, enabled, updated_by, updated_at
    ) VALUES (
        p_organization_id, p_version, p_mandatory_eligibility_rules,
        p_commercial_scoring_weights, p_enabled, p_actor_id, pg_catalog.now()
    ) ON CONFLICT (organization_id) DO UPDATE SET
        version = EXCLUDED.version,
        mandatory_eligibility_rules = EXCLUDED.mandatory_eligibility_rules,
        commercial_scoring_weights = EXCLUDED.commercial_scoring_weights,
        enabled = EXCLUDED.enabled,
        updated_by = EXCLUDED.updated_by,
        updated_at = EXCLUDED.updated_at
    RETURNING * INTO result_row;
    RETURN result_row;
END;
$function$;

REVOKE ALL ON TABLE public.manual_opportunity_audit_events FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.submit_manual_opportunity_intake(uuid, uuid, text, text, jsonb) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.link_manual_opportunity_intake(uuid, uuid, uuid, uuid, text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.record_opportunity_eligibility(uuid, uuid, uuid, text, text, text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.record_opportunity_qualification(uuid, uuid, uuid, text, numeric, text, text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.save_organization_qualification_config(uuid, uuid, integer, jsonb, jsonb, boolean) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.submit_manual_opportunity_intake(uuid, uuid, text, text, jsonb) TO service_role;
GRANT EXECUTE ON FUNCTION public.link_manual_opportunity_intake(uuid, uuid, uuid, uuid, text) TO service_role;
GRANT EXECUTE ON FUNCTION public.record_opportunity_eligibility(uuid, uuid, uuid, text, text, text) TO service_role;
GRANT EXECUTE ON FUNCTION public.record_opportunity_qualification(uuid, uuid, uuid, text, numeric, text, text) TO service_role;
GRANT EXECUTE ON FUNCTION public.save_organization_qualification_config(uuid, uuid, integer, jsonb, jsonb, boolean) TO service_role;

COMMIT;
