"""Exercise the real automation worker against disposable PG17 RPC persistence.

The schedule, run, provider reservation, action ledger, workflow and history use
real PostgreSQL functions. The single provider response is local synthetic data.
"""
from __future__ import annotations
import argparse
import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"backend"))
from src.agent.automation import AgentAutomationWorker

PSQL=Path(r"C:\Program Files\PostgreSQL\17\bin\psql.exe")
ORG="b1000000-0000-4000-8000-000000000001"
ADMIN="b2000000-0000-4000-8000-000000000001"

def q(value: str) -> str:
    return "'"+value.replace("'","''")+"'"

class Database:
    def __init__(self,host:str,port:int,database:str):
        self.host,self.port,self.database=host,port,database
        self.errors=[]
    def scalar(self,sql:str):
        args=[str(PSQL),"-X","-A","-t","-q","-v","ON_ERROR_STOP=1","-h",self.host,
              "-p",str(self.port),"-U","postgres","-d",self.database,"-c","SET ROLE service_role; "+sql]
        result=subprocess.run(args,capture_output=True,text=True,timeout=20,check=False)
        if result.returncode:
            detail=(result.stderr+result.stdout)[-1400:]
            self.errors.append(detail)
            raise RuntimeError(detail)
        values=[line.strip() for line in result.stdout.splitlines() if line.strip()]
        return values[-1] if values else None
    def row(self,sql:str):
        value=self.scalar(sql)
        return json.loads(value) if value else None
    def call_row(self,sql:str):
        return self.row("SELECT row_to_json(x)::text FROM ("+sql+") AS x")
    def rpc(self,name:str,payload:dict):
        if name=="claim_agent_automation_run":
            return self.call_row("SELECT * FROM public.claim_agent_automation_run("+
                f"{q(payload['p_organization_id'])}::uuid,{q(payload['p_run_id'])}::uuid,"+
                f"{q(payload['p_lease_token'])}::uuid,{int(payload['p_lease_seconds'])}::integer)")
        if name=="link_agent_automation_workflow":
            return self.call_row("SELECT * FROM public.link_agent_automation_workflow("+
                f"{q(payload['p_organization_id'])}::uuid,{q(payload['p_run_id'])}::uuid,"+
                f"{q(payload['p_lease_token'])}::uuid,{q(payload['p_workflow_id'])}::uuid)")
        if name=="finish_agent_automation_run":
            summary_value=payload.get("p_result_summary")
            summary_sql="NULL::jsonb" if summary_value is None else q(json.dumps(summary_value,separators=(",",":")))+"::jsonb"
            wid=payload.get("p_workflow_id")
            wid_sql="NULL::uuid" if wid is None else q(wid)+"::uuid"
            err=payload.get("p_error_code")
            err_sql="NULL::text" if err is None else q(err)+"::text"
            return self.call_row("SELECT * FROM public.finish_agent_automation_run("+
                f"{q(payload['p_organization_id'])}::uuid,{q(payload['p_run_id'])}::uuid,"+
                f"{q(payload['p_lease_token'])}::uuid,{q(payload['p_status'])}::text,{wid_sql},"+
                f"{summary_sql},{err_sql})")
        raise AssertionError("unexpected worker RPC: "+name)
    def rpc_scalar(self,name:str,payload:dict):
        if name!="agent_automation_run_authorized": raise AssertionError(name)
        return self.scalar("SELECT public.agent_automation_run_authorized("+
            f"{q(payload['p_organization_id'])}::uuid,{q(payload['p_run_id'])}::uuid,"+
            f"{q(payload['p_lease_token'])}::uuid)") in {"t","true"}
    def reserve_provider_requests(self,org,run,lease,pages,key):
        return json.loads(self.scalar("SELECT public.reserve_agent_automation_provider_requests("+
            f"{q(org)}::uuid,{q(run)}::uuid,{q(lease)}::uuid,{int(pages)}::integer,{q(key)}::text)::text"))
    def get_job(self,org,job):
        return self.row("SELECT row_to_json(j)::text FROM public.agent_automation_jobs j WHERE "+
            f"j.organization_id={q(org)}::uuid AND j.id={q(job)}::uuid")
    def get_run(self,org,run):
        return self.row("SELECT row_to_json(r)::text FROM public.agent_automation_job_runs r WHERE "+
            f"r.organization_id={q(org)}::uuid AND r.id={q(run)}::uuid")

class Planner:
    def preview(self,instruction,context,policy,repository):
        return SimpleNamespace(can_start=True,template_id="truelancer-discovery",timeout_seconds=270,
            model_copy=lambda *,update:SimpleNamespace(can_start=True,template_id="truelancer-discovery",**update))

