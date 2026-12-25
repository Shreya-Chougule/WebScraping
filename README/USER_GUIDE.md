# ScrapeScout User Guide

This guide describes the current authenticated application workflows. The configured review URL is [scrapescout.vercel.app](https://scrapescout.vercel.app); the latest local changes in this worktree have not been deployed, so check the displayed feature status before relying on a capability.

## Before you begin

- Sign in with the account associated with the correct organization. Every project, contact, conversation, employee, workflow and business record is organization-scoped.
- Ask an organization Admin to set up the team, qualification rules and communication policy. Your role controls which actions are available.
- A qualified opportunity must have an authorized employee assignment before outreach can be prepared.
- Confirm a client contact's source and email legitimacy. Creating a contact does not verify it; scraped text is not proof of permission to contact.
- Preparing an email draft does not send it. Real email delivery additionally requires an approved sender domain, configured backend provider, database support, organizational policy, server gate and an Admin's explicit send confirmation.
- Automation and scheduling controls can be visible while the server worker or organization policy is disabled. An unavailable status is not a completed operation.

## Complete business workflow

### 1. Team management and invitations — Settings → Team (`/settings/team`)

**Purpose:** Maintain organization teams and invite members.

**Prerequisites:** Admin authorization for organization membership changes. Team Manager invitations also require an assigned team and their separate feature gate. Multi-Admin operations depend on reviewed database support.

**Steps:** Open Team, create or select a team, choose Invite, enter the invitee's exact account email and role, and select a team for a Team Manager. If delivery is unavailable, use the one-time invitation link shown to the initiating Admin and share it through an approved channel. The invited user signs in with the same email to accept. Revoke an unused invitation from its row.

**Result and next step:** Review the member's active role and team membership. A provider status of accepted means the provider accepted the request, not that the inbox received it. If the invite is expired, create a new one rather than reusing an old link.

### 2. Workforce setup — Settings → Team

**Purpose:** Record employee availability, capacity and (when the reviewed skills capability is enabled) verified skills.

**Steps:** An Admin opens the workforce section, selects an active Employee, sets availability and capacity, and saves. Add only skills supported by the employee's verified profile. A Team Manager can update only employees in the manager's authorized team scope.

**Result and next step:** Assignment recommendations use recorded availability, workload, capacity and skill evidence. Missing skill data remains unknown. A missing workforce record or disabled skill-profile gate can prevent recommendations or automatic assignment.

### 3. Discover projects — Projects → Discovery (`/projects`)

**Purpose:** Retrieve permitted listings through the configured platform/provider integration.

**Steps:** Choose a source and any supported search, page, budget, currency or technology limits, then start a run only if the UI reports the source enabled. Review the run summary and open All Projects or Private Discovery Intake for records. Refresh the page after a successful run.

**Result and next step:** Counts distinguish examined, extracted, duplicate, persisted and failed records. A provider denial, timeout, quota limit or disabled source must be treated as a failed/partial run. Do not repeatedly retry a refused request. Private intake remains private until the authorized review/link workflow promotes it.

### 4. Review private intake — Projects → Private Discovery Intake (`/projects/intake`)

**Purpose:** Inspect organization-private discoveries before canonical linking.

**Steps:** Select a record, inspect its title, requirements, technologies, budget/currency, deadline and original listing link where present. Keep absent fields unknown. Use the explicit review/link controls only when the canonical target is confirmed.

**Result and next step:** Linking must use the authorized persistence workflow and preserve source attribution. Relevance is separate from eligibility and commercial qualification. Do not treat an intake row as a shared canonical or assignable opportunity until the UI confirms the required transition.

### 5. Qualification — Projects → Qualified Leads (`/projects/qualified`)

**Purpose:** Review saved eligibility and commercial evaluations.

**Steps:** Open an opportunity to see its eligibility result, score, priority and evidence. Resolve missing evidence through the authorized Admin review flow; do not infer budgets, client history, deadlines or capabilities. Check evaluation history after a review.

**Result and next step:** Only records with saved approved qualification are eligible for assignment. Pending or rejected records stay outside automatic assignment and outreach. If criteria/configuration are unavailable, ask an Admin to review configuration rather than treating an unknown result as zero or approved.

### 6. Assignments — Projects → Assignments (`/projects/assignments`)

**Purpose:** Recommend and assign one responsible employee, with optional collaborators.

**Steps:** Filter to approved, unassigned opportunities. Review recommendations and their evidence, then assign an eligible employee or use the authorized automatic policy. Reassignment and collaboration changes must use the visible audited controls.

**Result and next step:** The record should show one responsible owner, collaborators, assignment state and history. If no employee has verified availability/capacity or the workforce service is unavailable, do not force an assignment; update the workforce profile or ask an Admin.

### 7. Communications and outreach — Projects → Outreach and Communication (`/projects/communications`)

**Purpose:** Maintain contacts, templates, drafts and communication history.

**Steps:** Select an approved opportunity and authorized contact. Confirm email verification and opt-out state. Select an active introduction template and preview it, or write a subject and draft body. Review recipient and content, then choose **Save email draft for review**.

**Result and next step:** The saved record should show `manual_pending` and no sent timestamp. The page's delivery status explains the actual server capability. If it reports ready, an Admin can choose **Send reviewed email** and confirm the external recipient. The backend rechecks organization scope, draft, contact verification, opt-out, channel, pause, provider and idempotency. `sent` means provider accepted; it does not confirm inbox delivery. Provider errors are sanitized and the history should be checked before retry.

### 8. Follow-ups and escalations — Projects → Follow-ups and Escalations (`/projects/follow-ups`)

**Purpose:** Track reminders, manual follow-ups and internal escalations.

**Prerequisites:** A confirmed outbound communication is needed before a client follow-up can be scheduled. Draft-only records do not qualify.

**Steps:** Select the opportunity and contact, enter the follow-up note and due time, and create a manual follow-up. Inspect its approval/status row. For an escalation, choose a reason/severity, provide factual details and route it through the available internal workflow. A recorded client reply, rejection, opt-out or closed conversation may stop follow-ups.

**Result and next step:** The internal follow-up/reminder is persisted, but it is not evidence of an email being delivered. Worker execution and external follow-up dispatch remain separately gated.

### 9. Deal pipeline — Projects → Deal Pipeline (`/projects/deals`)

**Purpose:** Track an opportunity after a legitimate business conversation.

**Steps:** Choose the opportunity and associated authorized contact, create a deal, record notes and next action, then use backend-defined stage controls. Use hold/resume and Won/Lost/reopen controls only with the required reason and authorization.

**Result and next step:** Stage and status are audited. A reply or proposal acceptance does not automatically close a deal. Prepare a proposal only for the correct existing deal.

### 10. Proposals, pricing and negotiation — Projects → Proposals and Negotiation (`/projects/proposals`)

**Purpose:** Draft and version proposals, record pricing review and negotiation history.

**Steps:** Select a deal, create a proposal with its correct currency and scope, then edit/version it. Use pricing line items and request an authorized review. Record client negotiation/counteroffers only from verified communications and use a separate authorized reviewer where required.

**Result and next step:** Internal approval/readiness does not mean sent to the client. Record external sharing only after an authorized delivery is confirmed. Pricing changes, contractual terms and final deal closure require human approval.

### Qualification review and contextual AI assistance (2026-12-25)

On **Qualified Leads**, an Admin with an enabled organization rubric can choose **Evaluate pending** to run the currently loaded pending set one opportunity at a time through the existing persisted evaluation API. The page reports confirmed saved outcomes and leaves insufficient-evidence opportunities pending. If an API response is uncertain, retrying from the same open page reuses its per-opportunity idempotency key. The operation does not change criteria or approve records by itself. Use **History** and **Details** to inspect the saved result.

Record-level **Ask AI** actions on Qualified Leads and Assignments, plus **Continue with AI** on supported business screens, open the existing assistant with a prefilled prompt. Review the prompt and send it to request an operation. Opening the assistant does not execute anything; the normal authenticated action policy and any approval requirement still apply.

The integration frontend defaults to `http://127.0.0.1:3012`; it calls the backend at `http://127.0.0.1:8000` unless the app-specific API origin is explicitly configured. Restart Uvicorn after a backend code change. In particular, after the 2026-12-25 communication route correction, the already-running backend continued returning 503 until restarted.

### 11. AI Assistant — AI Assistant (`/assistant`) or floating Ask AI

**Purpose:** Ask questions against the capabilities available to the authenticated role and organization, and request supported registered operations.

**Examples:** “Show approved opportunities”; “Recommend an employee for [opportunity]”; “Prepare an introductory email draft for [opportunity]”; “Show overdue follow-ups”; “Summarize the current deal pipeline.”

**Steps:** Name the opportunity or conversation if there may be ambiguity. Review the proposed operation, its confirmation/approval needs, and the returned saved result. For outreach, ask for a draft and inspect it in Communications. Do not treat a plan, preview or unavailable response as execution.

**Result and next step:** Application data is fetched through authorized local services. Gemini prompt-only policy remains separate; retrieved private records and Knowledge Base content must not be forwarded unless separately approved. If an action is unavailable, use the corresponding module's authorized manual workflow.

### 12. Automation and scheduling — Settings → Automation / Scheduler

**Purpose:** Configure bounded jobs and inspect runs when the persistent worker is available.

**Steps:** Check the worker health, organization policy, schedule timezone, source/provider budget and global pause status first. Create a one-time or recurring workflow only when those controls are enabled; use pause, resume or cancel controls and verify the persisted history.

**Result and next step:** A browser being open is not required for an actual server worker, but the backend/worker must remain running and the hosting plan must support persistent background execution. A visible schedule or successful form response alone does not prove a job executed. Current sample/Blueprint worker flags remain off.

### 13. Notifications — Notifications (`/notifications`)

**Purpose:** Review organization events, filter/search and manage read state.

**Steps:** Open a notification to navigate to its linked record, mark individual items read, or mark all read. Change internal email preference only if the control is available and you agree to receive it.

**Result and next step:** In-app notifications are separate from optional transactional email. Email goes only to authorized same-organization recipients with their persisted preference and configured gates. An email delivery failure does not erase the in-app record.

### 14. Exports — Exports (`/exports`)

**Purpose:** Export records exposed to the current user's authorized scope.

**Steps:** Select the supported dataset and filters, review the export scope, and download the file. Treat downloaded client and business information as confidential.

**Result and next step:** If a requested format or dataset is not exposed, use the supported export controls or ask an Admin; do not copy unrestricted database output.

## Examination demonstration scenario

Use only synthetic, authorized data. Create a sample website/app opportunity, add truthful requirements and budget evidence, complete eligibility and commercial review, configure an employee's verified skills/capacity, and assign the approved opportunity. Add a synthetic contact address under your test policy; leave it unverified unless the test owner can verify it. Create and preview an introduction template, save a draft, and show that no message was sent. If no explicitly approved test recipient/provider is configured, stop at the draft. Then record a simulated reply, show follow-up stop behavior, create a deal, version a proposal, request pricing approval with a separate authorized reviewer, and record a synthetic counteroffer/decision. Show the audit/history, notification and relevant report at each step. Do not use a real client address or make a commercial commitment during the demonstration.

## Troubleshooting and release boundary

- **Invitation email unavailable:** use the single-use manual-copy link while delivery gates or migration support remain disabled. The invitee must use the exact invited email.
- **No contact appears:** confirm opportunity selection and role/assignment scope; do not add a scraped address as verified.
- **Cannot send a draft:** check Admin role, verified email, opt-out status, communication pause, allowed channel, actual provider configuration and server gate. Keep it as a manual draft when any prerequisite is missing.
- **Follow-up blocked:** confirm a provider-confirmed or explicitly recorded manual outbound communication and inspect reply/opt-out/closed-deal stop conditions.
- **Assignment unavailable:** review qualification approval and employee availability, workload, capacity, skills and team authorization.
- **Automation unavailable:** ask an Admin to review worker health and feature gates. Do not retry a provider call indefinitely.
- **Deployment:** this change has not been deployed and no hosted migration has been run. Review the local diff, migration 37 and its rehearsal evidence, take a verified application backup, obtain separate database approval, then configure Render/Vercel and verify with a test recipient approved by the owner. Keep all provider/service-role keys on the backend.


### Email notification preference

The Notifications page loads and saves your own email preference. The setting does not authorize email delivery by itself: organization policy, recipient opt-in and server-side provider gates still apply. If the preference service is unavailable, refresh and ask an Admin to check service readiness; the message does not imply a missing migration. Provider acceptance is not confirmation that an email reached an inbox.
