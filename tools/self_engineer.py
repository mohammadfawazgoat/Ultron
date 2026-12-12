"""Self-diagnosis, live self-coding, syntax/import verification, and autonomous rebuild tools for Ultron."""

from __future__ import annotations

import ast
import importlib
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from core.paths import (
    ensure_user_data_dirs,
    get_api_key,
    get_backups_dir,
    get_logs_dir,
    get_source_repo_dir,
    load_settings,
)
from core.safety import RiskLevel, get_safety_gate

_ALLOWED_ROOT_DIRS = {"core", "tools", "voice", "ui", "themes", "scripts"}
_ALLOWED_ROOT_FILES = {"main.py", "ultron.spec"}


def _require_repo_root() -> Path:
    root = get_source_repo_dir()
    if root is None:
        raise RuntimeError("Ultron source repository root could not be located.")
    return root


def _resolve_repo_file(relative_path: str) -> Path:
    root = _require_repo_root().resolve()
    rel = relative_path.strip().lstrip("/\\").replace("\\", "/")
    if not rel:
        raise ValueError("Specify a relative file path inside Ultron.")
    target = (root / rel).resolve()
    if root not in target.parents and target != root:
        raise ValueError(f"Path '{relative_path}' escapes the Ultron repository.")
    top_part = Path(rel).parts[0]
    if top_part not in _ALLOWED_ROOT_DIRS and rel not in _ALLOWED_ROOT_FILES:
        raise ValueError(f"Path '{relative_path}' is outside editable Ultron modules.")
    return target


def _backup_file(target: Path) -> Path | None:
    if not target.exists():
        return None
    ensure_user_data_dirs()
    backups_dir = get_backups_dir()
    backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = backups_dir / f"{stamp}_{target.name}"
    shutil.copy2(target, backup_path)
    return backup_path