class SyntheticCoordinator:
    action_coordinator=SimpleNamespace(repository=None)
    def __init__(self,db:Database,context):
        self.db,self.context=db,context
        self.synthetic_provider_calls=0
        self.workflow_id=None
        self.execution_id=None
        self.workflow_lease=None
        self.execution_lease=None
    def create(self,*,plan,context,idempotency_key):
        plan_hash="a"*64
        instruction="Synthetic one-time Truelancer workflow."
        steps=json.dumps([{"step_key":"read-summary","action_id":"opportunities.search",
            "arguments":{"query":"synthetic one-time discovery"},"depends_on":[],
            "input_bindings":{}}],separators=(",",":"))
        row=self.db.call_row("SELECT * FROM public.create_agent_workflow("+
            f"{q(context.organization_id)}::uuid,{q(context.user_id)}::uuid,'truelancer-discovery',"+
            f"'Synthetic one-time discovery','{instruction}',{q(plan_hash)},"+
            f"{q('workflow:'+idempotency_key)},{5},270,{q(steps)}::jsonb)")
        self.workflow_id=row["id"]
        args=json.dumps({"query":"synthetic one-time discovery"},separators=(",",":"))
        self.execution_id=self.db.call_row("SELECT * FROM public.create_agent_action_execution("+
            f"{q(context.organization_id)}::uuid,{q(context.user_id)}::uuid,'opportunities.search',"+
            "'read_only_retrieval',false,"+q("workflow-action:"+idempotency_key)+","+
            q("b"*64)+","+q(args)+"::jsonb,false,'[]'::jsonb,'Read synthetic organization-scoped test data.',"+
            "now()+interval '1 hour')")["id"]
        return {"id":self.workflow_id}
    def run(self,*,context,workflow_id,execution_guard,publish_completion_event):
        if not execution_guard(): return {"status":"paused","steps":[]}
        self.workflow_lease=str(uuid.uuid4())
        self.db.call_row("SELECT * FROM public.claim_agent_workflow("+
            f"{q(context.organization_id)}::uuid,{q(context.user_id)}::uuid,{q(workflow_id)}::uuid,"+
            f"{q(self.workflow_lease)}::uuid,300)")
        # Use the real action execution ledger around one local synthetic handler.
        self.execution_lease=str(uuid.uuid4())
        self.db.call_row("SELECT * FROM public.claim_agent_action_execution("+
            f"{q(context.organization_id)}::uuid,{q(context.user_id)}::uuid,{q(self.execution_id)}::uuid,"+
            f"{q(self.execution_lease)}::uuid,300)")
        self.synthetic_provider_calls+=1
        result={"available":True,"intent":"opportunity_search","records":[],
                "source":"synthetic-local-worker-test"}
        self.db.call_row("SELECT * FROM public.finish_agent_action_execution("+
            f"{q(context.organization_id)}::uuid,{q(context.user_id)}::uuid,{q(self.execution_id)}::uuid,"+
            f"{q(self.execution_lease)}::uuid,'completed',{q(json.dumps(result,separators=(',',':')))}::jsonb,"+
            "NULL::text,NULL::text,false)")
        self.db.call_row("SELECT * FROM public.update_agent_workflow_step("+
            f"{q(context.organization_id)}::uuid,{q(context.user_id)}::uuid,{q(workflow_id)}::uuid,"+
            f"{q(self.workflow_lease)}::uuid,'read-summary',1,'running',NULL::uuid,0,'[]'::jsonb,"+
            "NULL::jsonb,NULL::text,NULL::text)")
        self.db.call_row("SELECT * FROM public.update_agent_workflow_step("+
            f"{q(context.organization_id)}::uuid,{q(context.user_id)}::uuid,{q(workflow_id)}::uuid,"+
            f"{q(self.workflow_lease)}::uuid,'read-summary',2,'completed',{q(self.execution_id)}::uuid,0,"+
            "'[]'::jsonb,"+q(json.dumps(result,separators=(',',':')))+"::jsonb,NULL::text,NULL::text)")
        finished=self.db.call_row("SELECT * FROM public.finish_agent_workflow("+
            f"{q(context.organization_id)}::uuid,{q(context.user_id)}::uuid,{q(workflow_id)}::uuid,"+
            f"{q(self.workflow_lease)}::uuid,'completed','{{}}'::jsonb)")
        return {"status":finished["status"],"steps":[{"status":"completed"}]}

