"""Arbitrary Python and shell script execution tools, strictly gated by core.safety."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from core.paths import get_source_repo_dir
from core.safety import RiskLevel, get_safety_gate


def _resolve_python_executable() -> tuple[str | None, Path | None]:
    """Resolve the real Python interpreter (avoiding Ultron.exe when running frozen)."""
    repo_root = get_source_repo_dir()
    if not getattr(sys, "frozen", False) and sys.executable:
        return sys.executable, repo_root

    candidates: list[Path] = []
    if repo_root is not None:
        candidates.extend(
            [
                repo_root / ".venv" / "Scripts" / "python.exe",
                repo_root / ".venv" / "bin" / "python",
            ]
        )
    for exe in candidates:
        if exe.is_file():
            return str(exe.resolve()), repo_root

    for name in ("python", "python3"):
        found = shutil.which(name)
        if found and "windowsapps" not in found.lower() and Path(found).name.lower() != Path(sys.executable).name.lower():
            return found, repo_root
    return None, repo_root


def _run_subprocess(
    cmd: list[str],
    timeout_seconds: int,
    action_name: str,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    timeout = max(1, min(120, int(timeout_seconds)))
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=flags,
        )
        return {
            "status": "completed",
            "action": action_name,
            "exit_code": proc.returncode,
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip(),
        }
    except subprocess.TimeoutExpired:
        return {
            "status": "timeout",
            "action": action_name,
            "exit_code": -1,
            "stdout": "",
            "stderr": f"Execution exceeded timeout of {timeout}s.",
        }
    except OSError as exc:
        return {
            "status": "error",
            "action": action_name,
            "exit_code": -1,
            "stdout": "",
            "stderr": str(exc),
        }


def run_python_script(code: str, timeout_seconds: int = 30) -> dict[str, Any]:
    """Execute a custom Python script in an isolated subprocess (requires confirmation).

    Args:
        code: Complete Python source code to execute.
        timeout_seconds: Maximum runtime in seconds before termination (default 30).

    Returns:
        Dictionary with status, exit_code, stdout, and stderr.
    """
    gate = get_safety_gate()
    if not gate.confirm(
        "run_python_script",
        "Execute generated Python script?",
        details=code,
        risk_hint=RiskLevel.CONFIRM_REQUIRED,
    ):
        return {
            "status": "cancelled",
            "action": "run_python_script",
            "exit_code": -1,
            "stdout": "",
            "stderr": "User denied confirmation to execute Python script.",
        }

    python_exe, repo_root = _resolve_python_executable()
    if not python_exe:
        return {
            "status": "error",
            "action": "run_python_script",
            "exit_code": -1,
            "stdout": "",
            "stderr": "No Python interpreter found (.venv Python missing; refusing to invoke frozen Ultron.exe).",
        }

    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".py", encoding="utf-8", delete=False
    ) as tmp:
        tmp.write(code)
        tmp_path = Path(tmp.name)

    env = os.environ.copy()
    if repo_root is not None:
        existing_pp = env.get("PYTHONPATH", "")
        repo_str = str(repo_root)
        env["PYTHONPATH"] = f"{repo_str}{os.pathsep}{existing_pp}" if existing_pp else repo_str

    try:
        return _run_subprocess(
            [python_exe, str(tmp_path)],
            timeout_seconds=timeout_seconds,
            action_name="run_python_script",
            cwd=str(repo_root) if repo_root is not None else None,
            env=env,
        )
    finally:
        tmp_path.unlink(missing_ok=True)


def run_shell_command(command: str, timeout_seconds: int = 30) -> dict[str, Any]:
    """Execute a shell command via PowerShell/sh (requires confirmation).

    Args:
        command: Shell command string to execute.
        timeout_seconds: Maximum runtime in seconds before termination (default 30).

    Returns:
        Dictionary with status, exit_code, stdout, and stderr.
    """
    gate = get_safety_gate()
    if not gate.confirm(
        "run_shell_command",
        "Execute shell command?",
        details=command,
        risk_hint=RiskLevel.CONFIRM_REQUIRED,
    ):
        return {
            "status": "cancelled",
            "action": "run_shell_command",
            "exit_code": -1,
            "stdout": "",
            "stderr": "User denied confirmation to execute shell command.",
        }

    if sys.platform == "win32":
        ps_exe = shutil.which("powershell") or "powershell"
        cmd = [ps_exe, "-NoProfile", "-Command", command]
    else:
        sh_exe = shutil.which("bash") or "/bin/sh"
        cmd = [sh_exe, "-c", command]

    return _run_subprocess(
        cmd,
        timeout_seconds=timeout_seconds,
        action_name="run_shell_command",
    )
