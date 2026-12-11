-- ============================================================
-- ScrapeScout candidate migration: Company Knowledge Base and atomic RPCs.
-- ScrapeScout — Trident Techserv Business Development Platform
-- ============================================================
-- STATUS: REVIEWABLE CANDIDATE — NOT EXECUTED; requires database-owner review,
-- a fresh catalog check, and staging validation before any live execution.
-- IMPORTANT:
--   - Do NOT execute automatically against Supabase.
--   - Depends on Phase 1 (`public.organizations` and confirmed `auth.users`
--     identity reconciliation) and Phase 2 (grants/RLS baseline) per
--     `README/coordinated-supabase-migration-plan.md`.
--   - Keep `/knowledge` routes unregistered and blocked until Phase 4
--     authorization, tenant scoping, and resource-limit hardening are verified.
--   - Matches exact table names, columns, and enums in:
--       backend/src/knowledge/models.py
--       backend/src/knowledge/repository.py
-- ============================================================
-- Execution boundary:
--   - The DDL/DML statements in this block can be executed in one explicit
--     PostgreSQL/Supabase transaction: BEGIN; ... COMMIT;.
--   - Supabase SQL Editor / migration runners may already wrap statements.
--     Do not nest BEGIN when the runner uses an outer transaction.
BEGIN;

DO $preflight$
BEGIN
    IF pg_catalog.to_regclass('public.organizations') IS NULL
       OR pg_catalog.to_regclass('public.organization_memberships') IS NULL
       OR pg_catalog.to_regclass('auth.users') IS NULL THEN
        RAISE EXCEPTION 'knowledge_identity_schema_required';
    END IF;

    IF (
        SELECT COUNT(*)
        FROM pg_catalog.pg_attribute AS attribute_row
        WHERE attribute_row.attrelid =
            pg_catalog.to_regclass('public.organization_memberships')
          AND attribute_row.attname IN (
              'organization_id', 'user_id', 'status', 'role'
          )
          AND NOT attribute_row.attisdropped
    ) <> 4 THEN
        RAISE EXCEPTION 'knowledge_membership_contract_mismatch';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_catalog.pg_constraint AS constraint_row
        WHERE constraint_row.conrelid =
            pg_catalog.to_regclass('public.organization_memberships')
          AND constraint_row.contype IN ('u', 'p')
          AND constraint_row.conkey = ARRAY[
              (
                  SELECT attribute_row.attnum
                  FROM pg_catalog.pg_attribute AS attribute_row
                  WHERE attribute_row.attrelid =
                      pg_catalog.to_regclass('public.organization_memberships')
                    AND attribute_row.attname = 'organization_id'
                    AND NOT attribute_row.attisdropped
              ),
              (
                  SELECT attribute_row.attnum
                  FROM pg_catalog.pg_attribute AS attribute_row
                  WHERE attribute_row.attrelid =
                      pg_catalog.to_regclass('public.organization_memberships')
                    AND attribute_row.attname = 'user_id'
                    AND NOT attribute_row.attisdropped
              )
          ]::SMALLINT[]
    ) THEN
        RAISE EXCEPTION 'knowledge_membership_composite_key_required';
    END IF;

    IF pg_catalog.to_regclass('public.knowledge_documents') IS NOT NULL
       OR pg_catalog.to_regclass('public.knowledge_document_versions') IS NOT NULL
       OR pg_catalog.to_regclass('public.knowledge_review_events') IS NOT NULL
       OR pg_catalog.to_regprocedure(
           'public.prevent_knowledge_review_event_mutation()'
       ) IS NOT NULL
       OR pg_catalog.to_regprocedure(
           'public.review_knowledge_document_version(uuid,uuid,uuid,uuid,text,text,uuid)'
       ) IS NOT NULL
       OR pg_catalog.to_regprocedure(
           'public.delete_knowledge_document_if_unversioned(uuid,uuid,uuid)'
       ) IS NOT NULL THEN
        RAISE EXCEPTION 'knowledge_object_name_collision';
    END IF;

    IF (
        SELECT COUNT(*)
        FROM pg_catalog.pg_roles
        WHERE rolname IN ('service_role', 'anon', 'authenticated')
    ) <> 3 THEN
        RAISE EXCEPTION 'supabase_api_roles_required';
    END IF;
