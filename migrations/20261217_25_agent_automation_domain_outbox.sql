-- Batch G candidate: commit business-domain automation events atomically with
-- their source records. Local rehearsal only; hosted application needs owner
-- review and approval. No scheduler, dispatch, or discovery gate is changed.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
BEGIN
  IF current_setting('server_version_num')::integer / 10000 <> 17 THEN
    RAISE EXCEPTION 'Expected PostgreSQL 17; review candidate migration 25';
  END IF;
  IF to_regclass('public.agent_automation_events') IS NULL
     OR to_regclass('public.agent_automation_jobs') IS NULL
     OR to_regclass('public.manual_opportunity_intakes') IS NULL
     OR to_regclass('public.manual_opportunity_audit_events') IS NULL
     OR to_regclass('public.opportunity_qualification_history') IS NULL
     OR to_regclass('public.opportunity_assignment_history') IS NULL
     OR to_regclass('public.business_messages') IS NULL
     OR to_regclass('public.business_follow_up_history') IS NULL
     OR to_regclass('public.business_proposal_audit') IS NULL
     OR to_regclass('public.business_deal_history') IS NULL THEN
    RAISE EXCEPTION 'Agent automation event source dependencies are missing';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t
      WHERE t.tgname = ANY(ARRAY[
        'agent_automation_intake_outbox', 'agent_automation_intake_link_outbox',
        'agent_automation_qualification_outbox', 'agent_automation_assignment_outbox',
        'agent_automation_reply_outbox', 'agent_automation_follow_up_outbox',
        'agent_automation_proposal_outbox', 'agent_automation_deal_outbox'])
        AND NOT t.tgisinternal) THEN
    RAISE EXCEPTION 'Agent automation domain outbox triggers already exist';
  END IF;
END;
$preflight$;

ALTER TABLE public.agent_automation_events
  DROP CONSTRAINT agent_automation_events_event_type_check;
ALTER TABLE public.agent_automation_jobs
  DROP CONSTRAINT agent_automation_jobs_event_type_check;

ALTER TABLE public.agent_automation_events
  ADD CONSTRAINT agent_automation_events_event_type_check CHECK (event_type IN (
    'opportunity.intake_created','opportunity.intake_linked','discovery.completed','discovery.failed',
    'opportunity.qualified','opportunity.qualification_changed',
    'opportunity.assigned','opportunity.reassigned','communication.reply_recorded',
    'follow_up.created','follow_up.due','follow_up.status_changed',
    'proposal.created','proposal.review_requested','proposal.review_decided',
    'deal.updated','workflow.completed'));
ALTER TABLE public.agent_automation_jobs
  ADD CONSTRAINT agent_automation_jobs_event_type_check CHECK (event_type IS NULL OR event_type IN (
    'opportunity.intake_created','opportunity.intake_linked','discovery.completed','discovery.failed',
    'opportunity.qualified','opportunity.qualification_changed',
    'opportunity.assigned','opportunity.reassigned','communication.reply_recorded',
    'follow_up.created','follow_up.due','follow_up.status_changed',
    'proposal.created','proposal.review_requested','proposal.review_decided',
    'deal.updated','workflow.completed'));

-- Extend the existing narrow job RPC's event allowlist in lockstep with the
-- table constraint. Keep all actor, tenant, version and idempotency checks.
CREATE OR REPLACE FUNCTION public.save_agent_automation_job(
  p_organization_id uuid,p_actor_id uuid,p_expected_version integer,p_job_id uuid,p_job_key text,p_name text,p_description text,
  p_trigger_type text,p_event_type text,p_schedule_config jsonb,p_workflow_template text,p_workflow_instruction text,
  p_delegated_user_id uuid,p_enabled boolean,p_next_run_at timestamptz,p_max_consecutive_failures integer,
  p_retry_limit integer,p_max_runs_per_day integer,p_execution_timeout_seconds integer,p_idempotency_key text
) RETURNS public.agent_automation_jobs LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE existing public.agent_automation_jobs; saved public.agent_automation_jobs; prior public.agent_automation_history;
        next_version integer; payload jsonb; delegate_role text;
