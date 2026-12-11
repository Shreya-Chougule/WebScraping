-- ============================================================
-- PROPOSED Supabase Storage Configuration & Policies
-- Private Bucket: `company-knowledge`
-- ScrapeScout — Trident Techserv Business Development Platform
-- ============================================================
-- STATUS: DESIGN PROPOSAL ONLY — NOT EXECUTABLE WITHOUT PREFLIGHT & OWNER APPROVAL
-- IMPORTANT:
--   - Do NOT execute automatically against Supabase.
--   - Architecture: Private bucket accessed EXCLUSIVELY through the FastAPI
--     backend (`backend/src/knowledge/storage_service.py`) using the server-side
--     `service_role` Supabase client.
--   - CRITICAL TRUST BOUNDARY: Because `service_role` bypasses Storage RLS,
--     the policies below do NOT constrain `service_role` requests. FastAPI
--     handlers MUST derive `organization_id` and `actor_id`/`actor_role`
--     exclusively from verified `CurrentUser` (never caller-supplied org IDs).
--   - NEVER expose `SUPABASE_SERVICE_ROLE_KEY` to the React frontend.
--   - Direct `anon` and `authenticated` client access to `company-knowledge`
--     is deliberately disabled so every upload, download, and delete passes
--     through backend JWT authentication, organization-scope checks, file
--     validation, and RBAC enforcement.
-- ============================================================
-- Transaction boundary:
--   - Bucket and policy statements below may run together in BEGIN; ... COMMIT;
--     when the migration runner supports DDL in the transaction.
--   - In a Supabase SQL Editor or migration runner that uses an outer transaction,
--     do not emit nested BEGIN/COMMIT; stop on the first mismatch.

BEGIN;

DO $preflight$
BEGIN
    IF pg_catalog.to_regclass('storage.buckets') IS NULL
       OR pg_catalog.to_regclass('storage.objects') IS NULL THEN
        RAISE EXCEPTION 'supabase_storage_schema_required';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_catalog.pg_roles
        WHERE rolname = 'service_role'
    ) THEN
        RAISE EXCEPTION 'supabase_service_role_required';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM pg_catalog.pg_policies
        WHERE schemaname = 'storage'
          AND tablename = 'objects'
          AND policyname IN (
              'Public read company-knowledge',
              'Authenticated read company-knowledge',
              'Authenticated upload company-knowledge',
              'Authenticated update company-knowledge',
              'Authenticated delete company-knowledge',
              'Backend service_role select company-knowledge',
              'Backend service_role insert company-knowledge',
              'Backend service_role delete company-knowledge'
          )
    ) THEN
        RAISE EXCEPTION 'company_knowledge_policy_name_collision';
    END IF;
END;
$preflight$;

-- 0. Mandatory Preflight (Run Read-Only Before Preparing Executable SQL)
--   1. Inspect `storage.buckets` for `id = 'company-knowledge'`:
--        SELECT id, name, public, file_size_limit, allowed_mime_types
--        FROM storage.buckets WHERE id = 'company-knowledge' OR name = 'company-knowledge';
--   2. Inspect ALL existing policies on `storage.objects`:
--        SELECT policyname, permissive, roles, cmd, qual, with_check
--        FROM pg_policies WHERE schemaname = 'storage' AND tablename = 'objects'
--        ORDER BY policyname;
--   3. Confirm no existing policy grants broad bucket access across buckets or
--      specifically targets `company-knowledge` for client roles.

-- 1. Proposed Private Bucket Definition (Non-Mutating on Existing Bucket)
-- Matches:
--   - BUCKET_NAME = "company-knowledge" (storage_service.py)
--   - DEFAULT_MAX_FILE_SIZE = 10 * 1024 * 1024 = 10485760 bytes (document_processor.py)
--   - PDF_CONTENT_TYPE & DOCX_CONTENT_TYPE (document_processor.py)
-- Uses ON CONFLICT DO NOTHING and verifies configuration rather than silently
-- mutating an existing bucket with ON CONFLICT DO UPDATE.
INSERT INTO storage.buckets (
    id,
    name,
    public,
    file_size_limit,
    allowed_mime_types
)
VALUES (
    'company-knowledge',
    'company-knowledge',
    FALSE,
    10485760,
    ARRAY[
        'application/pdf',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    ]
)
ON CONFLICT (id) DO NOTHING;

DO $$
DECLARE
    v_bucket RECORD;
BEGIN
    SELECT id, name, public, file_size_limit, allowed_mime_types
    INTO v_bucket
    FROM storage.buckets
    WHERE id = 'company-knowledge';

    IF NOT FOUND THEN
        RAISE EXCEPTION 'BUCKET_MISSING: company-knowledge bucket was not created.';
    END IF;

    IF v_bucket.public IS DISTINCT FROM FALSE THEN
        RAISE EXCEPTION 'BUCKET_CONFIG_MISMATCH: company-knowledge must have public = FALSE.';
    END IF;

    IF v_bucket.file_size_limit IS DISTINCT FROM 10485760 THEN
        RAISE EXCEPTION 'BUCKET_CONFIG_MISMATCH: company-knowledge file_size_limit must be 10485760.';
    END IF;

    IF v_bucket.allowed_mime_types IS DISTINCT FROM ARRAY[
        'application/pdf',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    ] THEN
        RAISE EXCEPTION 'BUCKET_CONFIG_MISMATCH: company-knowledge allowed_mime_types mismatch.';
    END IF;
END;
$$;

-- 2. Policy names are collision-checked above. Resolve any existing same-name
-- policy from the owner-reviewed preflight; this proposal never replaces one.

