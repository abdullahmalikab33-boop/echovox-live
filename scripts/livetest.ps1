# EchoVox Live — Windows livetest entry (delegates to Python orchestrator)
param(
  [ValidateSet("windows","vps")]
  [string]$HostMode = "windows"
)
$ErrorActionPreference = "Continue"
$Root = if ($env:ECHOVOX_LIVE_ROOT) { $env:ECHOVOX_LIVE_ROOT } else { Split-Path -Parent $PSScriptRoot }
Set-Location $Root
$env:ECHOVOX_LIVE_ROOT = $Root
Write-Host "=== LIVE_TEST host=$HostMode ROOT=$Root ==="
Write-Host "PRODUCT_CLAIM=local_windows_no_vps"
$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
  Write-Host "Bootstrapping via one_click_setup.ps1..."
  powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "scripts\one_click_setup.ps1")
}
& $Py (Join-Path $Root "scripts\livetest_windows.py")
exit $LASTEXITCODE
