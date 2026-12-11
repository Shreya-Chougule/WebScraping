-- ============================================================
-- DRAFT Migration 06: Opportunity Assignment Management (Member 4)
-- ScrapeScout — Business Operations Module
-- ============================================================
-- DEFERRED / DO NOT APPLY:
-- The source proposal is not tenant-safe for the reconciled Phase 1 architecture.
-- It lacks organization_id on business tables, organization-membership actor
-- relationships, transaction boundaries, and exact least-privilege grants.
-- It also grants ALL table privileges to service_role and uses CASCADE deletes
-- for assignment and audit records. It must not be executed against staging or
-- production until these defects are redesigned and owner-approved.
--
-- IMPORTANT:
-- 1. Provisional filename (06_business_operations.sql): migration
--    number 06 is NOT yet confirmed/reserved. Coordinate with Member 1
--    before merging or numbering alongside Member 3 migrations.
-- 2. Do NOT execute automatically against the live Supabase database.
--    Review and apply manually only after Member 1 and Project Owner
--    explicitly authorize execution.
-- ============================================================

BEGIN;

DO $member4_preflight$
BEGIN
    RAISE EXCEPTION 'member4_business_operations_migration_not_approved';
END;
$member4_preflight$;
-- FOREIGN-KEY DEPENDENCIES:
-- - opportunity_assignments.project_id -> public.projects(id) ON DELETE CASCADE
--   Links each assignment/queue entry to the discovered opportunity.
-- - opportunity_assignments.assigned_to -> public.users(id) ON DELETE SET NULL
--   References the current responsible owner (NULL only when queued).
-- - opportunity_assignments.assigned_by -> public.users(id) ON DELETE SET NULL
--   References the admin/user who manually assigned or reassigned (NULL for system).
-- - opportunity_collaborators.project_id -> public.projects(id) ON DELETE CASCADE
--   Links collaborators to the opportunity.
-- - opportunity_collaborators.user_id -> public.users(id) ON DELETE CASCADE
--   References the collaborating team member.
-- - opportunity_collaborators.added_by -> public.users(id) ON DELETE SET NULL
--   References the user who added the collaborator.
-- - assignment_history.assignment_id -> public.opportunity_assignments(id) ON DELETE SET NULL
--   Links audit entries to the specific assignment row while preserving history.
-- - assignment_history.project_id -> public.projects(id) ON DELETE CASCADE
--   Links audit entries to the opportunity.
-- - assignment_history.from_user_id / to_user_id / actor_user_id -> public.users(id) ON DELETE SET NULL
--   Preserves user references for previous owner, new owner, and actor.
-- - assignment_round_robin_state.last_assigned_user_id -> public.users(id) ON DELETE SET NULL
--   Tracks the round-robin cursor across auto-assignment runs.
-- ============================================================

-- 1. Opportunity assignments & shared queue
CREATE TABLE IF NOT EXISTS public.opportunity_assignments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id UUID NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    assigned_to UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    assigned_by UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    assignment_mode TEXT NOT NULL
        CHECK (assignment_mode IN ('manual', 'round_robin', 'reassigned', 'shared_queue')),
    status TEXT NOT NULL
        CHECK (status IN ('active', 'queued', 'reassigned', 'released')),
    is_current BOOLEAN NOT NULL DEFAULT TRUE,
    reason TEXT NULL,
    assigned_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW()),
    ended_at TIMESTAMPTZ NULL,

    -- Enforce owner presence for active assignments and NULL owner for queued entries.
    CONSTRAINT chk_opportunity_assignments_owner_status CHECK (
        (status = 'queued' AND assigned_to IS NULL AND assignment_mode = 'shared_queue')
        OR (status = 'active' AND assigned_to IS NOT NULL)
        OR (status IN ('reassigned', 'released'))
    ),
    -- Only active or queued records can be marked is_current = TRUE.
    CONSTRAINT chk_opportunity_assignments_current_status CHECK (
        (is_current IS TRUE AND status IN ('active', 'queued'))
        OR (is_current IS FALSE AND status IN ('reassigned', 'released'))
    )
);

