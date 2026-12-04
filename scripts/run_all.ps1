param(
    [switch]$Headed,
    [switch]$Replay
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    Write-Error "Virtual environment not found. Run .\scripts\setup.ps1 first."
}

if ($Headed) {
    $env:PLAYWRIGHT_HEADED = "true"
    $env:PLAYWRIGHT_SLOW_MO_MS = "250"
    Write-Host "[Demo] PLAYWRIGHT_HEADED=true (browser window visible)"
}
if ($Replay) {
    $env:LLM_MODE = "replay"
    Write-Host "[Demo] LLM_MODE=replay (offline deterministic fallback)"
}

Write-Host "Starting Rajya Parivahan Sewa (Demo) Portal on http://127.0.0.1:8001 ..."
$portalProc = Start-Process -FilePath $Py -ArgumentList "portal\app.py" -WorkingDirectory $Root -PassThru

Write-Host "Starting Sarathi Agent Backend + Citizen App on http://127.0.0.1:8000 ..."
$agentProc = Start-Process -FilePath $Py -ArgumentList "agent\main.py" -WorkingDirectory $Root -PassThru

Write-Host ""
Write-Host "=== Sarathi Agent Running ==="
Write-Host "  Citizen App  : http://127.0.0.1:8000"
Write-Host "  Legacy Portal: http://127.0.0.1:8001"
Write-Host "  Eval Report  : http://127.0.0.1:8000/eval-report"
Write-Host "Press Ctrl+C to stop both servers."

try {
    Wait-Process -Id $portalProc.Id, $agentProc.Id
} finally {
    if ($portalProc -and -not $portalProc.HasExited) { Stop-Process -Id $portalProc.Id -Force }
    if ($agentProc -and -not $agentProc.HasExited) { Stop-Process -Id $agentProc.Id -Force }
}
