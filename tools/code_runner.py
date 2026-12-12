"""Arbitrary Python and shell script execution tools, strictly gated by core.safety."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from core.safety import RiskLevel, get_safety_gate


def _run_subprocess(
    cmd: list[str], timeout_seconds: int, action_name: str
) -> dict[str, Any]:
    timeout = max(1, min(120, int(timeout_seconds)))
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        proc = subprocess.run(
            cmd,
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

    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".py", encoding="utf-8", delete=False
    ) as tmp:
        tmp.write(code)
        tmp_path = Path(tmp.name)

    try:
        return _run_subprocess(
            [sys.executable, str(tmp_path)],
            timeout_seconds=timeout_seconds,
            action_name="run_python_script",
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