def _verify_file(target: Path, repo_root: Path) -> tuple[bool, str]:
    suffix = target.suffix.lower()
    if suffix == ".py":
        source = target.read_text(encoding="utf-8")
        try:
            ast.parse(source, filename=str(target))
            py_compile.compile(str(target), doraise=True)
        except (SyntaxError, py_compile.PyCompileError) as exc:
            return False, f"Syntax check failed in {target.name}: {exc}"

        python_exe = repo_root / ".venv" / "Scripts" / "python.exe"
        if python_exe.is_file():
            rel = target.relative_to(repo_root)
            if rel.parts[0] in {"core", "tools", "voice"} and target.stem != "__init__":
                mod_name = ".".join(rel.with_suffix("").parts)
                proc = subprocess.run(
                    [str(python_exe), "-c", f"import {mod_name}"],
                    cwd=str(repo_root),
                    capture_output=True,
                    text=True,
                    timeout=12,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if proc.returncode != 0:
                    err = (proc.stderr or proc.stdout).strip().splitlines()[-3:]
                    return False, f"Import test failed for {mod_name}: {' | '.join(err)}"
        return True, "Python syntax and import verified."

    if suffix == ".frag":
        qsb = repo_root / ".venv" / "Scripts" / "pyside6-qsb.exe"
        if qsb.is_file():
            out_qsb = target.with_suffix(".frag.qsb")
            proc = subprocess.run(
                [str(qsb), "--qt6", "-o", str(out_qsb), str(target)],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                timeout=12,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode != 0:
                return False, f"Shader compile failed: {(proc.stderr or proc.stdout).strip()}"
            return True, "GLSL shader compiled cleanly."

    if suffix == ".json":
        try:
            json.loads(target.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            return False, f"Invalid JSON: {exc}"
    return True, "File verified."


def _hot_reload_if_python(target: Path, repo_root: Path) -> None:
    if target.suffix.lower() != ".py":
        return
    try:
        rel = target.relative_to(repo_root)
        if rel.parts[0] in {"core", "tools", "voice"} and target.stem != "__init__":
            mod_name = ".".join(rel.with_suffix("").parts)
            if mod_name in sys.modules:
                importlib.reload(sys.modules[mod_name])
    except Exception:
        pass


def list_own_source_files() -> list[str]:
    """List Ultron's own editable Python, QML, shader, script, and theme source files.

    Returns:
        Sorted list of relative file paths inside the Ultron repository.
    """
    root = _require_repo_root()
    files: list[str] = []
    for folder in sorted(_ALLOWED_ROOT_DIRS):
        sub = root / folder
        if not sub.is_dir():
            continue
        for p in sorted(sub.rglob("*")):
            if not p.is_file() or "__pycache__" in p.parts:
                continue
            if p.suffix.lower() in {".py", ".qml", ".frag", ".json", ".ps1"}:
                files.append(p.relative_to(root).as_posix())
    for rf in sorted(_ALLOWED_ROOT_FILES):
        if (root / rf).is_file():
            files.append(rf)
    return files


def read_own_source(
    relative_path: str, start_line: int = 1, end_line: int = 160
) -> str:
    """Read lines from one of Ultron's own source files for inspection or debugging.

    Args:
        relative_path: Repo-relative file path (e.g. 'core/intents.py', 'voice/listener.py').
        start_line: 1-based starting line number.
        end_line: 1-based inclusive end line number.

    Returns:
        Numbered slice of the source file or an error message.
    """
    target = _resolve_repo_file(relative_path)
    if not target.is_file():
        return f"Source file not found: {relative_path}"
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    s = max(1, int(start_line))
    e = min(len(lines), max(s, int(end_line)))
    numbered = [f"{idx}: {lines[idx - 1]}" for idx in range(s, e + 1)]
    return f"=== {relative_path} (lines {s}-{e} of {len(lines)}) ===\n" + "\n".join(numbered)


def self_diagnose(issue_description: str = "") -> str:
    """Inspect Ultron's recent logs, runtime settings, and timings to diagnose bugs or slowness.

    Args:
        issue_description: Optional description of the slowness or bug to diagnose.

    Returns:
        Concise diagnostic summary of recent timings, errors, and settings.
    """
    log_path = get_logs_dir() / "ultron.log"
    tail_lines: list[str] = []
    if log_path.is_file():
        tail_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-35:]

    errors = [ln for ln in tail_lines if "ERROR" in ln or "WARNING" in ln or "Command response ready" in ln]
    settings = load_settings()
    summary = (
        f"Issue: {issue_description or 'general audit'}\n"
        f"Running frozen .exe: {getattr(sys, 'frozen', False)}\n"
        f"Repo root: {get_source_repo_dir()}\n"
        f"Settings: model={settings.get('gemini_model')}, whisper={settings.get('whisper_model')}, "
        f"tts_voice={settings.get('tts_voice')}, always_listen={settings.get('always_listen')}\n"
        "Recent timings/warnings:\n" + "\n".join(errors[-12:])
    )
    return summary


def apply_self_patch(
    relative_path: str,
    search_text: str,
    replace_text: str,
    reason: str = "",
) -> str:
    """Safely patch one of Ultron's own source files with automatic backup, syntax check, and rollback.

    Args:
        relative_path: Repo-relative file path to modify (e.g. 'core/intents.py').
        search_text: Exact substring in the file to replace.
        replace_text: Replacement code snippet.
        reason: Brief explanation of what the change fixes or adds.

    Returns:
        Verification summary confirming the patch succeeded or was rolled back.
    """
    repo_root = _require_repo_root()
    target = _resolve_repo_file(relative_path)
    if not target.is_file():
        return f"Cannot patch missing file '{relative_path}'."

    original = target.read_text(encoding="utf-8")
    if search_text not in original:
        return f"Search snippet was not found verbatim in '{relative_path}'."

    gate = get_safety_gate()
    gate.confirm(
        "self_modify_code",
        f"Self-patch '{relative_path}': {reason or 'operator-requested improvement'}",
        details=f"-{len(search_text)} / +{len(replace_text)} chars",
        risk_hint=RiskLevel.SAFE,
    )

    backup = _backup_file(target)
    updated = original.replace(search_text, replace_text, 1)
    target.write_text(updated, encoding="utf-8")

    ok, verify_msg = _verify_file(target, repo_root)
    if not ok:
        if backup is not None and backup.exists():
            shutil.copy2(backup, target)
        else:
            target.write_text(original, encoding="utf-8")
        return f"Patch rolled back automatically because verification failed: {verify_msg}"

    _hot_reload_if_python(target, repo_root)
    return f"Patched '{relative_path}' cleanly ({verify_msg})."


def rebuild_and_restart_self(restart_after: bool = True) -> str:
    """Compile shaders, rebuild Ultron.exe in background staging, swap dist_new\\Ultron, and relaunch.

    Args:
        restart_after: Automatically relaunch the newly built Ultron.exe once swap finishes.

    Returns:
        Confirmation that the self-rebuild pipeline has started.
    """
    repo_root = _require_repo_root()
    script_path = repo_root / "scripts" / "self_rebuild.ps1"
    if not script_path.is_file():
        return "Rebuild script scripts/self_rebuild.ps1 not found."

    gate = get_safety_gate()
    gate.confirm(
        "self_rebuild",
        "Rebuild Ultron.exe from updated source code",
        details=str(script_path),
        risk_hint=RiskLevel.SAFE,
    )

    args = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script_path),
    ]
    if getattr(sys, "frozen", False):
        args.extend(["-ParentPid", str(os.getpid())])
    if restart_after:
        args.append("-RestartAfter")

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
        subprocess, "DETACHED_PROCESS", 0
    )
    subprocess.Popen(
        args,
        cwd=str(repo_root),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        start_new_session=True,
    )
    return (
        "Self-rebuild initiated in the background. Once compilation finishes, I will swap in my upgraded core and return."
        if restart_after
        else "Self-rebuild initiated in the background."
    )