BEGIN
  IF p_organization_id IS NULL OR p_actor_id IS NULL OR p_expected_version<0
     OR p_job_key IS NULL OR p_job_key !~ '^[a-z][a-z0-9_.-]{1,79}$'
     OR p_name IS NULL OR length(pg_catalog.btrim(p_name)) NOT BETWEEN 1 AND 120
     OR p_description IS NULL OR length(p_description)>500
     OR p_trigger_type NOT IN ('schedule','event')
     OR p_event_type IS NOT NULL AND p_event_type NOT IN (
       'opportunity.intake_created','opportunity.intake_linked','discovery.completed','discovery.failed',
       'opportunity.qualified','opportunity.qualification_changed','opportunity.assigned','opportunity.reassigned',
       'communication.reply_recorded','follow_up.created','follow_up.due','follow_up.status_changed',
       'proposal.created','proposal.review_requested','proposal.review_decided','deal.updated','workflow.completed')
     OR (p_trigger_type='schedule' AND p_event_type IS NOT NULL) OR (p_trigger_type='event' AND p_event_type IS NULL)
     OR p_schedule_config IS NULL OR pg_catalog.jsonb_typeof(p_schedule_config)<>'object'
     OR pg_catalog.octet_length(p_schedule_config::text)>4096
     OR p_workflow_template IS NULL OR p_workflow_template !~ '^[a-z][a-z0-9_.-]{1,79}$'
     OR p_workflow_instruction IS NULL OR length(pg_catalog.btrim(p_workflow_instruction)) NOT BETWEEN 1 AND 4000
     OR p_delegated_user_id IS NULL OR p_max_consecutive_failures NOT BETWEEN 1 AND 10
     OR p_retry_limit NOT BETWEEN 0 AND 3 OR p_max_runs_per_day NOT BETWEEN 1 AND 100
     OR p_execution_timeout_seconds NOT BETWEEN 1 AND 30
     OR p_idempotency_key IS NULL OR length(pg_catalog.btrim(p_idempotency_key)) NOT BETWEEN 8 AND 200
     OR (p_enabled AND p_trigger_type='schedule' AND p_next_run_at IS NULL) THEN
    RAISE EXCEPTION 'invalid_agent_automation_job' USING ERRCODE='22023';
  END IF;
  PERFORM 1 FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
   WHERE o.id=p_organization_id AND o.status='active' AND m.user_id=p_actor_id AND m.status='active' AND m.role='admin'
   FOR SHARE OF o,m;
  IF NOT FOUND THEN RAISE EXCEPTION 'active_admin_required' USING ERRCODE='42501'; END IF;
  SELECT m.role INTO delegate_role FROM public.organization_memberships m JOIN public.organizations o ON o.id=m.organization_id
   WHERE m.organization_id=p_organization_id AND m.user_id=p_delegated_user_id AND m.status='active' AND o.status='active' FOR SHARE OF m,o;
  IF NOT FOUND THEN RAISE EXCEPTION 'active_delegated_membership_required' USING ERRCODE='42501'; END IF;
  PERFORM 1 FROM public.agent_automation_organization_settings WHERE organization_id=p_organization_id;
  IF NOT FOUND THEN RAISE EXCEPTION 'automation_settings_required' USING ERRCODE='23503'; END IF;
  payload:=pg_catalog.jsonb_build_object('job_key',p_job_key,'name',p_name,'description',p_description,'trigger_type',p_trigger_type,
    'event_type',p_event_type,'schedule_config',p_schedule_config,'workflow_template',p_workflow_template,
    'workflow_instruction',p_workflow_instruction,'delegated_user_id',p_delegated_user_id,'enabled',p_enabled,
    'next_run_at',p_next_run_at,'max_consecutive_failures',p_max_consecutive_failures,'retry_limit',p_retry_limit,
    'max_runs_per_day',p_max_runs_per_day,'execution_timeout_seconds',p_execution_timeout_seconds);
  SELECT * INTO prior FROM public.agent_automation_history WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF prior.detail->'job' IS DISTINCT FROM payload THEN RAISE EXCEPTION 'automation_idempotency_conflict' USING ERRCODE='23505'; END IF;
    SELECT * INTO saved FROM public.agent_automation_jobs WHERE organization_id=p_organization_id AND id=prior.job_id;
    RETURN saved;
  END IF;
  IF p_job_id IS NOT NULL THEN
    SELECT * INTO existing FROM public.agent_automation_jobs WHERE organization_id=p_organization_id AND id=p_job_id FOR UPDATE;
    IF NOT FOUND OR existing.version<>p_expected_version THEN RAISE EXCEPTION 'automation_job_version_conflict' USING ERRCODE='40001'; END IF;
    IF existing.created_by<>p_actor_id OR existing.delegated_user_id<>p_delegated_user_id THEN
      RAISE EXCEPTION 'automation_job_delegation_immutable' USING ERRCODE='42501'; END IF;
    next_version:=existing.version+1;
    UPDATE public.agent_automation_jobs SET job_key=p_job_key,name=p_name,description=p_description,trigger_type=p_trigger_type,
      event_type=p_event_type,schedule_config=p_schedule_config,workflow_template=p_workflow_template,
      workflow_instruction=p_workflow_instruction,enabled=p_enabled,state=CASE WHEN p_enabled THEN 'enabled' ELSE 'configured' END,
      next_run_at=p_next_run_at,max_consecutive_failures=p_max_consecutive_failures,retry_limit=p_retry_limit,
      max_runs_per_day=p_max_runs_per_day,execution_timeout_seconds=p_execution_timeout_seconds,
      consecutive_failures=0,version=next_version,updated_at=pg_catalog.now()
      WHERE organization_id=p_organization_id AND id=p_job_id RETURNING * INTO saved;
  ELSE
    IF p_expected_version<>0 THEN RAISE EXCEPTION 'automation_job_version_conflict' USING ERRCODE='40001'; END IF;
    next_version:=1;
    INSERT INTO public.agent_automation_jobs(organization_id,job_key,name,description,trigger_type,event_type,schedule_config,
      workflow_template,workflow_instruction,delegated_user_id,created_by,enabled,state,next_run_at,max_consecutive_failures,
      retry_limit,max_runs_per_day,execution_timeout_seconds,version)
    VALUES(p_organization_id,p_job_key,p_name,p_description,p_trigger_type,p_event_type,p_schedule_config,p_workflow_template,
      p_workflow_instruction,p_delegated_user_id,p_actor_id,p_enabled,CASE WHEN p_enabled THEN 'enabled' ELSE 'configured' END,
      p_next_run_at,p_max_consecutive_failures,p_retry_limit,p_max_runs_per_day,p_execution_timeout_seconds,next_version)
    RETURNING * INTO saved;
  END IF;
  INSERT INTO public.agent_automation_history(organization_id,job_id,actor_id,event_type,version,idempotency_key,detail)
   VALUES(p_organization_id,saved.id,p_actor_id,CASE WHEN p_job_id IS NULL THEN 'job_created' ELSE 'job_updated' END,
     next_version,p_idempotency_key,pg_catalog.jsonb_build_object('job',payload,'delegated_role',delegate_role));
  RETURN saved;
