"""
Configurable Message Template Service (Member 4 — Prompt 3).

Supports template creation, versioning, strict placeholder validation,
and preview/rendering grounded exclusively in approved company knowledge.
"""

from datetime import datetime, timezone
import re
from typing import Dict, List, Optional, Tuple
import uuid

from .contracts import (
    KnowledgeProvider,
    QualifiedOpportunityProvider,
    TeamProvider,
    association_id_from_legacy_project_field,
)
from .models import (
    ALLOWED_TEMPLATE_PLACEHOLDERS,
    MessageTemplateCreate,
    MessageTemplateRecord,
    MessageTemplateUpdate,
    TemplatePreviewRequest,
    TemplatePreviewResponse,
    TemplateType,
    TemplateVersionRecord,
)
from .repository import (
    CommunicationRepositoryProtocol,
    RepositoryInvariantError,
)
from .legacy_runtime import require_synthetic_test_runtime
from .context import TrustedBusinessContext
from .authorization import BusinessAuthorizationError, require_mutation_role, require_service_binding, trusted_actor


_PLACEHOLDER_TOKEN_RE = re.compile(r"\{([^{}]+)\}")
_VALID_PLACEHOLDER_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")


class TemplateError(Exception):
    """Base error for template operations."""


class TemplateNotFoundError(TemplateError):
    """Raised when a template ID does not exist."""


class DuplicateTemplateError(TemplateError):
    """Raised when a template name conflicts with an existing template."""


class InvalidTemplatePlaceholderError(TemplateError):
    """Raised when a template contains malformed or unsupported placeholders."""


class MissingTemplatePlaceholderError(TemplateError):
    """Raised when required placeholder values are missing during rendering."""


class MissingApprovedKnowledgeError(TemplateError):
    """Raised when approved company knowledge is required but unavailable."""


def extract_and_validate_placeholders(
    *template_texts: Optional[str],
) -> List[str]:
    """
    Extract placeholder names from one or more template strings and reject
    malformed braces or unsupported placeholder identifiers.
    """
    discovered: List[str] = []
    seen = set()

    for text in template_texts:
        if not text:
            continue

        for match in _PLACEHOLDER_TOKEN_RE.finditer(text):
            raw_name = match.group(1)
            if not _VALID_PLACEHOLDER_NAME_RE.match(raw_name):
                raise InvalidTemplatePlaceholderError(
                    f"Malformed placeholder '{{{raw_name}}}'. Only simple "
                    "alphanumeric/underscore placeholder names are allowed."
                )
            if raw_name not in ALLOWED_TEMPLATE_PLACEHOLDERS:
                allowed_list = ", ".join(sorted(ALLOWED_TEMPLATE_PLACEHOLDERS))
                raise InvalidTemplatePlaceholderError(
                    f"Unsupported placeholder '{{{raw_name}}}'. "
                    f"Supported placeholders: {allowed_list}."
                )
            if raw_name not in seen:
                seen.add(raw_name)
                discovered.append(raw_name)

        # Ensure no stray unclosed '{' or '}' remain outside valid tokens.
        stripped = _PLACEHOLDER_TOKEN_RE.sub("", text)
        if "{" in stripped or "}" in stripped:
            raise InvalidTemplatePlaceholderError(
                "Template contains unmatched '{' or '}' brace characters."
            )

    return discovered


def _render_safe(text: str, values: Dict[str, str]) -> str:
    """Substitute validated `{name}` placeholders without invoking str.format."""

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        return values[key]

    return _PLACEHOLDER_TOKEN_RE.sub(_replace, text)