END;
$preflight$;

-- 1. Knowledge Documents Table
CREATE TABLE public.knowledge_documents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL,
    title TEXT NOT NULL CHECK (LENGTH(TRIM(title)) > 0),
    created_by UUID NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'retired')),
    description TEXT,
    category TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW()),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW()),

    CONSTRAINT fk_knowledge_documents_organization
        FOREIGN KEY (organization_id)
        REFERENCES public.organizations(id)
        ON DELETE RESTRICT,

    CONSTRAINT fk_knowledge_documents_created_by
        FOREIGN KEY (created_by)
        REFERENCES auth.users(id)
        ON DELETE RESTRICT,

    CONSTRAINT fk_knowledge_documents_creator_membership
        FOREIGN KEY (organization_id, created_by)
        REFERENCES public.organization_memberships(organization_id, user_id)
        ON DELETE RESTRICT,

    -- Composite unique key required to back the organization-scoped FK from
    -- public.knowledge_document_versions(document_id, organization_id).
    CONSTRAINT uq_knowledge_documents_id_org UNIQUE (id, organization_id)
);

-- 2. Immutable Knowledge Document Versions Table
CREATE TABLE public.knowledge_document_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id UUID NOT NULL,
    organization_id UUID NOT NULL,
    version_number INTEGER NOT NULL CHECK (version_number >= 1),
    storage_path TEXT NOT NULL,
    original_filename TEXT NOT NULL CHECK (LENGTH(TRIM(original_filename)) > 0),
    content_type TEXT NOT NULL CHECK (
        content_type IN (
            'application/pdf',
            'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
        )
    ),
    file_size_bytes BIGINT NOT NULL CHECK (file_size_bytes > 0),
    sha256 TEXT NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    uploaded_by UUID NOT NULL,
    processing_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (processing_status IN ('pending', 'processing', 'completed', 'failed')),
    approval_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (approval_status IN ('pending', 'approved', 'rejected')),
    extracted_data JSONB,
    processing_error TEXT,
    approved_by UUID,
    approved_at TIMESTAMPTZ,
    uploaded_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW()),
    review_notes TEXT,

    -- Enforces parent document existence AND same-organization integrity.
    -- RESTRICT preserves version history; unversioned cleanup deletes only when
    -- zero child versions exist inside `delete_knowledge_document_if_unversioned`.
    CONSTRAINT fk_knowledge_versions_document_org
        FOREIGN KEY (document_id, organization_id)
        REFERENCES public.knowledge_documents(id, organization_id)
        ON DELETE RESTRICT,

    CONSTRAINT fk_knowledge_versions_uploaded_by
        FOREIGN KEY (uploaded_by)
        REFERENCES auth.users(id)
        ON DELETE RESTRICT,

    CONSTRAINT fk_knowledge_versions_uploader_membership
        FOREIGN KEY (organization_id, uploaded_by)
        REFERENCES public.organization_memberships(organization_id, user_id)
        ON DELETE RESTRICT,

    CONSTRAINT fk_knowledge_versions_approved_by
        FOREIGN KEY (approved_by)
        REFERENCES auth.users(id)
        ON DELETE RESTRICT,

    CONSTRAINT fk_knowledge_versions_approver_membership
        FOREIGN KEY (organization_id, approved_by)
        REFERENCES public.organization_memberships(organization_id, user_id)
        ON DELETE RESTRICT,

    -- Database-level uniqueness protection for per-document version numbering
    -- (non-redundant: document_id already determines organization_id via FK above).
    CONSTRAINT uq_knowledge_versions_doc_ver
        UNIQUE (document_id, version_number),

    -- Prevents two version rows from referencing the same Storage object.
    CONSTRAINT uq_knowledge_versions_storage_path
        UNIQUE (storage_path),

    -- Composite unique key required to back the composite FK from
    -- public.knowledge_review_events(version_id, document_id, organization_id).
    CONSTRAINT uq_knowledge_versions_id_doc_org
        UNIQUE (id, document_id, organization_id),

    -- Enforces organization-scoped 4-segment Storage path matching storage_service.py:
    -- `<organization_id>/<document_id>/<version_id>/<filename>` with no extra slashes or traversal.
    CONSTRAINT chk_knowledge_versions_storage_path_org
        CHECK (
            storage_path LIKE
                organization_id::TEXT || '/' || document_id::TEXT || '/' || id::TEXT || '/%'
            AND storage_path NOT LIKE
                organization_id::TEXT || '/' || document_id::TEXT || '/' || id::TEXT || '/%/%'
            AND LENGTH(TRIM(SUBSTRING(
                storage_path FROM LENGTH(organization_id::TEXT || '/' || document_id::TEXT || '/' || id::TEXT || '/') + 1
            ))) > 0
            AND POSITION(CHR(92) IN storage_path) = 0
            AND storage_path !~ '(^|/)\.\.(/|$)'
        ),

    -- Prevents pending, processing, or failed versions from ever being approved.
    CONSTRAINT chk_knowledge_versions_approved_completed
        CHECK (
            approval_status <> 'approved'
            OR (
                processing_status = 'completed'
                AND approved_by IS NOT NULL
                AND approved_at IS NOT NULL
            )
        ),

    -- Requires non-empty review notes on rejection and ensures approval columns stay NULL.
    CONSTRAINT chk_knowledge_versions_rejected_notes
        CHECK (
            approval_status <> 'rejected'
            OR (
                review_notes IS NOT NULL
                AND LENGTH(TRIM(review_notes)) > 0
                AND approved_by IS NULL
                AND approved_at IS NULL
            )
        )
);

