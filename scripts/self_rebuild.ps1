<#
.SYNOPSIS
    Safely rebuilds Ultron into a staging directory while running, swaps dist_new\Ultron, and relaunches.
#>
param(
    [int]$ParentPid = 0,
    [switch]$RestartAfter
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

$LogDir = Join-Path $env:APPDATA "Ultron\logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogFile = Join-Path $LogDir "self_rebuild.log"

function Write-BuildLog([string]$Msg) {
    $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $Msg"
    $line | Out-File -FilePath $LogFile -Append -Encoding utf8
}

Write-BuildLog "=== Self-rebuild started (ParentPid=$ParentPid, Restart=$RestartAfter) ==="

$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$QsbExe = Join-Path $RepoRoot ".venv\Scripts\pyside6-qsb.exe"
$PyInstallerExe = Join-Path $RepoRoot ".venv\Scripts\pyinstaller.exe"

if (-not (Test-Path $PyInstallerExe)) {
    Write-BuildLog "ERROR: PyInstaller not found at $PyInstallerExe"
    exit 1
}

try {
    Write-BuildLog "Compiling GLSL shaders..."
    & $QsbExe --qt6 -o (Join-Path $RepoRoot "ui\shaders\orb.frag.qsb") (Join-Path $RepoRoot "ui\shaders\orb.frag")
    & $QsbExe --qt6 -o (Join-Path $RepoRoot "ui\shaders\hologram.frag.qsb") (Join-Path $RepoRoot "ui\shaders\hologram.frag")

    $StagingDist = Join-Path $RepoRoot "dist_new_staging"
    if (Test-Path $StagingDist) {
        Remove-Item -Recurse -Force $StagingDist
    }

    Write-BuildLog "Running PyInstaller into $StagingDist..."
    & $PyInstallerExe --noconfirm --clean --distpath $StagingDist --workpath (Join-Path $RepoRoot "build_new") (Join-Path $RepoRoot "ultron.spec") *>> $LogFile
    if ($LASTEXITCODE -ne 0) {
        Write-BuildLog "ERROR: PyInstaller failed with exit code $LASTEXITCODE"
        exit $LASTEXITCODE
    }

    $StagedApp = Join-Path $StagingDist "Ultron"
    $TargetApp = Join-Path $RepoRoot "dist_new\Ultron"

    if (-not (Test-Path (Join-Path $StagedApp "Ultron.exe"))) {
        Write-BuildLog "ERROR: Staged Ultron.exe missing."
        exit 1
    }

    if ($ParentPid -gt 0) {
        Write-BuildLog "Stopping running Ultron process PID=$ParentPid for clean swap..."
        Stop-Process -Id $ParentPid -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 900
    }
    Get-Process -Name "Ultron" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 600

    if (Test-Path $TargetApp) {
        Remove-Item -Recurse -Force $TargetApp
    }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $TargetApp) | Out-Null
    Move-Item -Path $StagedApp -Destination $TargetApp
    Remove-Item -Recurse -Force $StagingDist -ErrorAction SilentlyContinue

    Write-BuildLog "Swap succeeded -> $TargetApp\Ultron.exe"

    if ($RestartAfter) {
        $ExePath = Join-Path $TargetApp "Ultron.exe"
        Write-BuildLog "Relaunching $ExePath..."
        Start-Process -FilePath $ExePath -WorkingDirectory $TargetApp
    }
    Write-BuildLog "=== Self-rebuild complete ==="
} catch {
    Write-BuildLog "EXCEPTION: $_"
    exit 1
}
