param(
    [string]$MysqlBin = "",
    [string]$DbHost = "127.0.0.1",
    [int]$Port = 3306,
    [string]$RootUser = "root",
    [string]$RootPassword = "",
    [string]$AppUser = "easyhub",
    [string]$AppPassword = "",
    [string]$Database = "easyhub",
    [string]$EnvFile = (Join-Path $PSScriptRoot "easyhub.env"),
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if ([string]::IsNullOrWhiteSpace($RootPassword)) { $RootPassword = $env:MYSQL_PWD }
if ([string]::IsNullOrWhiteSpace($RootPassword)) {
    throw "Provide -RootPassword or set MYSQL_PWD for the MySQL root account."
}
if ([string]::IsNullOrWhiteSpace($AppPassword)) {
    throw "Provide -AppPassword (at least 12 characters, letters/digits/._- only)."
}
if ($AppPassword.Length -lt 12 -or $AppPassword -notmatch '^[A-Za-z0-9_.-]+$') {
    throw "AppPassword must be at least 12 characters and contain only letters, digits, dot, underscore or hyphen."
}
if ($AppUser -notmatch '^[A-Za-z_][A-Za-z0-9_]*$') { throw "Invalid AppUser." }
if ($Database -notmatch '^[A-Za-z_][A-Za-z0-9_]*$') { throw "Invalid Database." }

if ([string]::IsNullOrWhiteSpace($MysqlBin)) {
    $found = Get-ChildItem "C:\Program Files\MySQL" -Directory -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending
    foreach ($item in $found) {
        $candidate = Join-Path $item.FullName "bin"
        if (Test-Path -LiteralPath (Join-Path $candidate "mysql.exe")) { $MysqlBin = $candidate; break }
    }
}
$Mysql = ""
if (-not [string]::IsNullOrWhiteSpace($MysqlBin)) { $Mysql = Join-Path $MysqlBin "mysql.exe" }
$DbUrl = "mysql+pymysql://{0}:{1}@{2}:{3}/{4}?charset=utf8mb4" -f $AppUser, $AppPassword, $DbHost, $Port, $Database

if ($DryRun) {
    if ([string]::IsNullOrWhiteSpace($Mysql)) { Write-Output "mysql: (not found; pass -MysqlBin or install MySQL)" }
    else { Write-Output "mysql: $Mysql" }
    Write-Output "host: $DbHost port: $Port database: $Database app_user: $AppUser"
    Write-Output "SQL: CREATE DATABASE $Database CHARACTER SET utf8mb4; CREATE USER $AppUser; GRANT ALL ON $Database.*"
    Write-Output "db url: mysql+pymysql://${AppUser}:***@${DbHost}:${Port}/${Database}?charset=utf8mb4"
    Write-Output "alembic: python -m alembic upgrade head"
    Write-Output "env file: $EnvFile"
    exit 0
}

if ([string]::IsNullOrWhiteSpace($MysqlBin) -or -not (Test-Path -LiteralPath $Mysql)) {
    throw "mysql.exe not found. Install MySQL 8 or pass -MysqlBin."
}

$env:MYSQL_PWD = $RootPassword
$SQL = @"
CREATE DATABASE IF NOT EXISTS ``$Database`` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS '$AppUser'@'%' IDENTIFIED BY '$AppPassword';
ALTER USER '$AppUser'@'%' IDENTIFIED BY '$AppPassword';
GRANT ALL PRIVILEGES ON ``$Database``.* TO '$AppUser'@'%';
FLUSH PRIVILEGES;
"@
& $Mysql --protocol=TCP -h $DbHost -P $Port -u $RootUser --default-character-set=utf8mb4 -e $SQL
if ($LASTEXITCODE -ne 0) { throw "MySQL bootstrap failed." }

$template = Join-Path $PSScriptRoot "easyhub.env.example"
if (-not (Test-Path -LiteralPath $EnvFile)) {
    Copy-Item -LiteralPath $template -Destination $EnvFile
    Write-Output "Created env file: $EnvFile"
}
$content = Get-Content -LiteralPath $EnvFile -Raw -Encoding UTF8
$content = [regex]::Replace($content, '(?m)^EASYHUB_DB_URL=.*$', "EASYHUB_DB_URL=$DbUrl")
$content = [regex]::Replace($content, '(?m)^EASYHUB_STORAGE_DIR=.*$', "EASYHUB_STORAGE_DIR=$Root\var\storage")
Set-Content -LiteralPath $EnvFile -Value $content -Encoding UTF8
New-Item -ItemType Directory -Force -Path (Join-Path $Root "var\storage") | Out-Null

$env:EASYHUB_DB_URL = $DbUrl
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python)) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($null -eq $cmd) { throw "Python not found. Create .venv first." }
    $Python = $cmd.Source
}
Write-Output "Running Alembic migrations with $Python ..."
& $Python -m alembic upgrade head
if ($LASTEXITCODE -ne 0) { throw "alembic upgrade head failed." }

Write-Output ""
Write-Output "MySQL is ready."
Write-Output "Env file: $EnvFile"
Write-Output "Next: set EASYHUB_REDIS_URL and EASYHUB_CORS_ORIGINS, then deploy\run-api.ps1 -Foreground"
Write-Output "Install startup task (elevated): powershell -ExecutionPolicy Bypass -File deploy\install-api-task.ps1"