-- 3. Append-Only Knowledge Review Audit Events Table
CREATE TABLE public.knowledge_review_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id UUID NOT NULL,
    version_id UUID NOT NULL,
    organization_id UUID NOT NULL,
    actor_id UUID NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('approved', 'rejected')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW()),
    notes TEXT,

    -- Enforces version, document, and organization consistency at DB level
    -- while preserving append-only audit history against accidental deletes.
    CONSTRAINT fk_knowledge_reviews_version_doc_org
        FOREIGN KEY (version_id, document_id, organization_id)
        REFERENCES public.knowledge_document_versions(id, document_id, organization_id)
        ON DELETE RESTRICT,

    CONSTRAINT fk_knowledge_reviews_actor
        FOREIGN KEY (actor_id)
        REFERENCES auth.users(id)
        ON DELETE RESTRICT,

    CONSTRAINT fk_knowledge_reviews_actor_membership
        FOREIGN KEY (organization_id, actor_id)
        REFERENCES public.organization_memberships(organization_id, user_id)
        ON DELETE RESTRICT,

    CONSTRAINT chk_knowledge_reviews_rejected_notes
        CHECK (
            action <> 'rejected'
            OR (notes IS NOT NULL AND LENGTH(TRIM(notes)) > 0)
        )
);

-- 4. Indexes
CREATE INDEX idx_knowledge_documents_org_status_created
    ON public.knowledge_documents (organization_id, status, created_at DESC);

CREATE INDEX idx_knowledge_documents_org_category
    ON public.knowledge_documents (organization_id, category)
    WHERE category IS NOT NULL;

CREATE INDEX idx_knowledge_versions_org_doc_ver
    ON public.knowledge_document_versions (organization_id, document_id, version_number ASC);

CREATE INDEX idx_knowledge_versions_approved_lookup
    ON public.knowledge_document_versions (organization_id, document_id, version_number DESC)
    WHERE approval_status = 'approved' AND processing_status = 'completed';

CREATE INDEX idx_knowledge_versions_org_sha256
    ON public.knowledge_document_versions (organization_id, sha256);

