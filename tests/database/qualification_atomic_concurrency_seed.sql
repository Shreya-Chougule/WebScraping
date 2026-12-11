-- Synthetic fixtures for run_qualification_atomic_concurrency.py.
-- Execute only against the disposable local migration rehearsal database.
\set ON_ERROR_STOP on
INSERT INTO public.organizations(id, slug, name, status) VALUES
 ('c1000000-0000-4000-8000-000000000001','qualification-race','Synthetic qualification race','active');
INSERT INTO auth.users(id,email,email_confirmed_at,confirmed_at,is_anonymous,raw_user_meta_data) VALUES
 ('c2000000-0000-4000-8000-000000000001','race-admin@example.test',pg_catalog.now(),pg_catalog.now(),false,'{}');
INSERT INTO public.organization_memberships(organization_id,user_id,role,status,created_via,invited_by) VALUES
 ('c1000000-0000-4000-8000-000000000001','c2000000-0000-4000-8000-000000000001','admin','active','owner_bootstrap',NULL);
INSERT INTO public.projects(id,original_url) VALUES
 ('c3000000-0000-4000-8000-000000000001','https://synthetic.example.test/qualification-race');
INSERT INTO public.organization_opportunity_associations(
 organization_id,canonical_project_id,linked_by,idempotency_key
) VALUES (
 'c1000000-0000-4000-8000-000000000001',
 'c3000000-0000-4000-8000-000000000001',
 'c2000000-0000-4000-8000-000000000001',
 'qualification-race-association'
);
SELECT (public.save_organization_qualification_config_cas(
 'c1000000-0000-4000-8000-000000000001',
 'c2000000-0000-4000-8000-000000000001',
 0,
 '{"allowed_services":["web_development","mobile_applications","custom_software","saas_development","ai_ml","ui_ux"],"priority_bands":{"high":80,"medium":65,"low":50},"minimum_qualification_score":65,"minimum_description_chars":40,"reject_expired":true}'::jsonb,
 '{"service_fit":25,"technology_fit":15,"commercial_potential":20,"client_quality":15,"market_potential":10,"engagement_potential":10,"feasibility":5}'::jsonb,
 true,
 'qualification-race-config-initial'
)).version;
