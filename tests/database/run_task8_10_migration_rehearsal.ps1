param([int]$Port = 18849)
$ErrorActionPreference = 'Stop'

$pgBin = 'C:\Program Files\PostgreSQL\17\bin'
$initdb = Join-Path $pgBin 'initdb.exe'
$pgCtl = Join-Path $pgBin 'pg_ctl.exe'
$psql = Join-Path $pgBin 'psql.exe'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$expectedRoot = [IO.Path]::GetFullPath('C:\Users\Admin\Desktop\WebScraping-security-integration')
if ([IO.Path]::GetFullPath($root) -ne $expectedRoot) { throw 'Unexpected repository root; rehearsal aborted.' }
if ($Port -lt 1024 -or $Port -gt 65535) { throw 'Choose a non-privileged loopback port.' }
if ($initdb, $pgCtl, $psql | Where-Object { -not (Test-Path -LiteralPath $_ -PathType Leaf) }) {
    throw 'PostgreSQL 17 server and client utilities are required.'
}
if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) {
    throw "Port $Port is occupied; choose a free loopback port. No server was started."
}

$id = [guid]::NewGuid().ToString('N')
$tempRoot = [IO.Path]::GetFullPath($env:TEMP).TrimEnd('\') + '\'
$clusterPath = [IO.Path]::GetFullPath((Join-Path $env:TEMP "scrapescout-task8-10-$id-data"))
$log = Join-Path $env:TEMP "scrapescout-task8-10-$id-postgres.log"
$database = "scrapescout_task8_10_$($id.Substring(0,12))"
if (-not $clusterPath.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase)) { throw 'Temporary cluster path check failed.' }
$serverStarted = $false

function Invoke-PsqlFile([string]$File) {
    if (-not (Test-Path -LiteralPath $File -PathType Leaf)) { throw "Missing rehearsal input: $([IO.Path]::GetFileName($File))" }
    Write-Host "STAGE=SQL FILE=$([IO.Path]::GetFileName($File))"
    & $psql -X -q -v ON_ERROR_STOP=1 -h 127.0.0.1 -p $Port -U postgres -d $database -f $File
    if ($LASTEXITCODE -ne 0) { throw "psql failed for $([IO.Path]::GetFileName($File)) with exit $LASTEXITCODE" }
}

