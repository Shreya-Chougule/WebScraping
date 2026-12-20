-- Bootstrap only a new disposable local PostgreSQL database for candidate
-- migration validation. This creates metadata-shaped objects and synthetic
-- roles, never live Supabase objects or application records.
DO $roles$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='anon') THEN
        EXECUTE 'CREATE ROLE anon NOLOGIN';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='authenticated') THEN
        EXECUTE 'CREATE ROLE authenticated NOLOGIN';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='service_role') THEN
        EXECUTE 'CREATE ROLE service_role NOLOGIN BYPASSRLS';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='supabase_admin') THEN
        EXECUTE 'CREATE ROLE supabase_admin NOLOGIN';
    END IF;
END;
$roles$;

CREATE SCHEMA auth;
CREATE TABLE auth.users (
    id uuid PRIMARY KEY,
    email text,
    email_confirmed_at timestamptz,
    confirmed_at timestamptz,
    deleted_at timestamptz,
    is_anonymous boolean NOT NULL DEFAULT false,
    raw_user_meta_data jsonb
);

CREATE TABLE public.sources (id uuid PRIMARY KEY, name text, base_url text);
CREATE TABLE public.duplicate_records (id uuid PRIMARY KEY);
CREATE TABLE public.keywords (id uuid PRIMARY KEY, keyword text);
CREATE TABLE public.projects (
    id uuid PRIMARY KEY,
    source_id uuid,
    title text,
    description text,
    project_type text,
    required_technologies text[] NOT NULL DEFAULT ARRAY[]::text[],
    client_name text,
    contact_info text,
    location text,
    budget text,
    currency text,
    posted_date timestamptz,
    deadline timestamptz,
    original_url text UNIQUE,
    category text,
    confidence_score numeric,
    is_duplicate boolean NOT NULL DEFAULT false,
    CONSTRAINT fk_projects_source FOREIGN KEY(source_id) REFERENCES public.sources(id),
    CONSTRAINT projects_source_id_fkey FOREIGN KEY(source_id) REFERENCES public.sources(id)
);
CREATE TABLE public.scraping_runs (id uuid PRIMARY KEY);
CREATE TABLE public.users (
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
