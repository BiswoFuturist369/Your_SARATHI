$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Transport = if ($args.Count -gt 0) { $args[0] } else { "stdio" }
& ".\.venv\Scripts\python.exe" -m mcp_server.server --transport $Transport
