"""Exercise scheduler enqueue/claim lock ordering on loopback disposable PostgreSQL 17."""
from __future__ import annotations
import argparse
import subprocess
from pathlib import Path

PSQL = Path(r"C:\Program Files\PostgreSQL\17\bin\psql.exe")
ORG = "b1000000-0000-4000-8000-000000000001"
ADMIN = "b2000000-0000-4000-8000-000000000001"
JOB_KEY = "lock-order-scheduler-race"
LEASE = "a3000000-0000-4000-8000-000000000051"

def command(host: str, port: int, database: str, sql: str) -> list[str]:
    return [str(PSQL), "-X", "-A", "-t", "-q", "-v", "ON_ERROR_STOP=1", "-h", host,
            "-p", str(port), "-U", "postgres", "-d", database, "-c", sql]

def invoke(host: str, port: int, database: str, sql: str, *, wait: bool = True):
    args = command(host, port, database, sql)
    if wait:
        return subprocess.run(args, capture_output=True, text=True, timeout=20, check=False)
    return subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

def require(ok: bool, name: str, detail: str = "") -> None:
    if not ok:
        print(f"{name}=FAIL")
        if detail:
            print(detail[:1200])
        raise SystemExit(2)
    print(f"{name}=PASS")

def main() -> int:
    parser=argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--database", required=True)
    args=parser.parse_args()
    if args.host not in {"127.0.0.1", "localhost"} or not args.database.startswith("scrapescout_agentb_"):
        parser.error("refusing a non-loopback or non-disposable database target")
    identity=invoke(args.host,args.port,args.database,
        "SELECT inet_server_addr()::text||'|'||inet_server_port()||'|'||current_setting('server_version_num');")
    require(identity.returncode==0 and identity.stdout.strip().startswith(f"127.0.0.1/32|{args.port}|17"),
        "SCHEDULER_LOCK_RACE_DATABASE_TARGET", identity.stderr)
    setup=f"""SET ROLE service_role;
SELECT id FROM public.save_agent_automation_job(
 '{ORG}','{ADMIN}',0,NULL,'{JOB_KEY}','Lock ordering test','Disposable local concurrency test','schedule',NULL,
 '{{\"frequency\":\"daily\",\"time_of_day\":\"09:00\",\"timezone\":\"UTC\"}}'::jsonb,
 'business-report','Synthetic lock ordering test.','{ADMIN}',true,now()-interval '1 minute',3,0,100,270,'scheduler-lock-race-job-01');
SELECT id FROM public.enqueue_due_agent_automation_job('{ORG}',
 (SELECT id FROM public.agent_automation_jobs WHERE organization_id='{ORG}' AND job_key='{JOB_KEY}'),
 now(),now()+interval '1 day');"""
    created=invoke(args.host,args.port,args.database,setup)
    require(created.returncode==0,"SCHEDULER_LOCK_RACE_FIXTURE_CREATED",created.stderr)
    lines=[x.strip() for x in created.stdout.splitlines() if x.strip()]
    run_ids=[x for x in lines if len(x)==36 and x.count('-')==4]
    require(len(run_ids)>=2,"SCHEDULER_LOCK_RACE_INITIAL_RUN_QUEUED",created.stdout)
    run_id=run_ids[-1]
    job_id=invoke(args.host,args.port,args.database,
        f"SELECT id FROM public.agent_automation_jobs WHERE organization_id='{ORG}' AND job_key='{JOB_KEY}';")
    require(job_id.returncode==0,"SCHEDULER_LOCK_RACE_JOB_ID",job_id.stderr)
    job=job_id.stdout.strip().splitlines()[-1]
    due=invoke(args.host,args.port,args.database,
        f"UPDATE public.agent_automation_jobs SET next_run_at=now()-interval '1 second' WHERE organization_id='{ORG}' AND id='{job}';")
    require(due.returncode==0,"SCHEDULER_LOCK_RACE_SECOND_OCCURRENCE_DUE",due.stderr)
    claim_sql=f"SET ROLE service_role; SELECT id FROM public.claim_agent_automation_run('{ORG}','{run_id}','{LEASE}',300);"
    enqueue_sql=f"SET ROLE service_role; SELECT id FROM public.enqueue_due_agent_automation_job('{ORG}','{job}',now(),now()+interval '1 day');"
    claim_proc=invoke(args.host,args.port,args.database,claim_sql,wait=False)
    enqueue_proc=invoke(args.host,args.port,args.database,enqueue_sql,wait=False)
    claim_out,claim_err=claim_proc.communicate(timeout=25)
    enqueue_out,enqueue_err=enqueue_proc.communicate(timeout=25)
    require(claim_proc.returncode==0,"SCHEDULER_LOCK_RACE_CLAIM_COMPLETED",claim_err+claim_out)
    require(enqueue_proc.returncode==0,"SCHEDULER_LOCK_RACE_ENQUEUE_COMPLETED",enqueue_err+enqueue_out)
    state=invoke(args.host,args.port,args.database,
        f"SELECT (SELECT status FROM public.agent_automation_job_runs WHERE id='{run_id}')||'|'||"
        f"(SELECT count(*) FROM public.agent_automation_job_runs WHERE organization_id='{ORG}' AND job_id='{job}' AND scheduled_for IS NOT NULL);")
    require(state.returncode==0 and state.stdout.strip()=="running|2","SCHEDULER_LOCK_RACE_ATOMIC_OUTCOME",state.stderr+state.stdout)
    finish=invoke(args.host,args.port,args.database,
        f"SET ROLE service_role; SELECT status FROM public.finish_agent_automation_run('{ORG}','{run_id}','{LEASE}','completed',NULL,'{{}}'::jsonb,NULL);")
    require(finish.returncode==0 and finish.stdout.strip().splitlines()[-1:]==["completed"],
        "SCHEDULER_LOCK_RACE_RELEASE",finish.stderr+finish.stdout)
    print("SCHEDULER_LOCK_ORDER_ORG_SETTINGS_JOB_RUN=PASS")
    print("HOSTED_DATABASE_ACCESSED=False")
    return 0

if __name__=="__main__":
    raise SystemExit(main())