CREATE INDEX idx_knowledge_reviews_org_doc_created
    ON public.knowledge_review_events (organization_id, document_id, created_at ASC);

CREATE INDEX idx_knowledge_reviews_org_ver_created
    ON public.knowledge_review_events (organization_id, version_id, created_at ASC);

-- 5. Row-Level Security & Narrow Service-Role Grants
ALTER TABLE public.knowledge_documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.knowledge_document_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.knowledge_review_events ENABLE ROW LEVEL SECURITY;

REVOKE ALL PRIVILEGES ON TABLE public.knowledge_documents
    FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL PRIVILEGES ON TABLE public.knowledge_document_versions
    FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL PRIVILEGES ON TABLE public.knowledge_review_events
    FROM PUBLIC, anon, authenticated, service_role;

-- Explicit deny-all policies for direct Supabase Data API client roles.
CREATE POLICY scrapescout_deny_direct_api ON public.knowledge_documents
    FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY scrapescout_deny_direct_api ON public.knowledge_document_versions
    FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY scrapescout_deny_direct_api ON public.knowledge_review_events
    FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);

-- Minimum privileges evidenced by `backend/src/knowledge/repository.py` and RPCs.
-- Direct review, delete, and immutable approval changes are not granted.
GRANT SELECT ON TABLE public.knowledge_documents TO service_role;
GRANT INSERT (
    id, organization_id, title, created_by, description, category, created_at
) ON TABLE public.knowledge_documents TO service_role;
GRANT UPDATE (status, updated_at)
ON TABLE public.knowledge_documents TO service_role;

GRANT SELECT ON TABLE public.knowledge_document_versions TO service_role;
GRANT INSERT (
    id, document_id, organization_id, version_number, storage_path,
    original_filename, content_type, file_size_bytes, sha256, uploaded_by,
    uploaded_at
) ON TABLE public.knowledge_document_versions TO service_role;
GRANT UPDATE (processing_status, extracted_data, processing_error)
ON TABLE public.knowledge_document_versions TO service_role;

-- Review events are insert-only through the review RPC; no direct insert,
-- update, or delete is granted to service_role.
GRANT SELECT ON TABLE public.knowledge_review_events TO service_role;

-- Append-only enforcement for every role, including service_role.
CREATE FUNCTION public.prevent_knowledge_review_event_mutation()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = ''
AS $$
BEGIN
    RAISE EXCEPTION 'KNOWLEDGE_REVIEW_EVENT_IMMUTABLE: review history cannot be modified or deleted.';
END;
$$;

REVOKE ALL ON FUNCTION public.prevent_knowledge_review_event_mutation()
FROM PUBLIC, anon, authenticated, service_role;

CREATE TRIGGER prevent_knowledge_review_event_mutation
BEFORE UPDATE OR DELETE ON public.knowledge_review_events
FOR EACH ROW EXECUTE FUNCTION public.prevent_knowledge_review_event_mutation();

-- ============================================================
-- 6. Atomic Transactional RPC: Review (Approve / Reject) Version
-- ============================================================
-- Security contract:
--   - Executable ONLY by trusted backend `service_role`.
--   - Uses `SET search_path = ''` with fully schema-qualified table names.
--   - The SQL function remains the database backstop: p_actor_id must be an
--     active Admin in p_organization_id under public.organization_memberships.
--   - Ownership must be established on deployment. The exact least-privileged
--     migration-owner role is not evidenced in this repository; do not claim
--     a specific owner until a database-owner preflight supplies one.
--   - Use `ALTER FUNCTION ... OWNER TO <verified-migration-owner>` only after
--     the owner role is confirmed; never invent or execute this substitution.
-- ============================================================

