<#
.SYNOPSIS
Stop, recompile, and restart both Dusker backend (Go daemon + Python agent) and frontend (Web Dashboard).
Usage:
  .\scripts\restart.ps1             # Stop, rebuild, and start both
  .\scripts\restart.ps1 -NoBuild    # Restart without recompiling
  .\scripts\restart.ps1 -StopOnly   # Stop both services
#>
param(
    [switch]$NoBuild,
    [switch]$StopOnly,
    [string]$DashboardHost = "127.0.0.1",
    [int]$DashboardPort = 7860
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$DaemonDir = Join-Path $RepoRoot "daemon"
$AgentDir = Join-Path $RepoRoot "agent"
$ConfigPath = Join-Path $RepoRoot "config.yaml"
$ExePath = Join-Path $DaemonDir "bin\duskerd.exe"
$LogDir = Join-Path $RepoRoot "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

Write-Host "[1/4] Stopping running Dusker services..." -ForegroundColor Cyan
Get-Process -Name "duskerd" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process | Where-Object {
    ($_.Name -match "python|dusker|uv") -and ($_.CommandLine -match "dusker.*dashboard")
} | ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
}
Start-Sleep -Milliseconds 600

if ($StopOnly) {
    Write-Host "Dusker daemon and dashboard stopped." -ForegroundColor Yellow
    exit 0
}

if (-not $NoBuild) {
    Write-Host "[2/4] Recompiling Go daemon & syncing Python environment..." -ForegroundColor Cyan
    Push-Location $DaemonDir
    try {
        & go build -o bin/duskerd.exe ./cmd/duskerd
        if ($LASTEXITCODE -ne 0) { throw "go build failed" }
    } finally {
        Pop-Location
    }

    Push-Location $AgentDir
    try {
        & uv sync --python 3.12 --extra dev
        if ($LASTEXITCODE -ne 0) { throw "uv sync failed" }
    } finally {
        Pop-Location
    }
} else {
    Write-Host "[2/4] Skipping build (-NoBuild)." -ForegroundColor DarkGray
}

Write-Host "[3/4] Starting Go daemon (duskerd.exe) & Web Dashboard (http://${DashboardHost}:${DashboardPort})..." -ForegroundColor Cyan
$DaemonLogOut = Join-Path $LogDir "duskerd.out.log"
$DaemonLogErr = Join-Path $LogDir "duskerd.err.log"
$DashLogOut = Join-Path $LogDir "dashboard.out.log"
$DashLogErr = Join-Path $LogDir "dashboard.err.log"

$DaemonProc = Start-Process -FilePath $ExePath `
    -ArgumentList @("-config", "`"$ConfigPath`"", "-agent-dir", "`"$AgentDir`"") `
    -WorkingDirectory $RepoRoot `
    -WindowStyle Hidden `
    -RedirectStandardOutput $DaemonLogOut `
    -RedirectStandardError $DaemonLogErr `
    -PassThru

$PythonExe = Join-Path $AgentDir ".venv\Scripts\python.exe"
$DashProc = Start-Process -FilePath $PythonExe `
    -ArgumentList @("-m", "dusker.cli", "--config", "`"$ConfigPath`"", "dashboard", "--host", $DashboardHost, "--port", "$DashboardPort") `
    -WorkingDirectory $AgentDir `
    -WindowStyle Hidden `
    -RedirectStandardOutput $DashLogOut `
    -RedirectStandardError $DashLogErr `
    -PassThru

Write-Host "[4/4] Verifying live health..." -ForegroundColor Cyan
$HealthUrl = "http://${DashboardHost}:${DashboardPort}/api/health"
$Ready = $false
for ($i = 0; $i -lt 15; $i++) {
    Start-Sleep -Milliseconds 400
    try {
        $health = Invoke-RestMethod -Uri $HealthUrl -TimeoutSec 2
        if ($health.daemon_running) {
            $Ready = $true
            break
        }
    } catch { }
}

if ($Ready) {
    Write-Host "READY: duskerd (PID $($DaemonProc.Id)) & dashboard (PID $($DashProc.Id)) running at http://${DashboardHost}:${DashboardPort}" -ForegroundColor Green
} else {
    Write-Warning "Services started (daemon PID $($DaemonProc.Id), dashboard PID $($DashProc.Id)), but health check did not report ready yet. Check logs in $LogDir"
}
