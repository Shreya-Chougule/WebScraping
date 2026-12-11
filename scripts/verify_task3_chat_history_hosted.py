"""Hosted verification of synthetic chat source hydration and tenant isolation.

Loads credentials from the workspace root .env, never prints them, and uses
only the isolated ``scrapescout-task3-hosted-*`` test organizations. It keeps
immutable assistant/audit records, retires its synthetic Knowledge Base document,
removes only the exact uploaded object, then deactivates the test tenants.
"""

from __future__ import annotations

import io
import os
import secrets
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=True)
sys.path.insert(0, str(ROOT))


def progress(name: str, passed: bool) -> None:
    print(f"{name}={'PASS' if passed else 'FAIL'}", flush=True)
    if not passed:
        raise AssertionError(name)


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def main() -> int:
    from supabase import create_client

    required = ("SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY")
    if any(not os.getenv(key, "").strip() for key in required):
        print("HOSTED_CHAT_HISTORY=BLOCKED_MISSING_CONFIGURATION", flush=True)
        return 2

    url = os.environ["SUPABASE_URL"].rstrip("/")
    project_ref = url.split("//", 1)[-1].split(".", 1)[0]
    if project_ref != "kpfdhmmocieeejruffuy":
        print("HOSTED_CHAT_HISTORY=BLOCKED_UNEXPECTED_PROJECT", flush=True)
        return 2

    admin_client = create_client(url, os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    public_client = create_client(url, os.environ["SUPABASE_ANON_KEY"])
    task_orgs: list[dict] = []
    memberships: list[dict] = []
    tokens: dict[tuple[str, str], str] = {}
    document_id = version_id = storage_path = None
    organization_id = None
    stage = "fixture discovery"

    try:
        task_orgs = admin_client.table("organizations").select(
            "id,slug,status"
        ).like("slug", "scrapescout-task3-hosted-%").execute().data or []
        progress("ISOLATED_TEST_ORGANIZATIONS", len(task_orgs) == 2 and all(
            row.get("status") == "active" for row in task_orgs
        ))
        org_a = next((row for row in task_orgs if row["slug"].endswith("-primary")), None)
        org_b = next((row for row in task_orgs if row["slug"].endswith("-other")), None)
        if org_a is None or org_b is None:
            # The random-run suffixes are intentionally opaque; order rows by
            # creation and use separate organizations after validating count.
            task_orgs = admin_client.table("organizations").select(
                "id,slug,status,created_at"
            ).like("slug", "scrapescout-task3-hosted-%").order("created_at").execute().data or []
            if len(task_orgs) != 2:
                raise AssertionError("isolated organization count changed")
            org_a, org_b = task_orgs
        organization_id = str(org_a["id"])
        outsider_organization_id = str(org_b["id"])

        memberships = admin_client.table("organization_memberships").select(
            "id,organization_id,user_id,role,status"
        ).in_("organization_id", [organization_id, outsider_organization_id]).execute().data or []
        active = [row for row in memberships if row.get("status") == "active"]
        primary = {row.get("role"): row for row in active if row.get("organization_id") == organization_id}
        outsider_admin = next((row for row in active if row.get("organization_id") == outsider_organization_id
                               and row.get("role") == "admin"), None)
        progress("HOSTED_ROLE_FIXTURES", all(role in primary for role in ("admin", "viewer", "employee", "team_manager"))
                 and outsider_admin is not None)

        stage = "synthetic Auth verification"
        role_memberships = {
            ("primary", role): primary[role]
            for role in ("admin", "viewer", "employee", "team_manager")
        }
        role_memberships[("other", "admin")] = outsider_admin
        for key, membership in role_memberships.items():
            user_result = admin_client.auth.admin.get_user_by_id(str(membership["user_id"]))
            auth_user = getattr(user_result, "user", None)
            email = getattr(auth_user, "email", None)
            if not isinstance(email, str) or not email.casefold().endswith("@example.invalid"):
                raise AssertionError("test identity was not synthetic")
            password = secrets.token_urlsafe(36)
            admin_client.auth.admin.update_user_by_id(str(membership["user_id"]), {"password": password})
            session = public_client.auth.sign_in_with_password({"email": email, "password": password})
            access_token = getattr(getattr(session, "session", None), "access_token", None)
            if not access_token:
                raise AssertionError("synthetic Auth sign-in did not issue an access token")
            tokens[key] = access_token
        progress("SYNTHETIC_HOSTED_AUTH", len(tokens) == 5)

        stage = "synthetic opportunity selection"
        associations = admin_client.table("organization_opportunity_associations").select(
            "id,canonical_project_id,qualifying_status"
        ).eq("organization_id", organization_id).limit(1).execute().data or []
        if not associations:
            raise AssertionError("isolated primary organization has no synthetic opportunity association")
        application_source_id = str(associations[0]["id"])
        progress("SYNTHETIC_APPLICATION_SOURCE", True)

        stage = "synthetic Knowledge Base upload and approval"
        from docx import Document
        doc = Document()
        marker = f"synthetic-chat-history-{uuid.uuid4().hex[:12]}"
        doc.add_paragraph(
            f"ScrapeScout isolated QA knowledge note. Marker {marker}. "
            "This content is synthetic and contains no company or client information."
        )
        stream = io.BytesIO()
        doc.save(stream)
        content = stream.getvalue()

        from fastapi.testclient import TestClient
        from backend.main import app

        with TestClient(app) as http:
            uploaded = http.post(
                "/knowledge/documents",
                headers=bearer(tokens[("primary", "admin")]),
                data={"title": f"Synthetic chat history {marker}", "description": "Synthetic QA source hydration test"},
                files={"file": ("synthetic-chat-history.docx", content,
                                 "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
            )
            if uploaded.status_code != 201:
                raise AssertionError(f"synthetic KB upload returned HTTP {uploaded.status_code}")
            body = uploaded.json()
            document_id = str(body["document"]["id"])
            version_id = str(body["version"]["id"])
            storage_path = f"{organization_id}/{document_id}/{version_id}/synthetic-chat-history.docx"
            if body["version"].get("processing_status") != "completed":
                raise AssertionError("synthetic KB version was not processed")
            approved = http.post(
                f"/knowledge/documents/{document_id}/versions/{version_id}/approve",
                headers=bearer(tokens[("primary", "admin")]),
                json={"notes": "Synthetic source hydration verification"},
            )
            if approved.status_code != 200 or approved.json().get("version", {}).get("approval_status") != "approved":
                raise AssertionError(f"synthetic KB approval returned HTTP {approved.status_code}")
            progress("HOSTED_SYNTHETIC_KB_APPROVAL", True)

            stage = "persistent chat message creation"
            from backend.src.business_ops.context import TrustedBusinessContext
            from backend.src.chat.models import ChatMessage, Conversation, MessageRole
            from backend.src.chat.repository import ContextBoundSupabaseChatRepository
            from backend.src.business_ops.supabase_factory import create_persistent_supabase_client

            membership = primary["admin"]
            context = TrustedBusinessContext(
                user_id=str(membership["user_id"]), organization_id=organization_id,
                membership_id=str(membership["id"]), role="admin", team_ids=frozenset(),
            )
            persistent_client = create_persistent_supabase_client()
            repository = ContextBoundSupabaseChatRepository(persistent_client, context)
            conversation_id = str(uuid.uuid4())
            now = datetime.now(timezone.utc)
            repository.create_conversation(Conversation(
                id=conversation_id, organization_id=organization_id,
                user_id=context.user_id, title="Synthetic source hydration verification",
                created_at=now, updated_at=now,
            ))
            repository.add_message(ChatMessage(
                id=str(uuid.uuid4()), conversation_id=conversation_id, role=MessageRole.USER,
                content="Synthetic source hydration verification request.", created_at=now,
            ))
            assistant_message = ChatMessage(
                id=str(uuid.uuid4()), conversation_id=conversation_id, role=MessageRole.ASSISTANT,
                content="Synthetic QA response associated with the approved synthetic note and organization opportunity.",
                knowledge_source_ids=[version_id], application_source_ids=[application_source_id],
                created_at=datetime.now(timezone.utc),
            )
            repository.add_message(assistant_message)
            progress("HOSTED_SOURCE_REFERENCES_PERSISTED", True)

        stage = "fresh authenticated history retrieval"
        with TestClient(app) as fresh_http:
            auth_headers = bearer(tokens[("primary", "admin")])
            history_response = fresh_http.get(
                f"/chat/conversations/{conversation_id}", headers=auth_headers
            )
            if history_response.status_code != 200:
                raise AssertionError(f"history retrieval returned HTTP {history_response.status_code}")
            messages = history_response.json().get("messages", [])
            assistant = next((message for message in messages if message.get("role") == "assistant"), None)
            if assistant is None:
                raise AssertionError("assistant message was absent from history")
            app_sources = assistant.get("application_source_ids") or []
            kb_sources = assistant.get("knowledge_source_ids") or []
            progress("HISTORY_APPLICATION_SOURCE_HYDRATION", application_source_id in app_sources)
            progress("HISTORY_KNOWLEDGE_SOURCE_HYDRATION", version_id in kb_sources)

            listing = fresh_http.get("/chat/conversations", headers=auth_headers)
            progress("HISTORY_CONVERSATION_LISTING", listing.status_code == 200 and any(
                item.get("id") == conversation_id for item in listing.json().get("conversations", [])
            ))

            viewer_detail = fresh_http.get(
                f"/chat/conversations/{conversation_id}",
                headers=bearer(tokens[("primary", "viewer")]),
            )
            # The repository deliberately hides another member's conversation
            # as not-found; either 403 or 404 is a safe deny, while 200 fails.
            progress("SAME_ORG_NONOWNER_RESTRICTION", viewer_detail.status_code in {403, 404})
            cross_org_detail = fresh_http.get(
                f"/chat/conversations/{conversation_id}",
                headers=bearer(tokens[("other", "admin")]),
            )
            progress("CROSS_ORG_HISTORY_REJECTION", cross_org_detail.status_code == 404)
            invalid = fresh_http.get(
                f"/chat/conversations/{conversation_id}",
                headers=bearer("invalid.synthetic.token"),
            )
            progress("INVALID_TOKEN_REJECTION", invalid.status_code == 401)

        print("HOSTED_CHAT_HISTORY=PASS", flush=True)
        return 0
    except Exception as exc:
        # Keep errors sanitized: provider/API exceptions can include request data.
        print(f"HOSTED_CHAT_HISTORY=FAIL stage={stage} error_type={type(exc).__name__}", flush=True)
        return 1
    finally:
        # Preserve immutable chat/audit history and all synthetic identity rows.
        if document_id and organization_id:
            try:
                from fastapi.testclient import TestClient
                from backend.main import app
                if tokens.get(("primary", "admin")):
                    with TestClient(app) as cleanup_http:
                        cleanup_http.post(
                            f"/knowledge/documents/{document_id}/retire",
                            headers=bearer(tokens[("primary", "admin")]),
                        )
                if storage_path:
                    from backend.src.business_ops.supabase_factory import create_persistent_supabase_client
                    from backend.src.knowledge.storage_service import KnowledgeStorageService
                    KnowledgeStorageService(create_persistent_supabase_client()).delete_document(
                        storage_path, organization_id=organization_id
                    )
                print("SYNTHETIC_KB_OBJECT_CLEANUP=PASS", flush=True)
            except Exception:
                print("SYNTHETIC_KB_OBJECT_CLEANUP=FAIL", flush=True)

        if task_orgs:
            try:
                # Deactivate exactly the isolated organizations identified by
                # the run-specific prefix; no application records are deleted.
                dsn = os.environ.get("DATABASE_URL", "").strip()
                parsed = urlsplit(dsn)
                if parsed.scheme not in {"postgres", "postgresql"} or not parsed.hostname or not parsed.username or not parsed.password:
                    raise RuntimeError("database connection configuration is unavailable")
                for key in ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE", "PGSSLMODE"):
                    os.environ.pop(key, None)
                pg_env = os.environ.copy()
                pg_env.update({
                    "PGHOST": parsed.hostname,
                    "PGPORT": str(parsed.port or 5432),
                    "PGUSER": unquote(parsed.username),
                    "PGPASSWORD": unquote(parsed.password),
                    "PGDATABASE": parsed.path.lstrip("/") or "postgres",
                    "PGSSLMODE": "require",
                })
                target_ids = [str(row["id"]) for row in task_orgs]
                if len(target_ids) != 2 or any(not all(c in "0123456789abcdefABCDEF-" for c in value) for value in target_ids):
                    raise RuntimeError("isolated cleanup target validation failed")
                id_list = ",".join(f"'{value}'::uuid" for value in target_ids)
                sql = (
                    "DO $cleanup$ DECLARE n integer; BEGIN "
                    f"SELECT count(*) INTO n FROM public.organizations WHERE id IN ({id_list}) "
                    "AND slug LIKE 'scrapescout-task3-hosted-%'; "
                    "IF n <> 2 THEN RAISE EXCEPTION 'synthetic cleanup target mismatch'; END IF; "
                    f"UPDATE public.organization_memberships SET status='inactive' WHERE organization_id IN ({id_list}) AND status='active'; "
                    f"UPDATE public.organizations SET status='inactive', updated_at=now() WHERE id IN ({id_list}) "
                    "AND slug LIKE 'scrapescout-task3-hosted-%' AND status='active'; END $cleanup$; "
                    f"SELECT 'orgs='||(SELECT count(*) FROM public.organizations WHERE id IN ({id_list}) "
                    "AND slug LIKE 'scrapescout-task3-hosted-%' AND status='inactive')||';memberships_active='||"
                    f"(SELECT count(*) FROM public.organization_memberships WHERE organization_id IN ({id_list}) AND status='active');"
                )
                psql = Path(r"C:\Program Files\PostgreSQL\17\bin\psql.exe")
                result = subprocess.run(
                    [str(psql), "-X", "-q", "-v", "ON_ERROR_STOP=1", "-At", "-c", sql],
                    env=pg_env, capture_output=True, text=True, timeout=30,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if result.returncode != 0 or "orgs=2;memberships_active=0" not in result.stdout:
                    raise RuntimeError("isolated cleanup verification did not pass")
                print(
                    "SYNTHETIC_TENANT_CLEANUP=PASS orgs=2 memberships_active=0 "
                    "(inactive; immutable audit retained)",
                    flush=True,
                )
            except Exception:
                print("SYNTHETIC_TENANT_CLEANUP=FAIL (no existing records deleted)", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