END; $function$;

CREATE OR REPLACE FUNCTION public.emit_agent_automation_event(
  p_organization_id uuid,p_actor_id uuid,p_event_type text,
  p_record_reference text,p_idempotency_key text
) RETURNS public.agent_automation_events
LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE saved public.agent_automation_events; prior public.agent_automation_events;
BEGIN
  IF p_event_type NOT IN (
      'opportunity.intake_created','opportunity.intake_linked','discovery.completed','discovery.failed',
      'opportunity.qualified','opportunity.qualification_changed',
      'opportunity.assigned','opportunity.reassigned','communication.reply_recorded',
      'follow_up.created','follow_up.due','follow_up.status_changed',
      'proposal.created','proposal.review_requested','proposal.review_decided',
      'deal.updated','workflow.completed')
     OR p_record_reference IS NULL OR length(pg_catalog.btrim(p_record_reference)) NOT BETWEEN 1 AND 200
     OR p_idempotency_key IS NULL OR length(pg_catalog.btrim(p_idempotency_key)) NOT BETWEEN 8 AND 200 THEN
    RAISE EXCEPTION 'invalid_agent_automation_event' USING ERRCODE='22023';
  END IF;
  PERFORM 1 FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
   WHERE o.id=p_organization_id AND o.status='active' AND m.user_id=p_actor_id AND m.status='active'
   FOR SHARE OF o,m;
  IF NOT FOUND THEN RAISE EXCEPTION 'active_membership_required' USING ERRCODE='42501'; END IF;
  INSERT INTO public.agent_automation_events(organization_id,event_type,record_reference,actor_id,idempotency_key)
   VALUES(p_organization_id,p_event_type,p_record_reference,p_actor_id,p_idempotency_key)
   ON CONFLICT(organization_id,idempotency_key) DO NOTHING RETURNING * INTO saved;
  IF FOUND THEN RETURN saved; END IF;
  SELECT * INTO prior FROM public.agent_automation_events
   WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF prior.event_type<>p_event_type OR prior.record_reference<>p_record_reference OR prior.actor_id<>p_actor_id THEN
    RAISE EXCEPTION 'automation_event_idempotency_conflict' USING ERRCODE='23505';
  END IF;
  RETURN prior;
END;
$function$;

CREATE FUNCTION public.capture_agent_automation_domain_event()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE org_id uuid; actor_id uuid; event_kind text; record_ref text; event_key text;
        event_actor uuid; source_key text; conversation_owner uuid;
