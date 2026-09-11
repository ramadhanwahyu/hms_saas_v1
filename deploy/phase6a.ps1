param(
    [ValidateSet('Verify', 'Down')]
    [string]$Action = 'Verify'
)

$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$stateDirectory = Join-Path $projectRoot '.phase6a'
$backupDirectory = Join-Path $stateDirectory 'backups'
$statePath = Join-Path $stateDirectory 'state.json'
$composeFiles = @(
    '-f', (Join-Path $projectRoot 'compose.yaml'),
    '-f', (Join-Path $projectRoot 'compose.phase6a.yaml')
)

function Invoke-Compose {
    param([string[]]$Arguments)
    & docker compose @composeFiles @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose gagal: $($Arguments -join ' ')"
    }
}

function Read-Compose {
    param([string[]]$Arguments)
    $result = & docker compose @composeFiles @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose gagal: $($Arguments -join ' ')"
    }
    return (($result | Out-String).Trim())
}

function Ensure-Role {
    param(
        [string]$Role,
        [string]$Password,
        [bool]$CanCreateDatabase
    )
    if ($Role -notmatch '^[a-z0-9_]+$' -or $Password -notmatch '^[A-Za-z0-9_-]+$') {
        throw 'Identitas PostgreSQL fase 6A tidak valid.'
    }
    Invoke-Compose -Arguments @(
        'exec', '-T', 'postgres', 'psql', '-U', 'phase6a_admin', '-d', 'postgres',
        '-v', 'ON_ERROR_STOP=1', '-c',
        "DO `$phase6a`$ BEGIN CREATE ROLE $Role LOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END `$phase6a`$;"
    )
    $createDatabase = if ($CanCreateDatabase) { 'CREATEDB' } else { 'NOCREATEDB' }
    Invoke-Compose -Arguments @(
        'exec', '-T', 'postgres', 'psql', '-U', 'phase6a_admin', '-d', 'postgres',
        '-v', 'ON_ERROR_STOP=1', '-c',
        "ALTER ROLE $Role WITH LOGIN PASSWORD '$Password' NOSUPERUSER $createDatabase NOCREATEROLE"
    )
}

function Ensure-Database {
    param([string]$Database, [string]$Owner)
    if ($Database -notmatch '^[a-z0-9_]+$' -or $Owner -notmatch '^[a-z0-9_]+$') {
        throw 'Nama database PostgreSQL fase 6A tidak valid.'
    }
    $exists = Read-Compose -Arguments @(
        'exec', '-T', 'postgres', 'psql', '-U', 'phase6a_admin', '-d', 'postgres',
        '-Atc', "SELECT 1 FROM pg_database WHERE datname = '$Database'"
    )
    if ($exists -ne '1') {
        Invoke-Compose -Arguments @(
            'exec', '-T', 'postgres', 'createdb', '-U', 'phase6a_admin',
            '--owner', $Owner, $Database
        )
    }
}

Set-Location $projectRoot
New-Item -ItemType Directory -Force -Path $backupDirectory | Out-Null

if (-not (Test-Path -LiteralPath $statePath)) {
    $state = [ordered]@{
        AdminPassword = 'p6a_admin_' + [Guid]::NewGuid().ToString('N')
        DatabasePassword = 'p6a_app_' + [Guid]::NewGuid().ToString('N')
        DjangoSecret = 'p6a_django_' + [Guid]::NewGuid().ToString('N') + [Guid]::NewGuid().ToString('N')
    }
    $state | ConvertTo-Json | Set-Content -LiteralPath $statePath -Encoding UTF8
}
$state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json

$env:COMPOSE_PROJECT_NAME = 'hms_phase6a'
$env:PHASE6A_ADMIN_PASSWORD = $state.AdminPassword
$env:PHASE6A_DB_PASSWORD = $state.DatabasePassword
$env:PHASE6A_DJANGO_SECRET_KEY = $state.DjangoSecret
$env:HMS_DOMAIN = 'localhost'
$env:HMS_TLS_DIRECTORY = (Join-Path $stateDirectory 'tls')
$env:HMS_RELEASE_TAG = 'phase6a-local'

& docker version *> $null
if ($LASTEXITCODE -ne 0) {
    throw 'Docker Engine belum dapat diakses. Pastikan Docker Desktop berstatus Engine running.'
}

if ($Action -eq 'Down') {
    Invoke-Compose -Arguments @('down', '--remove-orphans')
    Write-Host 'Container fase 6A dihentikan; volume PostgreSQL dan bukti lokal dipertahankan.'
    exit 0
}

Write-Host '[1/8] Validasi Compose dan build image aplikasi'
Invoke-Compose -Arguments @('config', '--quiet')
Invoke-Compose -Arguments @('build', 'web')

Write-Host '[2/8] Jalankan PostgreSQL 16 dan siapkan role terpisah'
Invoke-Compose -Arguments @('up', '-d', '--wait', 'postgres')
Ensure-Role -Role 'hms_phase6a' -Password $state.DatabasePassword -CanCreateDatabase $false
Ensure-Role -Role 'hms_phase6a_test' -Password $state.DatabasePassword -CanCreateDatabase $true
Ensure-Database -Database 'hms_phase6a' -Owner 'hms_phase6a'
Ensure-Database -Database 'hms_phase6a_testroot' -Owner 'hms_phase6a_test'

