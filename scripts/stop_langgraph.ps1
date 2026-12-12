# Job Application Manager - Stop LangGraph Server & Continuous Agent Runner
$ErrorActionPreference = "SilentlyContinue"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $ScriptDir
Set-Location $ProjectDir

Write-Host "=== Stopping LangGraph Server & Continuous Agent Runner ===" -ForegroundColor Cyan

foreach ($pidFileName in @("langgraph_server.pid", "agent_runner.pid")) {
    $PidFile = "$ProjectDir\data\$pidFileName"
    if (Test-Path $PidFile) {
        $ProcId = Get-Content $PidFile
        if ($ProcId) {
            Write-Host "[*] Stopping $pidFileName (PID $ProcId)..."
            Stop-Process -Id $ProcId -Force -ErrorAction SilentlyContinue
        }
        Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
    }
}

$Port = 2025
if (Test-Path "$ProjectDir\.env") {
    foreach ($line in (Get-Content "$ProjectDir\.env")) {
        if ($line -match "^LANGGRAPH_PORT=(\d+)") {
            $Port = $matches[1]
        }
    }
}

$conn = Get-NetTCPConnection -LocalPort $Port -ErrorAction SilentlyContinue
if ($conn) {
    foreach ($c in $conn) {
        if ($c.OwningProcess -and $c.OwningProcess -ne 0 -and $c.OwningProcess -ne 4) {
            Write-Host "[*] Releasing port $Port held by PID $($c.OwningProcess)..."
            Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue
        }
    }
}

Write-Host "=== LangGraph Agent & Server Stopped ===" -ForegroundColor Green