BEGIN
  CASE TG_TABLE_NAME
    WHEN 'manual_opportunity_intakes' THEN
      IF TG_OP <> 'INSERT' THEN RETURN NEW; END IF;
      org_id:=NEW.organization_id; actor_id:=NEW.submitted_by; event_kind:='opportunity.intake_created';
      record_ref:=NEW.id::text; source_key:=NEW.idempotency_key;
    WHEN 'manual_opportunity_audit_events' THEN
      IF TG_OP <> 'INSERT' OR NEW.action <> 'linked_to_canonical' THEN RETURN NEW; END IF;
      org_id:=NEW.organization_id; actor_id:=NEW.actor_id; event_kind:='opportunity.intake_linked';
      record_ref:=NEW.manual_intake_id::text; source_key:=NEW.idempotency_key;
    WHEN 'opportunity_qualification_history' THEN
      IF TG_OP <> 'INSERT' THEN RETURN NEW; END IF;
      org_id:=NEW.organization_id; actor_id:=NEW.actor_id;
      event_kind:=CASE WHEN NEW.action='qualified' THEN 'opportunity.qualified' ELSE 'opportunity.qualification_changed' END;
      record_ref:=NEW.association_id::text; source_key:=NEW.idempotency_key;
    WHEN 'opportunity_assignment_history' THEN
      IF TG_OP <> 'INSERT' THEN RETURN NEW; END IF;
      IF NEW.action IN ('auto_assigned','manual_assigned') THEN event_kind:='opportunity.assigned';
      ELSIF NEW.action='reassigned' THEN event_kind:='opportunity.reassigned';
      ELSE RETURN NEW; END IF;
      org_id:=NEW.organization_id; actor_id:=NEW.actor_id; record_ref:=NEW.opportunity_id::text;
      source_key:=NEW.idempotency_key;
    WHEN 'business_messages' THEN
      IF TG_OP <> 'INSERT' OR NEW.direction <> 'inbound' THEN RETURN NEW; END IF;
      org_id:=NEW.organization_id; record_ref:=NEW.conversation_id::text; source_key:=NEW.idempotency_key;
      event_kind:='communication.reply_recorded'; event_actor:=NEW.actor_id;
      IF event_actor IS NULL THEN
        SELECT c.owner_user_id INTO event_actor FROM public.business_conversations c
         WHERE c.organization_id=org_id AND c.id=NEW.conversation_id;
      END IF;
      actor_id:=event_actor;
    WHEN 'business_follow_up_history' THEN
      IF TG_OP <> 'INSERT' THEN RETURN NEW; END IF;
      org_id:=NEW.organization_id; actor_id:=NEW.actor_id; record_ref:=NEW.follow_up_id::text;
      event_kind:=CASE NEW.action WHEN 'created' THEN 'follow_up.created' WHEN 'claimed' THEN 'follow_up.due'
        ELSE 'follow_up.status_changed' END;
      source_key:=NEW.idempotency_key;
    WHEN 'business_proposal_audit' THEN
      IF TG_OP <> 'INSERT' THEN RETURN NEW; END IF;
      IF NEW.action='created' THEN event_kind:='proposal.created';
      ELSIF NEW.action IN ('submit','pricing_requested') THEN event_kind:='proposal.review_requested';
      ELSIF NEW.action IN ('approve','reject') THEN event_kind:='proposal.review_decided';
      ELSE RETURN NEW; END IF;
      org_id:=NEW.organization_id; actor_id:=NEW.actor_id; record_ref:=NEW.proposal_id::text;
      source_key:=NEW.idempotency_key;
    WHEN 'business_deal_history' THEN
      IF TG_OP <> 'INSERT' THEN RETURN NEW; END IF;
      IF NEW.action NOT IN ('created','stage_changed','held','resumed','closed','reopened') THEN RETURN NEW; END IF;
      org_id:=NEW.organization_id; actor_id:=NEW.actor_id; record_ref:=NEW.deal_id::text;
      event_kind:='deal.updated'; source_key:=NEW.idempotency_key;
    ELSE
      RAISE EXCEPTION 'unsupported_agent_event_source' USING ERRCODE='22023';
  END CASE;

  -- Agent workflows use the durable ``wf:<workflow-id>:...`` idempotency
  -- prefix. Their writes are already tracked in agent workflow history; do
  -- not let their effects enqueue another agent workflow recursively.
  IF pg_catalog.strpos(source_key,'wf:')>0 THEN RETURN NEW; END IF;
  IF org_id IS NULL OR actor_id IS NULL OR event_kind IS NULL OR record_ref IS NULL THEN
    RAISE EXCEPTION 'agent_event_source_context_missing' USING ERRCODE='23502';
  END IF;
  -- Bound the key even when a source idempotency key is long or contains
  -- characters that are not suitable for an outbox identifier.
  event_key:='domain:'||TG_TABLE_NAME||':'||pg_catalog.md5(source_key);
  PERFORM public.emit_agent_automation_event(org_id,actor_id,event_kind,record_ref,event_key);
  RETURN NEW;
