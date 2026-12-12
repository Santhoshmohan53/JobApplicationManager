# Job Application Manager - Start LangGraph Server & Continuous Agent Runner
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $ScriptDir
Set-Location $ProjectDir

$VenvPython = "$ProjectDir\.venv\Scripts\python.exe"
$LangGraphExe = "$ProjectDir\.venv\Scripts\langgraph.exe"
if (-not (Test-Path $VenvPython) -or -not (Test-Path $LangGraphExe)) {
    Write-Error "Virtual environment or langgraph CLI not found in .venv."
}

$Port = 2025
if (Test-Path "$ProjectDir\.env") {
    foreach ($line in (Get-Content "$ProjectDir\.env")) {
        if ($line -match "^LANGGRAPH_PORT=(\d+)") {
            $Port = $matches[1]
        }
    }
}

$Startup = New-CimInstance -ClassName Win32_ProcessStartup -Property @{ ShowWindow = [uint16]0 } -ClientOnly

Write-Host "=== Starting LangGraph Agent Server (headless) on http://127.0.0.1:$Port ===" -ForegroundColor Cyan
$ServerCmd = "`"$LangGraphExe`" dev --host 127.0.0.1 --port $Port --no-browser"
$ServerRes = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
    CommandLine = $ServerCmd
    CurrentDirectory = $ProjectDir
    ProcessStartupInformation = $Startup
}
if ($ServerRes.ReturnValue -ne 0) {
    Write-Error "Failed to start langgraph dev server. Error code: $($ServerRes.ReturnValue)"
}
Set-Content -Path "$ProjectDir\data\langgraph_server.pid" -Value $ServerRes.ProcessId

Write-Host "=== Starting Continuous LangGraph Worker Loop (headless) ===" -ForegroundColor Cyan
$RunnerCmd = "`"$VenvPython`" -m app.agent.runner"
$RunnerRes = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
    CommandLine = $RunnerCmd
    CurrentDirectory = $ProjectDir
    ProcessStartupInformation = $Startup
}
if ($RunnerRes.ReturnValue -ne 0) {
    Write-Error "Failed to start continuous agent runner. Error code: $($RunnerRes.ReturnValue)"
}
Set-Content -Path "$ProjectDir\data\agent_runner.pid" -Value $RunnerRes.ProcessId

Start-Sleep -Seconds 2
Write-Host "[+] LangGraph Server PID: $($ServerRes.ProcessId) -> http://127.0.0.1:$Port" -ForegroundColor Green
Write-Host "[+] Native LangGraph Studio UI: https://smith.langchain.com/studio/?baseUrl=http://127.0.0.1:$Port" -ForegroundColor Green
Write-Host "[+] Continuous Agent Runner PID: $($RunnerRes.ProcessId)" -ForegroundColor Green
