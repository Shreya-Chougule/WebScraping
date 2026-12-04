-- ============================================================
-- PROPOSED Supabase Storage Configuration & Policies
-- Private Bucket: `company-knowledge`
-- ScrapeScout — Trident Techserv Business Development Platform
-- ============================================================
-- STATUS: PROPOSAL FOR TEAM / COORDINATOR (MEMBER 1) REVIEW ONLY
-- IMPORTANT:
--   - Do NOT execute automatically against Supabase.
--   - Architecture: Private bucket accessed EXCLUSIVELY through the FastAPI
--     backend (`backend/src/knowledge/storage_service.py`) using the server-side
--     `service_role` Supabase client.
--   - NEVER expose `SUPABASE_SERVICE_ROLE_KEY` to the React frontend.
--   - Direct `anon` and `authenticated` client access to `company-knowledge`
--     is deliberately disabled so every upload, download, and delete passes
--     through backend JWT authentication, organization-scope checks, file
--     validation, and RBAC enforcement.
-- ============================================================

-- 1. Proposed Private Bucket Definition
-- Matches:
--   - BUCKET_NAME = "company-knowledge" (storage_service.py)
--   - DEFAULT_MAX_FILE_SIZE = 10 * 1024 * 1024 = 10485760 bytes (document_processor.py)
--   - PDF_CONTENT_TYPE & DOCX_CONTENT_TYPE (document_processor.py)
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
ON CONFLICT (id) DO UPDATE
SET
    public = EXCLUDED.public,
    file_size_limit = EXCLUDED.file_size_limit,
    allowed_mime_types = EXCLUDED.allowed_mime_types;

-- 2. Remove Any Broad or Client-Facing Policies on `company-knowledge`
DROP POLICY IF EXISTS "Public read company-knowledge" ON storage.objects;
DROP POLICY IF EXISTS "Authenticated read company-knowledge" ON storage.objects;
DROP POLICY IF EXISTS "Authenticated upload company-knowledge" ON storage.objects;
DROP POLICY IF EXISTS "Authenticated update company-knowledge" ON storage.objects;
DROP POLICY IF EXISTS "Authenticated delete company-knowledge" ON storage.objects;
DROP POLICY IF EXISTS "Backend service_role select company-knowledge" ON storage.objects;
DROP POLICY IF EXISTS "Backend service_role insert company-knowledge" ON storage.objects;
DROP POLICY IF EXISTS "Backend service_role delete company-knowledge" ON storage.objects;

-- 3. Backend Service-Role Organization-Scoped Policies
-- Object key convention enforced by KnowledgeStorageService.build_storage_path():
--     <organization_id>/<document_id>/<version_id>/<filename>
-- Note:
--   - `storage.foldername(name)` returns the path segments before the filename:
--       [1] = organization_id
--       [2] = document_id
--       [3] = version_id
--   - No UPDATE policy is granted so uploaded immutable document versions
--     cannot be overwritten in place (paired with `upsert="false"` in backend).

CREATE POLICY "Backend service_role select company-knowledge"
    ON storage.objects
    FOR SELECT
    TO service_role
    USING (
        bucket_id = 'company-knowledge'
        AND array_length(storage.foldername(name), 1) = 3
        AND name !~ '(^|/)\.\.(/|$)'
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
        AND name !~ '(^|/)\.\.(/|$)'
        AND name ~* '\.(pdf|docx)$'
    );

CREATE POLICY "Backend service_role delete company-knowledge"
    ON storage.objects
    FOR DELETE
    TO service_role
    USING (
        bucket_id = 'company-knowledge'
        AND array_length(storage.foldername(name), 1) = 3
        AND name !~ '(^|/)\.\.(/|$)'
    );

-- ============================================================
-- Verification Checklist Before Live Provisioning (Coordinator / Owner)
-- ============================================================
-- 1. Confirm `storage.buckets.public = FALSE` for `company-knowledge`.
-- 2. Confirm zero `anon` or `authenticated` policies exist for `company-knowledge`.
-- 3. Confirm zero `UPDATE` policies exist for `company-knowledge` (immutable versions).
-- 4. Confirm frontend never receives `SUPABASE_SERVICE_ROLE_KEY`; all file
--    downloads/uploads route through authenticated FastAPI backend endpoints.