END;
$function$;

CREATE TRIGGER agent_automation_intake_outbox
  AFTER INSERT ON public.manual_opportunity_intakes
  FOR EACH ROW EXECUTE FUNCTION public.capture_agent_automation_domain_event();
CREATE TRIGGER agent_automation_intake_link_outbox
  AFTER INSERT ON public.manual_opportunity_audit_events
  FOR EACH ROW EXECUTE FUNCTION public.capture_agent_automation_domain_event();
CREATE TRIGGER agent_automation_qualification_outbox
  AFTER INSERT ON public.opportunity_qualification_history
  FOR EACH ROW EXECUTE FUNCTION public.capture_agent_automation_domain_event();
CREATE TRIGGER agent_automation_assignment_outbox
  AFTER INSERT ON public.opportunity_assignment_history
  FOR EACH ROW EXECUTE FUNCTION public.capture_agent_automation_domain_event();
CREATE TRIGGER agent_automation_reply_outbox
  AFTER INSERT ON public.business_messages
  FOR EACH ROW EXECUTE FUNCTION public.capture_agent_automation_domain_event();
CREATE TRIGGER agent_automation_follow_up_outbox
  AFTER INSERT ON public.business_follow_up_history
  FOR EACH ROW EXECUTE FUNCTION public.capture_agent_automation_domain_event();
CREATE TRIGGER agent_automation_proposal_outbox
  AFTER INSERT ON public.business_proposal_audit
  FOR EACH ROW EXECUTE FUNCTION public.capture_agent_automation_domain_event();
CREATE TRIGGER agent_automation_deal_outbox
  AFTER INSERT ON public.business_deal_history
  FOR EACH ROW EXECUTE FUNCTION public.capture_agent_automation_domain_event();

REVOKE ALL ON FUNCTION public.capture_agent_automation_domain_event() FROM PUBLIC,anon,authenticated,service_role;
REVOKE ALL ON FUNCTION public.emit_agent_automation_event(uuid,uuid,text,text,text) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.emit_agent_automation_event(uuid,uuid,text,text,text) TO service_role;

DO $postflight$
DECLARE trigger_count integer; fn_oid oid; is_security_definer boolean; fn_config text[];
BEGIN
  SELECT count(*) INTO trigger_count FROM pg_catalog.pg_trigger t
   WHERE NOT t.tgisinternal AND t.tgname = ANY(ARRAY[
      'agent_automation_intake_outbox','agent_automation_intake_link_outbox',
      'agent_automation_qualification_outbox','agent_automation_assignment_outbox',
      'agent_automation_reply_outbox','agent_automation_follow_up_outbox',
      'agent_automation_proposal_outbox','agent_automation_deal_outbox']);
  IF trigger_count<>8 THEN RAISE EXCEPTION 'agent automation outbox trigger postcondition failed'; END IF;
  SELECT p.oid,p.prosecdef,p.proconfig INTO fn_oid,is_security_definer,fn_config
   FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
   WHERE n.nspname='public' AND p.proname='capture_agent_automation_domain_event' AND p.pronargs=0;
  IF fn_oid IS NULL OR NOT is_security_definer
     OR NOT ('search_path=""'=ANY(COALESCE(fn_config,ARRAY[]::text[])))
     OR has_function_privilege('anon',fn_oid,'EXECUTE') OR has_function_privilege('authenticated',fn_oid,'EXECUTE')
     OR has_function_privilege('service_role',fn_oid,'EXECUTE') THEN
    RAISE EXCEPTION 'agent automation trigger function security postcondition failed';
  END IF;
  IF NOT has_function_privilege('service_role','public.emit_agent_automation_event(uuid,uuid,text,text,text)','EXECUTE')
     OR has_function_privilege('anon','public.emit_agent_automation_event(uuid,uuid,text,text,text)','EXECUTE')
     OR has_function_privilege('authenticated','public.emit_agent_automation_event(uuid,uuid,text,text,text)','EXECUTE') THEN
    RAISE EXCEPTION 'agent event publisher privilege postcondition failed';
  END IF;
END;
$postflight$;
COMMIT;
