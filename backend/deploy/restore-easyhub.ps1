param(
    [Parameter(Mandatory = $true)]
    [string]$BackupDir,
    [Parameter(Mandatory = $true)]
    [string]$EnvFile,
    [Parameter(Mandatory = $true)]
    [string]$TargetDatabase,
    [Parameter(Mandatory = $true)]
    [string]$TargetStorageDir,
    [string]$MysqlBin = "",
    [string]$DockerContainer = "",
    [string]$DockerMysqlHost = "",
    [int]$DockerMysqlPort = 0,
    [switch]$DockerViaWsl,
    [string]$Python = "",
    [int]$TimeoutSeconds = 3600
)

$ErrorActionPreference = "Stop"
$Helper = Join-Path $PSScriptRoot "easyhub_recovery.py"
if (-not (Test-Path -LiteralPath $Helper)) {
    throw "Recovery helper not found: $Helper"
}

$PythonExe = ""
$Candidates = @(
    $Python,
    (Join-Path (Split-Path -Parent $PSScriptRoot) ".venv\Scripts\python.exe"),
    "python"
)
foreach ($Candidate in $Candidates) {
    if ([string]::IsNullOrWhiteSpace($Candidate)) { continue }
    if (Test-Path -LiteralPath $Candidate) {
        $PythonExe = (Resolve-Path -LiteralPath $Candidate).Path
        break
    }
    $Command = Get-Command $Candidate -ErrorAction SilentlyContinue
    if ($null -ne $Command) {
        $PythonExe = $Command.Source
        break
    }
}
if ([string]::IsNullOrWhiteSpace($PythonExe)) {
    throw "Python executable not found; pass -Python or install project dependencies."
}

$CliArgs = @(
    $Helper,
    "restore",
    "--backup-dir", $BackupDir,
    "--env-file", $EnvFile,
    "--target-database", $TargetDatabase,
    "--target-storage-dir", $TargetStorageDir,
    "--timeout-seconds", [string]$TimeoutSeconds
)
if (-not [string]::IsNullOrWhiteSpace($MysqlBin)) {
    $CliArgs += @("--mysql-bin", $MysqlBin)
}
if (-not [string]::IsNullOrWhiteSpace($DockerContainer)) {
    $CliArgs += @("--docker-container", $DockerContainer)
}
if (-not [string]::IsNullOrWhiteSpace($DockerMysqlHost)) {
    $CliArgs += @("--docker-mysql-host", $DockerMysqlHost)
}
if ($DockerMysqlPort -gt 0) {
    $CliArgs += @("--docker-mysql-port", [string]$DockerMysqlPort)
}
if ($DockerViaWsl) {
    $CliArgs += "--docker-via-wsl"
}

& $PythonExe @CliArgs
if ($LASTEXITCODE -ne 0) {
    throw "EasyHub restore failed with exit code $LASTEXITCODE."
}