class TemplateService:
    """Manages configurable communication templates and safe rendering."""

    def __init__(
        self,
        repository: CommunicationRepositoryProtocol,
        knowledge_provider: KnowledgeProvider,
        opportunity_provider: Optional[QualifiedOpportunityProvider] = None,
        team_provider: Optional[TeamProvider] = None,
        *,
        context: Optional[TrustedBusinessContext] = None,
    ) -> None:
        if context is None:
            require_synthetic_test_runtime()
        else:
            require_service_binding(context, repository, knowledge_provider, opportunity_provider, team_provider)
            if getattr(knowledge_provider, "context", None) != context:
                raise BusinessAuthorizationError("Knowledge provider must use the trusted context.")
            if opportunity_provider is not None and getattr(opportunity_provider, "context", None) != context:
                raise BusinessAuthorizationError("Opportunity provider must use the trusted context.")
        self.context = context
        self.repository = repository
        self.knowledge_provider = knowledge_provider
        self.opportunity_provider = opportunity_provider
        self.team_provider = team_provider

    @property
    def bound_organization_id(self) -> Optional[str]:
        return self.context.organization_id if self.context is not None else None

    def create_template(
        self,
        payload: MessageTemplateCreate,
        *,
        actor_user_id: Optional[str] = None,
    ) -> MessageTemplateRecord:
        actor_user_id = trusted_actor(self.context, actor_user_id)
        if self.context is not None and self.context.role != "admin":
            raise BusinessAuthorizationError("Template management requires organization Admin authority.")
        if self.context is not None:
            require_mutation_role(self.context)
        placeholders = extract_and_validate_placeholders(
            payload.subject_template, payload.body_template
        )
        now = datetime.now(timezone.utc)
        initial_version = TemplateVersionRecord(
            version_number=1,
            subject_template=payload.subject_template,
            body_template=payload.body_template,
            placeholders=placeholders,
            updated_by=actor_user_id,
            updated_at=now,
            change_note="Initial version",
        )
        record = MessageTemplateRecord(
            id=str(uuid.uuid4()),
            name=payload.name.strip(),
            template_type=payload.template_type,
            channel=payload.channel,
            subject_template=payload.subject_template,
            body_template=payload.body_template,
            placeholders=placeholders,
            version=1,
            version_history=[initial_version],
            requires_approved_knowledge=payload.requires_approved_knowledge,
            is_active=payload.is_active,
            created_by=actor_user_id,
            created_at=now,
            updated_at=now,
        )
        try:
            return self.repository.create_template(record)
        except RepositoryInvariantError as exc:
            raise DuplicateTemplateError(str(exc)) from exc

    def list_templates(
        self,
        *,
        template_type: Optional[TemplateType] = None,
        active_only: bool = False,
    ) -> List[MessageTemplateRecord]:
        if self.context is not None and self.context.role not in {"admin", "employee", "team_manager", "viewer"}:
            raise BusinessAuthorizationError("A verified organization role is required.")
        rows = self.repository.list_templates(
            template_type=template_type, active_only=active_only
        )
        return [row for row in rows if row.is_active or self.context.role == "admin"] if self.context is not None else rows

    def get_template(self, template_id: str) -> MessageTemplateRecord:
        if self.context is not None and self.context.role not in {"admin", "employee", "team_manager", "viewer"}:
            raise BusinessAuthorizationError("A verified organization role is required.")
        tpl = self.repository.get_template(template_id)
        if tpl is None or (self.context is not None and self.context.role != "admin" and not tpl.is_active):
            raise TemplateNotFoundError(f"Template '{template_id}' was not found.")
        return tpl

    def update_template(
        self,
        template_id: str,
        payload: MessageTemplateUpdate,
        *,
        actor_user_id: Optional[str] = None,
    ) -> MessageTemplateRecord:
        actor_user_id = trusted_actor(self.context, actor_user_id)
        if self.context is not None and self.context.role != "admin":
            raise BusinessAuthorizationError("Template management requires organization Admin authority.")
        if self.context is not None:
            require_mutation_role(self.context)
        existing = self.get_template(template_id)
        new_name = (
            payload.name.strip() if payload.name is not None else existing.name
        )
        new_type = (
            payload.template_type
            if payload.template_type is not None
            else existing.template_type
        )
        new_channel = (
            payload.channel
            if "channel" in payload.model_fields_set
            else existing.channel
        )
        new_subject = (
            payload.subject_template
            if "subject_template" in payload.model_fields_set
            else existing.subject_template
        )
        new_body = (
            payload.body_template
            if payload.body_template is not None
            else existing.body_template
        )
        new_req_kb = (
            payload.requires_approved_knowledge
            if payload.requires_approved_knowledge is not None
            else existing.requires_approved_knowledge
        )
        new_active = (
            payload.is_active
            if payload.is_active is not None
            else existing.is_active
        )

        placeholders = extract_and_validate_placeholders(new_subject, new_body)
        now = datetime.now(timezone.utc)
        next_version = existing.version + 1
        version_snapshot = TemplateVersionRecord(
            version_number=next_version,
            subject_template=new_subject,
            body_template=new_body,
            placeholders=placeholders,
            updated_by=actor_user_id,
            updated_at=now,
            change_note=payload.change_note or f"Updated to version {next_version}",
        )

        updated = existing.model_copy(
            update={
                "name": new_name,
                "template_type": new_type,
                "channel": new_channel,
                "subject_template": new_subject,
                "body_template": new_body,
                "placeholders": placeholders,
                "version": next_version,
                "version_history": [*existing.version_history, version_snapshot],
                "requires_approved_knowledge": new_req_kb,
                "is_active": new_active,
                "updated_at": now,
            }
        )
        try:
            return self.repository.update_template(updated)
        except RepositoryInvariantError as exc:
            raise DuplicateTemplateError(str(exc)) from exc

    def render_template(
        self,
        template_id: str,
        *,
        context: Optional[Dict[str, str]] = None,
        project_id: Optional[str] = None,
        contact_id: Optional[str] = None,
        owner_name: Optional[str] = None,
    ) -> Tuple[MessageTemplateRecord, Optional[str], str, List[str]]:
        """
        Validate placeholders and render `(template, subject, body, knowledge_ids)`
        using approved knowledge and supplied context.
        """
        template = self.get_template(template_id)
        if self.context is not None and not template.is_active:
            raise TemplateNotFoundError(f"Template '{template_id}' is not active.")
        if self.context is not None and contact_id and not project_id:
            raise BusinessAuthorizationError("A verified opportunity is required for contact-specific rendering.")
        if self.context is not None and project_id:
            opportunity = self.opportunity_provider.get_opportunity(
                association_id_from_legacy_project_field(project_id)
            ) if self.opportunity_provider is not None else None
            if opportunity is None or not opportunity.can_be_assigned:
                raise BusinessAuthorizationError("Template opportunity is unavailable in the active organization.")
        required_placeholders = extract_and_validate_placeholders(
            template.subject_template, template.body_template
        )

        merged: Dict[str, str] = {}

        if project_id and self.opportunity_provider is not None:
            opp = self.opportunity_provider.get_opportunity(
                association_id_from_legacy_project_field(project_id)
            )
            if opp is not None:
                merged["project_title"] = opp.title
                if opp.client_name:
                    merged["client_name"] = opp.client_name
                if opp.source_name:
                    merged["platform_name"] = opp.source_name

        if contact_id:
            contact = self.repository.get_contact(contact_id)
            if self.context is not None and (contact is None or (project_id and contact.project_id != project_id)):
                raise TemplateNotFoundError("Contact is unavailable for the requested template opportunity.")
            if contact is not None:
                merged["client_name"] = contact.name
                if contact.source_name:
                    merged["platform_name"] = contact.source_name

        if owner_name:
            merged["owner_name"] = owner_name

        if context and self.context is None:
            for key, value in context.items():
                if value is not None and str(value).strip():
                    merged[key] = str(value).strip()

        knowledge_ids: List[str] = []
        if template.requires_approved_knowledge or (
            self.context is not None and set(required_placeholders) & {"company_name", "service_description"}
        ):
            approved_entries = self.knowledge_provider.list_approved_knowledge()
            if not approved_entries:
                raise MissingApprovedKnowledgeError(
                    "Approved and active company knowledge is required before "
                    "rendering this template."
                )
            knowledge_ids = [entry.id for entry in approved_entries]
            kb_context = self.knowledge_provider.get_company_profile_context()
            # Verified company knowledge always takes precedence for company claims.
            for kb_key in ("company_name", "service_description"):
                if kb_key in kb_context and str(kb_context[kb_key]).strip():
                    merged[kb_key] = str(kb_context[kb_key]).strip()

        missing = [
            key
            for key in required_placeholders
            if not merged.get(key) or not str(merged.get(key)).strip()
        ]
        if missing:
            raise MissingTemplatePlaceholderError(
                f"Missing required template placeholder values: {', '.join(missing)}."
            )

        rendered_subject = (
            _render_safe(template.subject_template, merged)
            if template.subject_template is not None
            else None
        )
        rendered_body = _render_safe(template.body_template, merged)
        return template, rendered_subject, rendered_body, knowledge_ids

    def preview_template(
        self, template_id: str, payload: TemplatePreviewRequest
    ) -> TemplatePreviewResponse:
        template, subject, body, kb_ids = self.render_template(
            template_id,
            context=payload.context,
            project_id=payload.project_id,
            contact_id=payload.contact_id,
        )
        return TemplatePreviewResponse(
            template_id=template.id,
            version=template.version,
            rendered_subject=subject,
            rendered_body=body,
            placeholders_used=template.placeholders,
            knowledge_entry_ids=kb_ids,
        )
