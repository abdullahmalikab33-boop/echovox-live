# Pack EchoVox extension ZIP (no secrets). Fails if sk-or- / .env leaks into package.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Ext = Join-Path $Root "extension"
$OutDir = Join-Path $Root "out\store"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$hits = Get-ChildItem -Path $Ext -Recurse -File | Select-String -Pattern "sk-or-v1-|OPENROUTER_API_KEY\s*=" -SimpleMatch:$false -ErrorAction SilentlyContinue
if ($hits) {
  Write-Error "REFUSE: secret-like string found in extension/. Will not pack."
  exit 1
}
if (Test-Path (Join-Path $Ext ".env")) {
  Write-Error "REFUSE: extension/.env must not exist"
  exit 1
}
$ver = "0.0.0"
$man = Get-Content (Join-Path $Ext "manifest.json") -Raw | ConvertFrom-Json
$ver = $man.version
$zip = Join-Path $OutDir "echovox-live-$ver.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
# Compress so manifest.json is at zip root (store-ready)
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($Ext, $zip)
Write-Host "Wrote $zip"
Get-Item $zip | Select-Object FullName, Length
