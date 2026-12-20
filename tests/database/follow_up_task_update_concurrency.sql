-- Committed synthetic fixture for the disposable Batch D PostgreSQL rehearsal.
-- The enclosing runner destroys the entire temporary database after assertions.
BEGIN;
INSERT INTO public.organizations(id,slug,name,status) VALUES
 ('10000000-0000-0000-0000-000000000031','agent-d-concurrency','Agent D concurrency','active');
INSERT INTO auth.users(id,email,email_confirmed_at,confirmed_at,is_anonymous,raw_user_meta_data) VALUES
 ('20000000-0000-0000-0000-000000000031','agent-d-admin@example.test',now(),now(),false,'{}'),
 ('20000000-0000-0000-0000-000000000032','agent-d-owner@example.test',now(),now(),false,'{}');
INSERT INTO public.organization_memberships(organization_id,user_id,role,status,created_via,invited_by) VALUES
 ('10000000-0000-0000-0000-000000000031','20000000-0000-0000-0000-000000000031','admin','active','owner_bootstrap',NULL),
 ('10000000-0000-0000-0000-000000000031','20000000-0000-0000-0000-000000000032','employee','active','invitation','20000000-0000-0000-0000-000000000031');
INSERT INTO public.projects(id,original_url) VALUES
 ('30000000-0000-0000-0000-000000000031','https://synthetic.example.test/agent-d-follow-up');
SELECT public.submit_manual_opportunity_intake('10000000-0000-0000-0000-000000000031','20000000-0000-0000-0000-000000000032',
 'agent-d-intake','bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb',
 '{"title":"Synthetic concurrency opportunity","original_url":"https://synthetic.example.test/agent-d-follow-up"}'::jsonb);
SELECT public.link_manual_opportunity_intake('10000000-0000-0000-0000-000000000031','20000000-0000-0000-0000-000000000031',
 (SELECT id FROM public.manual_opportunity_intakes WHERE idempotency_key='agent-d-intake'),
 '30000000-0000-0000-0000-000000000031','agent-d-link');
SELECT public.save_organization_qualification_config('10000000-0000-0000-0000-000000000031','20000000-0000-0000-0000-000000000031',
 1,'{"must_be_open":true}'::jsonb,'{"commercial_fit":1}'::jsonb,true);
SELECT public.record_opportunity_eligibility('10000000-0000-0000-0000-000000000031','20000000-0000-0000-0000-000000000031',
 (SELECT id FROM public.organization_opportunity_associations WHERE organization_id='10000000-0000-0000-0000-000000000031'),
 'eligible','synthetic eligibility','agent-d-eligibility');
SELECT public.record_opportunity_qualification('10000000-0000-0000-0000-000000000031','20000000-0000-0000-0000-000000000031',
 (SELECT id FROM public.organization_opportunity_associations WHERE organization_id='10000000-0000-0000-0000-000000000031'),
 'approved',80,'synthetic qualification','agent-d-qualification');
SELECT public.set_organization_workforce_settings('10000000-0000-0000-0000-000000000031','20000000-0000-0000-0000-000000000031',
 '20000000-0000-0000-0000-000000000032','available',2);
SELECT public.transition_opportunity_assignment('10000000-0000-0000-0000-000000000031','20000000-0000-0000-0000-000000000031',
 (SELECT id FROM public.organization_opportunity_associations WHERE organization_id='10000000-0000-0000-0000-000000000031'),
 '20000000-0000-0000-0000-000000000032','manual',NULL,'synthetic assignment','agent-d-assignment','{}'::jsonb);
INSERT INTO public.business_contacts(id,organization_id,opportunity_id,owner_user_id,verified,consent_source,consented_at,idempotency_key)
VALUES ('40000000-0000-0000-0000-000000000031','10000000-0000-0000-0000-000000000031',
 (SELECT id FROM public.organization_opportunity_associations WHERE organization_id='10000000-0000-0000-0000-000000000031'),
 '20000000-0000-0000-0000-000000000032',true,'synthetic-test',now(),'agent-d-contact');
INSERT INTO public.business_conversations(id,organization_id,opportunity_id,contact_id,owner_user_id,channel,status)
VALUES ('45000000-0000-0000-0000-000000000031','10000000-0000-0000-0000-000000000031',
 (SELECT id FROM public.organization_opportunity_associations WHERE organization_id='10000000-0000-0000-0000-000000000031'),
 '40000000-0000-0000-0000-000000000031','20000000-0000-0000-0000-000000000032','manual','open');
INSERT INTO public.business_messages(id,organization_id,conversation_id,actor_id,direction,kind,delivery_status,idempotency_key,body)
VALUES ('46000000-0000-0000-0000-000000000031','10000000-0000-0000-0000-000000000031',
 '45000000-0000-0000-0000-000000000031','20000000-0000-0000-0000-000000000032','outbound','synthetic','sent','agent-d-outbound','Synthetic confirmed message');
SELECT public.create_business_follow_up('10000000-0000-0000-0000-000000000031','20000000-0000-0000-0000-000000000032',
 '47000000-0000-0000-0000-000000000031',(SELECT id FROM public.organization_opportunity_associations WHERE organization_id='10000000-0000-0000-0000-000000000031'),
 '40000000-0000-0000-0000-000000000031','45000000-0000-0000-0000-000000000031','46000000-0000-0000-0000-000000000031',
 now()+interval '1 day','agent-d-follow-up-create','{"mode":"manual","stage":1,"max_retries":2}'::jsonb);
COMMIT;
