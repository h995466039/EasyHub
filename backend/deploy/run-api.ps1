param(
    [string]$EnvFile = (Join-Path $PSScriptRoot "easyhub.env"),
    [switch]$Foreground
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Test-Path -LiteralPath $EnvFile)) {
    throw "Environment file not found: $EnvFile. Copy deploy\easyhub.env.example to deploy\easyhub.env and edit it."
}

Get-Content -LiteralPath $EnvFile -Encoding UTF8 | ForEach-Object {
    $line = $_.Trim()
    if ($line.Length -eq 0 -or $line.StartsWith("#")) { return }
    $idx = $line.IndexOf("=")
    if ($idx -lt 1) { return }
    $name = $line.Substring(0, $idx).Trim()
    $value = $line.Substring($idx + 1).Trim()
    [Environment]::SetEnvironmentVariable($name, $value, "Process")
}

$HostAddr = $env:EASYHUB_HOST
if ([string]::IsNullOrWhiteSpace($HostAddr)) { $HostAddr = "127.0.0.1" }
$Port = $env:EASYHUB_PORT
if ([string]::IsNullOrWhiteSpace($Port)) { $Port = "8000" }
$Workers = $env:EASYHUB_WORKERS
if ([string]::IsNullOrWhiteSpace($Workers)) { $Workers = "4" }

$Storage = $env:EASYHUB_STORAGE_DIR
if (-not [string]::IsNullOrWhiteSpace($Storage)) {
    New-Item -ItemType Directory -Force -Path $Storage | Out-Null
}
$LogDir = Join-Path $Root "var\logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$Log = Join-Path $LogDir ("api-" + (Get-Date -Format "yyyyMMdd") + ".log")

$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python)) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($null -eq $cmd) { throw "Python not found. Create .venv or install Python 3.12+." }
    $Python = $cmd.Source
}

$Arguments = @(
    "-m", "uvicorn", "app.main:app",
    "--host", $HostAddr,
    "--port", $Port,
    "--workers", $Workers,
    "--proxy-headers",
    "--forwarded-allow-ips", "127.0.0.1"
)

function Write-Log([string]$Message) {
    $line = "[{0}] {1}" -f (Get-Date -Format "o"), $Message
    Add-Content -LiteralPath $Log -Value $line -Encoding UTF8
}

function Invoke-Api([string[]]$ApiArguments) {
    # Windows PowerShell 5.1 turns native stderr into ErrorRecord objects.
    # With ErrorActionPreference=Stop that would kill the wrapper on uvicorn's
    # first INFO line, so relax it only around the native process.
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $Python @ApiArguments 2>&1 | ForEach-Object { Write-Log $_ }
    $code = $LASTEXITCODE
    $ErrorActionPreference = $previous
    return $code
}

Write-Log ("starting: {0} {1}" -f $Python, ($Arguments -join " "))
Write-Log ("env: EASYHUB_ENV={0} host={1} port={2} workers={3}" -f $env:EASYHUB_ENV, $HostAddr, $Port, $Workers)

if ($Foreground) {
    $code = Invoke-Api $Arguments
    exit $code
}

while ($true) {
    $code = Invoke-Api $Arguments
    Write-Log ("uvicorn exited with code {0}; restarting in 5 seconds" -f $code)
    Start-Sleep -Seconds 5
}