-- 3. Backend Service-Role Organization-Scoped Policies (Defense-in-Depth Metadata Only)
-- Object key convention enforced by KnowledgeStorageService.build_storage_path():
--     <organization_id>/<document_id>/<version_id>/<filename>
-- Note:
--   - `storage.foldername(name)` returns the path segments before the filename:
--       [1] = organization_id
--       [2] = document_id
--       [3] = version_id
--   - No UPDATE policy is created so uploaded immutable document versions
--     cannot be overwritten in place (paired with `upsert="false"` in backend).
--   - Because `service_role` bypasses RLS, FastAPI + KnowledgeStorageService
--     remain the authoritative enforcement boundary for organization isolation.

CREATE POLICY "Backend service_role select company-knowledge"
    ON storage.objects
    FOR SELECT
    TO service_role
    USING (
        bucket_id = 'company-knowledge'
        AND array_length(storage.foldername(name), 1) = 3
        AND LENGTH(TRIM((storage.foldername(name))[1])) > 0
        AND LENGTH(TRIM((storage.foldername(name))[2])) > 0
        AND LENGTH(TRIM((storage.foldername(name))[3])) > 0
        AND (storage.foldername(name))[1] = TRIM((storage.foldername(name))[1])
        AND (storage.foldername(name))[2] = TRIM((storage.foldername(name))[2])
        AND (storage.foldername(name))[3] = TRIM((storage.foldername(name))[3])
        AND split_part(name, '/', 4) = TRIM(split_part(name, '/', 4))
        AND split_part(name, '/', 4) NOT IN ('.', '..')
        AND name ~* '^[^/]+/[^/]+/[^/]+/[^/]+\.(pdf|docx)$'
        AND name !~ '(^|/)\.\.(/|$)'
        AND POSITION(CHR(92) IN name) = 0
        AND name !~ '[[:cntrl:]]'
    );

CREATE POLICY "Backend service_role insert company-knowledge"
    ON storage.objects
    FOR INSERT
    TO service_role
    WITH CHECK (
        bucket_id = 'company-knowledge'
        AND array_length(storage.foldername(name), 1) = 3
        AND LENGTH(TRIM((storage.foldername(name))[1])) > 0
        AND LENGTH(TRIM((storage.foldername(name))[2])) > 0
        AND LENGTH(TRIM((storage.foldername(name))[3])) > 0
        AND (storage.foldername(name))[1] NOT IN ('.', '..')
        AND (storage.foldername(name))[2] NOT IN ('.', '..')
        AND (storage.foldername(name))[3] NOT IN ('.', '..')
        AND (storage.foldername(name))[1] = TRIM((storage.foldername(name))[1])
        AND (storage.foldername(name))[2] = TRIM((storage.foldername(name))[2])
        AND (storage.foldername(name))[3] = TRIM((storage.foldername(name))[3])
        AND split_part(name, '/', 4) = TRIM(split_part(name, '/', 4))
        AND split_part(name, '/', 4) NOT IN ('.', '..')
        AND name !~ '(^|/)\.\.(/|$)'
        AND name ~* '^[^/]+/[^/]+/[^/]+/[^/]+\.(pdf|docx)$'
        AND POSITION(CHR(92) IN name) = 0
        AND name !~ '[[:cntrl:]]'
    );

CREATE POLICY "Backend service_role delete company-knowledge"
    ON storage.objects
    FOR DELETE
    TO service_role
    USING (
        bucket_id = 'company-knowledge'
        AND array_length(storage.foldername(name), 1) = 3
        AND LENGTH(TRIM((storage.foldername(name))[1])) > 0
        AND LENGTH(TRIM((storage.foldername(name))[2])) > 0
        AND LENGTH(TRIM((storage.foldername(name))[3])) > 0
        AND (storage.foldername(name))[1] = TRIM((storage.foldername(name))[1])
        AND (storage.foldername(name))[2] = TRIM((storage.foldername(name))[2])
        AND (storage.foldername(name))[3] = TRIM((storage.foldername(name))[3])
        AND split_part(name, '/', 4) = TRIM(split_part(name, '/', 4))
        AND split_part(name, '/', 4) NOT IN ('.', '..')
        AND name ~* '^[^/]+/[^/]+/[^/]+/[^/]+\.(pdf|docx)$'
        AND name !~ '(^|/)\.\.(/|$)'
        AND POSITION(CHR(92) IN name) = 0
        AND name !~ '[[:cntrl:]]'
    );

COMMIT;

-- ============================================================
-- Non-Destructive Rollback Guidance
-- ============================================================
-- 1. Do not DROP the bucket or remove objects: both actions destroy retained
--    document bytes or orphan database Storage-path references.
-- 2. If rollback is required, disable route exposure first and revoke application
--    service_role key access at the deployment boundary.
-- 3. Restore only the exact preflight-confirmed policy set. Do not restore broad
--    anon/authenticated Storage policies. Preserve existing objects and bucket
--    settings unless the owner authorizes a forward correction.
-- 4. Supabase Storage policy rollback and bucket settings should be rehearsed in
--    staging; no live or staging action is implied by this proposal.

-- ============================================================
-- Verification Checklist Before Live Provisioning (Coordinator / Owner)
-- ============================================================
-- 1. Confirm `storage.buckets.public = FALSE` for `company-knowledge`.
-- 2. Confirm zero client-role (`anon` or `authenticated`) policies apply to
--    `company-knowledge` (including any pre-existing wildcard policies on `storage.objects`).
-- 3. Confirm zero UPDATE policies exist for `company-knowledge` (immutable versions).
-- 4. Confirm frontend never receives `SUPABASE_SERVICE_ROLE_KEY`; all file
--    downloads/uploads route through authenticated FastAPI backend endpoints
--    using verified `CurrentUser.organization_id`.