CREATE FUNCTION public.review_knowledge_document_version(
    p_organization_id UUID,
    p_document_id UUID,
    p_version_id UUID,
    p_actor_id UUID,
    p_decision TEXT,
    p_notes TEXT DEFAULT NULL,
    p_event_id UUID DEFAULT NULL
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_doc_status TEXT;
    v_existing_approval TEXT;
    v_existing_processing TEXT;
    v_cleaned_notes TEXT;
    v_decided_at TIMESTAMPTZ := TIMEZONE('utc', NOW());
    v_event_id UUID := COALESCE(p_event_id, gen_random_uuid());
    v_updated_version public.knowledge_document_versions%ROWTYPE;
    v_created_event public.knowledge_review_events%ROWTYPE;
BEGIN
    IF p_organization_id IS NULL OR p_document_id IS NULL
       OR p_version_id IS NULL OR p_actor_id IS NULL
       OR p_decision IS NULL THEN
        RAISE EXCEPTION 'INVALID_PARAMETERS: organization, document, version, actor, and decision are required.';
    END IF;

    PERFORM 1
    FROM public.organization_memberships AS m
    WHERE m.organization_id = p_organization_id
      AND m.user_id = p_actor_id
      AND m.status = 'active'
      AND m.role = 'admin';

    IF NOT FOUND THEN
        RAISE EXCEPTION 'ACTOR_NOT_AUTHORIZED: actor must be an active Admin in the specified organization.';
    END IF;

    IF p_decision NOT IN ('approved', 'rejected') THEN
        RAISE EXCEPTION 'INVALID_DECISION: decision must be approved or rejected.';
    END IF;

    v_cleaned_notes := NULLIF(TRIM(COALESCE(p_notes, '')), '');
    IF p_decision = 'rejected' AND v_cleaned_notes IS NULL THEN
        RAISE EXCEPTION 'REJECTION_NOTES_REQUIRED: rejection requires non-empty notes.';
    END IF;

    -- Lock parent document FOR SHARE to prevent concurrent retirement during review.
    SELECT d.status
    INTO v_doc_status
    FROM public.knowledge_documents AS d
    WHERE d.id = p_document_id
      AND d.organization_id = p_organization_id
    FOR SHARE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'DOCUMENT_NOT_FOUND: knowledge document not found in organization.';
    END IF;

    IF v_doc_status = 'retired' THEN
        RAISE EXCEPTION 'DOCUMENT_RETIRED: cannot review a version of a retired document.';
    END IF;

    -- Conditional atomic update: succeeds ONLY while approval_status = 'pending'
    -- (and processing_status = 'completed' for approvals). Protects against
    -- concurrent approval/rejection attempts.
    UPDATE public.knowledge_document_versions AS v
    SET
        approval_status = p_decision,
        approved_by = CASE WHEN p_decision = 'approved' THEN p_actor_id ELSE NULL END,
        approved_at = CASE WHEN p_decision = 'approved' THEN v_decided_at ELSE NULL END,
        review_notes = v_cleaned_notes
    WHERE v.id = p_version_id
      AND v.document_id = p_document_id
      AND v.organization_id = p_organization_id
      AND v.approval_status = 'pending'
      AND (p_decision <> 'approved' OR v.processing_status = 'completed')
    RETURNING v.* INTO v_updated_version;

    IF NOT FOUND THEN
        SELECT v.approval_status, v.processing_status
        INTO v_existing_approval, v_existing_processing
        FROM public.knowledge_document_versions AS v
        WHERE v.id = p_version_id
          AND v.document_id = p_document_id
          AND v.organization_id = p_organization_id;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'VERSION_NOT_FOUND: document version not found in organization.';
        END IF;

        IF v_existing_approval <> 'pending' THEN
            RAISE EXCEPTION 'VERSION_ALREADY_REVIEWED: review decision already recorded.';
        END IF;

        IF p_decision = 'approved' AND v_existing_processing <> 'completed' THEN
            RAISE EXCEPTION 'PROCESSING_NOT_COMPLETED: only completed versions may be approved.';
        END IF;

        RAISE EXCEPTION 'REVIEW_CONFLICT: could not update document version.';
    END IF;

    -- Insert audit event inside the same transaction; any failure rolls back the UPDATE.
    INSERT INTO public.knowledge_review_events (
        id,
        document_id,
        version_id,
        organization_id,
        actor_id,
        action,
        created_at,
        notes
    )
    VALUES (
        v_event_id,
        p_document_id,
        p_version_id,
        p_organization_id,
        p_actor_id,
        p_decision,
        v_decided_at,
        v_cleaned_notes
    )
    RETURNING * INTO v_created_event;

    RETURN jsonb_build_object(
        'version', to_jsonb(v_updated_version),
        'review_event', to_jsonb(v_created_event)
    );
END;
$$;

REVOKE ALL ON FUNCTION public.review_knowledge_document_version(
    UUID, UUID, UUID, UUID, TEXT, TEXT, UUID
) FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.review_knowledge_document_version(
    UUID, UUID, UUID, UUID, TEXT, TEXT, UUID
) TO service_role;

-- ============================================================
-- 7. Atomic Transactional RPC: Safe Unversioned Document Cleanup
-- ============================================================
-- Atomically deletes a newly created document ONLY if zero versions exist.
-- Locking the parent row FOR UPDATE prevents a check-then-delete race with
-- concurrent version uploads (which acquire FOR KEY SHARE via the FK).
-- ============================================================

CREATE FUNCTION public.delete_knowledge_document_if_unversioned(
    p_organization_id UUID,
    p_document_id UUID,
    p_actor_id UUID
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_deleted_count INTEGER := 0;
BEGIN
    IF p_organization_id IS NULL OR p_document_id IS NULL OR p_actor_id IS NULL THEN
        RAISE EXCEPTION 'INVALID_PARAMETERS: organization, document, and actor are required.';
    END IF;

    PERFORM 1
    FROM public.organization_memberships AS m
    WHERE m.organization_id = p_organization_id
      AND m.user_id = p_actor_id
      AND m.status = 'active';

    IF NOT FOUND THEN
        RAISE EXCEPTION 'ACTOR_NOT_AUTHORIZED: actor must be an active organization member.';
    END IF;

    -- Lock target document row to serialize against concurrent version INSERTs.
    PERFORM 1
    FROM public.knowledge_documents AS d
    WHERE d.id = p_document_id
      AND d.organization_id = p_organization_id
      AND d.created_by = p_actor_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN FALSE;
    END IF;

    DELETE FROM public.knowledge_documents AS d
    WHERE d.id = p_document_id
      AND d.organization_id = p_organization_id
      AND d.created_by = p_actor_id
      AND NOT EXISTS (
          SELECT 1
          FROM public.knowledge_document_versions AS v
          WHERE v.document_id = d.id
            AND v.organization_id = d.organization_id
      );

    GET DIAGNOSTICS v_deleted_count = ROW_COUNT;
    RETURN v_deleted_count > 0;
END;
$$;

REVOKE ALL ON FUNCTION public.delete_knowledge_document_if_unversioned(
    UUID, UUID, UUID
) FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.delete_knowledge_document_if_unversioned(
    UUID, UUID, UUID
) TO service_role;

COMMIT;

-- ============================================================
-- Reversible Rollback (ONLY for an unused/empty Phase 3 rollout)
-- WARNING: Never drop populated Knowledge Base tables; doing so destroys
-- immutable review audit history and orphans Storage objects. Once documents
-- or review events exist, recover by disabling routes / revoking grants and
-- applying a forward fix.
-- ============================================================
-- DROP TRIGGER IF EXISTS prevent_knowledge_review_event_mutation ON public.knowledge_review_events;
-- DROP FUNCTION IF EXISTS public.prevent_knowledge_review_event_mutation();
-- DROP FUNCTION IF EXISTS public.delete_knowledge_document_if_unversioned(UUID, UUID);
-- DROP FUNCTION IF EXISTS public.review_knowledge_document_version(UUID, UUID, UUID, UUID, TEXT, TEXT, UUID);
-- DROP TABLE IF EXISTS public.knowledge_review_events;
-- DROP TABLE IF EXISTS public.knowledge_document_versions;
-- DROP TABLE IF EXISTS public.knowledge_documents;
