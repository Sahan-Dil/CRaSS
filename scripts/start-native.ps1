<#
.SYNOPSIS
  Starts CRaSS Virtual Office (Chatbot + Embedded Office Floorplan + Tasks UI)
  natively on Windows in ONE lightweight process (~200MB RAM, no Docker overhead).
#>
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RepoRoot "backend"
$FrontendDir = Join-Path $RepoRoot "frontend"
$FrontendDist = Join-Path $FrontendDir "dist\index.html"
$VenvPython = Join-Path $BackendDir ".venv\Scripts\python.exe"

# Ensure freshly installed agy (Google One Pro) & claude (Claude Code Pro) CLIs are always on PATH
$env:Path = "$env:LOCALAPPDATA\agy\bin;$env:USERPROFILE\.local\bin;$env:Path"

# Stop any stale CRaSS server already listening on port 8100 so updates always load cleanly
$existing = Get-NetTCPConnection -LocalPort 8100 -State Listen -ErrorAction SilentlyContinue
foreach ($conn in $existing) {
    if ($conn.OwningProcess -and $conn.OwningProcess -ne $PID) {
        Write-Host "[CRaSS] Stopping previous server on port 8100 (PID $($conn.OwningProcess))..." -ForegroundColor Yellow
        Stop-Process -Id $conn.OwningProcess -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 400
    }
}

if (-not (Test-Path (Join-Path $RepoRoot ".env"))) {
    Copy-Item (Join-Path $RepoRoot ".env.example") (Join-Path $RepoRoot ".env")
    Write-Host "[CRaSS] Created .env from .env.example. Add free/paid API keys or Pro toggles anytime." -ForegroundColor Yellow
}

if (-not (Test-Path $VenvPython)) {
    Write-Host "[CRaSS] Creating backend virtual environment..." -ForegroundColor Cyan
    if (Get-Command py -ErrorAction SilentlyContinue) {
        py -3.14 -m venv (Join-Path $BackendDir ".venv") 2>$null
        if (-not (Test-Path $VenvPython)) { python -m venv (Join-Path $BackendDir ".venv") }
    } else {
        python -m venv (Join-Path $BackendDir ".venv")
    }
    & $VenvPython -m pip install --upgrade pip
    & $VenvPython -m pip install -r (Join-Path $BackendDir "requirements.txt")
}

if (-not (Test-Path $FrontendDist)) {
    Write-Host "[CRaSS] Building local Web UI bundle (one-time setup)..." -ForegroundColor Cyan
    Set-Location $FrontendDir
    npm.cmd install
    npm.cmd run build
}

Write-Host "[CRaSS] Launching CRaSS Chatbot & Virtual Office UI at http://localhost:8100 ..." -ForegroundColor Green
Start-Process "http://localhost:8100"
Set-Location $BackendDir
& $VenvPython -m uvicorn app.main:app --host 0.0.0.0 --port 8100
