param(
    [switch]$BackendOnly,
    [switch]$FrontendOnly
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
if ($BackendOnly -and $FrontendOnly) {
    throw "Choose one service switch or omit both to start the full terminal."
}
$ListeningPorts = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port

if (-not (Test-Path "$Root\.env") -and (Test-Path "$Root\.env.example")) {
    Copy-Item "$Root\.env.example" "$Root\.env"
    Write-Host "[BloomLite] Created .env from .env.example (zero keys needed for initial run)." -ForegroundColor Cyan
}

if (-not $FrontendOnly -and $ListeningPorts -contains 8000) {
    Write-Warning "Port 8000 is already in use. Skipping API startup."
} elseif (-not $FrontendOnly) {
    Write-Host "[BloomLite] Starting FastAPI Backend on http://127.0.0.1:8000 ..." -ForegroundColor Green
    Get-Command uv -ErrorAction Stop | Out-Null
    $BackendCmd = "uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload"
    Start-Process powershell -WorkingDirectory "$Root\backend" -ArgumentList "-NoExit", "-Command", $BackendCmd
}

if (-not $BackendOnly -and $ListeningPorts -contains 3000) {
    Write-Warning "Port 3000 is already in use. Skipping frontend startup."
} elseif (-not $BackendOnly) {
    Write-Host "[BloomLite] Starting Next.js Super-Terminal on http://localhost:3000 ..." -ForegroundColor Green
    Get-Command pnpm -ErrorAction Stop | Out-Null
    $FrontendCmd = "pnpm --config.verify-deps-before-run=false dev"
    Start-Process powershell -WorkingDirectory "$Root\frontend" -ArgumentList "-NoExit", "-Command", $FrontendCmd
}