-- CRITICAL INVARIANT: At most ONE current assignment/queue record per opportunity.
-- Prevents multiple current owners or duplicate active assignments under concurrency.
CREATE UNIQUE INDEX IF NOT EXISTS uq_opportunity_assignments_one_current_per_project
    ON public.opportunity_assignments(project_id)
    WHERE is_current IS TRUE;

CREATE INDEX IF NOT EXISTS idx_opportunity_assignments_project_id
    ON public.opportunity_assignments(project_id, assigned_at DESC);

CREATE INDEX IF NOT EXISTS idx_opportunity_assignments_current_owner
    ON public.opportunity_assignments(assigned_to)
    WHERE is_current IS TRUE AND assigned_to IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_opportunity_assignments_queued
    ON public.opportunity_assignments(assigned_at ASC)
    WHERE is_current IS TRUE AND status = 'queued';


-- 2. Opportunity collaborators
CREATE TABLE IF NOT EXISTS public.opportunity_collaborators (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id UUID NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    added_by UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    added_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW()),

    CONSTRAINT uq_opportunity_collaborators_project_user UNIQUE (project_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_opportunity_collaborators_user_id
    ON public.opportunity_collaborators(user_id);


-- 3. Immutable assignment & ownership history
CREATE TABLE IF NOT EXISTS public.assignment_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    assignment_id UUID NULL REFERENCES public.opportunity_assignments(id) ON DELETE SET NULL,
    project_id UUID NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    action TEXT NOT NULL CHECK (
        action IN (
            'manual_assigned',
            'auto_assigned',
            'queued',
            'reassigned',
            'collaborator_added',
            'collaborator_removed'
        )
    ),
    from_user_id UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    to_user_id UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    actor_user_id UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    details TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW())
);

CREATE INDEX IF NOT EXISTS idx_assignment_history_project_created
    ON public.assignment_history(project_id, created_at DESC);


-- 4. Round-robin cursor persistence
CREATE TABLE IF NOT EXISTS public.assignment_round_robin_state (
    cursor_key TEXT PRIMARY KEY DEFAULT 'default',
    last_assigned_user_id UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW())
);


-- 5. Row-Level Security (service-role managed, matching Migration 05)
ALTER TABLE public.opportunity_assignments ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.opportunity_collaborators ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.assignment_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.assignment_round_robin_state ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.opportunity_assignments FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.opportunity_collaborators FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.assignment_history FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.assignment_round_robin_state FROM PUBLIC, anon, authenticated;

GRANT ALL ON TABLE public.opportunity_assignments TO service_role;
GRANT ALL ON TABLE public.opportunity_collaborators TO service_role;
GRANT ALL ON TABLE public.assignment_history TO service_role;
GRANT ALL ON TABLE public.assignment_round_robin_state TO service_role;


-- ============================================================
-- SECTION 2: DRAFT Outreach & Communication Tables (Prompt 3)
-- ============================================================
-- FOREIGN-KEY DEPENDENCIES (Outreach & Communication):
-- - contacts.project_id -> public.projects(id) ON DELETE CASCADE
-- - automation_settings.updated_by -> public.users(id) ON DELETE SET NULL
-- - opportunity_automation_overrides.project_id -> public.projects(id) ON DELETE CASCADE
-- - opportunity_automation_overrides.updated_by -> public.users(id) ON DELETE SET NULL
-- - message_templates.created_by -> public.users(id) ON DELETE SET NULL
-- - conversations.project_id -> public.projects(id) ON DELETE CASCADE
-- - conversations.contact_id -> public.contacts(id) ON DELETE CASCADE
-- - conversations.owner_user_id -> public.users(id) ON DELETE SET NULL
-- - messages.conversation_id -> public.conversations(id) ON DELETE CASCADE
-- - messages.project_id -> public.projects(id) ON DELETE CASCADE
-- - messages.contact_id -> public.contacts(id) ON DELETE CASCADE
-- - messages.template_id -> public.message_templates(id) ON DELETE SET NULL
-- - messages.sender_user_id -> public.users(id) ON DELETE SET NULL
-- ============================================================

