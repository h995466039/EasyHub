param(
    [string]$TaskName = "EasyHubBackup",
    [string]$EnvFile = (Join-Path $PSScriptRoot "easyhub.env"),
    [string]$BackupDir = "",
    [string]$At = "02:30",
    [int]$RetentionDays = 14,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$BackupScript = Join-Path $PSScriptRoot "backup-mysql.ps1"

if (-not (Test-Path -LiteralPath $EnvFile)) { throw "Environment file not found: $EnvFile" }
if (-not (Test-Path -LiteralPath $BackupScript)) { throw "Backup script not found: $BackupScript" }
if ([string]::IsNullOrWhiteSpace($BackupDir)) { $BackupDir = Join-Path $Root "var\backups" }

$PowerShell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$Argument = '-NoProfile -ExecutionPolicy Bypass -File "{0}" -EnvFile "{1}" -BackupDir "{2}" -RetentionDays {3}' -f $BackupScript, $EnvFile, $BackupDir, $RetentionDays
$Action = New-ScheduledTaskAction -Execute $PowerShell -Argument $Argument -WorkingDirectory $Root
$Trigger = New-ScheduledTaskTrigger -Daily -At $At
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 2)
$Principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest

if ($DryRun) {
    Write-Output "TaskName: $TaskName"
    Write-Output "Action: $PowerShell $Argument"
    Write-Output "Trigger: daily at $At"
    Write-Output "BackupDir: $BackupDir"
    Write-Output "Retention: $RetentionDays days"
    exit 0
}

$current = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $current.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Administrator privileges are required to register a scheduled task."
}
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Principal $Principal -Force | Out-Null
Write-Output "Registered daily backup task: $TaskName at $At"
Write-Output "Backups: $BackupDir"
