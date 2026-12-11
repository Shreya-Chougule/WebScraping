param([int]$Port = 18847)
$ErrorActionPreference = 'Stop'

$pgBin = 'C:\Program Files\PostgreSQL\17\bin'
$initdb = Join-Path $pgBin 'initdb.exe'
$pgCtl = Join-Path $pgBin 'pg_ctl.exe'
$psql = Join-Path $pgBin 'psql.exe'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$required = @($initdb, $pgCtl, $psql)
if ($required | Where-Object { -not (Test-Path -LiteralPath $_ -PathType Leaf) }) {
    throw 'PostgreSQL 17 server and client utilities are required at the standard installation path.'
}
if ($Port -lt 1024 -or $Port -gt 65535) { throw 'Choose a non-privileged local port.' }
if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) {
    throw "Port $Port is already in use; choose another loopback port. No server was started."
}

$id = [guid]::NewGuid().ToString('N')
$tempRoot = [IO.Path]::GetFullPath($env:TEMP).TrimEnd('\') + '\'
$data = Join-Path $env:TEMP "scrapescout-task4-$id-data"
$log = Join-Path $env:TEMP "scrapescout-task4-$id-postgres.log"
$database = "scrapescout_task4_$($id.Substring(0, 12))"
$serverStarted = $false
$clusterPath = [IO.Path]::GetFullPath($data)
if (-not $clusterPath.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Temporary PostgreSQL path verification failed; no data directory was created.'
}
$endpoint = "127.0.0.1:$Port/$database"

function Invoke-PsqlFile([string]$File) {
    if (-not (Test-Path -LiteralPath $File -PathType Leaf)) {
        throw "Required rehearsal file is missing: $([IO.Path]::GetFileName($File))"
    }
    Write-Host "STAGE=RUN_SQL FILE=$([IO.Path]::GetFileName($File))"
    & $psql -X -v ON_ERROR_STOP=1 -h 127.0.0.1 -p $Port -U postgres -d $database -f $File
    if ($LASTEXITCODE -ne 0) { throw "psql failed for $([IO.Path]::GetFileName($File)) with exit $LASTEXITCODE" }
}

try {
    Write-Host "CLUSTER_DATA=$clusterPath"
    Write-Host "LOOPBACK_ENDPOINT=$endpoint"
    Write-Host 'STAGE=INITDB'
    & $initdb -D $clusterPath -U postgres --auth-local=trust --auth-host=trust --encoding=UTF8 --no-locale
    if ($LASTEXITCODE -ne 0) { throw "initdb failed with exit $LASTEXITCODE" }

    Write-Host 'STAGE=START_DISPOSABLE_LOOPBACK_SERVER'
    & $pgCtl -D $clusterPath -l $log -o "-h 127.0.0.1 -p $Port -c listen_addresses=127.0.0.1" -w -t 60 start
    $startExit = $LASTEXITCODE
    if ($startExit -ne 0) {
        & $pgCtl -D $clusterPath status
        $serverStarted = ($LASTEXITCODE -eq 0)
        throw "pg_ctl start failed with exit $startExit; any exact temporary server detected will be stopped during cleanup."
    }
    $serverStarted = $true

    Write-Host 'STAGE=VERIFY_TARGET'
    $target = & $psql -X -A -t -h 127.0.0.1 -p $Port -U postgres -d postgres -c "SELECT inet_server_addr()::text || '|' || inet_server_port() || '|' || current_setting('server_version_num');"
    $targetParts = $target.Trim().Split('|')
    if ($LASTEXITCODE -ne 0 -or $targetParts.Count -ne 3 -or $targetParts[0] -notin @('127.0.0.1', '127.0.0.1/32') -or $targetParts[1] -ne "$Port" -or -not $targetParts[2].StartsWith('17')) {
        throw 'Temporary PostgreSQL target verification failed.'
    }
    Write-Host 'TARGET_CHECK=PASS'

    Write-Host 'STAGE=CREATE_DISPOSABLE_DATABASE'
    & $psql -X -v ON_ERROR_STOP=1 -h 127.0.0.1 -p $Port -U postgres -d postgres -c "CREATE DATABASE $database;"
    if ($LASTEXITCODE -ne 0) { throw 'Disposable CREATE DATABASE failed.' }

    $chain = @(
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
        '20261209_15_qualification_idempotency_version.sql'
    )
    Write-Host 'STAGE=SEED_SYNTHETIC_SUPABASE_BASE_CATALOG'
    Invoke-PsqlFile (Join-Path $root 'tests\database\seed_synthetic_supabase_catalog.sql')
    foreach ($name in $chain) {
        Invoke-PsqlFile (Join-Path $root "migrations\$name")
    }

    Write-Host 'STAGE=APPLY_LOCAL_CANDIDATE_MIGRATION_16'
    Invoke-PsqlFile (Join-Path $root 'migrations\20261211_16_team_management_write_rpcs.sql')
    Write-Host 'STAGE=APPLY_LOCAL_PLATFORM_EVENT_PROPOSAL'
    Invoke-PsqlFile (Join-Path $root 'backend\src\platforms\proposals\01_organization_platform_events.sql')
    Write-Host 'STAGE=TEAM_PLATFORM_ROLE_IDEMPOTENCY_ROLLBACK_AUDIT_TESTS'
    Invoke-PsqlFile (Join-Path $root 'tests\database\task4_team_platform_rehearsal.sql')

    Write-Host 'STAGE=CONCURRENT_TEAM_CREATION_TEST'
    & 'C:\Python313\python.exe' (Join-Path $root 'tests\database\run_team_creation_concurrency.py') --host 127.0.0.1 --port $Port --database $database
    if ($LASTEXITCODE -ne 0) { throw "Concurrent team creation test failed with exit $LASTEXITCODE" }

    $teamHash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'migrations\20261211_16_team_management_write_rpcs.sql')).Hash
    $eventHash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'backend\src\platforms\proposals\01_organization_platform_events.sql')).Hash
    Write-Host 'MIGRATION_CHAIN_01_03_TO_16=PASS'
    Write-Host 'PLATFORM_EVENT_PROPOSAL=PASS'
    Write-Host 'TEAM_AUTHORIZATION_IDEMPOTENCY_AUDIT_ROLLBACK=PASS'
    Write-Host 'EVENT_IDEMPOTENCY_TENANT_ISOLATION_METRICS=PASS'
    Write-Host "MIGRATION_16_SHA256=$teamHash"
    Write-Host "PLATFORM_EVENT_PROPOSAL_SHA256=$eventHash"
    Write-Host 'HOSTED_DATABASE_ACCESSED=False'
}
finally {
    if ($serverStarted) {
        Write-Host 'STAGE=STOP_EXACT_DISPOSABLE_SERVER'
        & $pgCtl -D $clusterPath -m fast -w -t 30 stop
        $stopExit = $LASTEXITCODE
        if ($stopExit -ne 0) { Write-Warning 'Temporary PostgreSQL server did not stop cleanly; its data directory was preserved.' }
        if ($stopExit -eq 0) {
            $resolvedData = [IO.Path]::GetFullPath($clusterPath)
            if (-not $resolvedData.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase) -or
                [IO.Path]::GetFileName($resolvedData) -ne "scrapescout-task4-$id-data") {
                throw 'Refusing to remove a temporary directory outside this rehearsal.'
            }
            if (Test-Path -LiteralPath $resolvedData) {
                Write-Host 'STAGE=REMOVE_EXACT_DISPOSABLE_CLUSTER'
                Remove-Item -LiteralPath $resolvedData -Recurse -Force
            }
            if (Test-Path -LiteralPath $log) { Remove-Item -LiteralPath $log -Force }
        }
    } else {
        $resolvedData = [IO.Path]::GetFullPath($clusterPath)
        if ($resolvedData.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase) -and
            [IO.Path]::GetFileName($resolvedData) -eq "scrapescout-task4-$id-data" -and
            (Test-Path -LiteralPath $resolvedData)) {
            Remove-Item -LiteralPath $resolvedData -Recurse -Force
        }
        if (Test-Path -LiteralPath $log) { Remove-Item -LiteralPath $log -Force }
    }
}