-- 6. Opportunity contacts
CREATE TABLE IF NOT EXISTS public.contacts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id UUID NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    email TEXT NULL,
    platform_handle TEXT NULL,
    platform_key TEXT NULL,
    source_name TEXT NULL,
    is_verified BOOLEAN NOT NULL DEFAULT FALSE,
    opted_out BOOLEAN NOT NULL DEFAULT FALSE,
    opted_out_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW()),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW())
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_contacts_project_email
    ON public.contacts(project_id, LOWER(email))
    WHERE email IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_contacts_project_platform_handle
    ON public.contacts(project_id, COALESCE(LOWER(platform_key), ''), LOWER(platform_handle))
    WHERE platform_handle IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_contacts_project_id
    ON public.contacts(project_id);


-- 7. Global automation settings (safe manual default)
CREATE TABLE IF NOT EXISTS public.automation_settings (
    settings_key TEXT PRIMARY KEY DEFAULT 'default',
    communication_mode TEXT NOT NULL DEFAULT 'manual'
        CHECK (communication_mode IN ('automatic', 'manual')),
    automatic_sending_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    global_paused BOOLEAN NOT NULL DEFAULT FALSE,
    permitted_channels TEXT[] NOT NULL DEFAULT ARRAY['manual', 'email', 'platform'],
    daily_sending_limit INTEGER NOT NULL DEFAULT 20 CHECK (daily_sending_limit >= 0),
    updated_by UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW())
);


-- 8. Per-opportunity automation overrides
CREATE TABLE IF NOT EXISTS public.opportunity_automation_overrides (
    project_id UUID PRIMARY KEY REFERENCES public.projects(id) ON DELETE CASCADE,
    is_paused BOOLEAN NOT NULL DEFAULT FALSE,
    mode_override TEXT NULL CHECK (mode_override IS NULL OR mode_override IN ('automatic', 'manual')),
    permitted_channels_override TEXT[] NULL,
    reason TEXT NULL,
    updated_by UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW())
);


-- 9. Configurable message templates with version snapshots
CREATE TABLE IF NOT EXISTS public.message_templates (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT UNIQUE NOT NULL,
    template_type TEXT NOT NULL CHECK (
        template_type IN ('introduction', 'proposal_cover', 'follow_up', 'interested_response')
    ),
    channel TEXT NULL CHECK (channel IS NULL OR channel IN ('platform', 'email', 'manual')),
    subject_template TEXT NULL,
    body_template TEXT NOT NULL,
    placeholders TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    version_history JSONB NOT NULL DEFAULT '[]'::JSONB,
    requires_approved_knowledge BOOLEAN NOT NULL DEFAULT TRUE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_by UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW()),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW())
);


-- 10. Client conversations linked to assigned owner
CREATE TABLE IF NOT EXISTS public.conversations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id UUID NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    contact_id UUID NOT NULL REFERENCES public.contacts(id) ON DELETE CASCADE,
    owner_user_id UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    channel TEXT NOT NULL CHECK (channel IN ('platform', 'email', 'manual')),
    status TEXT NOT NULL DEFAULT 'open' CHECK (
        status IN ('open', 'awaiting_reply', 'replied', 'declined', 'opted_out', 'closed')
    ),
    initial_outreach_sent BOOLEAN NOT NULL DEFAULT FALSE,
    last_outbound_at TIMESTAMPTZ NULL,
    last_inbound_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW()),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW()),

    CONSTRAINT uq_conversations_project_contact UNIQUE (project_id, contact_id)
);

CREATE INDEX IF NOT EXISTS idx_conversations_owner_user_id
    ON public.conversations(owner_user_id);


