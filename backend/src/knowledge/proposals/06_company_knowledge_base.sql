-- ============================================================
-- PROPOSED Migration 06: Company Knowledge Base Tables & Atomic RPCs
-- ScrapeScout — Trident Techserv Business Development Platform
-- ============================================================
-- STATUS: PROPOSAL FOR TEAM / COORDINATOR (MEMBER 1) REVIEW ONLY
-- IMPORTANT:
--   - Do NOT execute automatically against Supabase.
--   - Review column types (especially organization_id / actor UUIDs) against
--     Member 1's finalized organization/team schema before moving into
--     `migrations/` and applying manually in the Supabase SQL Editor.
--   - Matches exact table names, columns, and enums in:
--       backend/src/knowledge/models.py
--       backend/src/knowledge/repository.py
-- ============================================================

-- 1. Knowledge Documents Table
CREATE TABLE IF NOT EXISTS public.knowledge_documents (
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

    -- Composite unique key required to back the organization-scoped FK from
    -- public.knowledge_document_versions(document_id, organization_id).
    CONSTRAINT uq_knowledge_documents_id_org UNIQUE (id, organization_id)
);

-- 2. Immutable Knowledge Document Versions Table
CREATE TABLE IF NOT EXISTS public.knowledge_document_versions (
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
    CONSTRAINT fk_knowledge_versions_document_org
        FOREIGN KEY (document_id, organization_id)
        REFERENCES public.knowledge_documents(id, organization_id)
        ON DELETE CASCADE,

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

    -- Enforces organization-scoped Storage path prefix matching storage_service.py.
    CONSTRAINT chk_knowledge_versions_storage_path_org
        CHECK (
            storage_path LIKE
                organization_id::TEXT || '/' || document_id::TEXT || '/' || id::TEXT || '/%'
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
CREATE TABLE IF NOT EXISTS public.knowledge_review_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id UUID NOT NULL,
    version_id UUID NOT NULL,
    organization_id UUID NOT NULL,
    actor_id UUID NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('approved', 'rejected')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW()),
    notes TEXT,

    -- Enforces version, document, and organization consistency at DB level.
    CONSTRAINT fk_knowledge_reviews_version_doc_org
        FOREIGN KEY (version_id, document_id, organization_id)
        REFERENCES public.knowledge_document_versions(id, document_id, organization_id)
        ON DELETE CASCADE,

    CONSTRAINT chk_knowledge_reviews_rejected_notes
        CHECK (
            action <> 'rejected'
            OR (notes IS NOT NULL AND LENGTH(TRIM(notes)) > 0)
        )
);

-- 4. Indexes
CREATE INDEX IF NOT EXISTS idx_knowledge_documents_org_status_created
    ON public.knowledge_documents (organization_id, status, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_knowledge_documents_org_category
    ON public.knowledge_documents (organization_id, category)
    WHERE category IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_knowledge_versions_org_doc_ver
    ON public.knowledge_document_versions (organization_id, document_id, version_number ASC);

CREATE INDEX IF NOT EXISTS idx_knowledge_versions_approved_lookup
    ON public.knowledge_document_versions (organization_id, document_id, version_number DESC)
    WHERE approval_status = 'approved' AND processing_status = 'completed';

CREATE INDEX IF NOT EXISTS idx_knowledge_versions_org_sha256
    ON public.knowledge_document_versions (organization_id, sha256);

CREATE INDEX IF NOT EXISTS idx_knowledge_reviews_org_doc_created
    ON public.knowledge_review_events (organization_id, document_id, created_at ASC);

CREATE INDEX IF NOT EXISTS idx_knowledge_reviews_org_ver_created
    ON public.knowledge_review_events (organization_id, version_id, created_at ASC);

-- 5. Row-Level Security (Backend Service-Role Access Only)
ALTER TABLE public.knowledge_documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.knowledge_document_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.knowledge_review_events ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.knowledge_documents FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.knowledge_document_versions FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.knowledge_review_events FROM PUBLIC, anon, authenticated;

GRANT ALL ON TABLE public.knowledge_documents TO service_role;
GRANT ALL ON TABLE public.knowledge_document_versions TO service_role;
GRANT ALL ON TABLE public.knowledge_review_events TO service_role;

-- ============================================================
-- 6. Atomic Transactional RPC: Review (Approve / Reject) Version
-- ============================================================
-- Security contract:
--   - Executable ONLY by trusted backend `service_role`.
--   - Uses `SET search_path = ''` with fully schema-qualified table names.
--   - Backend MUST resolve p_organization_id and p_actor_id from trusted
--     authentication/tenant dependencies and enforce Admin authorization
--     before invoking this RPC. Never pass untrusted frontend actor/org IDs.
-- ============================================================

CREATE OR REPLACE FUNCTION public.review_knowledge_document_version(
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

CREATE OR REPLACE FUNCTION public.delete_knowledge_document_if_unversioned(
    p_organization_id UUID,
    p_document_id UUID
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_deleted_count INTEGER := 0;
BEGIN
    -- Lock target document row to serialize against concurrent version INSERTs.
    PERFORM 1
    FROM public.knowledge_documents AS d
    WHERE d.id = p_document_id
      AND d.organization_id = p_organization_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN FALSE;
    END IF;

    DELETE FROM public.knowledge_documents AS d
    WHERE d.id = p_document_id
      AND d.organization_id = p_organization_id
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
    UUID, UUID
) FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.delete_knowledge_document_if_unversioned(
    UUID, UUID
) TO service_role;

-- ============================================================
-- Reversible Rollback (Run ONLY if reverting Proposed Migration 06)
-- ============================================================
-- DROP FUNCTION IF EXISTS public.delete_knowledge_document_if_unversioned(UUID, UUID);
-- DROP FUNCTION IF EXISTS public.review_knowledge_document_version(UUID, UUID, UUID, UUID, TEXT, TEXT, UUID);
-- DROP TABLE IF EXISTS public.knowledge_review_events;
-- DROP TABLE IF EXISTS public.knowledge_document_versions;
-- DROP TABLE IF EXISTS public.knowledge_documents;
