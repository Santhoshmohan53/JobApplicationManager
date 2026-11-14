# Job Application Manager - Startup Script
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $ScriptDir
Set-Location $ProjectDir

$VenvPython = "$ProjectDir\.venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Error "Virtual environment not found. Please run .\scripts\setup.ps1 first."
}

# Read Port from .env or default to 8088
$Port = 8088
if (Test-Path "$ProjectDir\.env") {
    $EnvContent = Get-Content "$ProjectDir\.env"
    foreach ($line in $EnvContent) {
        if ($line -match "^APP_PORT=(\d+)") {
            $Port = $matches[1]
        }
    }
}

Write-Host "=== Starting Job Application Manager on http://127.0.0.1:$Port ===" -ForegroundColor Cyan

# Start Uvicorn process completely independent via WMI Win32_Process
$CommandLine = "`"$VenvPython`" -m uvicorn app.main:app --host 127.0.0.1 --port $Port"
$Result = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
    CommandLine = $CommandLine
    CurrentDirectory = $ProjectDir
}

if ($Result.ReturnValue -ne 0) {
    Write-Error "Failed to start server process. Error code: $($Result.ReturnValue)"
}

$ProcessId = $Result.ProcessId
Start-Sleep -Seconds 2

Set-Content -Path "$ProjectDir\data\server.pid" -Value $ProcessId
Write-Host "[+] Job Application Manager running with PID $ProcessId" -ForegroundColor Green
Write-Host "[+] URL: http://127.0.0.1:$Port" -ForegroundColor Green
