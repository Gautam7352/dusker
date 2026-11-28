# Registers Dusker background daemon in Windows Task Scheduler at user logon
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$ExePath = Join-Path $RepoRoot "daemon\bin\duskerd.exe"
$ConfigPath = Join-Path $RepoRoot "config.yaml"
$AgentDir = Join-Path $RepoRoot "agent"

if (-not (Test-Path $ExePath)) {
    throw "Build duskerd.exe first using: make build-daemon"
}

$Action = New-ScheduledTaskAction -Execute $ExePath -Argument "-config `"$ConfigPath`" -agent-dir `"$AgentDir`"" -WorkingDirectory $RepoRoot
$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)

Register-ScheduledTask -TaskName "DuskerWorklogDaemon" -Action $Action -Trigger $Trigger -Settings $Settings -Force
Write-Host "Registered Windows Task Scheduler job: DuskerWorklogDaemon"
