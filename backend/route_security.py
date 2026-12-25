import os
import os
import re

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from starlette.requests import Request

try:
    from backend.auth import get_auth_mode, get_environment, guest_auth_enabled
except ImportError:
    from auth import get_auth_mode, get_environment, guest_auth_enabled


PUBLIC_PATHS = {
    "/",
    "/auth/login",
    # Invitees cannot pass the normal membership middleware until this
    # transaction creates their first membership. The handler independently
    # verifies a signed Supabase JWT and delegates authorization to the RPC.
    "/auth/accept-invitation",
    "/auth/register",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/docs/oauth2-redirect",
}

# These feature modules are intentionally not exposed until their application
# handlers enforce membership-derived tenant scope. Keep the namespaces blocked
# even if a router is accidentally registered before that work is complete.
UNAVAILABLE_FEATURE_PATHS = (
    "/platforms",
    "/assignments",
    "/contacts",
    "/communications",
    "/automation",
    "/templates",
    "/follow-ups",
    "/escalations",
    "/deals",
    "/proposals",
    # Legacy scraping routes write to the shared/global corpus and do not use
    # the organization-owned intake contract. The new platform route is scoped.
    "/scrape",
)

_VALIDATED_BUSINESS_ROUTES = {
    ("GET", re.compile(r"^/assignments$")),
    ("POST", re.compile(r"^/assignments/auto-assign/[^/]+$")),
    ("POST", re.compile(r"^/assignments/[^/]+/(?:assign|reassign)$")),
    ("GET", re.compile(r"^/assignments/[^/]+/history$")),
    ("POST", re.compile(r"^/assignments/[^/]+/collaborators$")),
    ("DELETE", re.compile(r"^/assignments/[^/]+/collaborators/[^/]+$")),
    ("GET", re.compile(r"^/contacts$")),
    ("POST", re.compile(r"^/contacts$")),
    ("PATCH", re.compile(r"^/contacts/[^/]+$")),
    ("GET", re.compile(r"^/communications/conversations$")),
    ("GET", re.compile(r"^/communications/conversations/[^/]+$")),
    ("GET", re.compile(r"^/communications/delivery-status$")),
    ("POST", re.compile(r"^/communications/conversations/[^/]+/drafts/[^/]+/dispatch$")),
    ("POST", re.compile(r"^/communications/outreach/[^/]+$")),
    ("POST", re.compile(r"^/communications/conversations/[^/]+/(?:messages|replies)$")),
    ("GET", re.compile(r"^/templates(?:/[^/]+)?$")),
    ("POST", re.compile(r"^/templates$")),
    ("POST", re.compile(r"^/templates/[^/]+/preview$")),
    ("PATCH", re.compile(r"^/templates/[^/]+$")),
    ("POST", re.compile(r"^/escalations$")),
    ("GET", re.compile(r"^/escalations$")),
    ("POST", re.compile(r"^/escalations/[^/]+/(?:acknowledge|resolve)$")),
    ("POST", re.compile(r"^/deals$")),
    ("GET", re.compile(r"^/deals/pipeline/stages$")),
    ("GET", re.compile(r"^/deals(?:/[^/]+)?$")),
    ("PATCH", re.compile(r"^/deals/[^/]+/stage$")),
    ("POST", re.compile(r"^/deals/[^/]+/(?:hold|resume|close)$")),
    ("PATCH", re.compile(r"^/deals/[^/]+$")),
    ("POST", re.compile(r"^/deals/[^/]+/(?:reopen|assign|reassign|activities|notes)$")),
    ("GET", re.compile(r"^/deals/[^/]+/(?:ownership-history|activities|notes)$")),
    ("POST", re.compile(r"^/deals/[^/]+/proposals$")),
    ("POST", re.compile(r"^/proposals/[^/]+/(?:versions|submit-approval|approve|mark-ready|record-sharing|accept|negotiations)$")),
    ("POST", re.compile(r"^/proposals/[^/]+/(?:reject|decline|withdraw)$")),
    ("GET", re.compile(r"^/proposals/[^/]+/(?:versions|negotiations)$")),
    ("GET", re.compile(r"^/proposals/[^/]+$")),
    ("GET", re.compile(r"^/negotiations/[^/]+$")),
    ("GET", re.compile(r"^/negotiations/[^/]+/counteroffers$")),
    ("POST", re.compile(r"^/negotiations/[^/]+/counteroffers$")),
    ("PUT", re.compile(r"^/proposals/[^/]+/pricing$")),
    ("GET", re.compile(r"^/proposals/[^/]+/pricing$")),
    ("POST", re.compile(r"^/proposals/[^/]+/pricing/(?:submit-approval|approve)$")),
    ("POST", re.compile(r"^/proposals/[^/]+/pricing/reject$")),
    ("GET", re.compile(r"^/proposals/[^/]+/audit$")),
    ("PATCH", re.compile(r"^/negotiations/[^/]+$")),
    ("POST", re.compile(r"^/counteroffers/[^/]+/(?:accept|reject|revise)$")),
    ("GET", re.compile(r"^/counteroffers/[^/]+$")),
    ("GET", re.compile(r"^/automation/settings$")),
    ("PUT", re.compile(r"^/automation/settings$")),
    ("GET", re.compile(r"^/schedule-config$")),
    ("PUT", re.compile(r"^/schedule-config$")),
    ("PUT", re.compile(r"^/automation/opportunities/[^/]+$")),
    ("POST", re.compile(r"^/follow-ups$")),
    ("GET", re.compile(r"^/follow-ups$")),
    ("POST", re.compile(r"^/follow-ups/[^/]+/cancel$")),
    ("POST", re.compile(r"^/follow-ups/[^/]+/approve$")),
    ("GET", re.compile(r"^/follow-ups/reminders$")),
    ("PATCH", re.compile(r"^/follow-ups/reminders/[^/]+/read$")),
    ("GET", re.compile(r"^/notifications$")),
    ("GET", re.compile(r"^/notifications/email-preference$")),
    ("PUT", re.compile(r"^/notifications/email-preference$")),
    ("PATCH", re.compile(r"^/notifications/[^/]+/read$")),
    ("POST", re.compile(r"^/notifications/read-all$")),
    ("GET", re.compile(r"^/projects/export$")),
}


