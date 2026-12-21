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

from core.architecture import ArchitectureKnowledgeStore
from core.codebase import CodebaseIndex, get_codebase_index
from core.coding_providers import CodeProviderError, get_coding_provider
from core.dev_changelog import append_development_event
from core.progress import set_progress
from core.paths import (
    get_bundle_dir,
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
_READ_ROOT_DIRS = {"core", "tools", "voice", "tests", "ui", "themes", "scripts"}
_READ_ROOT_FILES = {"main.py", "ultron.spec", "requirements.txt", "installer.iss", "README.md", "GEMINI.md"}


def _require_repo_root() -> Path:
    root = get_source_repo_dir()
    if root is None:
        raise RuntimeError("Ultron source repository not found. The packaged app is read-only without its source checkout.")
    return root.resolve()


def _require_inspect_root() -> Path:
    """Return source checkout when present, else bundled read-only runtime assets directory."""
    repo = get_source_repo_dir()
    if repo is not None:
        return repo.resolve()
    return get_bundle_dir().resolve()


def _resolve_read_file(relative_path: str) -> Path:
    root = _require_inspect_root()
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
    """List Ultron project files for read-only architecture inspection.

    Returns:
        Sorted repository-relative source paths. Listing a UI or protected file
        does not grant permission to edit it; autonomous edit policy is backend-only.
    """
    return list(get_codebase_index(_require_inspect_root()).project_files)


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


def inspect_own_architecture(query: str = "") -> dict[str, Any]:
    """Inspect Ultron's architecture overview, module relationships, and targeted matches.

    Refreshes the static AST index incrementally when source files change (never imports
    or executes candidate modules) and returns subsystem mappings plus optional matches.

    Args:
        query: Optional feature, subsystem, or symbol name to locate inside the architecture.

    Returns:
        Structured architecture overview, subsystem module map, health status, and optional matches.
    """
    from core.brain import LAST_TOOL_LOAD_ERRORS
    from core.capabilities import get_live_capabilities

    idx = get_codebase_index(_require_inspect_root())
    caps = get_live_capabilities(query="", include_retired=False, refresh=False)
    active_count = sum(1 for c in caps if c.get("status") == "active")
    overview = idx.get_overview(capability_count=active_count, load_errors=LAST_TOOL_LOAD_ERRORS)
    if query.strip():
        overview["located_implementations"] = idx.locate_implementation(query, limit=8)
        overview["code_matches"] = idx.search_code(query, limit=15)
    return overview


def inspect_module_architecture(module_or_path: str) -> dict[str, Any]:
    """Retrieve exact signatures, docstrings, imports, dependents, and health for one Ultron module.

    Args:
        module_or_path: Module name or repo path, e.g. 'core/brain.py' or 'tools.app_control'.

    Returns:
        Detailed AST module breakdown including symbols, project_imports, and imported_by dependents.
    """
    idx = get_codebase_index(_require_inspect_root())
    return idx.inspect_module(module_or_path)


def locate_implementation(feature_or_symbol: str, limit: int = 10) -> list[dict[str, Any]]:
    """Locate which Ultron modules and functions implement a feature or symbol.

    Args:
        feature_or_symbol: Feature description or symbol name (e.g. 'voice recognition', 'SafetyGate', 'capability discovery').
        limit: Maximum ranked matching modules to return (1-25).

    Returns:
        Ranked list of matching modules with matched symbols, signatures, and dependency edges.
    """
    idx = get_codebase_index(_require_inspect_root())
    return idx.locate_implementation(feature_or_symbol, limit=limit)


def audit_codebase_health() -> dict[str, Any]:
    """Audit Ultron's codebase for syntax errors, unresolved imports, missing packages, or load failures.

    Returns:
        Diagnostic report of parse errors, unresolved internal/third-party imports, and load errors.
    """
    from core.brain import LAST_TOOL_LOAD_ERRORS

    idx = get_codebase_index(_require_inspect_root())
    return idx.audit_health(load_errors=LAST_TOOL_LOAD_ERRORS)


def query_architecture_knowledge(
    query: str = "",
    category: str = "",
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Retrieve persistent architectural knowledge (module maps, limitations, error patterns, decisions).

    Args:
        query: Optional search query across architectural knowledge entries.
        category: Optional category filter ('index', 'implementation', 'discovery', 'limitation', 'error_pattern', 'decision').
        limit: Maximum entries to return (1-30).

    Returns:
        Relevant persistent architectural knowledge records separate from chat history.
    """
    store = ArchitectureKnowledgeStore()
    try:
        idx = get_codebase_index(_require_inspect_root())
        store.sync_with_codebase(idx)
        return store.retrieve_relevant(query=query, category=category, limit=limit)
    finally:
        store.close()


def record_architecture_knowledge(
    title: str,
    content: str,
    category: str = "discovery",
    modules: list[str] | None = None,
) -> dict[str, Any]:
    """Persist a verified technical discovery, runtime limitation, or design decision in architecture memory.

    Args:
        title: Concise title for the architectural knowledge entry.
        content: Verified technical details, file paths, or constraints.
        category: One of discovery, limitation, error_pattern, decision, implementation.
        modules: Optional list of related repository module paths.

    Returns:
        Saved architectural knowledge record or validation error.
    """
    store = ArchitectureKnowledgeStore()
    try:
        idx = get_codebase_index(_require_inspect_root())
        return store.record(
            title=title,
            content=content,
            category=category,
            related_modules=modules,
            source_fingerprint=idx.fingerprint,
        )
    finally:
        store.close()


def search_own_code(query: str, limit: int = 25) -> list[str]:
    """Search Ultron source text statically without importing or executing it.

    Args:
        query: Literal, case-insensitive text to search for.
        limit: Maximum number of matching source lines to return.

    Returns:
        Repository-relative matching lines.
    """
    return get_codebase_index(_require_inspect_root()).search_code(query, limit=limit)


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
    """Create a candidate module or cleanly overwrite an editable existing file in this candidate."""
    rel = relative.replace("\\", "/").strip().lstrip("/")
    is_core = rel.startswith("core/")
    target = store.editable_path(
        change_id,
        rel,
        allow_new_tool=not is_test and not is_core,
        allow_new_test=is_test,
        allow_new_core=is_core,
    )
    if target.is_file():
        old = target.read_text(encoding="utf-8")
        if old == content:
            return f"No changes needed for {rel}."
        return store.apply_patch(change_id, rel, old, content)
    if is_test:
        return store.add_test_module(change_id, rel, content)
    if is_core:
        return store.add_core_module(change_id, rel, content)
    return store.add_tool_module(change_id, rel, content)


def _apply_exact_or_normalized_patch(
    store: SelfDevelopmentStore,
    change_id: str,
    relative_path: str,
    search: str,
    replace: str,
) -> str:
    """Apply an exact search/replace patch with a whitespace-normalized line-block fallback."""
    try:
        return store.apply_patch(change_id, relative_path, search, replace)
    except (SelfDevError, OSError):
        target = store.editable_path(change_id, relative_path)
        if target.is_file() and search.strip():
            current = target.read_text(encoding="utf-8")
            search_norm = "\n".join(line.rstrip() for line in search.splitlines()).strip()
            lines = current.splitlines()
            norm_lines = [line.rstrip() for line in lines]
            n_search = search_norm.splitlines()
            if n_search:
                matches = [
                    idx for idx in range(len(norm_lines) - len(n_search) + 1)
                    if norm_lines[idx : idx + len(n_search)] == n_search
                ]
                if len(matches) == 1:
                    start_idx = matches[0]
                    exact_old = "\n".join(lines[start_idx : start_idx + len(n_search)])
                    return store.apply_patch(change_id, relative_path, exact_old, replace)
        raise


def _apply_model_plan(store: SelfDevelopmentStore, change_id: str, plan: dict[str, Any]) -> list[str]:
    """Apply a structured patch/new_tool/new_tests dictionary inside a candidate worktree."""
    results: list[str] = []
    for patch in plan.get("patches") or []:
        if not isinstance(patch, dict):
            continue
        relative = str(patch.get("file", ""))
        try:
            results.append(
                _apply_exact_or_normalized_patch(
                    store,
                    change_id,
                    relative,
                    str(patch.get("search", "")),
                    str(patch.get("replace", "")),
                )
            )
        except (SelfDevError, OSError) as exc:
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


def _make_worktree_toolchain(
    store: SelfDevelopmentStore,
    change_id: str,
    gate: Any,
) -> list[Any]:
    """Build worktree-scoped read/search/edit/test tools for the iterative coding agent."""
    record = store.get(change_id)
    workspace = Path(record["workspace"]).resolve()

    def wt_list_files(folder: str = "") -> list[str]:
        """List editable and inspectable Python files inside the isolated candidate worktree.

        Args:
            folder: Optional subdirectory filter ('core', 'tools', 'voice', or 'tests').

        Returns:
            Repository-relative Python file paths with '[PROTECTED]' tag on non-editable files.
        """
        sub = folder.strip().strip("/\\").lower()
        roots = [sub] if sub in {"core", "tools", "voice", "tests"} else ["core", "tools", "voice", "tests"]
        found: list[str] = []
        for root_name in roots:
            root_dir = workspace / root_name
            if not root_dir.is_dir():
                continue
            for path in sorted(root_dir.glob("*.py")):
                rel = f"{root_name}/{path.name}"
                tag = " [PROTECTED]" if rel in PROTECTED_PATHS else ""
                found.append(f"{rel}{tag}")
        return found

    def wt_search_code(query: str, limit: int = 25) -> list[str]:
        """Search source lines in the candidate worktree for symbols, imports, or patterns.

        Args:
            query: Case-insensitive literal text to search for.
            limit: Maximum matching lines to return (1-50).

        Returns:
            Matching 'file:line: snippet' strings.
        """
        return SourceIndex(workspace).search(query, limit=max(1, min(50, int(limit))))

    def wt_read_file(relative_path: str, start_line: int = 1, end_line: int = 220) -> str:
        """Read numbered source lines from a file inside the isolated candidate worktree.

        Args:
            relative_path: Worktree-relative path such as 'tools/pdf_to_word.py'.
            start_line: One-based start line number.
            end_line: One-based inclusive end line number.

        Returns:
            Numbered file contents or a concise error message.
        """
        rel = relative_path.strip().lstrip("/\\").replace("\\", "/")
        if not rel or ".." in Path(rel).parts:
            return "Invalid path."
        target = (workspace / rel).resolve()
        if workspace not in target.parents or not target.is_file():
            return f"File not found in candidate worktree: {relative_path}"
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        first = max(1, int(start_line))
        last = min(len(lines), max(first, min(first + 300, int(end_line))))
        body = "\n".join(f"{idx}: {lines[idx - 1]}" for idx in range(first, last + 1))
        return f"=== {rel} ({first}-{last} of {len(lines)}) ===\n{body}"

    def wt_edit_file(relative_path: str, search: str, replace: str) -> str:
        """Edit an existing non-protected Python file inside the candidate worktree via search/replace.

        Args:
            relative_path: Worktree-relative editable file path (e.g. 'core/intents.py').
            search: Exact existing code block to replace.
            replace: Replacement code block.

        Returns:
            Status message confirming the staged patch or explaining the anchor error.
        """
        try:
            set_progress(f"Editing {relative_path}...", active=True)
            return _apply_exact_or_normalized_patch(store, change_id, relative_path, search, replace)
        except (SelfDevError, OSError) as exc:
            return f"Patch failed for {relative_path}: {exc}"

    def wt_write_module(relative_path: str, content: str) -> str:
        """Create or overwrite a candidate tool module ('tools/*.py') or test ('tests/test_*.py').

        Args:
            relative_path: Worktree-relative path under tools/ or tests/.
            content: Full Python source code for the module.

        Returns:
            Status message confirming the module was written or explaining policy rejection.
        """
        rel = relative_path.replace("\\", "/").strip().lstrip("/")
        is_test = rel.startswith("tests/")
        if not (rel.startswith("tools/") or is_test):
            return "wt_write_module only creates/updates modules under tools/ or tests/."
        try:
            set_progress(f"Writing {rel}...", active=True)
            return _upsert_candidate_file(store, change_id, rel, content, is_test=is_test)
        except (SelfDevError, OSError) as exc:
            return f"Write rejected for {rel}: {exc}"

    def wt_inspect_diff() -> str:
        """Return the current staged Git diff inside the candidate worktree."""
        try:
            return store.diff_text(change_id, max_chars=7000)
        except (SelfDevError, OSError) as exc:
            return f"Could not render diff: {exc}"

    def wt_install_package(package_name: str) -> dict[str, Any]:
        """Install an approved third-party PyPI package needed by the candidate module.

        Args:
            package_name: Exact PyPI package name (e.g. 'openpyxl', 'python-docx', 'yt-dlp').

        Returns:
            Installation result dictionary.
        """
        from tools.dependency_manager import install_approved_dependency

        set_progress(f"Installing {package_name}...", active=True)
        res = install_approved_dependency(package_name.strip())
        if res.get("status") in {"installed", "already_installed"}:
            importlib.invalidate_caches()
        return res

    def wt_validate_and_test(test_target: str = "") -> dict[str, Any]:
        """Run static checks, auto-install missing PyPI imports if approved, and execute tests.

        Args:
            test_target: Optional single test module (e.g. 'tests/test_x.py') or empty string for full suite.

        Returns:
            Dictionary with 'validation' and 'tests' outcomes including exact error tracebacks.
        """
        set_progress("Validating candidate code...", active=True)
        try:
            val = store.validate(change_id)
        except SelfDevError as exc:
            return {"validation": {"errors": [str(exc)]}, "tests": None}
        if val.get("errors"):
            return {"validation": val, "tests": None}

        missing = _scan_missing_packages(workspace, val.get("changed_files", []))
        if missing:
            _ensure_packages(missing)

        set_progress("Running candidate tests...", active=True)
        t_res = store.run_tests(change_id, gate, test_target=test_target)
        return {"validation": val, "tests": t_res}

    return [
        wt_list_files,
        wt_search_code,
        wt_read_file,
        wt_edit_file,
        wt_write_module,
        wt_inspect_diff,
        wt_install_package,
        wt_validate_and_test,
    ]


def self_modify_feature(request: str, auto_rebuild: bool = False) -> str:
    """Legacy Phase-0 backend modification helper without DevelopmentLedgerStore tracking.

    Prefer `engineer_capability(request)` for all new capabilities, bug fixes, and source modifications.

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
    set_progress("Analyzing codebase & setting up worktree...", active=True)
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

    change_id = record["change_id"]
    gate = get_safety_gate()
    workspace = Path(record["workspace"])
    index = SourceIndex(workspace).build()
    editable_records = [
        source for source in index.records
        if source.path.split("/", 1)[0] in {"core", "tools", "voice", "tests"}
        and source.path not in PROTECTED_PATHS
    ]
    inventory = "\n".join(
        f"- {item.path}: {item.summary}; symbols: {', '.join(item.symbols[:10])}"
        for item in editable_records
    )

    wt_tools = _make_worktree_toolchain(store, change_id, gate)
    coding_system = (
        "You are Ultron's iterative backend software engineer operating strictly inside an isolated Git worktree.\n"
        "You have real tools to list, search, read, edit, and create files, inspect diffs, install missing PyPI packages, "
        "and run static validation + unit tests.\n"
        "MANDATORY WORKFLOW:\n"
        "1. First inspect relevant files with `wt_list_files` / `wt_search_code` / `wt_read_file` (especially a clean tool example like `tools/pdf_to_word.py` or `tools/math_utils.py`).\n"
        "2. Plan minimally and cleanly. Edit existing editable files via `wt_edit_file`, or create a new tool via `wt_write_module('tools/<name>.py', ...)` plus a focused unittest file `wt_write_module('tests/test_<name>.py', ...)` that exercises real behavior (never empty `pass` tests).\n"
        "3. Rules for all tools/*.py modules: complete parameter types, return type annotations, and clear docstrings on every public function.\n"
        "   For NEW tools/*.py modules: NEVER import os/sys/pathlib/subprocess/shutil/tempfile; never place runtime statements/calls at module top level (top-level `try: import ...` or literal constants only).\n"
        "   NEVER attempt to modify UI/QML/themes or [PROTECTED] files.\n"
        "4. Always call `wt_validate_and_test` after your edits. If static checks or tests fail, read the exact error/traceback, inspect the code with `wt_read_file`, fix it with `wt_edit_file` or `wt_write_module`, and re-run `wt_validate_and_test` until everything passes!"
    )

    session_prompt = (
        f"OPERATOR REQUEST:\n{request}\n\n"
        f"EDITABLE REPOSITORY INVENTORY:\n{inventory[:9000]}\n\n"
        "Implement this completely inside the isolated worktree, verify with `wt_validate_and_test('')` (full suite), "
        "and fix any validation or test failures before finishing."
    )

    store.set_plan(change_id, f"Iterative worktree implementation for: {request[:300]}")
    try:
        set_progress("Developing & testing in isolated worktree...", active=True)
        agent_summary = provider.run_coding_session(
            coding_system, session_prompt, tools=wt_tools, max_remote_calls=24
        )
        if agent_summary:
            store.set_plan(change_id, agent_summary[:2000])
    except Exception as exc:
        logger.warning("Iterative coding session error for %s: %s", change_id, exc)

    changed = store._changed_paths(store.get(change_id))
    if not changed:
        store.cleanup_empty_draft(change_id)
        return f"Candidate {change_id} made no edits in the isolated worktree. Live source is untouched."

    # Enforce independent final static validation + full test-suite verification.
    validation: dict[str, Any] = {}
    test_result: dict[str, Any] | None = None
    for round_idx in range(3):
        set_progress("Verifying candidate validation...", active=True)
        try:
            validation = store.validate(change_id)
        except SelfDevError as exc:
            validation = {"errors": [str(exc)], "changed_files": changed}

        if not validation.get("errors"):
            missing = _scan_missing_packages(workspace, validation.get("changed_files", []))
            if missing:
                _ensure_packages(missing)
            set_progress("Running full verification test suite...", active=True)
            test_result = store.run_tests(change_id, gate)
            if test_result.get("status") in {"passed", "no_tests", "denied"}:
                break
            failure_detail = str(test_result.get("output") or test_result.get("message") or "")[-2600:]
        else:
            failure_detail = f"Validation errors: {validation['errors']}"

        if round_idx == 2:
            break

        set_progress(f"Repairing candidate failure (round {round_idx + 1}/2)...", active=True)
        try:
            diff_preview = store.diff_text(change_id, max_chars=5000)
            repair_prompt = (
                f"The candidate failed verification. Read the candidate files/errors, fix ALL errors without weakening tests, "
                f"and re-verify with `wt_validate_and_test('')`.\n"
                f"REQUEST: {request}\nFAILURE:\n{failure_detail}\n\nCURRENT DIFF:\n{diff_preview}"
            )
            provider.run_coding_session(coding_system, repair_prompt, tools=wt_tools, max_remote_calls=18)
        except Exception as exc:
            logger.warning("Repair session %d failed for %s: %s", round_idx + 1, change_id, exc)

    if validation.get("errors"):
        return (
            f"Candidate {change_id} failed validation after iterative repair attempts. "
            f"No live files were changed. Errors: {validation['errors']}"
        )

    assert test_result is not None
    if test_result.get("status") != "passed":
        return (
            f"Candidate {change_id} was not promoted. Test status: {test_result.get('status')}. "
            f"Live source is untouched. Details: {test_result.get('output', test_result.get('message', ''))}"
        )

    try:
        commit_sha = store.commit_candidate(change_id)
    except (SelfDevError, OSError, subprocess.SubprocessError) as exc:
        return f"Candidate {change_id} validated but could not be checkpointed: {exc}. Live source is untouched."

    append_development_event(
        "candidate",
        f"Candidate {change_id} validated: {store.get(change_id)['request'][:160]}",
        {"files": validation.get("changed_files", []), "branch": record["branch"]},
    )
    return (
        f"Validated self-development candidate {change_id} on branch {record['branch']} "
        f"(checkpoint {commit_sha[:12]}). Files: {', '.join(validation.get('changed_files', []))}. "
        "Static checks passed and all repository tests passed. "
        "Next: call promote_self_change(change_id) to present the SafetyGate approval prompt and activate it immediately."
        + (" Automatic rebuild was intentionally withheld." if auto_rebuild else "")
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
        from core.capabilities import activate_promoted_capabilities

        activation = activate_promoted_capabilities()
        result["activated_capabilities"] = activation.get("activated_capabilities", [])
        result["capability_count"] = activation.get("capability_count", 0)
        result["hook_updated"] = activation.get("hook_updated", False)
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


def analyze_engineering_request(request: str) -> dict[str, Any]:
    """Analyze whether a request reuses an existing capability, fixes a bug, modifies core code, or builds new code.

    Inspects live capabilities, Phase 2 technical knowledge & implementation specs, codebase module
    dependents, and load errors before starting code modifications.

    Args:
        request: Natural-language feature, fix, or improvement request.

    Returns:
        Structured engineering decision including strategy, target_modules, affected_dependents, and research gaps.
    """
    from core.engineering import analyze_engineering_request as _analyze

    return _analyze(request)


def engineer_capability(
    request: str,
    target_files: list[str] | None = None,
    verify_full_suite: bool = True,
    force_develop: bool = False,
) -> dict[str, Any]:
    """Run Ultron's full Phase 3 autonomous engineering loop inside an isolated Git worktree.

    Automatically evaluates existing capabilities, retrieves/gathers Phase 2 technical research,
    creates or modifies backend modules (`core/`, `tools/`, `tests/`), installs missing `.venv`
    dependencies when authorized, generates tests, iteratively repairs failures, and commits a
    verified candidate checkpoint ready for Phase 4 / operator promotion.

    Args:
        request: Natural-language specification of the capability, modification, or bug fix.
        target_files: Optional list of candidate relative file paths to inspect/modify first.
        verify_full_suite: If True, run the full repository regression suite after targeted tests pass.
        force_develop: If True, stage a candidate change even if a related capability already exists.

    Returns:
        Structured Phase 3 engineering outcome including run_id, change_id, files_created,
        files_modified, dependency_changes, tests_created, tests_passed, tests_failed,
        candidate_checkpoint, and ready_for_integration.
    """
    from core.engineering import run_autonomous_engineering

    return run_autonomous_engineering(
        request,
        target_files=target_files,
        verify_full_suite=bool(verify_full_suite),
        force_develop=bool(force_develop),
    )


def get_development_run(run_id: str) -> dict[str, Any]:
    """Retrieve a persistent Phase 3 autonomous development run record across restarts.

    Args:
        run_id: Twelve-character hex development run ID returned by engineer_capability().

    Returns:
        Full persisted development ledger entry or an error dictionary if unknown.
    """
    from core.engineering import DevelopmentLedgerStore

    store = DevelopmentLedgerStore()
    try:
        run = store.get_run(run_id)
        return run if run is not None else {"error": f"Development run '{run_id}' was not found."}
    finally:
        store.close()


def list_development_runs(limit: int = 15) -> list[dict[str, Any]]:
    """List recent persistent Phase 3 development runs (surviving application restarts).

    Args:
        limit: Maximum number of runs to return (1-50).

    Returns:
        Newest development runs with strategy, status, created/modified files, and integration readiness.
    """
    from core.engineering import DevelopmentLedgerStore

    store = DevelopmentLedgerStore()
    try:
        runs = store.list_runs(limit=max(1, min(50, int(limit))))
        return [
            {
                "run_id": r.get("run_id"),
                "change_id": r.get("change_id"),
                "strategy": r.get("strategy"),
                "status": r.get("status"),
                "request": r.get("request"),
                "files_created": r.get("files_created", []),
                "files_modified": r.get("files_modified", []),
                "tests_created": r.get("tests_created", []),
                "ready_for_integration": bool(r.get("ready_for_integration", False)),
                "updated_at": r.get("updated_at"),
            }
            for r in runs
        ]
    finally:
        store.close()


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
