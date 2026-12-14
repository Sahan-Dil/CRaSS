<#
.SYNOPSIS
  Configures Ollama on Windows with Intel Iris Xe Vulkan acceleration and pulls
  lightweight coding models tailored for 16GB RAM laptops.
  Run only after Ollama is installed.
#>
$ErrorActionPreference = "Stop"

if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
    Write-Host "[ERROR] Ollama is not installed yet. Install via: winget install Ollama.Ollama" -ForegroundColor Red
    exit 1
}

Write-Host "[CRaSS] Enabling Vulkan iGPU offloading for Intel Iris Xe..." -ForegroundColor Cyan
[Environment]::SetEnvironmentVariable("OLLAMA_VULKAN", "1", "User")
[Environment]::SetEnvironmentVariable("OLLAMA_IGPU_ENABLE", "1", "User")
[Environment]::SetEnvironmentVariable("OLLAMA_MAX_LOADED_MODELS", "1", "User")
[Environment]::SetEnvironmentVariable("OLLAMA_KEEP_ALIVE", "5m", "User")

$env:OLLAMA_VULKAN = "1"
$env:OLLAMA_IGPU_ENABLE = "1"

Write-Host "[CRaSS] Pulling Tier 1 lightweight coder model (qwen2.5-coder:3b ~2.0GB)..." -ForegroundColor Cyan
ollama pull qwen2.5-coder:3b

Write-Host "[CRaSS] Done! Restart Ollama tray app so User env vars take effect, then verify with: ollama ps" -ForegroundColor Green
