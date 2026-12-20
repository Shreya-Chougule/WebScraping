param(
    [Parameter(Mandatory=$true)][string]$Archive,
    [Parameter(Mandatory=$true)][string]$ExpectedSha256,
    [int]$Port = 18855
)
$ErrorActionPreference = 'Stop'

$pgBin = 'C:\Program Files\PostgreSQL\17\bin'
$initdb = Join-Path $pgBin 'initdb.exe'
$pgCtl = Join-Path $pgBin 'pg_ctl.exe'
$psql = Join-Path $pgBin 'psql.exe'
$pgRestore = Join-Path $pgBin 'pg_restore.exe'
$required = @($initdb,$pgCtl,$psql,$pgRestore)
if ($required | Where-Object { -not (Test-Path -LiteralPath $_ -PathType Leaf) }) {
    throw 'PostgreSQL 17 restore utilities are required.'
}
if ($Port -lt 1024 -or $Port -gt 65535) { throw 'Choose a non-privileged test port.' }
if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) {
    throw "Test port $Port is already in use; no database was started."
}

$archiveFull = [IO.Path]::GetFullPath((Resolve-Path -LiteralPath $Archive).Path)
$backupRoot = [IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'ScrapeScout\Backups\Task4')).TrimEnd([IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
if (-not $archiveFull.StartsWith($backupRoot,[StringComparison]::OrdinalIgnoreCase)) {
    throw 'Backup archive is outside the private application backup directory.'
}
$archiveHash = (Get-FileHash -LiteralPath $archiveFull -Algorithm SHA256).Hash
if ($archiveHash -ne $ExpectedSha256.ToUpperInvariant()) { throw 'Backup archive checksum mismatch.' }

$id = [guid]::NewGuid().ToString('N')
$tempRoot = [IO.Path]::GetFullPath($env:TEMP).TrimEnd([IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
$data = Join-Path $env:TEMP "scrapescout-backup-restore-$id-data"
$log = Join-Path $env:TEMP "scrapescout-backup-restore-$id.log"
$db = "scrapescout_backup_$($id.Substring(0,12))"
$dataFull = [IO.Path]::GetFullPath($data)
if (-not $dataFull.StartsWith($tempRoot,[StringComparison]::OrdinalIgnoreCase) -or
    [IO.Path]::GetFileName($dataFull) -ne "scrapescout-backup-restore-$id-data") {
    throw 'Disposable restore path validation failed.'
}
$started = $false
$preserve = $false

try {
    Write-Output 'RESTORE_ARCHIVE_SHA256=PASS'
    Write-Output 'STAGE=INIT_DISPOSABLE_LOCAL_POSTGRESQL_17'
    & $initdb -D $dataFull -U postgres --auth-local=trust --auth-host=trust --encoding=UTF8 --no-locale | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Disposable initdb failed.' }
    & $pgCtl -D $dataFull -l $log -o "-h 127.0.0.1 -p $Port -c listen_addresses=127.0.0.1" -w -t 60 start | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Disposable PostgreSQL startup failed.' }
    $started = $true
    $identity = & $psql -X -A -t -h 127.0.0.1 -p $Port -U postgres -d postgres -c "SELECT inet_server_addr()::text||'|'||inet_server_port()||'|'||current_setting('server_version_num')::integer/10000;"
    if ($LASTEXITCODE -ne 0 -or $identity.Trim() -ne "127.0.0.1/32|$Port|17") { throw 'Disposable restore database identity check failed.' }
    & $psql -X -v ON_ERROR_STOP=1 -h 127.0.0.1 -p $Port -U postgres -d postgres -c "CREATE DATABASE $db;" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Disposable restore database creation failed.' }
    $bootstrap = @"
DO `$roles`$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='anon') THEN CREATE ROLE anon NOLOGIN; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='authenticated') THEN CREATE ROLE authenticated NOLOGIN; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='service_role') THEN CREATE ROLE service_role NOLOGIN; END IF;
END
`$roles`$;
CREATE SCHEMA auth;
CREATE TABLE auth.users (id uuid PRIMARY KEY);
CREATE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql STABLE AS 'SELECT NULL::uuid';
CREATE SCHEMA IF NOT EXISTS extensions;
CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA extensions;
"@
    & $psql -X -v ON_ERROR_STOP=1 -h 127.0.0.1 -p $Port -U postgres -d $db -c $bootstrap | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Synthetic Supabase dependency bootstrap failed.' }

    Write-Output 'STAGE=RESTORE_PUBLIC_APPLICATION_SCHEMA_TO_DISPOSABLE_DATABASE'
    & $pgRestore --exit-on-error --no-owner --no-privileges --schema=public --dbname="host=127.0.0.1 port=$Port user=postgres dbname=$db" $archiveFull
    if ($LASTEXITCODE -ne 0) { throw "Application-scoped local restore failed with exit $LASTEXITCODE." }
    $restored = & $psql -X -A -t -h 127.0.0.1 -p $Port -U postgres -d $db -c "SELECT (SELECT count(*) FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind='r')||'|'||(SELECT count(*) FROM public.organizations)||'|'||(SELECT count(*) FROM public.manual_opportunity_intakes);"
    if ($LASTEXITCODE -ne 0) { throw 'Restored application catalog/data validation query failed.' }
    $parts = $restored.Trim().Split('|')
    if ($parts.Count -ne 3 -or [int]$parts[0] -lt 1) { throw 'Restored application schema did not validate.' }
    Write-Output 'PUBLIC_APPLICATION_SCHEMA_RESTORE=PASS'
    Write-Output "RESTORED_APPLICATION_TABLES=$($parts[0])"
    Write-Output "RESTORED_ORGANIZATION_ROWS=$($parts[1])"
    Write-Output "RESTORED_PRIVATE_INTAKE_ROWS=$($parts[2])"
    Write-Output 'RESTORE_TARGET=DISPOSABLE_LOOPBACK_POSTGRESQL_17'
    Write-Output 'HOSTED_DATABASE_MODIFIED=False'
}
catch {
    $preserve = $true
    Write-Error $_
    throw
}
finally {
    if ($started) {
        & $pgCtl -D $dataFull -m fast -w -t 30 stop | Out-Null
        if ($LASTEXITCODE -ne 0) {
            $preserve = $true
            Write-Warning 'Temporary database did not stop; cluster preserved for diagnosis.'
        }
    }
    if (-not $preserve -and (Test-Path -LiteralPath $dataFull)) {
        $resolved = [IO.Path]::GetFullPath((Resolve-Path -LiteralPath $dataFull).Path)
        if ($resolved.StartsWith($tempRoot,[StringComparison]::OrdinalIgnoreCase) -and
            [IO.Path]::GetFileName($resolved) -eq "scrapescout-backup-restore-$id-data") {
            Remove-Item -LiteralPath $resolved -Recurse -Force
            if (Test-Path -LiteralPath $log) { Remove-Item -LiteralPath $log -Force }
            Write-Output 'DISPOSABLE_RESTORE_CLUSTER_CLEANUP=PASS'
        }
    } elseif ($preserve) {
        Write-Output "DISPOSABLE_RESTORE_CLUSTER_PRESERVED=$dataFull"
    }
}
