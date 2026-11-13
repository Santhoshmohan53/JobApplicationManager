# Job Application Manager - Shutdown Script
$ErrorActionPreference = "SilentlyContinue"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $ScriptDir
Set-Location $ProjectDir

Write-Host "=== Stopping Job Application Manager ===" -ForegroundColor Cyan

$PidFile = "$ProjectDir\data\server.pid"
if (Test-Path $PidFile) {
    $ServerPid = Get-Content $PidFile
    if ($ServerPid) {
        Write-Host "[*] Stopping PID $ServerPid..."
        Stop-Process -Id $ServerPid -Force -ErrorAction SilentlyContinue
    }
    Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
}

# Also verify port cleanup
$Port = 8089
if (Test-Path "$ProjectDir\.env") {
    $EnvContent = Get-Content "$ProjectDir\.env"
    foreach ($line in $EnvContent) {
        if ($line -match "^APP_PORT=(\d+)") {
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

Write-Host "=== Job Application Manager Stopped ===" -ForegroundColor Green
