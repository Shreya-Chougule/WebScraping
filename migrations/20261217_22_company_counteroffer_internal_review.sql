-- Candidate migration for Batch E. Company-authored counteroffers are internal
-- drafts until an independent reviewer approves them; they are not represented
-- as submitted to a client. No existing business rows are modified.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';

DO $preflight$
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17
       OR to_regclass('public.business_negotiations') IS NULL
       OR to_regclass('public.business_counteroffers') IS NULL
       OR to_regclass('public.business_proposals') IS NULL
       OR to_regprocedure('public.create_business_counteroffer(uuid,uuid,uuid,jsonb,text)') IS NULL THEN
        RAISE EXCEPTION 'Required business counteroffer schema or RPC is missing';
    END IF;
    IF NOT (SELECT prosecdef FROM pg_proc
            WHERE oid = to_regprocedure('public.create_business_counteroffer(uuid,uuid,uuid,jsonb,text)')) THEN
        RAISE EXCEPTION 'Existing counteroffer RPC must remain SECURITY DEFINER';
    END IF;
END;
$preflight$;

CREATE OR REPLACE FUNCTION public.create_business_counteroffer(
    p_organization_id uuid,p_negotiation_id uuid,p_actor_id uuid,p_data jsonb,p_idempotency_key text
) RETURNS public.business_counteroffers
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE negotiation_row public.business_negotiations; proposal_row public.business_proposals;
        deal_row public.business_deals; actor_role text; result_row public.business_counteroffers;
        existing_row public.business_counteroffers; submitting_party text;
BEGIN
    IF pg_catalog.jsonb_typeof(p_data) IS DISTINCT FROM 'object'
       OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
        RAISE EXCEPTION 'counteroffer_data_and_key_required' USING ERRCODE='22023';
    END IF;
    submitting_party := lower(coalesce(nullif(btrim(p_data->>'submitted_by_party'),''),'client'));
    IF submitting_party NOT IN ('client','company') THEN
        RAISE EXCEPTION 'invalid_counteroffer_submitting_party' USING ERRCODE='22023';
    END IF;
    PERFORM pg_catalog.pg_advisory_xact_lock(
        pg_catalog.hashtextextended(p_organization_id::text || ':' || p_idempotency_key, 0)
    );
    SELECT * INTO negotiation_row FROM public.business_negotiations AS n
    WHERE n.organization_id=p_organization_id AND n.id=p_negotiation_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'negotiation_not_found' USING ERRCODE='P0002'; END IF;
    SELECT * INTO proposal_row FROM public.business_proposals AS p
    WHERE p.organization_id=p_organization_id AND p.id=negotiation_row.proposal_id FOR UPDATE;
    SELECT * INTO deal_row FROM public.business_deals AS d
    WHERE d.organization_id=p_organization_id AND d.id=proposal_row.deal_id;
    SELECT m.role INTO actor_role FROM public.organization_memberships AS m
    WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active';
    IF actor_role IS NULL OR actor_role NOT IN ('admin','employee')
       OR (actor_role='employee' AND deal_row.owner_user_id<>p_actor_id) THEN
        RAISE EXCEPTION 'deal_owner_or_admin_required' USING ERRCODE='42501';
    END IF;
    SELECT * INTO existing_row FROM public.business_counteroffers AS c
    WHERE c.organization_id=p_organization_id AND c.idempotency_key=p_idempotency_key;
    IF FOUND THEN
        IF existing_row.negotiation_id<>p_negotiation_id OR existing_row.created_by<>p_actor_id
           OR existing_row.data<>p_data THEN
            RAISE EXCEPTION 'counteroffer_idempotency_conflict' USING ERRCODE='23505';
        END IF;
        RETURN existing_row;
    END IF;
    IF negotiation_row.status IN ('AGREED','REJECTED','CLOSED') THEN
        RAISE EXCEPTION 'active_negotiation_required' USING ERRCODE='23514';
    END IF;
    INSERT INTO public.business_counteroffers(
      organization_id,negotiation_id,created_by,status,data,idempotency_key
    ) VALUES(p_organization_id,p_negotiation_id,p_actor_id,'PENDING_REVIEW',p_data,p_idempotency_key)
    RETURNING * INTO result_row;
    UPDATE public.business_negotiations AS n
      SET status=CASE WHEN submitting_party='company' THEN 'UNDER_INTERNAL_REVIEW'
                      ELSE 'COUNTEROFFER_SUBMITTED' END,
          updated_at=pg_catalog.now()
    WHERE n.organization_id=p_organization_id AND n.id=p_negotiation_id;
    INSERT INTO public.business_proposal_audit(organization_id,proposal_id,actor_id,action,after_state,idempotency_key)
    VALUES(p_organization_id,proposal_row.id,p_actor_id,'counteroffer_created',pg_catalog.to_jsonb(result_row),p_idempotency_key||':audit');
    RETURN result_row;
END;
$function$;

REVOKE ALL ON FUNCTION public.create_business_counteroffer(uuid,uuid,uuid,jsonb,text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.create_business_counteroffer(uuid,uuid,uuid,jsonb,text) TO service_role;

DO $postcondition$
DECLARE function_oid oid := to_regprocedure('public.create_business_counteroffer(uuid,uuid,uuid,jsonb,text)');
BEGIN
    IF function_oid IS NULL
       OR NOT (SELECT prosecdef FROM pg_proc WHERE oid=function_oid)
       OR NOT (SELECT 'search_path=pg_catalog, public, pg_temp' = ANY(proconfig) FROM pg_proc WHERE oid=function_oid)
       OR has_function_privilege('anon',function_oid,'EXECUTE')
       OR has_function_privilege('authenticated',function_oid,'EXECUTE')
       OR EXISTS (SELECT 1 FROM pg_proc p, LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
                  WHERE p.oid=function_oid AND a.grantee=0 AND a.privilege_type='EXECUTE')
       OR NOT has_function_privilege('service_role',function_oid,'EXECUTE') THEN
        RAISE EXCEPTION 'Counteroffer function security postconditions failed';
    END IF;
END;
$postcondition$;
COMMIT;
