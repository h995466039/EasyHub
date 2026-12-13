param(
    [string]$TaskName = "EasyHubAPI",
    [string]$EnvFile = (Join-Path $PSScriptRoot "easyhub.env"),
    [string]$RunAsUser = "SYSTEM",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$RunScript = Join-Path $PSScriptRoot "run-api.ps1"

if (-not (Test-Path -LiteralPath $EnvFile)) {
    throw "Environment file not found: $EnvFile"
}
if (-not (Test-Path -LiteralPath $RunScript)) {
    throw "Run script not found: $RunScript"
}

$PowerShell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$Argument = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{0}" -EnvFile "{1}"' -f $RunScript, $EnvFile
$Action = New-ScheduledTaskAction -Execute $PowerShell -Argument $Argument -WorkingDirectory $Root
$Trigger = New-ScheduledTaskTrigger -AtStartup
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero)
$Principal = New-ScheduledTaskPrincipal -UserId $RunAsUser -LogonType ServiceAccount -RunLevel Highest

if ($DryRun) {
    Write-Output "TaskName: $TaskName"
    Write-Output "Action: $PowerShell $Argument"
    Write-Output "WorkingDirectory: $Root"
    Write-Output "Trigger: AtStartup"
    Write-Output "Principal: $RunAsUser (ServiceAccount, Highest)"
    Write-Output "Register with: powershell -ExecutionPolicy Bypass -File deploy\install-api-task.ps1"
    exit 0
}

$current = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $current.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Administrator privileges are required to register a startup task. Run this script in an elevated PowerShell."
}

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Principal $Principal -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName
Write-Output "Registered and started scheduled task: $TaskName"
Write-Output "Check status: Get-ScheduledTask -TaskName $TaskName | Get-ScheduledTaskInfo"
Write-Output "Logs: $Root\var\logs"
