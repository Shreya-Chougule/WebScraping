param([int]$Port = 18819)
$ErrorActionPreference = 'Stop'

$pgBin = 'C:\Program Files\PostgreSQL\17\bin'
$initdb = Join-Path $pgBin 'initdb.exe'
$pgCtl = Join-Path $pgBin 'pg_ctl.exe'
$psql = Join-Path $pgBin 'psql.exe'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$required = @($initdb, $pgCtl, $psql)
if ($required | Where-Object { -not (Test-Path -LiteralPath $_ -PathType Leaf) }) {
    throw 'PostgreSQL 17.12 client/server utilities are required at the standard installation path.'
}
if ($Port -lt 1024 -or $Port -gt 65535) { throw 'Choose a non-privileged local port.' }
if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) {
    throw "Port $Port is already in use; choose a free loopback port. No server was started."
}

$id = [guid]::NewGuid().ToString('N')
$data = Join-Path $env:TEMP "scrapescout-m15-$id-data"
$log = Join-Path $env:TEMP "scrapescout-m15-$id-postgres.log"
$database = "scrapescout_m14_$($id.Substring(0,12))"
$serverStarted = $false
$databaseCreated = $false
$endpoint = "127.0.0.1:$Port/$database"

function Invoke-PsqlFile([string]$File, [string]$DatabaseName = $database) {
    Write-Host "RUN_SQL_FILE=$([IO.Path]::GetFileName($File)) DATABASE=$DatabaseName"
    & $psql -X -v ON_ERROR_STOP=1 -h 127.0.0.1 -p $Port -U postgres -d $DatabaseName -f $File
    if ($LASTEXITCODE -ne 0) { throw "psql failed for $([IO.Path]::GetFileName($File)) with exit $LASTEXITCODE" }
}

try {
    Write-Host "CLUSTER_DATA=$data"
    Write-Host "LOOPBACK_ENDPOINT=$endpoint"
    Write-Host 'STAGE=INITDB'
    & $initdb -D $data -U postgres --auth-local=trust --auth-host=trust --encoding=UTF8 --no-locale
    if ($LASTEXITCODE -ne 0) { throw "initdb failed with exit $LASTEXITCODE" }

    Write-Host 'STAGE=START_LOOPBACK_ONLY_SERVER'
    & $pgCtl -D $data -l $log -o "-h 127.0.0.1 -p $Port -c listen_addresses=127.0.0.1" -w -t 60 start
    if ($LASTEXITCODE -ne 0) { throw "pg_ctl start failed with exit $LASTEXITCODE; inspect the private temp log locally." }
    $serverStarted = $true

    $target = & $psql -X -A -t -h 127.0.0.1 -p $Port -U postgres -d postgres -c "SELECT inet_server_addr()::text || '|' || inet_server_port() || '|' || current_setting('server_version_num');"
    $targetParts = $target.Trim().Split('|')
    if ($LASTEXITCODE -ne 0 -or $targetParts.Count -ne 3 -or $targetParts[0] -notin @('127.0.0.1', '127.0.0.1/32') -or $targetParts[1] -ne "$Port" -or -not $targetParts[2].StartsWith('17')) {
        throw 'Temporary PostgreSQL target verification failed.'
    }
    Write-Host 'TARGET_CHECK=PASS'

    Write-Host 'STAGE=CREATE_DISPOSABLE_DATABASE'
    & $psql -X -v ON_ERROR_STOP=1 -h 127.0.0.1 -p $Port -U postgres -d postgres -c "CREATE DATABASE $database;"
    if ($LASTEXITCODE -ne 0) { throw 'CREATE DATABASE failed.' }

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
        '20261209_15_qualification_idempotency_version.sql'
    )

    Write-Host 'STAGE=SYNTHETIC_SUPABASE_BASE_CATALOG'
    Invoke-PsqlFile (Join-Path $root 'tests\database\seed_synthetic_supabase_catalog.sql')
    foreach ($name in $migrationNames) {
        Invoke-PsqlFile (Join-Path $root "migrations\$name")
    }
    Write-Host 'STAGE=MIGRATION_15_POSTCONDITIONS'
    Invoke-PsqlFile (Join-Path $root 'tests\database\qualification_idempotency_migration15_postconditions.sql')
    Write-Host 'STAGE=ATOMIC_IDEMPOTENCY_ROLLBACK_AUTHORIZATION_WORKFLOW'
    Invoke-PsqlFile (Join-Path $root 'tests\database\qualification_atomic_workflow.sql')
    Write-Host 'STAGE=EXISTING_MIGRATION_14_POSTCONDITIONS'
    Invoke-PsqlFile (Join-Path $root 'tests\database\qualification_atomic_migration14_postconditions.sql')
    Write-Host 'STAGE=CONCURRENCY_TEST'
    & 'C:\Python313\python.exe' (Join-Path $root 'tests\database\run_qualification_atomic_concurrency.py') --host 127.0.0.1 --port $Port --database $database
    if ($LASTEXITCODE -ne 0) { throw "Concurrent persistence test failed with exit $LASTEXITCODE" }

    $migrationHash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'migrations\20261209_15_qualification_idempotency_version.sql')).Hash
    Write-Host 'MIGRATION_CHAIN=PASS'
    Write-Host 'MIGRATION_15_POSTCONDITIONS=PASS'
    Write-Host 'ATOMIC_RETRY_VERSION_CONFLICT_AUTHORIZATION_ROLLBACK=PASS'
    Write-Host "MIGRATION_15_SHA256=$migrationHash"
    Write-Host 'HOSTED_DATABASE_ACCESSED=False'
}
finally {
    if ($serverStarted) {
        Write-Host 'STAGE=STOP_OWN_TEMPORARY_SERVER'
        & $pgCtl -D $data -m fast -w -t 30 stop
        if ($LASTEXITCODE -ne 0) { Write-Warning 'Temporary PostgreSQL server did not stop cleanly; preserve its data directory for safe diagnosis.' }
    }
    if (-not $serverStarted -or $LASTEXITCODE -eq 0) {
        if (Test-Path -LiteralPath $data) {
            Write-Host 'STAGE=REMOVE_OWN_TEMPORARY_CLUSTER'
            Remove-Item -LiteralPath $data -Recurse -Force
        }
        if (Test-Path -LiteralPath $log) { Remove-Item -LiteralPath $log -Force }
    }
}
