<#
.SYNOPSIS
    Builds Ultron (PyInstaller), portable zip, Inno Setup installer, and signed update manifest.
#>

param(
    [string]$Version = ""
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$QsbExe = Join-Path $RepoRoot ".venv\Scripts\pyside6-qsb.exe"
$PyInstallerExe = Join-Path $RepoRoot ".venv\Scripts\pyinstaller.exe"

if (-not (Test-Path $PythonExe)) {
    throw "Virtual environment not found at $PythonExe. Run setup first."
}

if (-not $Version) {
    $Version = (& $PythonExe -c "from core.version import APP_VERSION; print(APP_VERSION)").Trim()
}

Write-Host "[1/6] Checking icon asset..." -ForegroundColor Cyan
$IconPath = Join-Path $RepoRoot "assets\ultron.ico"
if (-not (Test-Path $IconPath)) {
    & $PythonExe (Join-Path $RepoRoot "scripts\generate_icon.py")
}

Write-Host "[2/6] Checking compiled GLSL shaders for Qt6..." -ForegroundColor Cyan
$OrbQsb = Join-Path $RepoRoot "ui\shaders\orb.frag.qsb"
$HoloQsb = Join-Path $RepoRoot "ui\shaders\hologram.frag.qsb"
if (-not (Test-Path $OrbQsb)) {
    & $QsbExe --qt6 -o $OrbQsb (Join-Path $RepoRoot "ui\shaders\orb.frag")
}
if (-not (Test-Path $HoloQsb)) {
    & $QsbExe --qt6 -o $HoloQsb (Join-Path $RepoRoot "ui\shaders\hologram.frag")
}

Write-Host "[3/6] Packaging Ultron v$Version via PyInstaller (ultron.spec -> dist_new)..." -ForegroundColor Cyan
& $PyInstallerExe --noconfirm --clean --distpath (Join-Path $RepoRoot "dist_new") --workpath (Join-Path $RepoRoot "build_new") (Join-Path $RepoRoot "ultron.spec")
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE."
}

$DistExe = Join-Path $RepoRoot "dist_new\Ultron\Ultron.exe"
Write-Host "[4/6] Smoke-testing packaged Ultron.exe..." -ForegroundColor Cyan
$selfCheck = Start-Process -FilePath $DistExe -ArgumentList @("--self-check") -WorkingDirectory (Split-Path -Parent $DistExe) -Wait -PassThru
if ($selfCheck.ExitCode -ne 0) {
    throw "Packaged Ultron.exe --self-check failed with exit code $($selfCheck.ExitCode)."
}
$uiSmoke = Start-Process -FilePath $DistExe -ArgumentList @("--ui-demo", "--demo-ms", "1500") -WorkingDirectory (Split-Path -Parent $DistExe) -Wait -PassThru
if ($uiSmoke.ExitCode -ne 0) {
    throw "Packaged Ultron.exe --ui-demo failed with exit code $($uiSmoke.ExitCode)."
}

New-Item -ItemType Directory -Force -Path (Join-Path $RepoRoot "dist") | Out-Null

Write-Host "[5/6] Building portable ZIP & Inno Setup installer..." -ForegroundColor Cyan
$ZipPath = Join-Path $RepoRoot "dist\Ultron-win64.zip"
& $PythonExe -c "
import pathlib, zipfile
src = pathlib.Path(r'dist_new\Ultron').resolve()
dst = pathlib.Path(r'$ZipPath').resolve()
if dst.exists(): dst.unlink()
with zipfile.ZipFile(dst, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
    for p in sorted(src.rglob('*')):
        if p.is_file():
            zf.write(p, p.relative_to(src).as_posix())
print('Wrote ZIP:', dst, dst.stat().st_size, 'bytes')
"
if ($LASTEXITCODE -ne 0) {
    throw "Failed to create Ultron-win64.zip"
}

$IsccCandidates = @(
    (Get-Command "ISCC.exe" -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 5\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
) | Where-Object { $_ -and (Test-Path $_) }

$IsccExe = $IsccCandidates | Select-Object -First 1
if (-not $IsccExe) {
    Write-Warning "Inno Setup compiler (ISCC.exe) was not found. Ultron-win64.zip is ready at $ZipPath"
    exit 0
}

& $IsccExe "/DMyAppVersion=$Version" (Join-Path $RepoRoot "installer.iss")
if ($LASTEXITCODE -ne 0) {
    throw "ISCC.exe failed with exit code $LASTEXITCODE."
}

$SetupExe = Join-Path $RepoRoot "dist\Ultron-Setup.exe"
Write-Host "[6/6] Generating SHA256SUMS and signed update manifest..." -ForegroundColor Cyan
$PrivKey = Join-Path $env:APPDATA "Ultron\keys\release_signing_ed25519.pem"
if (Test-Path -LiteralPath $PrivKey) {
    & $PythonExe -c "
import pathlib
from core.updater import generate_signed_release_manifest, sha256_file
setup = pathlib.Path(r'$SetupExe')
zfile = pathlib.Path(r'$ZipPath')
manifest = pathlib.Path(r'dist\ultron-update-manifest.json')
generate_signed_release_manifest(r'$Version', [setup, zfile], pathlib.Path(r'$PrivKey'), manifest)
sums = [f'{sha256_file(p)}  {p.name}' for p in (setup, zfile, manifest)]
pathlib.Path(r'dist\SHA256SUMS.txt').write_text('\n'.join(sums) + '\n', encoding='utf-8')
print('Signed manifest & SHA256SUMS written cleanly.')
"
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to sign update manifest."
    }
} else {
    Write-Warning "Signing key not found at $PrivKey; skipping signed manifest generation."
}

Write-Host "Release artifacts ready in: $RepoRoot\dist" -ForegroundColor Green
Get-ChildItem (Join-Path $RepoRoot "dist") | Format-Table Name, Length -AutoSize
