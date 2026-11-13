# Job Application Manager - Manual Database Backup Script
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $ScriptDir
Set-Location $ProjectDir

$VenvPython = "$ProjectDir\.venv\Scripts\python.exe"

Write-Host "=== Creating Database Backup ===" -ForegroundColor Cyan
& $VenvPython -c "from app.services.backup_service import BackupService; p = BackupService.create_backup(note='cli_script'); print(f'Backup saved: {p}')"
Write-Host "=== Backup Completed ===" -ForegroundColor Green
