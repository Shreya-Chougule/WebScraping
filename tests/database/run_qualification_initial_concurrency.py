"""Race two exact initial-qualification requests on the disposable PG17 rehearsal."""

from __future__ import annotations

import argparse
from datetime import date, timedelta
import json
from pathlib import Path
import subprocess
import sys

PSQL = Path(r"C:\Program Files\PostgreSQL\17\bin\psql.exe")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from src.platforms.qualification import APPROVED_WEIGHTS, evaluate_opportunity  # noqa: E402

ORG = "e1000000-0000-4000-8000-000000000001"
ADMIN = "e2000000-0000-4000-8000-000000000001"
PROJECT_URL = "https://truelancer.com/freelance-project/auto-qualification-concurrent"


def synthetic_decision() -> dict:
    """Use the production evaluator to create the decision persisted by PG RPCs."""
    config = {
        "organization_id": ORG,
        "version": 2,
        "enabled": True,
        "commercial_scoring_weights": dict(APPROVED_WEIGHTS),
        "mandatory_eligibility_rules": {
            "allowed_services": [
                "web_development", "mobile_applications", "custom_software",
                "saas_development", "ai_ml", "ui_ux",
            ],
            "priority_bands": {"high": 80, "medium": 65, "low": 50},
            "minimum_qualification_score": 65,
            "minimum_description_chars": 40,
            "reject_expired": True,
        },
    }

    def evidence(score: int, description: str) -> dict:
        return {
            "verified": True,
            "score": score,
            "reason": "Verified synthetic evidence for local integration testing.",
            "evidence": [description],
            "source_type": "synthetic_test_record",
            "source_reference": "initial-qualification-pg17-synthetic",
        }

    project = {
        "title": "Develop a secure React business web application",
        "description": (
            "Develop a secure React web application for business workflows, "
            "reporting, and role-based access."
        ),
        "original_url": PROJECT_URL,
        "budget": "75,000",
        "currency": "INR",
        "deadline": (date.today() + timedelta(days=30)).isoformat(),
        "availability": "open",
        "required_technologies": ["React", "Python"],
        "verified_qualification_evidence": {
            "technology_fit": evidence(90, "Verified synthetic React and Python capability match"),
            "commercial_potential": evidence(90, "Verified synthetic INR scope review"),
            "client_quality": evidence(80, "Verified synthetic client history"),
            "market_potential": evidence(75, "Verified synthetic target-sector demand"),
            "engagement_potential": evidence(85, "Verified synthetic maintenance scope"),
            "feasibility": evidence(90, "Verified synthetic scope and delivery review"),
        },
    }
    decision = evaluate_opportunity(project, config, today=date.today())
    if (decision["eligibility"]["status"] != "eligible"
            or decision["qualification"]["score"] != 84.0
            or decision["qualification"]["priority"] != "high"
            or decision["qualification"]["status"] != "approved"):
        raise RuntimeError("Production evaluator did not produce the expected synthetic integration result.")
    return decision


def command(host: str, port: int, database: str, sql: str) -> list[str]:
    return [str(PSQL), "-X", "-A", "-t", "-q", "-v", "ON_ERROR_STOP=1", "-h", host,
            "-p", str(port), "-U", "postgres", "-d", database, "-c", sql]


def run(host: str, port: int, database: str, sql: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command(host, port, database, sql), capture_output=True,
                          text=True, timeout=30, check=False)


def require(condition: bool, name: str, detail: str = "") -> None:
    if not condition:
        print(f"{name}=FAIL")
        if detail:
            print(detail[:1000])
        raise SystemExit(2)
    print(f"{name}=PASS")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--database", required=True)
    args = parser.parse_args()
    if args.host not in {"127.0.0.1", "localhost"} or not args.database.startswith("scrapescout_agentb_"):
        parser.error("refusing a non-loopback or non-disposable database target")
    if not PSQL.is_file():
        parser.error("PostgreSQL 17 psql utility is unavailable")

    identity = run(args.host, args.port, args.database,
        "SELECT inet_server_addr()::text||'|'||inet_server_port()||'|'||current_setting('server_version_num');")
    require(identity.returncode == 0 and identity.stdout.strip().startswith(f"127.0.0.1/32|{args.port}|17"),
            "INITIAL_QUALIFICATION_RACE_DATABASE_TARGET", identity.stderr)

    assoc = run(args.host, args.port, args.database,
        f"SELECT a.id FROM public.organization_opportunity_associations a JOIN public.projects p ON p.id=a.canonical_project_id "
        f"WHERE a.organization_id='{ORG}' AND p.original_url='{PROJECT_URL}';")
    require(assoc.returncode == 0 and len(assoc.stdout.strip()) == 36,
            "INITIAL_QUALIFICATION_RACE_ASSOCIATION", assoc.stderr + assoc.stdout)
    association_id = assoc.stdout.strip()
    decision = synthetic_decision()
    score = decision["qualification"]["score"]
    decision_json = json.dumps(decision, separators=(",", ":")).replace("'", "''")
    decision_sql = f"'{decision_json}'::jsonb"
    base = (
        f"SET ROLE service_role; SELECT public.record_initial_opportunity_evaluation("
        f"'{ORG}','{ADMIN}','{association_id}',2,'eligible',{score},{decision_sql},'auto-initial-concurrent-001');"
    )
    processes = [
        subprocess.Popen(command(args.host, args.port, args.database, base),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True),
        subprocess.Popen(command(args.host, args.port, args.database, base),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True),
    ]
    outputs = [process.communicate(timeout=30) + (process.returncode,) for process in processes]
    require(all(code == 0 for _out, _err, code in outputs),
            "INITIAL_QUALIFICATION_CONCURRENT_REQUESTS_COMPLETE", repr(outputs))
    applied = sum('"evaluation_applied": true' in out for out, _err, _code in outputs)
    no_op = sum('"evaluation_applied": false' in out for out, _err, _code in outputs)
    require(applied == 1 and no_op == 1, "INITIAL_QUALIFICATION_SINGLE_CONCURRENT_WINNER", repr(outputs))
    print("APPLICATION_EVALUATOR_RESULT=eligible|approved|84.00|high")

    state = run(args.host, args.port, args.database,
        f"SELECT a.eligibility_status||'|'||a.qualifying_status||'|'||a.qualification_score||'|'||a.qualification_config_version||'|'||"
        f"(h.after_state #>> '{{evaluation,qualification,priority}}')||'|'||h.action||'|'||"
        f"(SELECT count(*) FROM public.opportunity_qualification_history WHERE association_id='{association_id}') "
        f"FROM public.organization_opportunity_associations a JOIN public.opportunity_qualification_history h "
        f"ON h.association_id=a.id AND h.idempotency_key='auto-initial-concurrent-001' WHERE a.id='{association_id}';")
    require(state.returncode == 0 and state.stdout.strip() == "eligible|approved|84.00|2|high|qualified|1",
            "INITIAL_QUALIFICATION_CONCURRENT_SAVED_SCORE_PRIORITY_HISTORY", state.stderr + state.stdout)
    print("PERSISTED_EVALUATION=eligible|approved|84.00|config-v2|high|qualified|history-count-1")
    print("HOSTED_DATABASE_ACCESSED=False")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