def _validated_business_route(method: str, path: str) -> bool:
    return any(allowed_method == method and pattern.fullmatch(path)
               for allowed_method, pattern in _VALIDATED_BUSINESS_ROUTES)




def authentication_is_required() -> bool:
    """Use the same validated auth settings as the authentication dependency."""
    try:
        get_auth_mode()
        return not guest_auth_enabled()
    except RuntimeError:
        # Misconfiguration must never make an endpoint anonymous.
        return True


def membership_auth_mode_enabled() -> bool:
    try:
        return get_auth_mode() == "supabase"
    except RuntimeError:
        # Continue to apply restrictive role/tenant gates while startup fails.
        try:
            return get_environment() in {"production", "staging"} or os.getenv("AUTH_MODE", "").strip().lower() == "supabase"
        except RuntimeError:
            return True


class ProductionAuthMiddleware:
    """
    Protect application API routes when authentication is enabled.

    Public routes remain accessible. Existing route-level dependencies
    continue to enforce administrator permissions.
    """

    def __init__(self, app, auth_validator):
        self.app = app
        self.auth_validator = auth_validator

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive=receive)

        if request.method == "OPTIONS":
            await self.app(scope, receive, send)
            return

        path = request.url.path.rstrip("/") or "/"

        platform_capability_read = (
            request.method == "GET"
            and (
                path == "/platforms/capabilities"
                or (
                    path.startswith("/platforms/")
                    and path.endswith("/capabilities")
                    and len(path.strip("/").split("/")) == 3
                )
            )
        )
        platform_manual_ingest = (
            request.method == "POST"
            and path.startswith("/platforms/")
            and path.endswith("/manual-ingest")
            and len(path.strip("/").split("/")) == 3
        )
        platform_automated_discovery = (
            request.method == "POST"
            and (
                path == "/platforms/himalayas/discover"
                or (path == "/platforms/truelancer/discover"
                    and os.getenv("TRUELANCER_AUTOMATED_DISCOVERY_ENABLED", "false").strip().lower() == "true")
            )
        )
        platform_private_intake = (
            (request.method == "GET" and path == "/platforms/intakes")
            or (request.method == "GET" and re.fullmatch(r"/platforms/intakes/[^/]+/canonical-matches", path) is not None)
            or (request.method == "POST" and re.fullmatch(r"/platforms/intakes/[^/]+/link", path) is not None)
            or (
                request.method == "POST"
                and re.fullmatch(
                    r"/platforms/intakes/[^/]+/promote", path
                ) is not None
                and os.getenv(
                    "INTAKE_PROMOTION_ENABLED", "false"
                ).strip().lower() == "true"
            )
        )
        platform_qualification_read = request.method == "GET" and path == "/platforms/qualification/config"
        platform_qualification_history_read = (
            request.method == "GET"
            and re.fullmatch(r"/platforms/associations/[^/]+/qualification/history", path) is not None
        )
        platform_qualification_write = (
            (request.method == "PUT" and path == "/platforms/qualification/config")
            or (request.method == "POST" and re.fullmatch(r"/platforms/associations/[^/]+/qualification/evaluate", path) is not None)
            or (request.method == "POST" and re.fullmatch(r"/platforms/associations/[^/]+/qualification/evidence", path) is not None)
        ) and os.getenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "false").strip().lower() == "true"
        platform_manual_qualification_approval = (
            request.method == "POST"
            and re.fullmatch(
                r"/platforms/associations/[^/]+/qualification/manual-approve", path
            ) is not None
            and os.getenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "false").strip().lower() == "true"
            and os.getenv("MANUAL_QUALIFICATION_APPROVAL_ENABLED", "false").strip().lower() == "true"
        )
        platform_outcome_ledger = (
            (request.method == "GET" and path == "/platforms/performance")
            or (request.method == "POST" and re.fullmatch(r"/platforms/[^/]+/outcomes", path) is not None)
        ) and os.getenv("PLATFORM_OUTCOME_LEDGER_ENABLED", "false").strip().lower() == "true"
        validated_business_route = _validated_business_route(request.method.upper(), path)
        if any(
            path == prefix or path.startswith(prefix + "/")
            for prefix in UNAVAILABLE_FEATURE_PATHS
        ) and not (path.startswith("/platforms") and (platform_capability_read or platform_manual_ingest
                                                        or platform_private_intake or platform_qualification_read
                                                        or platform_qualification_history_read or platform_outcome_ledger
                                                        or platform_qualification_write
                                                        or platform_manual_qualification_approval)) \
                and not platform_automated_discovery and not validated_business_route:
            response = JSONResponse(
                status_code=503,
                content={
                    "detail": "This feature is unavailable until its authorization and organization scope are implemented."
                },
            )
            await response(scope, receive, send)
            return

        if path in PUBLIC_PATHS:
            await self.app(scope, receive, send)
            return

        if not authentication_is_required():
            await self.app(scope, receive, send)
            return

        try:
            current_user = self.auth_validator(request.headers.get("authorization"))
            role = getattr(current_user, "role", None)
            if role is not None:
                method = request.method.upper()
                tenant_unavailable = membership_auth_mode_enabled() and (
                    ((path == "/projects" or path.startswith("/projects/")
                      or path == "/analytics" or path.startswith("/analytics/"))
                     and not (method == "GET" and (
                         path == "/projects" or path == "/projects/search"
                         or path == "/projects/export"
                         or re.fullmatch(r"/projects/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", path)
                         or path == "/analytics/dashboard"
                         or path == "/analytics/daily-opportunities"
                     )))
                    or path == "/sources" or path.startswith("/sources/")
                    or path == "/keywords" or path.startswith("/keywords/")
                    or path == "/scraping-runs" or path.startswith("/scraping-runs/")
                    or path == "/schedules" or path.startswith("/schedules/")
                    or ((path == "/notifications" or path.startswith("/notifications/"))
                        and not validated_business_route)
                    or path == "/scrape" or path.startswith("/scrape/")
                )
                if tenant_unavailable:
                    raise HTTPException(
                        status_code=503,
                        detail="Organization-scoped access is not configured for this resource.",
                    )
                admin_only = (
                    (path == "/users")
                    or (method == "POST" and re.fullmatch(
                        r"/communications/conversations/[^/]+/drafts/[^/]+/dispatch", path
                    ) is not None)
                    or (path == "/teams/manage" and method == "GET")
                    or (path == "/teams/teams" and method == "POST")
                    or (method == "PUT" and re.fullmatch(r"/teams/teams/[^/]+/members/[^/]+", path) is not None)
                    or (method == "POST" and re.fullmatch(r"/platforms/[^/]+/outcomes", path) is not None)
                    or (path == "/teams/memberships")
                    or (path == "/teams/invitations")
                    or (path == "/teams/workforce")
                    or (path.startswith("/teams/invitations/") and method == "DELETE")
                    or (path.startswith("/teams/memberships/") and method == "PATCH")
                    or (path.startswith("/teams/workforce/") and method == "PUT")
                    or (path.startswith("/sources") and method in {"POST", "PATCH", "DELETE"})
                    or (path.startswith("/keywords") and method in {"POST", "PATCH", "DELETE"})
                    or (path.startswith("/schedules") and method in {"POST", "PATCH", "DELETE"})
                    or (path.startswith("/scraping-runs") and method in {"POST", "PATCH", "DELETE"})
                    or (path == "/scrape/truelancer/manual")
                    or (method == "POST" and re.fullmatch(r"/platforms/intakes/[^/]+/link", path) is not None)
                    or (
                        method == "POST"
                        and re.fullmatch(
                            r"/platforms/intakes/[^/]+/promote", path
                        ) is not None
                    )
                    or (method == "GET" and re.fullmatch(r"/platforms/intakes/[^/]+/canonical-matches", path) is not None)
                    or (path == "/platforms/qualification/config" and method == "PUT")
                    or (method == "POST" and re.fullmatch(r"/platforms/[^/]+/outcomes", path) is not None)
                    or (path == "/schedule-config" and method == "PUT")
                    or (method == "POST" and re.fullmatch(r"/platforms/associations/[^/]+/qualification/evaluate", path) is not None)
                    or (method == "POST" and re.fullmatch(r"/platforms/associations/[^/]+/qualification/evidence", path) is not None)
                    or (method == "POST" and re.fullmatch(r"/platforms/associations/[^/]+/qualification/manual-approve", path) is not None)
                    or (method == "GET" and re.fullmatch(r"/platforms/associations/[^/]+/qualification/history", path) is not None)
                    or platform_automated_discovery
                    or (path == "/notifications" and method == "POST")
                    or (path.startswith("/projects") and method in {"POST", "PATCH", "DELETE"})
                )
                if admin_only and role != "admin":
                    raise HTTPException(status_code=403, detail="Administrator access required.")
                viewer_read_only_exception = (
                    (method == "PATCH" and path.startswith("/notifications/") and path.endswith("/read"))
                    or (method == "POST" and path == "/notifications/read-all")
                    or (method == "PUT" and path == "/notifications/email-preference")
                )
                if role == "viewer" and method not in {"GET", "HEAD", "OPTIONS"} and not viewer_read_only_exception:
                    raise HTTPException(status_code=403, detail="Viewer access is read-only.")
        except HTTPException as exc:
            response = JSONResponse(
                status_code=exc.status_code,
                content={"detail": exc.detail},
                headers=exc.headers,
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)
