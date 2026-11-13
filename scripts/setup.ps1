# Job Application Manager - Setup Script (PowerShell)
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $ScriptDir
Set-Location $ProjectDir

Write-Host "=== Setting up Job Application Manager ===" -ForegroundColor Cyan

# 1. Check Python
$PythonExe = "py -3.12"
try {
    & py -3.12 --version | Out-Null
} catch {
    $PythonExe = "python"
}
Write-Host "[*] Using Python: $PythonExe"

# 2. Virtual Environment
if (-not (Test-Path "$ProjectDir\.venv")) {
    Write-Host "[*] Creating virtual environment at .venv..."
    & py -3.12 -m venv "$ProjectDir\.venv"
}

$VenvPython = "$ProjectDir\.venv\Scripts\python.exe"

# 3. Install Dependencies
Write-Host "[*] Upgrading pip and installing requirements..."
& $VenvPython -m pip install --upgrade pip
& $VenvPython -m pip install -r "$ProjectDir\requirements.txt"

# 4. Playwright Browser Runtime
Write-Host "[*] Installing Playwright Chromium..."
& $VenvPython -m playwright install chromium

# 5. Environment File
if (-not (Test-Path "$ProjectDir\.env")) {
    Write-Host "[*] Copying .env.example to .env..."
    Copy-Item "$ProjectDir\.env.example" "$ProjectDir\.env"
}

# 6. Initialize Database
Write-Host "[*] Initializing SQLite Database and running migrations..."
& $VenvPython "$ProjectDir\app\database\migrations.py"

Write-Host "=== Setup Completed Successfully! ===" -ForegroundColor Green
Write-Host "You can now run .\scripts\start.ps1 to start the application."
