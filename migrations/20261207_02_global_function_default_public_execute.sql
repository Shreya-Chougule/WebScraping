-- ScrapeScout global function default ACL review migration.
--
-- REVIEW STATUS: NOT EXECUTED. Separate from the public-table hardening
-- transaction because this changes defaults for future functions created by
-- postgres and supabase_admin in every schema, including managed schemas.
-- It does not alter existing function ACLs or data.
--
-- Execute only after an explicit database-owner decision accepts this global
-- effect and a fresh catalog confirms the same owners and no explicit global
-- default-ACL entries. If the owner declines, do not run this file; every new
-- application function migration must explicitly REVOKE EXECUTE FROM PUBLIC.

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';

DO $preflight$
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17 THEN
        RAISE EXCEPTION 'Expected PostgreSQL 17; refresh and review';
    END IF;

    IF to_regrole('postgres') IS NULL OR to_regrole('supabase_admin') IS NULL THEN
        RAISE EXCEPTION 'Expected default-ACL owners are missing; refresh and review';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM pg_default_acl
        WHERE defaclnamespace = 0
          AND defaclrole IN ('postgres'::regrole, 'supabase_admin'::regrole)
    ) THEN
        RAISE EXCEPTION 'Explicit global default ACLs exist; review owner effects before changing them';
    END IF;
END;
$preflight$;

ALTER DEFAULT PRIVILEGES FOR ROLE postgres
    REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE supabase_admin
    REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;

DO $postflight$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM pg_default_acl AS d
        CROSS JOIN LATERAL aclexplode(d.defaclacl) AS acl
        WHERE d.defaclnamespace = 0
          AND d.defaclrole IN ('postgres'::regrole, 'supabase_admin'::regrole)
          AND acl.grantee = 0
          AND acl.privilege_type = 'EXECUTE'
    ) THEN
        RAISE EXCEPTION 'PUBLIC EXECUTE remains in a global default function ACL';
    END IF;
END;
$postflight$;

COMMIT;
