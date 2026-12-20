param([int]$Port = 18826)
$ErrorActionPreference = 'Stop'

$pgBin = 'C:\Program Files\PostgreSQL\17\bin'
$initdb = Join-Path $pgBin 'initdb.exe'
$pgCtl = Join-Path $pgBin 'pg_ctl.exe'
$psql = Join-Path $pgBin 'psql.exe'
$python = 'C:\Python313\python.exe'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$required = @($initdb, $pgCtl, $psql, $python)
if ($required | Where-Object { -not (Test-Path -LiteralPath $_ -PathType Leaf) }) {
    throw 'PostgreSQL 17 and Python 3.13 utilities are required at the established installation paths.'
}
if ($Port -lt 1024 -or $Port -gt 65535) { throw 'Choose a non-privileged local port.' }
if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) {
    throw "Port $Port is already in use; choose another loopback-only port. No server was started."
}

$id = [guid]::NewGuid().ToString('N')
$data = Join-Path $env:TEMP "scrapescout-agentb-$id-data"
$log = Join-Path $env:TEMP "scrapescout-agentb-$id-postgres.log"
$database = "scrapescout_agentb_$($id.Substring(0,12))"
$dataFull = [IO.Path]::GetFullPath($data)
$tempFull = [IO.Path]::GetFullPath($env:TEMP).TrimEnd([IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
$dataWithinTemp = $dataFull.StartsWith($tempFull, [StringComparison]::OrdinalIgnoreCase)
$dataNameValid = [IO.Path]::GetFileName($dataFull) -like 'scrapescout-agentb-*-data'
if (-not $dataWithinTemp -or -not $dataNameValid) {
    throw 'Disposable cluster path validation failed.'
}
$serverStarted = $false
$preserveCluster = $false
$endpoint = "127.0.0.1:$Port/$database"

function Invoke-PsqlFile([string]$File, [string]$DatabaseName = $database) {
    Write-Host "RUN_SQL_FILE=$([IO.Path]::GetFileName($File)) DATABASE=$DatabaseName"
    & $psql -X -q -v ON_ERROR_STOP=1 -h 127.0.0.1 -p $Port -U postgres -d $DatabaseName -f $File
    if ($LASTEXITCODE -ne 0) { throw "psql failed for $([IO.Path]::GetFileName($File)) with exit $LASTEXITCODE" }
}

function Assert-TemporaryTarget([string]$DatabaseName) {
    $identity = & $psql -X -A -t -h 127.0.0.1 -p $Port -U postgres -d $DatabaseName -c "SELECT inet_server_addr()::text || '|' || inet_server_port() || '|' || current_setting('server_version_num') || '|' || current_database();"
    $parts = $identity.Trim().Split('|')
    if ($LASTEXITCODE -ne 0 -or $parts.Count -ne 4 -or $parts[0] -notin @('127.0.0.1/32','127.0.0.1') -or $parts[1] -ne "$Port" -or -not $parts[2].StartsWith('17') -or $parts[3] -ne $DatabaseName) {
        throw 'Disposable database target verification failed.'
    }
    Write-Host 'DISPOSABLE_LOOPBACK_POSTGRES_TARGET=PASS'
}

try {
    Write-Host "TEMP_CLUSTER=$dataFull"
    Write-Host "LOOPBACK_ENDPOINT=$endpoint"
    Write-Host 'STAGE=INITDB'
    & $initdb -D $dataFull -U postgres --auth-local=trust --auth-host=trust --encoding=UTF8 --no-locale
    if ($LASTEXITCODE -ne 0) { throw "initdb failed with exit $LASTEXITCODE" }

    Write-Host 'STAGE=START_LOOPBACK_ONLY_SERVER'
    & $pgCtl -D $dataFull -l $log -o "-h 127.0.0.1 -p $Port -c listen_addresses=127.0.0.1" -w -t 60 start
    if ($LASTEXITCODE -ne 0) { throw "pg_ctl start failed with exit $LASTEXITCODE; inspect the private temporary log." }
    $serverStarted = $true
    Assert-TemporaryTarget 'postgres'

    Write-Host 'STAGE=CREATE_DISPOSABLE_DATABASE'
    & $psql -X -v ON_ERROR_STOP=1 -h 127.0.0.1 -p $Port -U postgres -d postgres -c "CREATE DATABASE $database;"
    if ($LASTEXITCODE -ne 0) { throw 'Disposable database creation failed.' }

    Write-Host 'STAGE=APPROVED_MIGRATION_CHAIN_AND_AGENT_BATCH_C_D_E_G_CANDIDATES'
    Invoke-PsqlFile (Join-Path $root 'tests\database\seed_synthetic_supabase_catalog.sql')
    $migrationNames = @(
        '20261207_01_public_api_security_hardening.sql',
        '20261207_03_identity_organizations_teams.sql',
        '20261207_04_opportunity_qualification.sql',
        '20261207_05_company_knowledge_base.sql',
        '20261208_06_business_operations_persistence.sql',
        '20261208_07_notifications_assistant_scheduling.sql',
        '20261208_08_contacts_templates_persistence.sql',
        '20261208_09_deals_proposals_persistence.sql',
        '20261208_10_followups_persistence.sql',
        '20261208_11_communication_pricing_persistence.sql',
        '20261208_12_business_detail_lifecycle.sql',
        '20261209_13_business_conversation_transition_rpc.sql',
        '20261209_14_qualification_atomic_config.sql',
        '20261209_15_qualification_idempotency_version.sql',
        '20261211_16_team_management_write_rpcs.sql',
        '20261216_17_agent_action_policies.sql',
        '20261216_18_agent_execution_ledger.sql',
        '20261216_19_reminder_resolution.sql',
        '20261216_20_follow_up_task_updates.sql',
        '20261216_21_team_manager_escalation_authority.sql',
        '20261217_22_company_counteroffer_internal_review.sql',
        '20261217_23_agent_workflow_orchestration.sql',
        '20261217_24_agent_automation_engine.sql'
    )
    foreach ($name in $migrationNames) { Invoke-PsqlFile (Join-Path $root "migrations\$name") }

    Write-Host 'STAGE=EXISTING_BUSINESS_OPERATIONS_PERSISTENCE_FOR_BATCH_D'
    Invoke-PsqlFile (Join-Path $root 'tests\database\candidate_persistence_workflow.sql')

    Write-Host 'STAGE=AGENT_POLICY_APPROVAL_EXECUTION_WORKFLOW'
    Invoke-PsqlFile (Join-Path $root 'tests\database\agent_batch_b_workflow.sql')
    Write-Host 'STAGE=AGENT_WORKFLOW_ORCHESTRATION_PERSISTENCE'
    Invoke-PsqlFile (Join-Path $root 'tests\database\agent_batch_f_workflow.sql')
    Write-Host 'STAGE=DURABLE_AGENT_AUTOMATION_SECURITY_AND_RETRY'
    Invoke-PsqlFile (Join-Path $root 'tests\database\agent_batch_g_automation.sql')
    Write-Host 'STAGE=APPLY_LOCAL_BATCH_G_DOMAIN_OUTBOX_CANDIDATE'
    Invoke-PsqlFile (Join-Path $root 'migrations\20261217_25_agent_automation_domain_outbox.sql')
    Write-Host 'STAGE=DOMAIN_OUTBOX_ATOMICITY_AND_EVENT_WORKFLOW'
    Invoke-PsqlFile (Join-Path $root 'tests\database\agent_batch_g_event_outbox.sql')

    Write-Host 'STAGE=APPLY_LOCAL_AUTOMATED_INTAKE_PROMOTION_MIGRATION_26'
    Invoke-PsqlFile (Join-Path $root 'migrations\20261219_26_automated_intake_promotion.sql')
    Write-Host 'STAGE=APPLY_LOCAL_AUTOMATIC_INITIAL_QUALIFICATION_MIGRATION_27'
    Invoke-PsqlFile (Join-Path $root 'migrations\20261219_27_automatic_initial_qualification.sql')
    Write-Host 'STAGE=INITIAL_QUALIFICATION_ROLE_TENANT_ROLLBACK_IDEMPOTENCY_WORKFLOW'
    Invoke-PsqlFile (Join-Path $root 'tests\database\qualification_initial_workflow.sql')
    Write-Host 'STAGE=APPLY_LOCAL_TASK6_STANDING_AUTOMATIC_POLICY_MIGRATION_28'
    Invoke-PsqlFile (Join-Path $root 'migrations\20261219_28_agent_routine_automatic_execution.sql')
    Write-Host 'STAGE=TASK6_STANDING_AUTOMATIC_POLICY_AUTHORIZATION_AND_EXECUTION'
    Invoke-PsqlFile (Join-Path $root 'tests\database\agent_task6_automatic_policy.sql')
    Write-Host 'STAGE=APPLY_LOCAL_PROVIDER_BUDGET_MIGRATION_29'
    Invoke-PsqlFile (Join-Path $root 'migrations\20261219_29_agent_automation_provider_budget.sql')
    Write-Host 'STAGE=APPLY_LOCAL_ONE_TIME_SCHEDULE_CONSUMPTION_MIGRATION_30'
    Invoke-PsqlFile (Join-Path $root 'migrations\20261219_30_agent_one_time_schedule_consumption.sql')
    Write-Host 'STAGE=CREATE_MIGRATION_30_PREEXISTING_ONE_TIME_QUEUE_FIXTURE'
    Invoke-PsqlFile (Join-Path $root 'tests\database\agent_one_time_schedule_pre31_fixture.sql')
    Write-Host 'STAGE=APPLY_LOCAL_ONE_TIME_AUTHORIZATION_AND_PROVIDER_SAFETY_MIGRATION_31'
    Invoke-PsqlFile (Join-Path $root 'migrations\20261219_31_agent_one_time_authorization_and_provider_safety.sql')
    Write-Host 'STAGE=PROVIDER_BUDGET_IDEMPOTENCY_TENANT_ROLLBACK_AND_LIMIT_WORKFLOW'
    Invoke-PsqlFile (Join-Path $root 'tests\database\agent_automation_provider_budget.sql')
    Write-Host 'STAGE=PROVIDER_BUDGET_CONCURRENT_LAST_REQUEST_RACE'
    & $python (Join-Path $root 'tests\database\run_agent_provider_budget_concurrency.py') --host 127.0.0.1 --port $Port --database $database
    if ($LASTEXITCODE -ne 0) { throw "Concurrent provider budget assertions failed with exit $LASTEXITCODE" }
    Write-Host 'STAGE=ONE_TIME_SCHEDULE_TRANSACTIONAL_CONSUMPTION'
    Invoke-PsqlFile (Join-Path $root 'tests\database\agent_one_time_schedule.sql')
    Write-Host 'STAGE=CONCURRENT_SCHEDULER_ENQUEUE_CLAIM_LOCK_ORDER'
    & $python (Join-Path $root 'tests\database\run_agent_scheduler_lock_order.py') --host 127.0.0.1 --port $Port --database $database
    if ($LASTEXITCODE -ne 0) { throw "Scheduler lock-order concurrency assertions failed with exit $LASTEXITCODE" }
    Write-Host 'STAGE=ACTUAL_WORKER_POSTGRES_RPC_AND_SYNTHETIC_PROVIDER_INTEGRATION'
    & $python (Join-Path $root 'tests\database\run_agent_one_time_worker_integration.py') --host 127.0.0.1 --port $Port --database $database
    if ($LASTEXITCODE -ne 0) { throw "Integrated worker assertions failed with exit $LASTEXITCODE" }
    Write-Host 'STAGE=MIGRATION_27_SECURITY_POSTCONDITIONS'
    Invoke-PsqlFile (Join-Path $root 'tests\database\qualification_initial_migration27_postconditions.sql')
    Write-Host 'STAGE=CONCURRENT_INITIAL_QUALIFICATION_RACE'
    & $python (Join-Path $root 'tests\database\run_qualification_initial_concurrency.py') --host 127.0.0.1 --port $Port --database $database
    if ($LASTEXITCODE -ne 0) { throw "Concurrent initial qualification assertions failed with exit $LASTEXITCODE" }

    Write-Host 'STAGE=RESTART_AFTER_INITIAL_QUALIFICATION'
    & $pgCtl -D $dataFull -m fast -w -t 30 stop
    if ($LASTEXITCODE -ne 0) { throw 'Temporary PostgreSQL server did not stop after initial qualification tests.' }
    $serverStarted = $false
    & $pgCtl -D $dataFull -l $log -o "-h 127.0.0.1 -p $Port -c listen_addresses=127.0.0.1" -w -t 60 start
    if ($LASTEXITCODE -ne 0) { throw 'Temporary PostgreSQL restart after initial qualification failed.' }
    $serverStarted = $true
    Assert-TemporaryTarget $database
    $initialRestart = & $psql -X -A -t -h 127.0.0.1 -p $Port -U postgres -d $database -c "SELECT a.qualifying_status||'|'||a.qualification_score||'|'||(SELECT count(*) FROM public.opportunity_qualification_history h WHERE h.association_id=a.id) FROM public.organization_opportunity_associations a JOIN public.projects p ON p.id=a.canonical_project_id WHERE a.organization_id='e1000000-0000-4000-8000-000000000001' AND p.original_url='https://truelancer.com/freelance-project/auto-qualification-concurrent';"
    if ($LASTEXITCODE -ne 0 -or $initialRestart.Trim() -ne 'approved|84.00|1') { throw 'Initial qualification and history did not survive PostgreSQL restart.' }
    Write-Host 'INITIAL_QUALIFICATION_RESTART_PERSISTENCE=PASS'

    Write-Host 'STAGE=RESTART_DISPOSABLE_POSTGRES_SERVER'
    & $pgCtl -D $dataFull -m fast -w -t 30 stop
    if ($LASTEXITCODE -ne 0) { throw 'Temporary PostgreSQL server did not stop cleanly; cluster will be preserved for diagnosis.' }
    $serverStarted = $false
    & $pgCtl -D $dataFull -l $log -o "-h 127.0.0.1 -p $Port -c listen_addresses=127.0.0.1" -w -t 60 start
    if ($LASTEXITCODE -ne 0) { throw 'Temporary PostgreSQL restart failed; cluster will be preserved for diagnosis.' }
    $serverStarted = $true
    Assert-TemporaryTarget $database
    $workflowRestart = & $psql -X -A -t -h 127.0.0.1 -p $Port -U postgres -d $database -c "SELECT w.status||'|'||(SELECT count(*) FROM public.agent_workflow_steps s WHERE s.workflow_id=w.id)||'|'||(SELECT count(*) FROM public.agent_workflow_events e WHERE e.workflow_id=w.id) FROM public.agent_workflows w WHERE w.idempotency_key='agent-batchf-idempotent-0001';"
    if ($LASTEXITCODE -ne 0 -or $workflowRestart.Trim() -notmatch '^completed\|2\|[6-9][0-9]*$') { throw "Agent workflow state and audit history did not survive PostgreSQL restart: $($workflowRestart.Trim())" }
    Write-Host 'AGENT_WORKFLOW_RESTART_PERSISTENCE=PASS'
    $automationRestart = & $psql -X -A -t -h 127.0.0.1 -p $Port -U postgres -d $database -c "SELECT (SELECT version=5 AND provider_request_budget=100 FROM public.agent_automation_organization_settings WHERE organization_id='b1000000-0000-4000-8000-000000000001') AND (SELECT engine_enabled AND NOT emergency_stopped FROM public.agent_automation_global_state WHERE singleton) AND (SELECT count(*) FROM public.agent_automation_jobs WHERE organization_id='b1000000-0000-4000-8000-000000000001')>=16 AND (SELECT count(*) FROM public.agent_automation_events WHERE organization_id='b1000000-0000-4000-8000-000000000001')=11 AND (SELECT count(*) FROM public.agent_automation_job_runs WHERE organization_id='b1000000-0000-4000-8000-000000000001')>=18 AND (SELECT count(*) FROM public.agent_automation_history WHERE organization_id='b1000000-0000-4000-8000-000000000001')>=20 AND (SELECT count(*) FROM public.agent_automation_provider_budget_reservations WHERE organization_id='b1000000-0000-4000-8000-000000000001')>=5 AND (SELECT coalesce(sum(request_count),0) FROM public.agent_automation_provider_budget_reservations WHERE organization_id='b1000000-0000-4000-8000-000000000001')>=9 AND EXISTS (SELECT 1 FROM public.agent_automation_jobs j JOIN public.agent_automation_job_runs r ON r.organization_id=j.organization_id AND r.job_id=j.id WHERE j.organization_id='b1000000-0000-4000-8000-000000000001' AND j.job_key='one-time-truelancer' AND NOT j.enabled AND j.next_run_at IS NULL AND r.consumed_schedule_occurrence AND r.status='completed' AND (SELECT count(*) FROM public.agent_automation_provider_budget_reservations q WHERE q.run_id=r.id)=1) AND EXISTS (SELECT 1 FROM public.agent_automation_jobs j JOIN public.agent_automation_job_runs r ON r.organization_id=j.organization_id AND r.job_id=j.id WHERE j.organization_id='b1000000-0000-4000-8000-000000000001' AND j.job_key='once-uncertain-provider' AND r.status='failed' AND (SELECT count(*) FROM public.agent_automation_provider_budget_reservations q WHERE q.run_id=r.id)=1) AND EXISTS (SELECT 1 FROM public.agent_automation_jobs j JOIN public.agent_automation_job_runs r ON r.organization_id=j.organization_id AND r.job_id=j.id JOIN public.agent_workflows w ON w.organization_id=r.organization_id AND w.id=r.workflow_id JOIN public.agent_workflow_steps s ON s.organization_id=w.organization_id AND s.workflow_id=w.id WHERE j.organization_id='b1000000-0000-4000-8000-000000000001' AND j.name='Synthetic integrated worker run' AND r.status='completed' AND r.result_summary->>'completed_steps'='1' AND w.status='completed' AND s.status='completed');"
    if ($LASTEXITCODE -ne 0 -or $automationRestart.Trim() -ne 't') { throw "Agent automation state/history did not survive PostgreSQL restart: $($automationRestart.Trim())" }
    Write-Host 'AGENT_AUTOMATION_RESTART_PERSISTENCE=PASS'

    Write-Host 'STAGE=FOLLOW_UP_UPDATE_CONCURRENT_SYNTHETIC_FIXTURE'
    Invoke-PsqlFile (Join-Path $root 'tests\database\follow_up_task_update_concurrency.sql')
    & $python (Join-Path $root 'tests\database\run_follow_up_task_update_concurrency.py') --host 127.0.0.1 --port $Port --database $database
    if ($LASTEXITCODE -ne 0) { throw "Concurrent follow-up update assertions failed with exit $LASTEXITCODE" }

    Write-Host 'STAGE=RESTART_AFTER_FOLLOW_UP_UPDATE'
    & $pgCtl -D $dataFull -m fast -w -t 30 stop
    if ($LASTEXITCODE -ne 0) { throw 'Temporary PostgreSQL server did not stop after follow-up update test.' }
    $serverStarted = $false
    & $pgCtl -D $dataFull -l $log -o "-h 127.0.0.1 -p $Port -c listen_addresses=127.0.0.1" -w -t 60 start
    if ($LASTEXITCODE -ne 0) { throw 'Temporary PostgreSQL restart after follow-up update failed.' }
    $serverStarted = $true
    Assert-TemporaryTarget $database
    $followUpRestart = & $psql -X -A -t -h 127.0.0.1 -p $Port -U postgres -d $database -c "SELECT count(*)||'|'||(SELECT data->>'body' FROM public.business_follow_ups WHERE id='47000000-0000-0000-0000-000000000031') FROM public.business_follow_up_history WHERE follow_up_id='47000000-0000-0000-0000-000000000031' AND action='updated';"
    if ($LASTEXITCODE -ne 0 -or $followUpRestart.Trim() -notmatch '^1\|Concurrent edit [AB]$') { throw 'Follow-up update and history did not survive the second PostgreSQL restart.' }
    Write-Host 'FOLLOW_UP_UPDATE_RESTART_PERSISTENCE=PASS'

    Write-Host 'STAGE=CONCURRENT_POLICY_IDEMPOTENCY_APPROVAL_AND_CLAIM_TESTS'
    & $python (Join-Path $root 'tests\database\run_agent_batch_b_concurrency.py') --host 127.0.0.1 --port $Port --database $database
    if ($LASTEXITCODE -ne 0) { throw "Concurrent Batch B database assertions failed with exit $LASTEXITCODE" }

    Write-Host 'STAGE=CONCURRENT_WORKFLOW_CLAIM_TESTS'
    & $python (Join-Path $root 'tests\database\run_agent_batch_f_concurrency.py') --host 127.0.0.1 --port $Port --database $database
    if ($LASTEXITCODE -ne 0) { throw "Concurrent Batch F workflow claim assertions failed with exit $LASTEXITCODE" }

    Write-Host 'STAGE=CONCURRENT_DURABLE_AUTOMATION_RUN_CLAIM'
    & $python (Join-Path $root 'tests\database\run_agent_batch_g_concurrency.py') --host 127.0.0.1 --port $Port --database $database
    if ($LASTEXITCODE -ne 0) { throw "Concurrent Batch G automation claim assertions failed with exit $LASTEXITCODE" }

    $hash17 = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'migrations\20261216_17_agent_action_policies.sql')).Hash
    $hash18 = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'migrations\20261216_18_agent_execution_ledger.sql')).Hash
    $hash19 = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'migrations\20261216_19_reminder_resolution.sql')).Hash
    $hash20 = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'migrations\20261216_20_follow_up_task_updates.sql')).Hash
    $hash21 = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'migrations\20261216_21_team_manager_escalation_authority.sql')).Hash
    $hash22 = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'migrations\20261217_22_company_counteroffer_internal_review.sql')).Hash
    $hash23 = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'migrations\20261217_23_agent_workflow_orchestration.sql')).Hash
    $hash24 = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'migrations\20261217_24_agent_automation_engine.sql')).Hash
    $hash25 = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'migrations\20261217_25_agent_automation_domain_outbox.sql')).Hash
    $hash26 = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'migrations\20261219_26_automated_intake_promotion.sql')).Hash
    $hash27 = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'migrations\20261219_27_automatic_initial_qualification.sql')).Hash
    $hash28 = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'migrations\20261219_28_agent_routine_automatic_execution.sql')).Hash
    $hash29 = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'migrations\20261219_29_agent_automation_provider_budget.sql')).Hash
    $hash30 = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'migrations\20261219_30_agent_one_time_schedule_consumption.sql')).Hash
    $hash31 = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'migrations\20261219_31_agent_one_time_authorization_and_provider_safety.sql')).Hash
    Write-Host 'MIGRATION_17_REHEARSAL=PASS'
    Write-Host 'MIGRATION_18_REHEARSAL=PASS'
    Write-Host 'MIGRATION_19_REHEARSAL=PASS'
    Write-Host 'MIGRATION_20_REHEARSAL=PASS'
    Write-Host 'MIGRATION_21_REHEARSAL=PASS'
    Write-Host 'MIGRATION_22_REHEARSAL=PASS'
    Write-Host 'MIGRATION_23_REHEARSAL=PASS'
    Write-Host 'MIGRATION_24_REHEARSAL=PASS'
    Write-Host 'MIGRATION_25_REHEARSAL=PASS'
    Write-Host 'MIGRATION_26_REHEARSAL=PASS'
    Write-Host 'MIGRATION_27_REHEARSAL=PASS'
    Write-Host 'MIGRATION_28_REHEARSAL=PASS'
    Write-Host 'MIGRATION_29_REHEARSAL=PASS'
    Write-Host 'MIGRATION_29_PROVIDER_BUDGET_IDEMPOTENCY_ROLLBACK_CONCURRENCY=PASS'
    Write-Host 'MIGRATION_30_REHEARSAL=PASS'
    Write-Host 'MIGRATION_31_REHEARSAL=PASS'
    Write-Host 'MIGRATION_30_31_ONE_TIME_AUTH_PROVIDER_SAFETY_AND_RESTART=PASS'
    Write-Host 'MIGRATION_30_31_SCHEDULER_LOCK_ORDER_CONCURRENCY=PASS'
    Write-Host 'COUNTEROFFER_INTERNAL_DRAFT_IDEMPOTENCY_AUDIT=PASS'
    Write-Host 'BUSINESS_OPERATIONS_PERSISTENCE_FOR_BATCH_D=PASS'
    Write-Host 'POLICY_APPROVAL_EXECUTION_ROLE_TENANT_ROLLBACK_RESTART=PASS'
    Write-Host 'AGENT_WORKFLOW_IDEMPOTENCY_LEASE_APPROVAL_CANCEL_RESTART=PASS'
    Write-Host 'AGENT_AUTOMATION_DUE_EVENT_IDEMPOTENCY_LEASE_RETRY_ROLE_TENANT_AUDIT=PASS'
    Write-Host 'AGENT_DOMAIN_OUTBOX_ATOMICITY_IDEMPOTENCY_RECURSION_TENANT_WORKFLOW=PASS'
    Write-Host 'AGENT_AUTOMATION_RESTART_AND_CONCURRENT_LEASE=PASS'
    Write-Host 'INITIAL_QUALIFICATION_RETRY_CONFLICT_AUTH_ROLLBACK_CONCURRENCY=PASS'
    Write-Host 'INITIAL_QUALIFICATION_RESTART_PERSISTENCE=PASS'
    Write-Host 'TASK6_STANDING_AUTOMATIC_POLICY_AUTHORIZATION_EXECUTION=PASS'
    Write-Host 'HOSTED_DATABASE_ACCESSED=False'
    Write-Host "MIGRATION_17_SHA256=$hash17"
    Write-Host "MIGRATION_18_SHA256=$hash18"
    Write-Host "MIGRATION_19_SHA256=$hash19"
    Write-Host "MIGRATION_20_SHA256=$hash20"
    Write-Host "MIGRATION_21_SHA256=$hash21"
    Write-Host "MIGRATION_22_SHA256=$hash22"
    Write-Host "MIGRATION_23_SHA256=$hash23"
    Write-Host "MIGRATION_24_SHA256=$hash24"
    Write-Host "MIGRATION_25_SHA256=$hash25"
    Write-Host "MIGRATION_26_SHA256=$hash26"
    Write-Host "MIGRATION_27_SHA256=$hash27"
    Write-Host "MIGRATION_28_SHA256=$hash28"
    Write-Host "MIGRATION_29_SHA256=$hash29"
    Write-Host "MIGRATION_30_SHA256=$hash30"
    Write-Host "MIGRATION_31_SHA256=$hash31"
}
catch {
    $preserveCluster = $true
    Write-Error $_
    throw
}
finally {
    if ($serverStarted) {
        Write-Host 'STAGE=STOP_OWN_TEMPORARY_SERVER'
        & $pgCtl -D $dataFull -m fast -w -t 30 stop
        if ($LASTEXITCODE -ne 0) {
            $preserveCluster = $true
            Write-Warning 'Temporary server did not stop cleanly; its disposable cluster has been preserved for diagnosis.'
        }
    }
    if (-not $preserveCluster -and (Test-Path -LiteralPath $dataFull)) {
        $resolvedData = [IO.Path]::GetFullPath((Resolve-Path -LiteralPath $dataFull).Path)
        $resolvedWithinTemp = $resolvedData.StartsWith($tempFull, [StringComparison]::OrdinalIgnoreCase)
        $resolvedNameValid = [IO.Path]::GetFileName($resolvedData) -like 'scrapescout-agentb-*-data'
        if ($resolvedWithinTemp -and $resolvedNameValid) {
            Write-Host 'STAGE=REMOVE_OWN_DISPOSABLE_CLUSTER'
            Remove-Item -LiteralPath $resolvedData -Recurse -Force
            if (Test-Path -LiteralPath $log) { Remove-Item -LiteralPath $log -Force }
        } else {
            Write-Warning 'Resolved cluster path failed cleanup validation; no files were removed.'
        }
    } elseif ($preserveCluster) {
        Write-Host "DISPOSABLE_CLUSTER_PRESERVED_FOR_DIAGNOSIS=$dataFull"
    }
}
