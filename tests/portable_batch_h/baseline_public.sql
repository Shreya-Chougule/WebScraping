-- Bootstrap only the six legacy public application relations required by
-- migration 20261207_01, on a newly created disposable local Supabase DB.
-- Never run against hosted Supabase or a developer's existing database.
BEGIN;
DO $preflight$
DECLARE public_relations text[];
BEGIN
  IF current_setting('server_version_num')::integer / 10000 <> 17 THEN
    RAISE EXCEPTION 'portable_h_requires_postgresql_17';
  END IF;
  IF to_regclass('auth.users') IS NULL
     OR to_regrole('anon') IS NULL OR to_regrole('authenticated') IS NULL
     OR to_regrole('service_role') IS NULL OR to_regrole('supabase_admin') IS NULL THEN
    RAISE EXCEPTION 'portable_h_requires_real_local_supabase_auth_and_roles';
  END IF;
  SELECT array_agg(c.relname::text ORDER BY c.relname)
    INTO public_relations
    FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
   WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f','S');
  IF public_relations IS NOT NULL THEN
    RAISE EXCEPTION 'portable_h_requires_blank_public_schema';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_event_trigger WHERE evtname='ensure_rls')
     OR EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public')
     OR EXISTS (SELECT 1 FROM pg_default_acl d JOIN pg_namespace n ON n.oid=d.defaclnamespace WHERE n.nspname='public') THEN
    RAISE EXCEPTION 'portable_h_public_baseline_conflict';
  END IF;
END;
$preflight$;

CREATE TABLE public.sources(id uuid PRIMARY KEY, name text);
CREATE TABLE public.duplicate_records(id uuid PRIMARY KEY);
CREATE TABLE public.keywords(id uuid PRIMARY KEY, keyword text);
CREATE TABLE public.projects(
  id uuid PRIMARY KEY,
  source_id uuid,
  original_url text UNIQUE,
  CONSTRAINT fk_projects_source FOREIGN KEY(source_id) REFERENCES public.sources(id),
  CONSTRAINT projects_source_id_fkey FOREIGN KEY(source_id) REFERENCES public.sources(id)
);
CREATE TABLE public.scraping_runs(id uuid PRIMARY KEY);
CREATE TABLE public.users(
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email varchar NOT NULL UNIQUE,
  hashed_password text NOT NULL,
  full_name varchar(100),
  created_at timestamptz DEFAULT now(),
  role varchar(20)
);

ALTER TABLE public.duplicate_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.keywords ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.scraping_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
  GRANT ALL PRIVILEGES ON TABLES TO anon;
ALTER DEFAULT PRIVILEGES FOR ROLE supabase_admin IN SCHEMA public
  GRANT ALL PRIVILEGES ON TABLES TO authenticated;
CREATE FUNCTION public.rls_auto_enable() RETURNS event_trigger
LANGUAGE plpgsql AS $function$ BEGIN NULL; END; $function$;
CREATE EVENT TRIGGER ensure_rls ON ddl_command_end
  EXECUTE FUNCTION public.rls_auto_enable();
COMMIT;
