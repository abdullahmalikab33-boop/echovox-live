# EchoVox Live one-click setup (Windows) — OPTIONAL / LEGACY sidecar
# Daily path is 100% browser: load extension/ in Chrome. Prefer:
#   .\scripts\clean_local_pc.ps1
# This script only keeps the old Python dashboard for power-verify / Contabo labs.
$ErrorActionPreference = "Stop"
$Root = if ($env:ECHOVOX_LIVE_ROOT) { $env:ECHOVOX_LIVE_ROOT } else { Split-Path -Parent $PSScriptRoot }
Set-Location $Root
$env:ECHOVOX_LIVE_ROOT = $Root
Write-Host "NOTE: Browser-only product does not need this. Extension folder = extension\"

function Resolve-PythonLauncher {
  try {
    $v = & py -3 -c "import sys; print(sys.executable)" 2>$null
    if ($LASTEXITCODE -eq 0 -and $v) { return @("py", "-3") }
  } catch {}
  $cmd = Get-Command python -ErrorAction SilentlyContinue
  if ($cmd -and $cmd.Source -notmatch "WindowsApps") {
    return @("python")
  }
  throw "No usable Python. Install Python 3.10+ or enable py launcher."
}

function Test-DashHealth {
  try {
    $r = Invoke-WebRequest -Uri "http://127.0.0.1:8787/api/health" -UseBasicParsing -TimeoutSec 2
    return ($r.StatusCode -eq 200)
  } catch { return $false }
}

$T0 = Get-Date
Write-Host "=== EchoVox Live one-click setup ==="
Write-Host "ROOT=$Root"

$launcher = Resolve-PythonLauncher
Write-Host ("PY_LAUNCHER=" + ($launcher -join " "))

if (-not (Test-Path ".venv")) {
  if ($launcher.Count -ge 2) {
    & $launcher[0] $launcher[1] -m venv .venv
  } else {
    & $launcher[0] -m venv .venv
  }
  if ($LASTEXITCODE -ne 0) { throw "venv create failed" }
}
$py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "missing $py" }
& $py -m pip install -q --upgrade pip
& $py -m pip install -q fastapi uvicorn cryptography pydantic websockets python-multipart
& $py -m pip install -q sounddevice numpy
# WASAPI loopback (Listen tab) — best-effort on Windows
& $py -m pip install -q PyAudioWPatch 2>$null
if ($LASTEXITCODE -ne 0) { Write-Host "WARN: PyAudioWPatch not installed — Listen loopback may be limited" }

New-Item -ItemType Directory -Force -Path ".secrets","out\runtime","docs","dashboard\static","live","scripts" | Out-Null
if (-not (Test-Path ".env")) { New-Item -ItemType File -Path ".env" | Out-Null }

$T1 = Get-Date
$SetupSeconds = [int]($T1 - $T0).TotalSeconds

$T2 = Get-Date
$ActiveUrl = "http://127.0.0.1:8787"
if (-not (Test-DashHealth)) {
  $logOut = Join-Path $Root "out\runtime\dashboard.out.log"
  $logErr = Join-Path $Root "out\runtime\dashboard.err.log"
  Start-Process -FilePath $py -ArgumentList "dashboard\app.py","serve","--host","127.0.0.1","--port","8787" `
    -RedirectStandardOutput $logOut -RedirectStandardError $logErr -WindowStyle Hidden
  Start-Sleep -Milliseconds 800
}

$ok = $false
for ($i = 0; $i -lt 40; $i++) {
  if (Test-DashHealth) { $ok = $true; break }
  Start-Sleep -Milliseconds 250
}
$T3 = Get-Date
$BootSeconds = [int]($T3 - $T2).TotalSeconds

Write-Host "SETUP_SECONDS=$SetupSeconds"
Write-Host "BOOT_SECONDS=$BootSeconds"
Write-Host "ACTIVE_URL=$ActiveUrl"
Write-Host "EXTENSION=Load unpacked from $Root\extension (see extension\README.md)"
if ($ok) {
  Write-Host "STATUS=READY_ADD_KEYS"
  & $py -m dashboard.app doctor
  exit 0
}
Write-Host "STATUS=BOOT_TIMEOUT"
Write-Host "See out\runtime\dashboard.out.log / dashboard.err.log"
exit 1
