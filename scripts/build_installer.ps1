<#
.SYNOPSIS
    Builds the Ultron Windows executable (PyInstaller) and compiles Ultron-Setup.exe (Inno Setup).
#>

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$QsbExe = Join-Path $RepoRoot ".venv\Scripts\pyside6-qsb.exe"
$PyInstallerExe = Join-Path $RepoRoot ".venv\Scripts\pyinstaller.exe"

if (-not (Test-Path $PythonExe)) {
    throw "Virtual environment not found at $PythonExe. Run setup first."
}

Write-Host "[1/4] Checking icon asset..." -ForegroundColor Cyan
$IconPath = Join-Path $RepoRoot "assets\ultron.ico"
if (-not (Test-Path $IconPath)) {
    & $PythonExe (Join-Path $RepoRoot "scripts\generate_icon.py")
}

Write-Host "[2/4] Compiling GLSL shaders for Qt6..." -ForegroundColor Cyan
& $QsbExe --qt6 -o (Join-Path $RepoRoot "ui\shaders\orb.frag.qsb") (Join-Path $RepoRoot "ui\shaders\orb.frag")
& $QsbExe --qt6 -o (Join-Path $RepoRoot "ui\shaders\hologram.frag.qsb") (Join-Path $RepoRoot "ui\shaders\hologram.frag")

Write-Host "[3/4] Packaging Ultron via PyInstaller (ultron.spec -> dist_new)..." -ForegroundColor Cyan
& $PyInstallerExe --noconfirm --clean --distpath (Join-Path $RepoRoot "dist_new") --workpath (Join-Path $RepoRoot "build_new") (Join-Path $RepoRoot "ultron.spec")
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE."
}

Write-Host "[4/4] Compiling Inno Setup installer (installer.iss)..." -ForegroundColor Cyan
$IsccCandidates = @(
    (Get-Command "ISCC.exe" -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 5\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
) | Where-Object { $_ -and (Test-Path $_) }

$IsccExe = $IsccCandidates | Select-Object -First 1

if (-not $IsccExe) {
    Write-Warning "Inno Setup compiler (ISCC.exe) was not found on this machine."
    Write-Host "PyInstaller bundle is ready at: $RepoRoot\dist\Ultron\Ultron.exe" -ForegroundColor Green
    Write-Host "To build dist\Ultron-Setup.exe:" -ForegroundColor Yellow
    Write-Host "  1. Install Inno Setup 6 from https://jrsoftware.org/isdl.php (or: winget install JRSoftware.InnoSetup)"
    Write-Host "  2. Re-run: .\scripts\build_installer.ps1"
    exit 0
}

& $IsccExe (Join-Path $RepoRoot "installer.iss")
if ($LASTEXITCODE -ne 0) {
    throw "ISCC.exe failed with exit code $LASTEXITCODE."
}

Write-Host "Installer built successfully: $RepoRoot\dist\Ultron-Setup.exe" -ForegroundColor Green
