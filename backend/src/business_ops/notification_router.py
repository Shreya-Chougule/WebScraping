"""Authenticated API for recipient-scoped persistent notifications."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, StrictBool

from .context import TrustedBusinessContext
from .persistent_notifications import (
    ContextBoundSupabaseNotifications,
    NotificationPersistenceUnavailable,
)
from .router import get_trusted_business_context
from .supabase_factory import create_persistent_supabase_client


router = APIRouter(prefix="/notifications", tags=["notifications"])


class EmailPreferenceUpdate(BaseModel):
    enabled: StrictBool


def get_notification_repository(
    context: TrustedBusinessContext = Depends(get_trusted_business_context),
) -> ContextBoundSupabaseNotifications:
    try:
        return ContextBoundSupabaseNotifications(
            create_persistent_supabase_client(), context
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Persistent notifications are unavailable.",
        ) from exc


def _notification_response(row: dict) -> dict:
    payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    return {
        **payload,
        "id": row.get("id"),
        "category": row.get("category"),
        "type": payload.get("type") or row.get("category"),
        "resource_type": row.get("resource_type"),
        "resource_id": row.get("resource_id"),
        "created_at": row.get("created_at"),
        "user_id": row.get("recipient_user_id"),
        "read_at": row.get("read_at"),
        "is_read": bool(row.get("read_at")),
        "email_delivery_status": row.get("email_delivery_status", "not_requested"),
        "email_delivery_attempts": row.get("email_delivery_attempts", 0),
    }


@router.get("")
def list_notifications(
    unread_only: bool = False,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=10000),
    repository: ContextBoundSupabaseNotifications = Depends(get_notification_repository),
):
    try:
        rows = repository.list_for_current_user(
            limit=limit, offset=offset, unread_only=unread_only
        )
        return {
            "notifications": [_notification_response(row) for row in rows],
            "unread_count": repository.unread_count(),
            "total": repository.total_count(unread_only=unread_only),
        }
    except (NotificationPersistenceUnavailable, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Persistent notifications are unavailable.",
        ) from exc


@router.patch("/{event_id}/read")
def mark_notification_read(
    event_id: str,
    repository: ContextBoundSupabaseNotifications = Depends(get_notification_repository),
):
    try:
        event_id = str(uuid.UUID(event_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(status_code=422, detail="A valid notification identifier is required.") from exc
    try:
        if not repository.mark_as_read(event_id):
            # Do not reveal whether an event exists for another recipient.
            raise HTTPException(status_code=404, detail="Notification was not found.")
        return {"id": event_id, "is_read": True}
    except HTTPException:
        raise
    except NotificationPersistenceUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Notification read state could not be saved.",
        ) from exc


@router.post("/read-all")
def mark_all_notifications_read(
    repository: ContextBoundSupabaseNotifications = Depends(get_notification_repository),
):
    try:
        count = repository.mark_all_as_read()
        return {"marked_read": count}
    except (NotificationPersistenceUnavailable, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Notification read state could not be saved.",
        ) from exc


@router.get("/email-preference")
def get_email_notification_preference(
    repository: ContextBoundSupabaseNotifications = Depends(get_notification_repository),
):
    try:
        return {"enabled": repository.email_notifications_enabled()}
    except NotificationPersistenceUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail="Your email notification preference could not be loaded. Refresh and try again; contact an administrator if the problem continues.",
        ) from exc


@router.put("/email-preference")
def set_email_notification_preference(
    payload: EmailPreferenceUpdate,
    repository: ContextBoundSupabaseNotifications = Depends(get_notification_repository),
):
    try:
        return {"enabled": repository.set_email_notifications_enabled(payload.enabled)}
    except (NotificationPersistenceUnavailable, ValueError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Your email notification preference could not be saved. Try again; contact an administrator if the problem continues.",
        ) from exc
