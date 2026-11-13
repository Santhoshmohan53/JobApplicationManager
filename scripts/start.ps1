# Job Application Manager - Startup Script
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $ScriptDir
Set-Location $ProjectDir

$VenvPython = "$ProjectDir\.venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Error "Virtual environment not found. Please run .\scripts\setup.ps1 first."
}

# Read Port from .env or default to 8089
$Port = 8089
if (Test-Path "$ProjectDir\.env") {
    $EnvContent = Get-Content "$ProjectDir\.env"
    foreach ($line in $EnvContent) {
        if ($line -match "^APP_PORT=(\d+)") {
            $Port = $matches[1]
        }
    }
}

Write-Host "=== Starting Job Application Manager on http://127.0.0.1:$Port ===" -ForegroundColor Cyan

# Start Uvicorn process detached
$Process = Start-Process -FilePath $VenvPython `
    -ArgumentList "-m uvicorn app.main:app --host 127.0.0.1 --port $Port" `
    -WorkingDirectory $ProjectDir `
    -WindowStyle Hidden `
    -PassThru

Start-Sleep -Seconds 2

Set-Content -Path "$ProjectDir\data\server.pid" -Value $Process.Id
Write-Host "[+] Job Application Manager running with PID $($Process.Id)" -ForegroundColor Green
Write-Host "[+] URL: http://127.0.0.1:$Port" -ForegroundColor Green
