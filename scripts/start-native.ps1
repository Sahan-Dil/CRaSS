<#
.SYNOPSIS
  Starts CRaSS Virtual Office natively on Windows (no Docker Desktop overhead).
  Ideal for 16GB RAM laptops running VS Code + target apps simultaneously.
#>
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RepoRoot "backend"
$VenvPython = Join-Path $BackendDir ".venv\Scripts\python.exe"

if (-not (Test-Path (Join-Path $RepoRoot ".env"))) {
    Copy-Item (Join-Path $RepoRoot ".env.example") (Join-Path $RepoRoot ".env")
    Write-Host "[CRaSS] Created .env from .env.example. Edit it to add API keys if needed." -ForegroundColor Yellow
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

Write-Host "[CRaSS] Starting Office Backend on http://localhost:8100 ..." -ForegroundColor Green
Set-Location $BackendDir
& $VenvPython -m uvicorn app.main:app --host 0.0.0.0 --port 8100 --reload