-- 11. External client messages (strictly separate from internal notifications)
CREATE TABLE IF NOT EXISTS public.messages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID NOT NULL REFERENCES public.conversations(id) ON DELETE CASCADE,
    project_id UUID NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    contact_id UUID NOT NULL REFERENCES public.contacts(id) ON DELETE CASCADE,
    direction TEXT NOT NULL CHECK (direction IN ('outbound', 'inbound')),
    message_kind TEXT NOT NULL CHECK (
        message_kind IN (
            'introduction',
            'proposal_cover',
            'follow_up',
            'interested_response',
            'manual_log',
            'client_reply'
        )
    ),
    channel TEXT NOT NULL CHECK (channel IN ('platform', 'email', 'manual')),
    audience TEXT NOT NULL DEFAULT 'external_client' CHECK (audience = 'external_client'),
    template_id UUID NULL REFERENCES public.message_templates(id) ON DELETE SET NULL,
    template_version INTEGER NULL,
    subject TEXT NULL,
    body TEXT NOT NULL,
    sender_user_id UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    delivery_status TEXT NOT NULL CHECK (
        delivery_status IN (
            'draft',
            'dry_run_sent',
            'sent',
            'delivered',
            'failed',
            'manual_pending',
            'manual_sent',
            'received'
        )
    ),
    idempotency_key TEXT NULL,
    external_message_id TEXT NULL,
    knowledge_entry_ids TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    requires_manual_action BOOLEAN NOT NULL DEFAULT FALSE,
    manual_action_reason TEXT NULL,
    error_detail TEXT NULL,
    sent_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW())
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_messages_project_idempotency_key
    ON public.messages(project_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_messages_conversation_created
    ON public.messages(conversation_id, created_at ASC);


-- 12. Follow-up configuration and scheduled actions (Prompt 4)
CREATE TABLE IF NOT EXISTS public.follow_up_configs (
    project_id UUID PRIMARY KEY REFERENCES public.projects(id) ON DELETE CASCADE,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    mode TEXT NOT NULL DEFAULT 'manual'
        CHECK (mode IN ('automatic', 'manual')),
    interval_hours INTEGER[] NOT NULL DEFAULT ARRAY[72, 120, 168],
    max_retries INTEGER NOT NULL DEFAULT 3 CHECK (max_retries >= 0),
    updated_by UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW())
);

CREATE TABLE IF NOT EXISTS public.follow_ups (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id UUID NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    contact_id UUID NOT NULL REFERENCES public.contacts(id) ON DELETE CASCADE,
    conversation_id UUID NULL REFERENCES public.conversations(id) ON DELETE SET NULL,
    stage INTEGER NOT NULL DEFAULT 1 CHECK (stage >= 1),
    mode TEXT NOT NULL CHECK (mode IN ('automatic', 'manual')),
    status TEXT NOT NULL CHECK (
        status IN ('pending', 'due', 'sent', 'skipped', 'cancelled', 'failed')
    ),
    due_at TIMESTAMPTZ NOT NULL,
    channel TEXT NOT NULL DEFAULT 'email'
        CHECK (channel IN ('platform', 'email', 'manual')),
    template_id UUID NULL REFERENCES public.message_templates(id) ON DELETE SET NULL,
    subject TEXT NULL,
    body TEXT NULL,
    context JSONB NOT NULL DEFAULT '{}'::JSONB,
    idempotency_key TEXT NULL,
    approved_by UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    approved_at TIMESTAMPTZ NULL,
    execution_started_at TIMESTAMPTZ NULL,
    sent_at TIMESTAMPTZ NULL,
    cancelled_at TIMESTAMPTZ NULL,
    retry_count INTEGER NOT NULL DEFAULT 0 CHECK (retry_count >= 0),
    max_retries INTEGER NOT NULL DEFAULT 3 CHECK (max_retries >= 0),
    last_error TEXT NULL,
    external_message_id TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW()),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW())
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_follow_ups_idempotency
    ON public.follow_ups(project_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_follow_ups_active_stage
    ON public.follow_ups(project_id, contact_id, stage)
    WHERE status IN ('pending', 'due');

CREATE INDEX IF NOT EXISTS idx_follow_ups_due
    ON public.follow_ups(due_at ASC)
    WHERE status IN ('pending', 'due', 'failed');

CREATE TABLE IF NOT EXISTS public.follow_up_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    follow_up_id UUID NOT NULL REFERENCES public.follow_ups(id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    actor_user_id UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    details TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW())
);

