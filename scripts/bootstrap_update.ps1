<#
.SYNOPSIS
    One-time bootstrap updater for older Ultron installations (v1.0.0 - v1.2.0).
.DESCRIPTION
    Downloads the latest stable Ultron release from https://github.com/mohammadfawazgoat/Ultron/releases,
    verifies SHA-256 against ultron-update-manifest.json, upgrades the application binaries in place
    while preserving %APPDATA%\Ultron (settings, API key, database, themes), and launches Ultron v1.3.0+.
#>

param(
    [string]$InstallDir = ""
)

$ErrorActionPreference = "Stop"
$Repo = "mohammadfawazgoat/Ultron"
$ApiUrl = "https://api.github.com/repos/$Repo/releases/latest"

Write-Host "Checking $Repo for latest stable release..." -ForegroundColor Cyan
$headers = @{ "User-Agent" = "UltronBootstrap/1.0"; "Accept" = "application/vnd.github+json" }
$release = Invoke-RestMethod -Uri $ApiUrl -Headers $headers -TimeoutSec 20
if ($release.draft -or $release.prerelease) {
    throw "Latest release returned draft/prerelease unexpectedly."
}

$tag = $release.tag_name
$assets = @{}
foreach ($a in $release.assets) {
    $assets[$a.name] = $a.browser_download_url
}

if (-not $assets.ContainsKey("ultron-update-manifest.json")) {
    throw "Release $tag does not contain ultron-update-manifest.json."
}

$tempDir = Join-Path $env:TEMP "ultron_bootstrap_$tag"
New-Item -ItemType Directory -Force -Path $tempDir | Out-Null

$manifestPath = Join-Path $tempDir "ultron-update-manifest.json"
Invoke-WebRequest -Uri $assets["ultron-update-manifest.json"] -OutFile $manifestPath -UseBasicParsing
$manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json

$setupEntry = $manifest.assets | Where-Object { $_.name -eq "Ultron-Setup.exe" } | Select-Object -First 1
if (-not $setupEntry -or -not $assets.ContainsKey("Ultron-Setup.exe")) {
    throw "Ultron-Setup.exe missing in release $tag."
}

$setupPath = Join-Path $tempDir "Ultron-Setup.exe"
Write-Host "Downloading Ultron-Setup.exe ($tag)..." -ForegroundColor Cyan
Invoke-WebRequest -Uri $assets["Ultron-Setup.exe"] -OutFile $setupPath -UseBasicParsing

$actualHash = (Get-FileHash -LiteralPath $setupPath -Algorithm SHA256).Hash.ToLower()
if ($actualHash -ne $setupEntry.sha256.ToLower()) {
    Remove-Item -LiteralPath $setupPath -Force -ErrorAction SilentlyContinue
    throw "SHA-256 verification failed ($actualHash != $($setupEntry.sha256)). Aborted."
}
Write-Host "SHA-256 verified ($actualHash)." -ForegroundColor Green

Get-Process -Name "Ultron" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 700

$argsList = @("/SP-", "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS")
if ($InstallDir) {
    $argsList += "/DIR=$InstallDir"
}

Write-Host "Installing Ultron $tag (user data in %APPDATA%\Ultron is preserved)..." -ForegroundColor Cyan
Start-Process -FilePath $setupPath -ArgumentList $argsList -Wait
Remove-Item -LiteralPath $tempDir -Recurse -Force -ErrorAction SilentlyContinue
Write-Host "Upgrade to Ultron $tag complete! Future updates will apply automatically on startup." -ForegroundColor Green
