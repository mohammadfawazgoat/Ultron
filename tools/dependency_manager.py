"""Explicit, confirmation-gated Python dependency installation for the checkout."""

from __future__ import annotations

import importlib.metadata
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from core.dev_changelog import append_development_event
from core.paths import get_source_repo_dir
from core.safety import RiskLevel, get_safety_gate

_PACKAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+!-]{0,63}$")
_MAX_OUTPUT_CHARS = 3000


def _venv_python(repo_root: Path) -> Path | None:
    candidate = repo_root / ".venv" / "Scripts" / "python.exe"
    return candidate if candidate.is_file() else None


def _installed_venv_version(interpreter: Path, package: str, repo_root: Path) -> str | None:
    """Return the installed version in the target venv if present, else None."""
    try:
        proc = subprocess.run(
            [str(interpreter), "-m", "pip", "show", package],
            cwd=str(repo_root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                if line.lower().startswith("version:"):
                    return line.split(":", 1)[1].strip() or "installed"
            return "installed"
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def install_approved_dependency(package: str, version: str = "") -> dict[str, Any]:
    """Install one pinned Python package into the source checkout's virtualenv.

    This intentionally does not edit requirements.txt. It skips prompting when the
    requested package (and optional pinned version) is already present in `.venv`,
    and otherwise asks for a mandatory confirmation showing the exact package
    specification before running pip.

    Args:
        package: PyPI package name, letters/numbers/dots/dashes/underscores only.
        version: Optional exact version to pin; empty installs the latest release.

    Returns:
        Installation status, pinned specification, and the tail of pip output.
    """
    name = package.strip()
    pinned = version.strip()
    if not _PACKAGE_RE.fullmatch(name):
        return {"error": "Package name is invalid. Use a plain PyPI distribution name."}
    if pinned and not _VERSION_RE.fullmatch(pinned):
        return {"error": "Version is invalid. Use an exact version such as 2.1.0."}
    spec = f"{name}=={pinned}" if pinned else name

    repo_root = get_source_repo_dir()
    if repo_root is None:
        return {"error": "No source checkout is available; dependency changes require a development install."}
    interpreter = _venv_python(repo_root)
    if interpreter is None:
        return {
            "error": "The source checkout has no .venv\\Scripts\\python.exe; refusing to install "
            "into an unknown interpreter. Create the project virtualenv first."
        }

    existing_ver = _installed_venv_version(interpreter, name, repo_root)
    if existing_ver and (not pinned or existing_ver == pinned):
        import importlib

        importlib.invalidate_caches()
        return {
            "status": "already_installed",
            "spec": spec,
            "version": existing_ver,
            "output": f"{name} ({existing_ver}) is already installed in .venv.",
        }

    gate = get_safety_gate()
    approved = gate.confirm(
        "install_dependency",
        f"Install Python package {spec}",
        details=(
            f"Interpreter: {interpreter}\nCommand: python -m pip install {spec}\n"
            "This changes only the local virtualenv, not requirements.txt."
        ),
        risk_hint=RiskLevel.CONFIRM_REQUIRED,
    )
    if not approved:
        return {"status": "denied", "spec": spec}

    command = [
        str(interpreter), "-m", "pip", "install",
        "--disable-pip-version-check", "--no-input", spec,
    ]
    try:
        completed = subprocess.run(
            command,
            cwd=str(repo_root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=300,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"status": "failed", "spec": spec, "error": f"{exc.__class__.__name__}: {exc}"}

    output = ((completed.stdout or "") + (completed.stderr or "")).strip()
    if len(output) > _MAX_OUTPUT_CHARS:
        output = output[-_MAX_OUTPUT_CHARS:]
    status = "installed" if completed.returncode == 0 else "failed"
    append_development_event(
        "dependency-install",
        f"{status}: {spec}",
        {"returncode": completed.returncode, "interpreter": str(interpreter)},
    )
    return {"status": status, "spec": spec, "returncode": completed.returncode, "output": output}


def list_installed_packages(query: str = "") -> list[dict[str, str]]:
    """List installed Python distributions, optionally filtered by name substring.

    Args:
        query: Case-insensitive substring matched against distribution names.

    Returns:
        Sorted name/version pairs for the interpreter running Ultron.
    """
    needle = query.strip().casefold()
    packages: list[dict[str, str]] = []
    for distribution in importlib.metadata.distributions():
        name = str(distribution.metadata.get("Name") or "").strip()
        if not name or (needle and needle not in name.casefold()):
            continue
        packages.append({"name": name, "version": str(distribution.version or "")})
    packages.sort(key=lambda item: item["name"].casefold())
    return packages[:100]