-- 13. Internal reminders are separate from external client messages
CREATE TABLE IF NOT EXISTS public.internal_reminders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    reminder_type TEXT NOT NULL CHECK (
        reminder_type IN (
            'due_follow_up', 'overdue_follow_up', 'client_reply',
            'failed_delivery', 'pending_manual_approval', 'opportunity_attention'
        )
    ),
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    project_id UUID NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    contact_id UUID NULL REFERENCES public.contacts(id) ON DELETE CASCADE,
    follow_up_id UUID NULL REFERENCES public.follow_ups(id) ON DELETE CASCADE,
    escalation_id UUID NULL,
    responsible_user_id UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    is_read BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW())
);

-- 14. Escalation workflow
CREATE TABLE IF NOT EXISTS public.escalations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    reason TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('low', 'medium', 'high', 'critical')),
    responsible_user_id UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    project_id UUID NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    contact_id UUID NULL REFERENCES public.contacts(id) ON DELETE CASCADE,
    follow_up_id UUID NULL REFERENCES public.follow_ups(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('active', 'acknowledged', 'resolved')),
    details TEXT NULL,
    acknowledged_by UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    acknowledged_at TIMESTAMPTZ NULL,
    resolved_by UUID NULL REFERENCES public.users(id) ON DELETE SET NULL,
    resolved_at TIMESTAMPTZ NULL,
    resolution TEXT NULL,
    history JSONB NOT NULL DEFAULT '[]'::JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW()),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW())
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_escalations_active_issue
    ON public.escalations(reason, COALESCE(project_id::TEXT, ''),
                           COALESCE(follow_up_id::TEXT, ''))
    WHERE status IN ('active', 'acknowledged');


ALTER TABLE public.contacts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.automation_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.opportunity_automation_overrides ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.message_templates ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.messages ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.contacts FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.automation_settings FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.opportunity_automation_overrides FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.message_templates FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.conversations FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.messages FROM PUBLIC, anon, authenticated;

GRANT ALL ON TABLE public.contacts TO service_role;
GRANT ALL ON TABLE public.automation_settings TO service_role;
GRANT ALL ON TABLE public.opportunity_automation_overrides TO service_role;
GRANT ALL ON TABLE public.message_templates TO service_role;
GRANT ALL ON TABLE public.conversations TO service_role;
GRANT ALL ON TABLE public.messages TO service_role;

ALTER TABLE public.follow_up_configs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.follow_ups ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.follow_up_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.internal_reminders ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.escalations ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.follow_up_configs FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.follow_ups FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.follow_up_history FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.internal_reminders FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.escalations FROM PUBLIC, anon, authenticated;

GRANT ALL ON TABLE public.follow_up_configs TO service_role;
GRANT ALL ON TABLE public.follow_ups TO service_role;
GRANT ALL ON TABLE public.follow_up_history TO service_role;
GRANT ALL ON TABLE public.internal_reminders TO service_role;
GRANT ALL ON TABLE public.escalations TO service_role;


-- ============================================================
-- Reversible Rollback (Run only if reverting this draft migration)
-- ============================================================
-- DROP TABLE IF EXISTS public.escalations;
-- DROP TABLE IF EXISTS public.internal_reminders;
-- DROP TABLE IF EXISTS public.follow_up_history;
-- DROP TABLE IF EXISTS public.follow_ups;
-- DROP TABLE IF EXISTS public.follow_up_configs;
-- DROP TABLE IF EXISTS public.messages;
-- DROP TABLE IF EXISTS public.conversations;
-- DROP TABLE IF EXISTS public.message_templates;
-- DROP TABLE IF EXISTS public.opportunity_automation_overrides;
-- DROP TABLE IF EXISTS public.automation_settings;
-- DROP TABLE IF EXISTS public.contacts;
-- DROP TABLE IF EXISTS public.assignment_round_robin_state;
-- DROP TABLE IF EXISTS public.assignment_history;
-- DROP TABLE IF EXISTS public.opportunity_collaborators;
-- DROP TABLE IF EXISTS public.opportunity_assignments;