def require(ok:bool,name:str,detail:str=""):
    if not ok:
        print(name+"=FAIL")
        if detail: print(detail[:1400])
        raise SystemExit(2)
    print(name+"=PASS")

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--host",required=True); parser.add_argument("--port",required=True,type=int)
    parser.add_argument("--database",required=True); args=parser.parse_args()
    if args.host not in {"127.0.0.1","localhost"} or not args.database.startswith("scrapescout_agentb_"):
        parser.error("refusing a non-loopback or non-disposable database target")
    if not PSQL.is_file(): parser.error("PostgreSQL 17 psql utility unavailable")
    db=Database(args.host,args.port,args.database)
    identity=db.scalar("SELECT inet_server_addr()::text||'|'||inet_server_port()||'|'||current_setting('server_version_num')")
    require(identity.startswith(f"127.0.0.1/32|{args.port}|17"),"WORKER_INTEGRATION_DATABASE_TARGET",identity)
    job_key="worker-once-"+uuid.uuid4().hex[:12]
    schedule="pg_catalog.jsonb_build_object('frequency','once','timezone','UTC','run_at',pg_catalog.now()-interval '1 second','discovery_max_pages',1)"
    job=db.call_row("SELECT * FROM public.save_agent_automation_job("+
        f"'{ORG}'::uuid,'{ADMIN}'::uuid,0,NULL::uuid,{q(job_key)},'Synthetic integrated worker run',"+
        "'Disposable PostgreSQL worker verification','schedule',NULL::text,"+schedule+",'truelancer-discovery',"+
        "'Fetch one synthetic listing page. No external request is made.','"+ADMIN+"'::uuid,true,now()-interval '1 second',"+
        "3,0,100,270,"+q("worker-job:"+job_key)+")")
    run=db.call_row("SELECT * FROM public.enqueue_due_agent_automation_job("+
        f"'{ORG}'::uuid,{q(job['id'])}::uuid,now(),now()+interval '5 seconds')")
    require(run and run["status"]=="queued" and run["consumed_schedule_occurrence"],
        "WORKER_INTEGRATION_CONSUMED_RUN_QUEUED")
    context=SimpleNamespace(organization_id=ORG,user_id=ADMIN)
    coordinator=SyntheticCoordinator(db,context)
    runtime=SimpleNamespace(workflow_coordinator=coordinator,workflow_planner=Planner(),policy=None)
    chat=SimpleNamespace(_context=context,_agent_runtime=runtime)
    os.environ["AGENT_PROVIDER_BUDGET_LEDGER_ENABLED"]="true"
    worker=AgentAutomationWorker(db,lambda _user,_org:chat)
    ok=worker._process_run({"id":run["id"],"organization_id":ORG,"job_id":job["id"]},datetime.now(timezone.utc))
    require(ok,"ACTUAL_AUTOMATION_WORKER_RETURNED","\n".join(db.errors))
    saved=db.get_run(ORG,run["id"])
    saved_workflow=db.row("SELECT row_to_json(w)::text FROM public.agent_workflows w WHERE w.id="+q(coordinator.workflow_id)+"::uuid")
    saved_step=db.row("SELECT row_to_json(s)::text FROM public.agent_workflow_steps s WHERE s.organization_id="+
        q(ORG)+"::uuid AND s.workflow_id="+q(coordinator.workflow_id)+"::uuid AND s.step_key='read-summary'")
    saved_exec=db.row("SELECT row_to_json(e)::text FROM public.agent_action_executions e WHERE e.id="+q(coordinator.execution_id)+"::uuid")
    reservations=db.scalar("SELECT count(*) FROM public.agent_automation_provider_budget_reservations WHERE organization_id="+
        q(ORG)+"::uuid AND run_id="+q(run["id"])+"::uuid")
    require(saved["status"]=="completed" and saved["result_summary"]["completed_steps"]==1,
        "ACTUAL_WORKER_RUN_COMPLETED_AND_PERSISTED",json.dumps(saved,sort_keys=True)+"\n"+"\n".join(db.errors))
    require(saved_workflow["status"]=="completed" and saved_step["status"]=="completed" and saved_exec["status"]=="completed",
        "ACTUAL_WORKFLOW_STEP_AND_ACTION_LEDGER_PERSISTED")
    require(reservations=="1" and coordinator.synthetic_provider_calls==1,
        "SYNTHETIC_PROVIDER_DISPATCH_RESERVED_AND_CALLED_ONCE")
    try:
        worker._process_run({"id":run["id"],"organization_id":ORG,"job_id":job["id"]},datetime.now(timezone.utc))
    except Exception:
        pass
    else:
        raise SystemExit("completed run was unexpectedly reprocessed")
    require(coordinator.synthetic_provider_calls==1,"COMPLETED_WORKER_RUN_NOT_REPEATED")
    print("EXTERNAL_PROVIDER_CALLS=0")
    print("HOSTED_DATABASE_ACCESSED=False")

if __name__=="__main__": main()
