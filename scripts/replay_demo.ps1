$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

& ".\.venv\Scripts\python.exe" "scripts\replay_demo.py"