Write-Host '[3/8] Jalankan migration dan pemeriksaan konfigurasi produksi'
Invoke-Compose -Arguments @('run', '--rm', 'web', 'python', 'manage.py', 'migrate', '--noinput')
Invoke-Compose -Arguments @('run', '--rm', 'web', 'python', 'manage.py', 'migrate', '--check')
Invoke-Compose -Arguments @('run', '--rm', 'web', 'python', 'manage.py', 'makemigrations', '--check', '--dry-run')
Invoke-Compose -Arguments @('run', '--rm', 'web', 'python', 'manage.py', 'check', '--deploy', '--fail-level', 'WARNING')
Invoke-Compose -Arguments @('run', '--rm', 'web', 'python', '-m', 'pip', 'check')

Write-Host '[4/8] Jalankan seluruh test pada PostgreSQL, termasuk concurrency'
# Django memakai prefiks `test_` untuk database sementara. Bersihkan sisa run
# yang terputus agar verifikasi dapat dijalankan ulang tanpa prompt interaktif.
Invoke-Compose -Arguments @(
    'exec', '-T', 'postgres', 'dropdb', '-U', 'phase6a_admin',
    '--if-exists', '--force', 'test_hms_phase6a_testroot'
)
Invoke-Compose -Arguments @(
    'run', '--rm',
    '-e', 'DJANGO_DEBUG=true',
    '-e', 'DJANGO_DB_NAME=hms_phase6a_testroot',
    '-e', 'DJANGO_DB_USER=hms_phase6a_test',
    'web', 'python', 'manage.py', 'test'
)

Write-Host '[5/8] Kumpulkan static dan verifikasi runtime PDF'
Invoke-Compose -Arguments @('run', '--rm', 'web', 'python', 'manage.py', 'collectstatic', '--noinput')
Invoke-Compose -Arguments @(
    'run', '--rm', '--entrypoint', 'python', 'web', '-c',
    "from weasyprint import HTML; assert HTML(string='<p>Phase 6A PDF</p>').write_pdf().startswith(b'%PDF')"
)

Write-Host '[6/8] Buat data sentinel, backup, checksum, dan restore drill'
Invoke-Compose -Arguments @(
    'run', '--rm', 'web', 'python', 'manage.py', 'shell', '-c',
    "from core.models import Hotel; Hotel.objects.get_or_create(name='Phase 6A Restore Sentinel', defaults={'address':'Synthetic','phone':'0','email':'phase6a@example.invalid'})"
)
$backupPath = Join-Path $backupDirectory 'phase6a.dump'
$checksumPath = $backupPath + '.sha256'
foreach ($path in @($backupPath, $checksumPath)) {
    if (Test-Path -LiteralPath $path) {
        Remove-Item -LiteralPath $path -Force
    }
}
Invoke-Compose -Arguments @(
    'exec', '-T', '-e', "PGPASSWORD=$($state.DatabasePassword)", 'postgres',
    'pg_dump', '-U', 'hms_phase6a', '-d', 'hms_phase6a', '--format=custom',
    '--no-owner', '--no-acl', '--file=/phase6a-backups/phase6a.dump'
)
$checksum = (Get-FileHash -LiteralPath $backupPath -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -LiteralPath $checksumPath -Value $checksum -Encoding ascii
Invoke-Compose -Arguments @(
    'exec', '-T', 'postgres', 'dropdb', '-U', 'phase6a_admin',
    '--if-exists', '--force', 'hms_restore_phase6a'
)
Invoke-Compose -Arguments @(
    'exec', '-T', 'postgres', 'createdb', '-U', 'phase6a_admin',
    '--owner', 'hms_phase6a', 'hms_restore_phase6a'
)
Invoke-Compose -Arguments @(
    'exec', '-T', '-e', "PGPASSWORD=$($state.DatabasePassword)", 'postgres',
    'pg_restore', '-U', 'hms_phase6a', '-d', 'hms_restore_phase6a',
    '--exit-on-error', '--single-transaction', '--no-owner', '--no-acl',
    '/phase6a-backups/phase6a.dump'
)
Invoke-Compose -Arguments @(
    'run', '--rm', '-e', 'DJANGO_DB_NAME=hms_restore_phase6a',
    'web', 'python', 'manage.py', 'migrate', '--check'
)
Invoke-Compose -Arguments @(
    'run', '--rm', '-e', 'DJANGO_DB_NAME=hms_restore_phase6a',
    'web', 'python', 'manage.py', 'shell', '-c',
    "from core.models import Hotel; assert Hotel.objects.filter(name='Phase 6A Restore Sentinel').count() == 1"
)

Write-Host '[7/8] Jalankan Gunicorn dan health check internal'
Invoke-Compose -Arguments @('up', '-d', '--wait', 'web')
Invoke-Compose -Arguments @('exec', '-T', 'web', 'python', 'deploy/phase6a_smoke.py')
Invoke-Compose -Arguments @(
    'exec', '-T', 'web', 'python', '-c',
    "from pathlib import Path; assert Path('/app/staticfiles/css/style.css').is_file(); assert Path('/app/staticfiles/images/branding/sohib-hotel-logo.png').is_file()"
)

Write-Host '[8/8] Ringkasan service'
Invoke-Compose -Arguments @('ps')
Write-Host "FASE 6A LULUS. Backup dan checksum berada di $backupDirectory"
