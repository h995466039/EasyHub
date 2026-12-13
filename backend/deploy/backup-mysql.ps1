param(
    [string]$EnvFile = (Join-Path $PSScriptRoot "easyhub.env"),
    [string]$BackupDir = "",
    [int]$RetentionDays = 14,
    [string]$MysqlBin = "",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Test-Path -LiteralPath $EnvFile)) { throw "Environment file not found: $EnvFile" }
if ([string]::IsNullOrWhiteSpace($BackupDir)) { $BackupDir = Join-Path $Root "var\backups" }

$content = Get-Content -LiteralPath $EnvFile -Raw -Encoding UTF8
$match = [regex]::Match($content, '(?m)^EASYHUB_DB_URL=(.+)$')
if (-not $match.Success) { throw "EASYHUB_DB_URL not found in $EnvFile" }
$url = $match.Groups[1].Value.Trim()
$conn = [regex]::Match($url, '^mysql[^:]*://([^:]+):([^@]+)@([^:/]+):(\d+)/([^?]+)')
if (-not $conn.Success) { throw "Cannot parse MySQL URL in $EnvFile" }
$DbUser = [uri]::UnescapeDataString($conn.Groups[1].Value)
$DbPassword = [uri]::UnescapeDataString($conn.Groups[2].Value)
$DbHost = $conn.Groups[3].Value
$DbPort = $conn.Groups[4].Value
$DbName = $conn.Groups[5].Value

if ([string]::IsNullOrWhiteSpace($MysqlBin)) {
    $found = Get-ChildItem "C:\Program Files\MySQL" -Directory -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending
    foreach ($item in $found) {
        $candidate = Join-Path $item.FullName "bin"
        if (Test-Path -LiteralPath (Join-Path $candidate "mysqldump.exe")) { $MysqlBin = $candidate; break }
    }
}
$Dump = ""
if (-not [string]::IsNullOrWhiteSpace($MysqlBin)) { $Dump = Join-Path $MysqlBin "mysqldump.exe" }

New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$file = Join-Path $BackupDir ("easyhub-{0}.sql" -f $stamp)

if ($DryRun) {
    if ([string]::IsNullOrWhiteSpace($Dump)) { Write-Output "mysqldump: (not found; pass -MysqlBin or install MySQL)" }
    else { Write-Output "mysqldump: $Dump" }
    Write-Output "database: $DbName at $DbHost`:$DbPort as $DbUser"
    Write-Output "backup: $file"
    Write-Output "retention: $RetentionDays days"
    exit 0
}
if (-not (Test-Path -LiteralPath $Dump)) { throw "mysqldump.exe not found at $Dump" }

$env:MYSQL_PWD = $DbPassword
& $Dump --protocol=TCP -h $DbHost -P $DbPort -u $DbUser --single-transaction --routines --events --default-character-set=utf8mb4 --result-file=$file $DbName
if ($LASTEXITCODE -ne 0) { throw "mysqldump failed." }

$cutoff = (Get-Date).AddDays(-$RetentionDays)
Get-ChildItem -LiteralPath $BackupDir -Filter "easyhub-*.sql" | Where-Object { $_.LastWriteTime -lt $cutoff } | Remove-Item -Force
Write-Output "Backup written: $file"
Write-Output "Restore example: mysql --protocol=TCP -h $DbHost -P $DbPort -u $DbUser $DbName < `"$file`""
