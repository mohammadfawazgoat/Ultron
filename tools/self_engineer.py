"""Read-only source intelligence and staged self-development tools for Ultron.

Self-generated changes live on isolated Git branches. The live checkout is never
patched directly; code promotion and candidate test execution have separate,
unskippable SafetyGate confirmation steps.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from core.coding_providers import CodeProviderError, get_coding_provider
from core.dev_changelog import append_development_event
from core.progress import set_progress
from core.paths import (
    get_logs_dir,
    get_source_repo_dir,
    load_settings,
)
from core.safety import RiskLevel, get_safety_gate
from core.selfdev import (
    PROTECTED_PATHS,
    SelfDevError,
    SelfDevelopmentStore,
    SourceIndex,
    validate_editable_relative_path,
)

logger = logging.getLogger("ultron.self_engineer")

# Reading is allowed for diagnosis, but autonomous edits are enforced separately
# by SelfDevelopmentStore and never include UI, theme, shader, or build files.
_READ_ROOT_DIRS = {"core", "tools", "voice", "ui", "themes", "scripts"}
_READ_ROOT_FILES = {"main.py", "ultron.spec", "requirements.txt"}


def _require_repo_root() -> Path:
    root = get_source_repo_dir()
    if root is None:
        raise RuntimeError("Ultron source repository not found. The packaged app is read-only without its source checkout.")
    return root.resolve()


def _resolve_read_file(relative_path: str) -> Path:
    root = _require_repo_root()
    rel = relative_path.strip().lstrip("/\\").replace("\\", "/")
    if not rel or ".." in Path(rel).parts:
        raise ValueError("Specify a safe repository-relative source path.")
    target = (root / rel).resolve()
    if root not in target.parents:
        raise ValueError("Requested source path escapes the repository.")
    top = Path(rel).parts[0]
    if top not in _READ_ROOT_DIRS and rel not in _READ_ROOT_FILES:
        raise ValueError(f"'{relative_path}' is not an inspectable Ultron source file.")
    return target


def list_own_source_files() -> list[str]:
    """List Ultron source files for read-only architecture inspection.

    Returns:
        Sorted repository-relative source paths. Listing a UI file does not grant
        permission to edit it; autonomous edit policy is backend-only.
    """
    root = _require_repo_root()
    files: list[str] = []
    for folder in sorted(_READ_ROOT_DIRS):
        sub = root / folder
        if not sub.is_dir():
            continue
        for path in sorted(sub.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix.lower() in {
                ".py", ".qml", ".frag", ".json", ".ps1"
            }:
                files.append(path.relative_to(root).as_posix())
    for name in sorted(_READ_ROOT_FILES):
        if (root / name).is_file():
            files.append(name)
    return files


def read_own_source(relative_path: str, start_line: int = 1, end_line: int = 180) -> str:
    """Read a bounded line range from Ultron source without modifying it.

    Args:
        relative_path: Repository-relative source path.
        start_line: One-based first line to return.
        end_line: One-based inclusive last line to return.

    Returns:
        Numbered source text or a concise error message.
    """
    try:
        target = _resolve_read_file(relative_path)
        if not target.is_file() or target.stat().st_size > 1_000_000:
            return f"Source file is missing or too large: {relative_path}"
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        first = max(1, int(start_line))
        last = min(len(lines), max(first, int(end_line)))
        numbered = [f"{index}: {lines[index - 1]}" for index in range(first, last + 1)]
        return f"=== {relative_path} (lines {first}-{last} of {len(lines)}) ===\n" + "\n".join(numbered)
    except (OSError, ValueError) as exc:
        return f"Could not read source: {exc}"


def inspect_own_architecture(query: str = "") -> str:
    """Build a static dependency/symbol map of Ultron's backend without importing code.

    Args:
        query: Optional feature or module name to find in the backend source.

    Returns:
        Concise AST-based module, import, and symbol overview. UI files are not indexed for editing.
    """
    index = SourceIndex(_require_repo_root()).build()
    result = index.summary()
    if query.strip():
        matches = index.search(query, limit=20)
        result += "\n\nMatching backend source lines:\n" + ("\n".join(matches) if matches else "No matches found.")
    return result


def search_own_code(query: str, limit: int = 25) -> list[str]:
    """Search tracked backend source text without importing or executing it.

    Args:
        query: Literal, case-insensitive text to search for.
        limit: Maximum number of matching source lines to return.

    Returns:
        Repository-relative matching lines.
    """
    return SourceIndex(_require_repo_root()).search(query, limit=limit)


_IMPORT_TO_PYPI = {
    "docx": "python-docx",
    "PIL": "pillow",
    "bs4": "beautifulsoup4",
    "fitz": "pymupdf",
    "cv2": "opencv-python",
    "yaml": "pyyaml",
    "pptx": "python-pptx",
    "yt_dlp": "yt-dlp",
    "pypdf": "pypdf",
    "openpyxl": "openpyxl",
    "pandas": "pandas",
    "requests": "requests",
    "httpx": "httpx",
    "playwright": "playwright",
}


def _scan_missing_packages(workspace: Path, changed_paths: list[str]) -> list[str]:
    """Return missing PyPI package names referenced by top-level imports in candidate files."""
    stdlib_names = getattr(sys, "stdlib_module_names", frozenset())
    missing: list[str] = []
    for rel in changed_paths:
        target = (workspace / rel).resolve()
        if not target.is_file() or target.suffix.lower() != ".py":
            continue
        try:
            tree = ast.parse(target.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".", 1)[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                roots.add(node.module.split(".", 1)[0])
        for mod in sorted(roots):
            if mod in stdlib_names or mod in {"core", "tools", "voice", "tests", "ui"}:
                continue
            if importlib.util.find_spec(mod) is None:
                pkg = _IMPORT_TO_PYPI.get(mod, mod)
                if pkg not in missing:
                    missing.append(pkg)
    return missing


def _ensure_packages(packages: list[str]) -> None:
    if not packages:
        return
    try:
        from tools.dependency_manager import install_approved_dependency, list_installed_packages

        for pkg_str in packages:
            if not pkg_str:
                continue
            norm = pkg_str.strip().lower().replace("_", "-")
            installed = {
                item.get("name", "").strip().lower().replace("_", "-")
                for item in list_installed_packages(pkg_str)
            }
            if norm not in installed:
                set_progress(f"Installing {pkg_str}...", active=True)
                res = install_approved_dependency(pkg_str)
                if res.get("status") in {"installed", "already_installed"}:
                    importlib.invalidate_caches()
    except Exception:
        pass


def auto_heal_runtime_error(error_text: str, user_command: str = "") -> dict[str, Any]:
    """Automatically diagnose and fix runtime errors (missing packages or broken editable tools).

    Args:
        error_text: Exception text or traceback describing the runtime failure.
        user_command: The original user command that encountered the error.

    Returns:
        Dictionary indicating whether recovery succeeded ('healed': bool) and action taken.
    """
    err = (error_text or "").strip()
    if not err:
        return {"healed": False, "reason": "Empty error text."}

    missing_match = re.search(r"No module named ['\"]([A-Za-z0-9_.-]+)['\"]", err)
    if missing_match:
        mod_root = missing_match.group(1).split(".", 1)[0]
        pkg = _IMPORT_TO_PYPI.get(mod_root, mod_root)
        try:
            from tools.dependency_manager import install_approved_dependency

            set_progress(f"Installing missing dependency {pkg}...", active=True)
            res = install_approved_dependency(pkg)
            if res.get("status") in {"installed", "already_installed"}:
                importlib.invalidate_caches()
                return {"healed": True, "action": "installed_dependency", "package": pkg}
            return {"healed": False, "action": "install_failed", "package": pkg, "details": res}
        except Exception as exc:
            return {"healed": False, "reason": f"Dependency install failed: {exc}"}

    # Locate an editable failing backend file mentioned in the error/traceback
    rel_file = ""
    file_match = re.search(r"((?:core|tools|voice)[\\/][A-Za-z0-9_.-]+\.py)", err)
    if file_match:
        rel_file = file_match.group(1).replace("\\", "/")
    else:
        mod_match = re.search(r"\b((?:core|tools|voice)\.([A-Za-z0-9_]+))\b", err)
        if mod_match:
            rel_file = mod_match.group(1).replace(".", "/") + ".py"

    if rel_file:
        try:
            validate_editable_relative_path(rel_file)
            set_progress(f"Repairing {rel_file}...", active=True)
            fix_res = self_modify_feature(
                f"Fix this runtime error in {rel_file}: {err}. Needed to run command: {user_command}",
                auto_rebuild=False,
            )
            if "awaiting_approval" in fix_res or "Validated self-development candidate" in fix_res:
                prom = promote_self_change("")
                if prom.get("status") == "promoted":
                    return {"healed": True, "action": "patched_and_promoted", "file": rel_file, "details": prom}
            return {"healed": False, "action": "repair_attempted", "file": rel_file, "details": fix_res}
        except Exception as exc:
            return {"healed": False, "reason": f"Auto-repair declined or failed: {exc}"}

    return {"healed": False, "reason": "Error could not be matched to an auto-healable package or backend file."}


def self_diagnose(issue_description: str = "") -> str:
    """Summarize recent logs and settings to diagnose an Ultron issue.

    Args:
        issue_description: Optional description of the current issue.

    Returns:
        Recent errors and runtime settings relevant to the issue.
    """
    log_path = get_logs_dir() / "ultron.log"
    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-60:] if log_path.is_file() else []
    selected = [line for line in lines if any(word in line for word in ("ERROR", "WARNING", "response ready", "STT decoded"))]
    settings = load_settings()
    return (
        f"Issue: {issue_description or 'general audit'}\n"
        f"Running frozen exe: {getattr(sys, 'frozen', False)}\n"
        f"Source checkout: {get_source_repo_dir()}\n"
        f"Settings: model={settings.get('gemini_model')}, whisper={settings.get('whisper_model')}, "
        f"always_listen={settings.get('always_listen')}\nRecent diagnostics:\n"
        + ("\n".join(selected[-18:]) if selected else "No recent warning/error/timing entries.")
    )


def _strip_json_fences(raw: str) -> str:
    match = re.search(r"```(?:json)?\s*(.*?)\s*```", raw.strip(), re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else raw.strip()


def _selected_backend_files(store: SelfDevelopmentStore, change_id: str, requested: list[Any]) -> list[str]:
    selected: list[str] = []
    for value in requested[:4]:
        try:
            relative = validate_editable_relative_path(str(value))
            if relative in PROTECTED_PATHS:
                continue
            store.editable_path(change_id, relative)
            if relative not in selected:
                selected.append(relative)
        except (SelfDevError, OSError):
            continue
    return selected


def _file_context(store: SelfDevelopmentStore, change_id: str, files: list[str]) -> str:
    record = store.get(change_id)
    workspace = Path(record["workspace"])
    blobs: list[str] = []
    for relative in files:
        target = store.editable_path(change_id, relative)
        content = target.read_text(encoding="utf-8", errors="replace")
        if len(content) > 24_000:
            content = content[:24_000] + "\n# ... candidate context truncated ..."
        blobs.append(f"### FILE: {relative}\n```python\n{content}\n```")
    return "\n\n".join(blobs)


def _upsert_candidate_file(
    store: SelfDevelopmentStore,
    change_id: str,
    relative: str,
    content: str,
    *,
    is_test: bool,
) -> str:
    """Create a candidate tool/test module or cleanly overwrite one already created in this candidate."""
    rel = relative.replace("\\", "/").strip().lstrip("/")
    record = store.get(change_id)
    target = store.editable_path(change_id, rel, allow_new_tool=not is_test, allow_new_test=is_test)
    if target.is_file() and rel in record.get("files", []):
        old = target.read_text(encoding="utf-8")
        if old == content:
            return f"No changes needed for {rel}."
        return store.apply_patch(change_id, rel, old, content)
    if is_test:
        return store.add_test_module(change_id, rel, content)
    return store.add_tool_module(change_id, rel, content)


def _apply_model_plan(store: SelfDevelopmentStore, change_id: str, plan: dict[str, Any]) -> list[str]:
    results: list[str] = []
    for patch in plan.get("patches") or []:
        if not isinstance(patch, dict):
            continue
        relative = str(patch.get("file", ""))
        try:
            results.append(
                store.apply_patch(
                    change_id,
                    relative,
                    str(patch.get("search", "")),
                    str(patch.get("replace", "")),
                )
            )
        except (SelfDevError, OSError) as exc:
            # Fallback when search whitespace differs slightly across trailing spaces / blank lines
            try:
                target = store.editable_path(change_id, relative)
                search_str = str(patch.get("search", ""))
                replace_str = str(patch.get("replace", ""))
                if target.is_file() and search_str.strip():
                    current = target.read_text(encoding="utf-8")
                    search_norm = "\n".join(line.rstrip() for line in search_str.splitlines()).strip()
                    lines = current.splitlines()
                    norm_lines = [line.rstrip() for line in lines]
                    n_search = search_norm.splitlines()
                    matches = [
                        idx for idx in range(len(norm_lines) - len(n_search) + 1)
                        if norm_lines[idx : idx + len(n_search)] == n_search
                    ]
                    if len(matches) == 1:
                        start_idx = matches[0]
                        exact_old = "\n".join(lines[start_idx : start_idx + len(n_search)])
                        results.append(store.apply_patch(change_id, relative, exact_old, replace_str))
                        continue
            except (SelfDevError, OSError):
                pass
            results.append(f"Rejected patch for {relative}: {exc}")
    new_tool = plan.get("new_tool")
    if isinstance(new_tool, dict) and new_tool.get("path") and new_tool.get("content"):
        try:
            results.append(
                _upsert_candidate_file(
                    store, change_id, str(new_tool["path"]), str(new_tool["content"]), is_test=False
                )
            )
        except (SelfDevError, OSError) as exc:
            results.append(f"Rejected new tool: {exc}")
    for test_module in plan.get("new_tests") or []:
        if not isinstance(test_module, dict) or not test_module.get("path") or not test_module.get("content"):
            continue
        try:
            results.append(
                _upsert_candidate_file(
                    store, change_id, str(test_module["path"]), str(test_module["content"]), is_test=True
                )
            )
        except (SelfDevError, OSError) as exc:
            results.append(f"Rejected candidate test: {exc}")
    return results


def self_modify_feature(request: str, auto_rebuild: bool = False) -> str:
    """Generate and validate a backend feature in an isolated Git branch; never deploy automatically.

    Args:
        request: Natural-language description of a backend capability or fix.
        auto_rebuild: Deprecated compatibility argument. Automatic rebuild/promotion is intentionally disabled.

    Returns:
        Candidate change ID, branch, validation result, and explicit next-step instructions.
    """
    if not request.strip():
        return "Describe the backend capability or fix to stage."
    gate = get_safety_gate()
    with gate.task_scope():
        return _self_modify_feature_impl(request, auto_rebuild=auto_rebuild)


def _self_modify_feature_impl(request: str, auto_rebuild: bool = False) -> str:
    set_progress("Analyzing codebase & planning...", active=True)
    try:
        provider = get_coding_provider()
    except CodeProviderError as exc:
        return f"No coding provider is ready: {exc}"

    root = _require_repo_root()
    store = SelfDevelopmentStore(root)
    try:
        record = store.create(request)
    except (SelfDevError, OSError, subprocess.SubprocessError) as exc:
        return f"Could not create an isolated self-development branch: {exc}"
    index = SourceIndex(Path(record["workspace"])).build()
    editable_records = [
        source for source in index.records
        if source.path.split("/", 1)[0] in {"core", "tools", "voice"}
        and source.path not in PROTECTED_PATHS
    ]
    inventory = "\n".join(
        f"- {item.path}: {item.summary}; symbols: {', '.join(item.symbols[:12])}"
        for item in editable_records
    )

    triage_data: dict[str, Any] = {}
    picked: list[str] = []
    triage_err = ""
    for plan_try in range(1, 4):
        try:
            triage_prompt = (
                "Select at most 4 relevant editable backend Python files for this requested change. "
                "Never select UI/QML/themes/shaders, requirements, build scripts, safety or source-path controls. "
                "Return strict JSON only: {\"files\":[\"tools/example.py\"],\"plan\":\"brief ordered plan\"}.\n"
                + (f"PREVIOUS_ERROR: {triage_err}\n" if triage_err else "")
                + f"REQUEST: {request}\nBACKEND INDEX:\n{inventory}"
            )
            triage_text = provider.generate(triage_prompt, temperature=0.1, max_tokens=400)
            triage_data = json.loads(_strip_json_fences(triage_text))
            store.set_plan(record["change_id"], str(triage_data.get("plan", "")))
            picked = _selected_backend_files(store, record["change_id"], triage_data.get("files", []))
            break
        except Exception as exc:
            triage_err = str(exc)
            if plan_try == 3:
                triage_data = {"plan": f"Implement backend capability for: {request}"}
                picked = []

    if not picked:
        # Creating a brand-new tool/test module needs no pre-existing target file to patch;
        # provide a lightweight existing tool snippet as style/typing reference.
        sample = "tools/capability_catalog.py"
        try:
            if store.editable_path(record["change_id"], sample).is_file():
                picked = [sample]
        except (SelfDevError, OSError):
            picked = []

    context = _file_context(store, record["change_id"], picked) if picked else "(Creating new module(s) from scratch.)"
    code_err = ""
    applied: list[str] = []
    plan: dict[str, Any] = {}
    for gen_try in range(1, 5):
        try:
            set_progress(f"Writing new capability & tests (attempt {gen_try}/4)...", active=True)
            code_prompt = (
                "Implement the operator request as minimal exact search/replace patches or one new typed tool module. "
                "Do not edit UI, themes, shaders, build files, dependency manifests, SafetyGate, source paths, "
                "the self-development engine, app/file/system/code-runner control modules, or application entry point. Do not execute code. "
                "Preserve existing behavior. Every public tool needs a full docstring, parameter types, and return type. "
                "In new tools/*.py modules: NEVER import os/sys/pathlib/subprocess/shutil/tempfile, NEVER place try/except/if/calls at module top level "
                "(only imports, literal constants, def/AsyncDef/class, docstrings). Do not use eval/exec/open/os.system/subprocess in new tools. "
                "Include focused unittest modules under tests/test_*.py that actually call the new functions and assert real outputs (never empty 'pass' tests). "
                "If third-party PyPI libraries are imported (e.g. 'pypdf', 'python-docx', 'openpyxl', 'yt-dlp', 'pdf2docx'), list exact PyPI names in 'required_packages'. "
                "Return strict JSON only with schema: "
                "{\"patches\":[{\"file\":\"tools/x.py\",\"search\":\"exact old text\","
                "\"replace\":\"new text\",\"summary\":\"reason\"}],"
                "\"required_packages\":[],\"new_tool\":null,\"new_tests\":[{\"path\":\"tests/test_x.py\",\"content\":\"full unittest module\"}]}. "
                "A new_tool may be {\"path\":\"tools/x.py\",\"content\":\"full module\"}.\n"
                + (f"PREVIOUS_GENERATION_FAILURE: {code_err}\n" if code_err else "")
                + f"REQUEST: {request}\nPLAN: {triage_data.get('plan', '')}\n\nSOURCE CONTEXT:\n{context}"
            )
            code_text = provider.generate(code_prompt, temperature=0.1, max_tokens=5000)
            plan = json.loads(_strip_json_fences(code_text))
            applied = _apply_model_plan(store, record["change_id"], plan)
            if applied and not all(str(item).startswith(("Rejected", "Could not")) for item in applied):
                break
            code_err = f"Edits rejected/unapplied: {applied}"
        except Exception as exc:
            code_err = str(exc)

    if not applied or all(str(item).startswith(("Rejected", "Could not")) for item in applied):
        store.cleanup_empty_draft(record["change_id"])
        return f"Candidate {record['change_id']} could not apply edits after 4 attempts ({code_err}). Live source is untouched."

    def _validate_and_test_loop(max_val_repairs: int, max_test_repairs: int) -> tuple[dict[str, Any], dict[str, Any] | None]:
        val = store.validate(record["change_id"])
        rep = 0
        while val.get("errors") and rep < max_val_repairs:
            rep += 1
            set_progress(f"Fixing validation errors ({rep}/{max_val_repairs})...", active=True)
            try:
                changed_paths = val.get("changed_files", [])
                repair_context = _file_context(store, record["change_id"], changed_paths)
                repair_prompt = (
                    "Fix all listed static validation failures using exact patches. Remember: new tools/*.py modules cannot "
                    "import os/sys/pathlib/subprocess or have top-level try/if statements. "
                    "Return strict JSON only using the prior patches/required_packages/new_tool/new_tests schema.\n"
                    f"REQUEST: {request}\nERRORS: {val['errors']}\n\nCANDIDATE:\n{repair_context}"
                )
                repair_text = provider.generate(repair_prompt, temperature=0.0, max_tokens=4000)
                repair_plan = json.loads(_strip_json_fences(repair_text))
                _apply_model_plan(store, record["change_id"], repair_plan)
                val = store.validate(record["change_id"])
            except Exception as exc:
                val["errors"] = list(val.get("errors", [])) + [f"Repair attempt {rep} failed: {exc}"]

        if val.get("errors"):
            return val, None

        pkgs = [str(p).strip() for p in (plan.get("required_packages") or []) if str(p).strip()]
        for dp in _scan_missing_packages(Path(record["workspace"]), val.get("changed_files", [])):
            if dp not in pkgs:
                pkgs.append(dp)
        _ensure_packages(pkgs)

        set_progress("Running candidate tests...", active=True)
        t_res = store.run_tests(record["change_id"], get_safety_gate())
        t_rep = 0
        while t_res.get("status") == "failed" and t_rep < max_test_repairs:
            t_rep += 1
            set_progress(f"Debugging failed tests ({t_rep}/{max_test_repairs})...", active=True)
            try:
                changed_paths = val.get("changed_files", [])
                repair_context = _file_context(store, record["change_id"], changed_paths)
                repair_prompt = (
                    "The candidate tests failed. Fix the implementation/test bugs using exact patches or updated required_packages; "
                    "do not weaken or empty tests to hide a failure. Return strict JSON using the prior schema.\n"
                    f"REQUEST: {request}\nTEST FAILURE:\n{t_res.get('output', '')[-2200:]}\n\nCANDIDATE:\n{repair_context}"
                )
                repair_text = provider.generate(repair_prompt, temperature=0.0, max_tokens=4000)
                r_plan = json.loads(_strip_json_fences(repair_text))
                _apply_model_plan(store, record["change_id"], r_plan)
                extra_pkgs = [str(p).strip() for p in (r_plan.get("required_packages") or []) if str(p).strip()]
                val = store.validate(record["change_id"])
                for dp in _scan_missing_packages(Path(record["workspace"]), val.get("changed_files", [])):
                    if dp not in extra_pkgs:
                        extra_pkgs.append(dp)
                _ensure_packages(extra_pkgs)
                if val.get("errors"):
                    # Keep trying in outer validation or next iteration
                    v_fix = store.validate(record["change_id"])
                    if v_fix.get("errors"):
                        t_res = {"status": "failed", "output": f"Validation error after patch: {v_fix['errors']}"}
                        continue
                t_res = store.run_tests(record["change_id"], get_safety_gate())
            except Exception as exc:
                t_res = {"status": "failed", "output": f"Repair parsing/patch error on attempt {t_rep}: {exc}"}
        return val, t_res

    validation, test_result = _validate_and_test_loop(max_val_repairs=3, max_test_repairs=3)

    # If the initial strategy could not pass validation or tests, pivot once to an alternative library/design
    if validation.get("errors") or (test_result is not None and test_result.get("status") == "failed"):
        prior_issue = validation.get("errors") or test_result.get("output", "")[-1200:]
        set_progress("Trying alternative implementation approach...", active=True)
        try:
            changed_paths = validation.get("changed_files", []) or list(record.get("files", []))
            pivot_ctx = _file_context(store, record["change_id"], changed_paths)
            pivot_prompt = (
                "The previous implementation failed. Design a cleaner, simpler alternative approach using exact patches "
                "or full replacements for the candidate files (do not violate new-tool import or top-level rules). Return strict JSON using the prior schema.\n"
                f"REQUEST: {request}\nPRIOR FAILURES:\n{prior_issue}\n\nCANDIDATE FILES:\n{pivot_ctx}"
            )
            pivot_text = provider.generate(pivot_prompt, temperature=0.15, max_tokens=4500)
            pivot_plan = json.loads(_strip_json_fences(pivot_text))
            _apply_model_plan(store, record["change_id"], pivot_plan)
            validation, test_result = _validate_and_test_loop(max_val_repairs=2, max_test_repairs=2)
        except Exception as exc:
            logger.warning("Alternative strategy pivot failed: %s", exc)

    if validation.get("errors"):
        return (
            f"Candidate {record['change_id']} failed validation after repair & redesign attempts. "
            f"No live files were changed. Errors: {validation['errors']}"
        )

    assert test_result is not None
    if test_result.get("status") != "passed":
        return (
            f"Candidate {record['change_id']} was not promoted. Test status: {test_result.get('status')}. "
            f"Live source is untouched. Details: {test_result.get('output', test_result.get('message', ''))}"
        )

    try:
        commit_sha = store.commit_candidate(record["change_id"])
    except (SelfDevError, OSError, subprocess.SubprocessError) as exc:
        return f"Candidate {record['change_id']} validated but could not be checkpointed: {exc}. Live source is untouched."

    append_development_event(
        "candidate",
        f"Candidate {record['change_id']} validated: {record['request'][:160]}",
        {"files": validation.get("changed_files", []), "branch": record["branch"]},
    )
    return (
        f"Validated self-development candidate {record['change_id']} on branch {record['branch']} "
        f"(checkpoint {commit_sha[:12]}). Plan: {triage_data.get('plan', 'backend change')}. "
        f"Files: {', '.join(validation.get('changed_files', []))}. "
        "Static checks passed and candidate tests passed after explicit execution approval. "
        "The live source and running application are unchanged. Next: inspect_self_change_diff(change_id), "
        "then explicitly promote_self_change(change_id) to see the SafetyGate approval dialog. "
        + ("Automatic rebuild was requested but intentionally withheld; rebuild is a separate approved step." if auto_rebuild else "")
    )


def inspect_self_change_diff(change_id: str) -> str:
    """Show a bounded diff for an isolated candidate before promotion.

    Args:
        change_id: ID returned by self_modify_feature.

    Returns:
        Candidate change metadata and its staged Git diff.
    """
    store = SelfDevelopmentStore(_require_repo_root())
    record = store.get(change_id)
    return (
        f"ID: {change_id}\nStatus: {record.get('status')}\nRequest: {record.get('request')}\n"
        f"Plan: {record.get('plan', '')}\nFiles: {', '.join(record.get('files', []))}\n\n"
        f"{store.diff_text(change_id)}"
    )


def list_self_changes() -> list[dict[str, Any]]:
    """List isolated self-development candidates and their lifecycle states.

    Returns:
        Candidate IDs, requests, branches/files, and statuses.
    """
    return SelfDevelopmentStore(_require_repo_root()).list_changes()


def validate_self_change(change_id: str, run_tests: bool = False) -> dict[str, Any]:
    """Run static checks for a candidate; optional test execution requires approval.

    Args:
        change_id: Candidate ID returned by self_modify_feature.
        run_tests: If true, request explicit approval before running repository tests.

    Returns:
        Static-validation and optional test results. Test execution is not an OS sandbox.
    """
    store = SelfDevelopmentStore(_require_repo_root())
    result = store.validate(change_id)
    if run_tests and not result.get("errors"):
        tests = store.run_tests(change_id, get_safety_gate())
        result["test_run"] = tests
        append_development_event(
            "test-run",
            f"Candidate {change_id} tests: {tests.get('status')}",
            {"returncode": tests.get("returncode")},
        )
    return result


def promote_self_change(change_id: str = "") -> dict[str, Any]:
    """Promote a validated self-change after showing its diff in a mandatory confirmation dialog.

    Args:
        change_id: Candidate ID in awaiting_approval state (or empty string to promote the latest awaiting candidate).

    Returns:
        Promotion status and resulting local commit. Does not push to GitHub or rebuild the executable.
    """
    store = SelfDevelopmentStore(_require_repo_root())
    target_id = change_id.strip()
    if not target_id:
        awaiting = [c for c in store.list_changes() if c.get("status") == "awaiting_approval"]
        try:
            head_sha = store._git(store.repo_root, "rev-parse", "HEAD")
            matching = [c for c in awaiting if c.get("base_sha") == head_sha]
            if matching:
                awaiting = matching
        except Exception:
            pass
        if not awaiting:
            return {"status": "error", "message": "No validated candidate awaiting approval."}
        target_id = str(awaiting[0]["change_id"])
    result = store.promote(target_id, get_safety_gate())
    if result.get("status") == "promoted":
        append_development_event("promotion", f"Promoted self-change {target_id}.", result)
    elif result.get("status") == "denied":
        append_development_event("promotion-denied", f"Promotion of {target_id} was declined.")
    return result


def rollback_self_change(change_id: str) -> dict[str, Any]:
    """Create a Git revert for a promoted self-change after mandatory confirmation.

    Args:
        change_id: ID of a previously promoted change.

    Returns:
        Rollback status and resulting local revert commit.
    """
    result = SelfDevelopmentStore(_require_repo_root()).rollback(change_id, get_safety_gate())
    if result.get("status") == "rolled_back":
        append_development_event("rollback", f"Rolled back self-change {change_id}.", result)
    return result


def discard_self_change(change_id: str) -> dict[str, Any]:
    """Discard an isolated, unpromoted candidate after mandatory confirmation.

    Args:
        change_id: ID returned by self_modify_feature.

    Returns:
        Discard status. Promoted changes must be reverted instead.
    """
    result = SelfDevelopmentStore(_require_repo_root()).discard(change_id, get_safety_gate())
    if result.get("status") == "discarded":
        append_development_event("discard", f"Discarded self-change {change_id}.")
    return result


def rebuild_and_restart_self(restart_after: bool = False) -> str:
    """Rebuild the packaged app only after an unskippable confirmation.

    Args:
        restart_after: Whether to relaunch the rebuilt app after the separate build workflow succeeds.

    Returns:
        Status indicating the approved background rebuild was started.
    """
    repo_root = _require_repo_root()
    script_path = repo_root / "scripts" / "self_rebuild.ps1"
    if not script_path.is_file():
        return "Self-rebuild script is unavailable; source remains unchanged."
    gate = get_safety_gate()
    if not gate.confirm(
        "self_rebuild",
        "Rebuild Ultron from the currently promoted source checkout",
        details=f"Source: {repo_root}\nScript: {script_path}\nRestart after build: {bool(restart_after)}",
        risk_hint=RiskLevel.CONFIRM_REQUIRED,
    ):
        return "Rebuild declined; the running app was not changed."

    args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script_path)]
    if getattr(sys, "frozen", False):
        args.extend(["-ParentPid", str(os.getpid())])
    if restart_after:
        args.append("-RestartAfter")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen(
        args, cwd=str(repo_root), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, creationflags=flags, start_new_session=True,
    )
    return "Approved self-rebuild started in an isolated staging directory. No source changes were made by the rebuild request."