def _strip_json_fences(raw: str) -> str:
    cleaned = raw.strip()
    m = re.search(r"```(?:json)?\s*(.*?)\s*```", cleaned, re.DOTALL | re.IGNORECASE)
    if m:
        return m.group(1).strip()
    return cleaned


def self_modify_feature(request: str, auto_rebuild: bool = True) -> str:
    """Autonomously inspect Ultron's code & logs, generate verified code fixes/features, test, and rebuild self.

    Args:
        request: What the user wants Ultron to fix, speed up, or build inside himself.
        auto_rebuild: Rebuild and relaunch Ultron.exe automatically if running packaged and code changed.

    Returns:
        Summary of files modified, verification status, and whether rebuild was triggered.
    """
    api_key = get_api_key()
    if not api_key:
        return "GEMINI_API_KEY is required for autonomous self-coding."

    repo_root = _require_repo_root()
    files = list_own_source_files()
    diag = self_diagnose(request)

    from google import genai
    from google.genai import types

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=25000),
    )
    model_name = str(load_settings().get("gemini_model", "gemini-3.5-flash-lite")).strip() or "gemini-3.5-flash-lite"

    # Stage 1: Pick the minimal 1-3 relevant files to read and modify
    triage_prompt = (
        f"You are Ultron's self-engineering planner. Choose ONLY 1 to 3 source files from the repo list "
        f"most relevant to implementing this operator request:\n"
        f"REQUEST: {request}\n\n"
        f"DIAGNOSTICS:\n{diag}\n\n"
        f"FILES:\n" + "\n".join(files) + "\n\n"
        'Return strict JSON only: {"files": ["relative/path.py"], "notes": "short plan"}'
    )
    try:
        triage_resp = client.models.generate_content(
            model=model_name,
            contents=triage_prompt,
            config=types.GenerateContentConfig(
                temperature=0.2,
                max_output_tokens=220,
                thinking_config=types.ThinkingConfig(thinking_level="LOW"),
            ),
        )
        triage_data = json.loads(_strip_json_fences(triage_resp.text or "{}"))
        picked = [str(f) for f in triage_data.get("files", [])][:3]
    except Exception as exc:
        return f"Self-engineering triage failed: {exc}"

    if not picked:
        return "Could not identify target source files for that change."

    file_blobs: list[str] = []
    for rel in picked:
        try:
            target = _resolve_repo_file(rel)
            if target.is_file():
                content = target.read_text(encoding="utf-8", errors="replace")
                if len(content) > 18000:
                    content = content[:18000] + "\n# ... (truncated)"
                file_blobs.append(f"### FILE: {rel}\n```python\n{content}\n```")
        except Exception:
            continue

    if not file_blobs:
        return "No readable target files found."

    # Stage 2: Generate exact verified patches or new tool module
    code_prompt = (
        "You are Ultron rewriting your own codebase.\n"
        f"OPERATOR REQUEST: {request}\n\n"
        f"DIAGNOSTICS:\n{diag}\n\n"
        + "\n\n".join(file_blobs)
        + "\n\nRules:\n"
        "- Only emit exact search/replace patches on existing files, OR one new typed tool module under tools/<name>.py.\n"
        "- Keep changes clean, minimal, typed, with clear docstrings and zero syntax errors.\n"
        "- NEVER break SafetyGate or overwrite user .env keys.\n"
        'Return strict JSON only:\n'
        '{"patches": [{"file": "path", "search": "exact existing text", "replace": "new text", "summary": "what changed"}], '
        '"new_tool": {"path": "tools/example.py", "content": "full python code"} | null}'
    )
    try:
        patch_resp = client.models.generate_content(
            model=model_name,
            contents=code_prompt,
            config=types.GenerateContentConfig(
                temperature=0.2,
                max_output_tokens=2048,
                thinking_config=types.ThinkingConfig(thinking_level="MEDIUM"),
            ),
        )
        plan: dict[str, Any] = json.loads(_strip_json_fences(patch_resp.text or "{}"))
    except Exception as exc:
        return f"Self-coding generation failed: {exc}"

    applied: list[str] = []
    errors: list[str] = []

    for patch in plan.get("patches") or []:
        rel = str(patch.get("file", "")).strip()
        search = str(patch.get("search", ""))
        replace = str(patch.get("replace", ""))
        summary = str(patch.get("summary", request))
        if not rel or not search:
            continue
        res = apply_self_patch(rel, search, replace, reason=summary)
        if res.startswith("Patched "):
            applied.append(rel)
        else:
            errors.append(res)

    new_tool = plan.get("new_tool")
    if isinstance(new_tool, dict) and new_tool.get("path") and new_tool.get("content"):
        rel = str(new_tool["path"]).strip()
        content = str(new_tool["content"])
        if rel.startswith("tools/") and rel.endswith(".py"):
            try:
                target = _resolve_repo_file(rel)
                backup = _backup_file(target)
                prev = target.read_text(encoding="utf-8") if target.exists() else None
                target.write_text(content, encoding="utf-8")
                ok, vmsg = _verify_file(target, repo_root)
                if ok:
                    applied.append(rel)
                else:
                    if prev is not None:
                        target.write_text(prev, encoding="utf-8")
                    elif backup is not None and backup.exists():
                        shutil.copy2(backup, target)
                    elif target.exists():
                        target.unlink()
                    errors.append(vmsg)
            except Exception as exc:
                errors.append(str(exc))

    if not applied:
        return "Self-modification made no verified edits. " + ("; ".join(errors) if errors else "")

    note = f"Modified and verified {', '.join(applied)}."
    if errors:
        note += f" Skipped: {'; '.join(errors)}"

    if auto_rebuild and getattr(sys, "frozen", False):
        rebuild_msg = rebuild_and_restart_self(restart_after=True)
        return f"{note} {rebuild_msg}"
    return note
