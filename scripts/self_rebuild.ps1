<#
.SYNOPSIS
    Builds Ultron in a unique staging directory, smoke-tests it, then swaps with rollback.
.DESCRIPTION
    Never deletes the current build before a successful staged build exists. The previous
    app directory is preserved under dist_new as a rollback copy.
#>
param(
    [int]$ParentPid = 0,
    [switch]$RestartAfter
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Split-Path -Parent $PSScriptRoot) | Resolve-Path
Set-Location $RepoRoot

$AppDataRoot = Join-Path $env:APPDATA "Ultron"
$LogDir = Join-Path $AppDataRoot "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogFile = Join-Path $LogDir "self_rebuild.log"
$BuildId = "$(Get-Date -Format 'yyyyMMdd_HHmmss')_$([guid]::NewGuid().ToString('N').Substring(0,8))"
$StagingDist = Join-Path $RepoRoot "dist_new_staging_$BuildId"
$StagingWork = Join-Path $RepoRoot "build_new_staging_$BuildId"
$TargetParent = Join-Path $RepoRoot "dist_new"
$TargetApp = Join-Path $TargetParent "Ultron"
$BackupApp = Join-Path $TargetParent "Ultron.rollback_$BuildId"
$StagedApp = Join-Path $StagingDist "Ultron"

function Write-BuildLog([string]$Message) {
    $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $Message"
    $line | Out-File -FilePath $LogFile -Append -Encoding utf8
}

function Remove-OwnedDirectory([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return }
    $resolved = (Resolve-Path -LiteralPath $Path).Path
    $repoPrefix = $RepoRoot.Path.TrimEnd('\') + '\'
    if (-not $resolved.StartsWith($repoPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to remove a staging path outside the repository: $resolved"
    }
    Remove-Item -LiteralPath $resolved -Recurse -Force
}

Write-BuildLog "=== Staged rebuild started (id=$BuildId, parent=$ParentPid, restart=$RestartAfter) ==="
$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$PyInstallerExe = Join-Path $RepoRoot ".venv\Scripts\pyinstaller.exe"

try {
    if (-not (Test-Path -LiteralPath $PyInstallerExe)) {
        throw "PyInstaller not found at $PyInstallerExe"
    }
    if (-not (Test-Path -LiteralPath $PythonExe)) {
        throw "Project Python not found at $PythonExe"
    }
    foreach ($asset in @("ui\shaders\orb.frag.qsb", "ui\shaders\hologram.frag.qsb", "assets\ultron.ico")) {
        if (-not (Test-Path -LiteralPath (Join-Path $RepoRoot $asset))) {
            throw "Required build asset is missing: $asset"
        }
    }

    Write-BuildLog "Building into unique staging directory $StagingDist"
    & $PyInstallerExe --noconfirm --clean --distpath $StagingDist --workpath $StagingWork (Join-Path $RepoRoot "ultron.spec") *>> $LogFile
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE"
    }
    $StagedExe = Join-Path $StagedApp "Ultron.exe"
    if (-not (Test-Path -LiteralPath $StagedExe)) {
        throw "Staged Ultron.exe was not created."
    }

    Write-BuildLog "Smoke-testing bundled tool loading and UI"
    $ToolSmoke = Start-Process -FilePath $StagedExe -ArgumentList @('--self-check') -WorkingDirectory $StagedApp -PassThru
    if (-not $ToolSmoke.WaitForExit(45000)) {
        Stop-Process -Id $ToolSmoke.Id -Force -ErrorAction SilentlyContinue
        throw "Staged tool-loading smoke test timed out. Existing build was not touched."
    }
    if ($ToolSmoke.ExitCode -ne 0) {
        throw "Staged tool-loading smoke test failed with exit code $($ToolSmoke.ExitCode). Existing build was not touched."
    }

    $Smoke = Start-Process -FilePath $StagedExe -ArgumentList @('--ui-demo', '--demo-ms', '1200') -WorkingDirectory $StagedApp -PassThru
    if (-not $Smoke.WaitForExit(45000)) {
        Stop-Process -Id $Smoke.Id -Force -ErrorAction SilentlyContinue
        throw "Staged UI smoke test timed out. Existing build was not touched."
    }
    if ($Smoke.ExitCode -ne 0) {
        throw "Staged UI smoke test failed with exit code $($Smoke.ExitCode). Existing build was not touched."
    }

    if ($ParentPid -gt 0) {
        $Parent = Get-Process -Id $ParentPid -ErrorAction SilentlyContinue
        if ($Parent) {
            if ($Parent.ProcessName -notin @("Ultron", "python", "pythonw")) {
                throw "Refusing to stop unexpected parent process '$($Parent.ProcessName)' (PID $ParentPid)."
            }
            Write-BuildLog "Stopping only the requesting process PID=$ParentPid for the directory swap."
            Stop-Process -Id $ParentPid -Force -ErrorAction SilentlyContinue
            Start-Sleep -Milliseconds 900
        }
    }

    New-Item -ItemType Directory -Force -Path $TargetParent | Out-Null
    $oldMoved = $false
    try {
        if (Test-Path -LiteralPath $TargetApp) {
            Move-Item -LiteralPath $TargetApp -Destination $BackupApp
            $oldMoved = $true
            Write-BuildLog "Previous build preserved at $BackupApp"
        }
        Move-Item -LiteralPath $StagedApp -Destination $TargetApp
        Write-BuildLog "Staged build promoted to $TargetApp"
    } catch {
        if ($oldMoved -and -not (Test-Path -LiteralPath $TargetApp) -and (Test-Path -LiteralPath $BackupApp)) {
            Move-Item -LiteralPath $BackupApp -Destination $TargetApp
            Write-BuildLog "Swap failed; previous build restored."
        }
        throw
    }

    if ($RestartAfter) {
        Start-Process -FilePath (Join-Path $TargetApp "Ultron.exe") -WorkingDirectory $TargetApp
        Write-BuildLog "Restarted the newly promoted app."
    }
    Write-BuildLog "=== Rebuild succeeded; rollback copy retained at $BackupApp ==="
} catch {
    Write-BuildLog "ERROR: $_"
    throw
} finally {
    Remove-OwnedDirectory $StagingDist
    Remove-OwnedDirectory $StagingWork
}
