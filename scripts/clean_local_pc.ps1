# EchoVox — clean local PC for 100% browser path (no sidecar required)
# Stops dashboard on 8787, clears runtime noise. Does NOT delete API keys or enroll samples.
$ErrorActionPreference = "Continue"
$Root = if ($env:ECHOVOX_LIVE_ROOT) { $env:ECHOVOX_LIVE_ROOT } else { Split-Path -Parent $PSScriptRoot }
Set-Location $Root
$OutDir = Join-Path $Root "out\runtime"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

Write-Host "=== EchoVox local PC clean (browser-only) ==="
Write-Host "ROOT=$Root"

$killed = @()
# Stop listeners on 8787 (old dashboard / sidecar)
try {
  $conns = Get-NetTCPConnection -LocalPort 8787 -State Listen -ErrorAction SilentlyContinue
  foreach ($c in $conns) {
    $procId = $c.OwningProcess
    if ($procId -and $procId -gt 0) {
      try {
        $p = Get-Process -Id $procId -ErrorAction SilentlyContinue
        if ($p) {
          Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
          $killed += @{ pid = $procId; name = $p.ProcessName }
          Write-Host "Stopped PID $procId ($($p.ProcessName)) on :8787"
        }
      } catch {}
    }
  }
} catch {
  Write-Host "WARN: could not query port 8787 ($($_.Exception.Message))"
}

# Stop stale uvicorn/python titled with this project path (best-effort)
try {
  Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object {
      $_.CommandLine -and
      ($_.CommandLine -match "make a job" -or $_.CommandLine -match "echovox") -and
      ($_.CommandLine -match "uvicorn|dashboard\.app|8787")
    } |
    ForEach-Object {
      try {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        $killed += @{ pid = $_.ProcessId; name = $_.Name }
        Write-Host "Stopped related PID $($_.ProcessId)"
      } catch {}
    }
} catch {}

# Clear ephemeral runtime locks / logs noise (keep reports)
$noise = @(
  "dashboard.out.log",
  "dashboard.err.log",
  "live_call.lock",
  "supervisor.lock",
  "browser_bridge.lock"
)
$cleared = @()
foreach ($n in $noise) {
  $p = Join-Path $OutDir $n
  if (Test-Path $p) {
    Remove-Item -Force $p -ErrorAction SilentlyContinue
    $cleared += $n
  }
}

$report = @{
  ok = $true
  mode = "browser_only"
  sidecar_required = $false
  killed = $killed
  cleared = $cleared
  extension_path = (Join-Path $Root "extension")
  next = @(
    "chrome://extensions → Load unpacked → extension folder",
    "Popup: save OpenRouter key + upload clone WAV",
    "Tab Voice ON on YouTube / any tab"
  )
  note = "Python dashboard (.venv) left on disk unused. Delete .venv manually if you want disk back."
  at = (Get-Date).ToString("o")
}
$path = Join-Path $OutDir "browser_only_clean.json"
$report | ConvertTo-Json -Depth 6 | Set-Content -Path $path -Encoding UTF8
Write-Host "Wrote $path"
Write-Host "DONE - use Chrome extension only. No 8787 needed."