try {
    Write-Host "TEMPORARY_CLUSTER=$clusterPath"
    Write-Host 'HOSTED_DATABASE_ACCESSED=False'
    Write-Host 'STAGE=INITDB_POSTGRES_17'
    & $initdb -D $clusterPath -U postgres --auth-local=trust --auth-host=trust --encoding=UTF8 --no-locale
    if ($LASTEXITCODE -ne 0) { throw "initdb failed with exit $LASTEXITCODE" }
    Write-Host 'STAGE=START_LOOPBACK_ONLY'
    & $pgCtl -D $clusterPath -l $log -o "-h 127.0.0.1 -p $Port -c listen_addresses=127.0.0.1" -w -t 60 start
    if ($LASTEXITCODE -ne 0) { throw "pg_ctl start failed with exit $LASTEXITCODE" }
    $serverStarted = $true
    $target = & $psql -X -A -t -h 127.0.0.1 -p $Port -U postgres -d postgres -c "SELECT inet_server_addr()::text || '|' || inet_server_port() || '|' || current_setting('server_version_num');"
    $parts = $target.Trim().Split('|')
    if ($LASTEXITCODE -ne 0 -or $parts.Count -ne 3 -or $parts[0] -notin @('127.0.0.1','127.0.0.1/32') -or $parts[1] -ne "$Port" -or -not $parts[2].StartsWith('17')) {
        throw 'The disposable PostgreSQL target could not be verified.'
    }
    Write-Host 'TARGET_VERIFICATION=PASS;POSTGRES=17;BIND=127.0.0.1'
    & $psql -X -v ON_ERROR_STOP=1 -h 127.0.0.1 -p $Port -U postgres -d postgres -c "CREATE DATABASE $database;"
    if ($LASTEXITCODE -ne 0) { throw 'Disposable database creation failed.' }

    Invoke-PsqlFile (Join-Path $root 'tests\database\seed_synthetic_supabase_catalog.sql')
    $baseChain = @(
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
        '20261211_16_team_management_write_rpcs.sql'
    )
    foreach ($name in $baseChain) { Invoke-PsqlFile (Join-Path $root "migrations\$name") }
    Invoke-PsqlFile (Join-Path $root 'backend\src\platforms\proposals\01_organization_platform_events.sql')
    Invoke-PsqlFile (Join-Path $root 'tests\database\task4_team_platform_rehearsal.sql')

    $agentChain = @(
        '20261216_17_agent_action_policies.sql',
        '20261216_18_agent_execution_ledger.sql',
        '20261216_19_reminder_resolution.sql',
        '20261216_20_follow_up_task_updates.sql',
        '20261216_21_team_manager_escalation_authority.sql',
        '20261217_22_company_counteroffer_internal_review.sql',
        '20261217_23_agent_workflow_orchestration.sql',
        '20261217_24_agent_automation_engine.sql',
        '20261217_25_agent_automation_domain_outbox.sql',
        '20261219_26_automated_intake_promotion.sql',
        '20261219_27_automatic_initial_qualification.sql',
        '20261219_28_agent_routine_automatic_execution.sql',
        '20261219_29_agent_automation_provider_budget.sql',
        '20261219_30_agent_one_time_schedule_consumption.sql',
        '20261219_31_agent_one_time_authorization_and_provider_safety.sql',
        '20261220_32_workforce_skill_profiles.sql',
        '20261220_33_team_manager_assignment_scope.sql',
        '20261220_34_team_manager_invitation_scope.sql',
        '20261220_35_agent_admin_read_policies.sql',
        '20261220_36_assistant_conversation_management.sql',
        '20261220_37_multi_admin_email_delivery.sql'
    )
    foreach ($name in $agentChain) { Invoke-PsqlFile (Join-Path $root "migrations\$name") }
    Invoke-PsqlFile (Join-Path $root 'tests\database\team_manager_invitation_workflow.sql')
    Invoke-PsqlFile (Join-Path $root 'tests\database\workforce_assignment_scope.sql')
    Invoke-PsqlFile (Join-Path $root 'tests\database\multi_admin_email_delivery.sql')
    Invoke-PsqlFile (Join-Path $root 'tests\database\multi_admin_email_delivery_postconditions.sql')

    foreach ($name in @(
        '20261220_32_workforce_skill_profiles.sql',
        '20261220_33_team_manager_assignment_scope.sql',
        '20261220_34_team_manager_invitation_scope.sql',
        '20261220_35_agent_admin_read_policies.sql',
        '20261220_36_assistant_conversation_management.sql',
        '20261220_37_multi_admin_email_delivery.sql'
    )) {
        $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root "migrations\$name")).Hash
        Write-Host "SHA256_$($name)=$hash"
    }
    Write-Host 'MIGRATION_CHAIN_01_03_THROUGH_37=PASS'
    Write-Host 'TEAM_MANAGER_INVITATION_ATOMIC_ACCEPTANCE_AUDIT_ROLLBACK=PASS'
    Write-Host 'WORKFORCE_PROFILE_AUDIT_AND_TEAM_ASSIGNMENT_SCOPE_IDEMPOTENCY=PASS'
    Write-Host 'MULTI_ADMIN_ROLE_INVITE_LAST_ADMIN_CONCURRENCY_AND_EMAIL_PREFERENCE=PASS'
    Write-Host 'MULTI_ADMIN_EMAIL_NOTIFICATION_POSTCONDITIONS=PASS'
    Write-Host 'UNAPPROVED_GLOBAL_PRIVILEGE_MIGRATION=EXCLUDED'
} finally {
    if ($serverStarted) {
        Write-Host 'STAGE=STOP_EXACT_DISPOSABLE_SERVER'
        & $pgCtl -D $clusterPath -m fast -w -t 30 stop
        $stopCode = $LASTEXITCODE
        if ($stopCode -eq 0) {
            $resolved = [IO.Path]::GetFullPath($clusterPath)
            if (-not $resolved.StartsWith($tempRoot,[StringComparison]::OrdinalIgnoreCase) -or
                [IO.Path]::GetFileName($resolved) -ne "scrapescout-task8-10-$id-data") { throw 'Cleanup target verification failed.' }
            Remove-Item -LiteralPath $resolved -Recurse -Force
            if (Test-Path -LiteralPath $log) { Remove-Item -LiteralPath $log -Force }
            Write-Host 'DISPOSABLE_CLUSTER_CLEANUP=PASS'
        } else {
            Write-Warning "Could not stop the exact disposable cluster; its data was preserved at $clusterPath"
        }
    }
}
