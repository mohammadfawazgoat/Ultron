"""Phase 3 Autonomous Self-Coding, Debugging, Dependency & Development Ledger Engine."""

from __future__ import annotations

import ast
import importlib
import importlib.util
import json
import logging
import py_compile
import re
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.architecture import ArchitectureKnowledgeStore
from core.capabilities import get_live_capabilities
from core.codebase import get_codebase_index
from core.coding_providers import CodeProviderError, get_coding_provider
from core.dev_changelog import append_development_event
from core.memory import MemoryStore
from core.paths import get_bundle_dir, get_source_repo_dir
from core.progress import set_progress
from core.research import fetch_pypi_package, infer_package_candidate
from core.safety import get_safety_gate
from core.selfdev import (
    EDITABLE_ROOTS,
    PROTECTED_PATHS,
    SelfDevError,
    SelfDevelopmentStore,
    _file_sha256,
    _repo_python,
    validate_editable_relative_path,
)

logger = logging.getLogger("ultron.engineering")

_DEV_RUN_PREFIX = "dev_run:"
_BUG_RE = re.compile(r"\b(fix|repair|debug|broken|failing|bug|error|crash|traceback|heal)\b", re.IGNORECASE)
_MODIFY_RE = re.compile(
    r"\b(inspect|improve|enhance|upgrade|modify|rewrite|refactor|update|extend|optimize)\b",
    re.IGNORECASE,
)
_BUILD_RE = re.compile(
    r"\b(create|build|add|develop|engineer|implement|make|write|integrate|utility|tool|capability)\b",
    re.IGNORECASE,
)
_MULTIFILE_RE = re.compile(
    r"\b(multi[- ]?file|architecture|integration|pipeline|orchestrat|github\s+api|oauth|provider|engine)\b",
    re.IGNORECASE,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _import_to_pypi_name(mod_root: str) -> str:
    mapping = {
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
        "github": "PyGithub",
    }
    return mapping.get(mod_root, mod_root)


class DevelopmentLedgerStore:
    """Persistent development execution ledger surviving restarts via SQLite MemoryStore."""

    def __init__(self, memory: MemoryStore | None = None) -> None:
        self._owns_memory = memory is None
        self.memory = memory or MemoryStore()

    def close(self) -> None:
        if self._owns_memory:
            self.memory.close()

    def create_run(self, *, request: str, strategy: str, change_id: str = "") -> dict[str, Any]:
        run_id = uuid.uuid4().hex[:12]
        now = _utc_now()
        record: dict[str, Any] = {
            "run_id": run_id,
            "change_id": change_id,
            "request": request.strip()[:2000],
            "strategy": strategy,
            "status": "planning",
            "created_at": now,
            "updated_at": now,
            "knowledge_consumed": [],
            "files_inspected": [],
            "files_created": [],
            "files_modified": [],
            "affected_dependents": [],
            "dependency_changes": [],
            "commands_executed": [],
            "tests_created": [],
            "tests_passed": [],
            "tests_failed": [],
            "errors_encountered": [],
            "repair_attempts": [],
            "file_hashes": {},
            "candidate_checkpoint": {},
            "remaining_limitations": [],
            "ready_for_integration": False,
            "next_phase_handoff": {},
        }
        self.memory.set_preference(_DEV_RUN_PREFIX + run_id, record)
        return record

    def save_run(self, record: dict[str, Any]) -> dict[str, Any]:
        run_id = str(record.get("run_id", "")).strip().lower()
        if not run_id:
            raise ValueError("Development run missing run_id.")
        record["updated_at"] = _utc_now()
        self.memory.set_preference(_DEV_RUN_PREFIX + run_id, record)
        return record

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        norm = run_id.strip().lower()
        if not norm or not re.fullmatch(r"[a-f0-9]{12}", norm):
            return None
        val = self.memory.get_preference(_DEV_RUN_PREFIX + norm)
        return val if isinstance(val, dict) else None

    def list_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        items = self.memory.get_all_preferences()
        runs = [
            v
            for k, v in items.items()
            if k.startswith(_DEV_RUN_PREFIX) and isinstance(v, dict)
        ]
        runs.sort(key=lambda item: str(item.get("updated_at", "")), reverse=True)
        return runs[: max(1, min(100, int(limit)))]


def parse_unittest_failures(output: str) -> dict[str, Any]:
    """Extract failing test names, exceptions, and trace locations from unittest output."""
    text = output or ""
    failed_tests: list[str] = []
    passed_tests: list[str] = []
    locations: list[str] = []
    exceptions: list[str] = []

    for line in text.splitlines():
        s = line.strip()
        m_ok = re.match(r"^(test_[A-Za-z0-9_]+)\s+\([^)]+\)\s+\.\.\.\s+ok$", s)
        if m_ok:
            passed_tests.append(m_ok.group(1))
            continue
        m_fail = re.match(r"^(FAIL|ERROR):\s+([A-Za-z0-9_.-]+(?:\s+\([^)]+\))?)$", s)
        if m_fail:
            failed_tests.append(m_fail.group(2))
            continue
        m_inline = re.match(r"^(test_[A-Za-z0-9_]+)\s+\([^)]+\)\s+\.\.\.\s+(FAIL|ERROR)$", s)
        if m_inline:
            failed_tests.append(m_inline.group(1))
            continue
        m_loc = re.search(r'File "([^"]+)", line (\d+), in ([A-Za-z0-9_<>]+)', s)
        if m_loc:
            locations.append(f"{Path(m_loc.group(1)).name}:{m_loc.group(2)} in {m_loc.group(3)}")
        if re.match(r"^[A-Za-z0-9_]*(?:Error|Exception|Warning):\s+", s):
            exceptions.append(s[:300])

    return {
        "passed_tests": sorted(set(passed_tests)),
        "failed_tests": sorted(set(failed_tests)),
        "locations": locations[-8:],
        "exceptions": exceptions[-8:],
    }


def quick_check_file(workspace: Path, relative_path: str, base_sha: str = "") -> dict[str, Any]:
    """Run immediate AST, bytecode compile, policy, and import checks on one candidate file."""
    rel = relative_path.strip().replace("\\", "/").lstrip("/")
    target = (workspace / rel).resolve()
    if workspace not in target.parents or not target.is_file():
        return {"ok": False, "errors": [f"File missing in worktree: {rel}"], "missing_packages": []}

    errors: list[str] = []
    missing_pkgs: list[str] = []
    try:
        source = target.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return {"ok": False, "errors": [f"Cannot read {rel}: {exc}"], "missing_packages": []}

    try:
        tree = ast.parse(source, filename=str(target))
    except SyntaxError as exc:
        return {"ok": False, "errors": [f"SyntaxError in {rel} line {exc.lineno}: {exc.msg}"], "missing_packages": []}

    errors.extend(f"{rel}: {msg}" for msg in SelfDevelopmentStore._validate_tool_annotations(target, source))

    is_new_file = False
    if base_sha:
        is_new_file = (
            subprocess.run(
                ["git", "cat-file", "-e", f"{base_sha}:{rel}"],
                cwd=str(workspace),
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).returncode
            != 0
        )
    if is_new_file and rel.startswith("tools/"):
        errors.extend(f"{rel}: {msg}" for msg in SelfDevelopmentStore._validate_new_tool_imports(tree))

    try:
        py_compile.compile(str(target), doraise=True)
    except py_compile.PyCompileError as exc:
        errors.append(f"Compile error in {rel}: {exc.msg}")

    stdlib_names = getattr(sys, "stdlib_module_names", frozenset())
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_roots.update(a.name.split(".", 1)[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            imported_roots.add(node.module.split(".", 1)[0])
    for root_mod in sorted(imported_roots):
        if root_mod in stdlib_names or root_mod in {"core", "tools", "voice", "tests", "ui"}:
            continue
        if importlib.util.find_spec(root_mod) is None:
            pkg = _import_to_pypi_name(root_mod)
            if pkg not in missing_pkgs:
                missing_pkgs.append(pkg)

    return {
        "ok": not errors,
        "file": rel,
        "sha256": _file_sha256(target),
        "errors": errors,
        "missing_packages": missing_pkgs,
    }


def _inspect_dependents(inspect_root: Path, rel_paths: list[str]) -> list[dict[str, Any]]:
    """Use CodebaseIndex to compute reverse dependencies affected by modifying `rel_paths`."""
    idx = get_codebase_index(inspect_root)
    idx.refresh()
    details: list[dict[str, Any]] = []
    seen: set[str] = set()
    for rel in rel_paths:
        if rel in seen:
            continue
        seen.add(rel)
        mod_info = idx.inspect_module(rel)
        if isinstance(mod_info, dict) and "error" not in mod_info:
            details.append(
                {
                    "module": rel,
                    "imported_by": list(mod_info.get("imported_by") or []),
                    "project_imports": list(mod_info.get("project_imports") or []),
                }
            )
    return details


def analyze_engineering_request(request: str, memory: MemoryStore | None = None) -> dict[str, Any]:
    """Autonomous Development Decision Engine: decide reuse vs repair vs modify vs build + research needs."""
    cleaned = " ".join((request or "").split())
    if not cleaned:
        return {"error": "Describe the requested feature, fix, or capability."}

    from tools.tech_learning import detect_knowledge_gaps

    repo_root = get_source_repo_dir()
    inspect_root = repo_root.resolve() if repo_root is not None else get_bundle_dir().resolve()

    from core.brain import LAST_TOOL_LOAD_ERRORS

    caps = get_live_capabilities(query="", include_retired=False, refresh=True)
    idx = get_codebase_index(inspect_root)
    idx.refresh()
    health = idx.audit_health(load_errors=LAST_TOOL_LOAD_ERRORS)
    gaps = detect_knowledge_gaps(cleaned)

    terms = [str(t) for t in gaps.get("topic_terms") or []]
    matched_caps = list(gaps.get("existing_capabilities") or [])
    related_modules = [str(m.get("path", "")) for m in (gaps.get("related_code_modules") or []) if m.get("path")]

    wants_fix = bool(_BUG_RE.search(cleaned))
    wants_modify = bool(_MODIFY_RE.search(cleaned))
    wants_build = bool(_BUILD_RE.search(cleaned))
    wants_multi = bool(_MULTIFILE_RE.search(cleaned))

    # Filter out meta self-development tools and generic spec glue words when scoring domain capability matches
    generic_spec_words = {
        "function", "method", "class", "module", "dict", "list", "str", "int", "bool",
        "float", "json", "http", "https", "url", "api", "unit", "test", "tests",
        "error", "errors", "robust", "robustly", "handle", "handles", "handling",
        "extract", "extracts", "return", "returns", "accept", "accepts", "query",
        "queries", "retrieving", "retrieve", "retrieves", "information", "details",
        "new", "capability", "utility", "tool", "tools", "using", "py", "module",
        "includes", "create", "build", "httpx", "requests",
    }
    domain_terms = [t for t in terms if t not in generic_spec_words] or terms
    explicit_target_match = re.search(r"\b(?:tools|core|voice)/([A-Za-z0-9_]+)\.py\b", cleaned)
    explicit_target_stem = explicit_target_match.group(1).lower() if explicit_target_match else ""
    scored_domain_caps: list[tuple[int, int, dict[str, Any]]] = []
    for c in matched_caps:
        mod = str(c.get("module", ""))
        if any(
            meta in mod
            for meta in (
                "self_engineer",
                "tech_learning",
                "capability_catalog",
                "task_management",
                "improvement_scanner",
                "dev_changelog",
                "agent_orchestrator",
            )
        ):
            continue
        id_name = f"{c.get('name', '')} {c.get('module', '')}".lower()
        hay = f"{id_name} {c.get('description', '')}".lower()
        name_hits = sum(1 for t in domain_terms if t in id_name)
        total_hits = sum(1 for t in domain_terms if t in hay)
        if total_hits >= 2 or (len(domain_terms) == 1 and total_hits == 1):
            scored_domain_caps.append((name_hits, total_hits, c))
    scored_domain_caps.sort(key=lambda pair: (-pair[0], -pair[1]))
    domain_caps = [c for _, _, c in scored_domain_caps]
    target_already_exists = bool(
        explicit_target_stem and any(explicit_target_stem in str(c.get("module", "")).lower() for c in domain_caps)
    )
    strong_name_match = bool(
        scored_domain_caps
        and (scored_domain_caps[0][0] >= 2 or (len(domain_terms) == 1 and scored_domain_caps[0][0] == 1))
        and (not explicit_target_stem or target_already_exists)
    )

    editable_targets = [
        p
        for p in related_modules
        if p.split("/", 1)[0] in EDITABLE_ROOTS and p not in PROTECTED_PATHS
    ]

    # Classify cleanly into distinct engineering modes
    load_errors = dict(LAST_TOOL_LOAD_ERRORS)
    broken_matching = [
        mod for mod in load_errors
        if any(t in mod.lower() for t in terms)
    ]

    if broken_matching or (wants_fix and (editable_targets or not domain_caps)):
        strategy = "repair_broken"
        should_write_code = True
        reason = "Detected broken/failing module or explicit bug-repair request; will diagnose and repair iteratively."
    elif wants_modify and editable_targets:
        strategy = "modify_existing"
        should_write_code = True
        reason = f"Explicit request to improve/modify existing backend module(s): {', '.join(editable_targets[:4])}."
    elif domain_caps and (strong_name_match or not wants_build) and not wants_modify and not wants_fix:
        strategy = "reuse_existing"
        should_write_code = False
        reason = "Healthy existing capability already matches this request; reuse it instead of generating duplicate code."
    elif wants_multi or len(editable_targets) >= 2:
        strategy = "multi_file_architecture"
        should_write_code = True
        reason = "Request spans multiple architectural components or external API integration requiring multi-file design."
    else:
        strategy = "create_new_capability"
        should_write_code = True
        reason = "Required capability is missing from healthy runtime tools; will build, test, and stage it."

    dependents = _inspect_dependents(inspect_root, editable_targets[:5])
    pkg_candidate = str(gaps.get("inferred_package") or "")

    return {
        "request": cleaned,
        "strategy": strategy,
        "should_write_code": should_write_code,
        "editable_checkout_available": bool(repo_root and (repo_root / ".git").exists()),
        "repo_root": str(repo_root) if repo_root else "",
        "existing_capabilities": domain_caps[:8],
        "target_modules": editable_targets[:6],
        "affected_dependents": dependents,
        "fresh_cached_knowledge": gaps.get("fresh_cached_knowledge") or [],
        "cached_implementation_specs": gaps.get("cached_implementation_specs") or [],
        "needs_external_research": bool(gaps.get("needs_external_research")),
        "suggested_package": pkg_candidate,
        "load_errors": load_errors,
        "codebase_healthy": bool(health.get("healthy", True)),
        "reasoning": reason,
    }


def _gather_research_brief(request: str, analysis: dict[str, Any]) -> tuple[str, list[str]]:
    """Retrieve stored Phase 2 knowledge/specs or run research automatically before coding."""
    consumed: list[str] = []
    sections: list[str] = []

    store = ArchitectureKnowledgeStore()
    try:
        tech_hits = store.list_technical_knowledge(
            query=request, category="tech_knowledge", include_stale=False, limit=3
        )
        spec_hits = store.list_technical_knowledge(
            query=request, category="impl_spec", include_stale=True, limit=2
        )

        # Auto-research when missing fresh knowledge and a new capability or external tech is involved
        if not tech_hits and analysis.get("needs_external_research"):
            try:
                from tools.tech_learning import research_technology

                pkg = str(analysis.get("suggested_package") or "")
                set_progress(f"Researching {pkg or request[:40]}...", active=True)
                res = research_technology(topic=request[:180], package_name=pkg, max_pages=2)
                if isinstance(res, dict) and not res.get("error"):
                    tech_hits = [
                        {
                            "key": f"research:{pkg or 'topic'}",
                            "title": f"Auto-researched: {pkg or request[:60]}",
                            "structured_data": res,
                        }
                    ]
                    consumed.append(f"auto_research:{pkg or 'topic'}")
            except Exception as exc:
                logger.debug("Pre-coding research skipped/failed safely: %s", exc)

        for hit in tech_hits:
            consumed.append(str(hit.get("key", "")))
            data = hit.get("structured_data") or hit.get("content") or ""
            sections.append(
                f"TECH KNOWLEDGE [{hit.get('title', '')}]:\n"
                + (json.dumps(data, indent=2, default=str)[:3200] if isinstance(data, dict) else str(data)[:3200])
            )
        for spec in spec_hits:
            consumed.append(str(spec.get("key", "")))
            data = spec.get("structured_data") or spec.get("content") or ""
            sections.append(
                f"IMPLEMENTATION SPEC [{spec.get('title', '')}]:\n"
                + (json.dumps(data, indent=2, default=str)[:3200] if isinstance(data, dict) else str(data)[:3200])
            )
    finally:
        store.close()

    return "\n\n".join(sections), [c for c in consumed if c]


def verify_and_install_dependency(
    package_name: str,
    version: str = "",
    *,
    import_name: str = "",
    store: SelfDevelopmentStore | None = None,
    change_id: str = "",
) -> dict[str, Any]:
    """Check PyPI compatibility, install into repo `.venv`, verify import, and record declaration."""
    from tools.dependency_manager import install_approved_dependency

    pkg = package_name.strip()
    if not pkg:
        return {"error": "Package name is required."}

    repo_root = get_source_repo_dir()
    if repo_root is None:
        return {"error": "No editable source checkout found; packaged build cannot modify project environment."}
    interpreter = _repo_python(repo_root)
    if interpreter is None or ".venv" not in str(interpreter):
        return {"error": "Project .venv interpreter missing; refusing to install into unrelated global Python."}

    pypi_info = fetch_pypi_package(pkg, timeout_seconds=8)
    requires_py = str(pypi_info.get("requires_python") or "")
    latest_ver = str(pypi_info.get("version") or "")
    install_res = install_approved_dependency(pkg, version=version.strip())
    status = str(install_res.get("status") or "")

    verified_import = False
    mod_to_test = (import_name or pkg).strip().replace("-", "_")
    if status in {"installed", "already_installed"}:
        proc = subprocess.run(
            [str(interpreter), "-c", f"import importlib; importlib.import_module({mod_to_test!r}); print('IMPORT_OK')"],
            cwd=str(repo_root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        verified_import = proc.returncode == 0 and "IMPORT_OK" in proc.stdout

    if store is not None and change_id and status in {"installed", "already_installed"}:
        try:
            store.record_dependency_declaration(change_id, pkg, status=status, version=version or latest_ver)
        except Exception:
            pass

    return {
        "package": pkg,
        "requested_version": version.strip() or latest_ver,
        "requires_python": requires_py,
        "pypi_found": bool(pypi_info.get("found")),
        "status": status or ("error" if install_res.get("error") else "unknown"),
        "verified_import": verified_import,
        "interpreter": str(interpreter),
        "details": install_res,
    }


def build_engineering_toolchain(
    store: SelfDevelopmentStore,
    change_id: str,
    gate: Any,
    dev_ledger: DevelopmentLedgerStore,
    dev_run: dict[str, Any],
) -> list[Any]:
    """Build complete worktree-scoped autonomous software-engineering tools for the coding agent."""
    record = store.get(change_id)
    workspace = Path(record["workspace"]).resolve()
    from tools.self_engineer import _apply_exact_or_normalized_patch, _upsert_candidate_file

    def _track_unique(field: str, value: str) -> None:
        arr = dev_run.setdefault(field, [])
        if value and value not in arr:
            arr.append(value)
            dev_ledger.save_run(dev_run)

    def wt_list_files(folder: str = "") -> list[str]:
        """List editable and inspectable Python files inside the isolated candidate worktree.

        Args:
            folder: Optional subdirectory filter ('core', 'tools', 'voice', or 'tests').

        Returns:
            Repository-relative Python file paths with '[PROTECTED]' tag on non-editable files.
        """
        sub = folder.strip().strip("/\\").lower()
        roots = [sub] if sub in EDITABLE_ROOTS else sorted(EDITABLE_ROOTS)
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

    def wt_inspect_module(module_or_path: str) -> dict[str, Any]:
        """Inspect AST symbols, signatures, imports, and reverse dependents inside the worktree.

        Args:
            module_or_path: Module name or relative path such as 'core/brain.py' or 'tools.web_research'.

        Returns:
            Module architecture breakdown including imported_by reverse dependents.
        """
        idx = get_codebase_index(workspace)
        idx.refresh()
        return idx.inspect_module(module_or_path)

    def wt_search_code(query: str, limit: int = 30) -> list[str]:
        """Search source lines statically across the candidate worktree.

        Args:
            query: Case-insensitive literal text to search for.
            limit: Maximum matching lines to return (1-60).

        Returns:
            Matching 'file:line: snippet' strings.
        """
        from core.selfdev import SourceIndex

        return SourceIndex(workspace).search(query, limit=max(1, min(60, int(limit))))

    def wt_read_file(relative_path: str, start_line: int = 1, end_line: int = 500) -> str:
        """Read numbered source lines from a file inside the isolated candidate worktree.

        Args:
            relative_path: Worktree-relative path such as 'core/brain.py' or 'tools/web_research.py'.
            start_line: One-based start line number.
            end_line: One-based inclusive end line number (up to 650 lines per read).

        Returns:
            Numbered source lines, file SHA-256 header, or a concise error message.
        """
        rel = relative_path.strip().lstrip("/\\").replace("\\", "/")
        if not rel or ".." in Path(rel).parts:
            return "Invalid path."
        target = (workspace / rel).resolve()
        if workspace not in target.parents or not target.is_file():
            return f"File not found in candidate worktree: {relative_path}"
        _track_unique("files_inspected", rel)
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        first = max(1, int(start_line))
        last = min(len(lines), max(first, min(first + 650, int(end_line))))
        digest = _file_sha256(target)[:12]
        body = "\n".join(f"{idx}: {lines[idx - 1]}" for idx in range(first, last + 1))
        return f"=== {rel} (lines {first}-{last} of {len(lines)}, sha256:{digest}) ===\n{body}"

    def wt_edit_file(relative_path: str, search: str, replace: str, expected_sha256: str = "") -> str:
        """Edit an existing non-protected Python file inside the candidate worktree and syntax-check it.

        Args:
            relative_path: Worktree-relative editable file path (e.g. 'tools/web_research.py').
            search: Exact existing code block to replace.
            replace: Replacement code block.
            expected_sha256: Optional SHA-256 prefix/hash guard against stale reads.

        Returns:
            Status message confirming the staged patch plus immediate syntax/import check result.
        """
        try:
            set_progress(f"Editing {relative_path}...", active=True)
            rel = relative_path.strip().replace("\\", "/").lstrip("/")
            if expected_sha256:
                cur_sha = _file_sha256((workspace / rel).resolve())
                if not cur_sha.startswith(expected_sha256.strip()):
                    return f"Patch rejected for {rel}: file hash changed ({cur_sha[:12]} != {expected_sha256[:12]})."
            msg = _apply_exact_or_normalized_patch(store, change_id, rel, search, replace)
            _track_unique("files_modified", rel)
            chk = quick_check_file(workspace, rel, base_sha=record.get("base_sha", ""))
            dev_run["file_hashes"][rel] = chk.get("sha256", "")
            dev_ledger.save_run(dev_run)
            if not chk["ok"]:
                return f"{msg}\nIMMEDIATE CHECK WARNING: {chk['errors']}"
            if chk["missing_packages"]:
                return f"{msg}\nNote: uninstalled imports detected: {chk['missing_packages']}"
            return msg
        except (SelfDevError, OSError) as exc:
            _track_unique("errors_encountered", f"edit:{relative_path}: {exc}")
            return f"Patch failed for {relative_path}: {exc}"

    def wt_apply_multi_patch(relative_path: str, patches: list[dict[str, str]]) -> str:
        """Atomically apply multiple search/replace hunks to one editable file in the worktree.

        Args:
            relative_path: Editable file path such as 'core/brain.py'.
            patches: Ordered list of {'search': '...', 'replace': '...'} hunks.

        Returns:
            Status confirming applied hunks plus immediate syntax/import validation.
        """
        try:
            rel = relative_path.strip().replace("\\", "/").lstrip("/")
            msg = store.apply_multi_patch(change_id, rel, patches)
            _track_unique("files_modified", rel)
            chk = quick_check_file(workspace, rel, base_sha=record.get("base_sha", ""))
            if not chk["ok"]:
                return f"{msg}\nIMMEDIATE CHECK WARNING: {chk['errors']}"
            return msg
        except (SelfDevError, OSError) as exc:
            _track_unique("errors_encountered", f"multi_patch:{relative_path}: {exc}")
            return f"Multi-patch failed for {relative_path}: {exc}"

    def wt_write_module(relative_path: str, content: str) -> str:
        """Create or update a backend module under tools/, core/, or tests/ inside the candidate worktree.

        Args:
            relative_path: Worktree-relative path under tools/, core/, or tests/.
            content: Full Python source code for the module.

        Returns:
            Status message plus immediate AST/syntax/policy check result.
        """
        rel = relative_path.replace("\\", "/").strip().lstrip("/")
        is_test = rel.startswith("tests/")
        is_core = rel.startswith("core/")
        if not (rel.startswith("tools/") or is_test or is_core):
            return "wt_write_module only creates/updates modules under tools/, core/, or tests/."
        try:
            set_progress(f"Writing {rel}...", active=True)
            existed = (workspace / rel).exists()
            if is_core and not existed:
                msg = store.add_core_module(change_id, rel, content)
            else:
                msg = _upsert_candidate_file(store, change_id, rel, content, is_test=is_test)
            _track_unique("files_modified" if existed else "files_created", rel)
            if is_test:
                _track_unique("tests_created", rel)
            chk = quick_check_file(workspace, rel, base_sha=record.get("base_sha", ""))
            dev_run["file_hashes"][rel] = chk.get("sha256", "")
            dev_ledger.save_run(dev_run)
            if not chk["ok"]:
                return f"{msg}\nIMMEDIATE CHECK ERRORS: {chk['errors']}"
            if chk["missing_packages"]:
                return f"{msg}\nMissing packages referenced: {chk['missing_packages']}. Install via wt_install_package()."
            return msg
        except (SelfDevError, OSError) as exc:
            _track_unique("errors_encountered", f"write:{rel}: {exc}")
            return f"Write rejected for {rel}: {exc}"

    def wt_get_research_context(topic: str, package_name: str = "") -> dict[str, Any]:
        """Look up stored Phase 2 knowledge/specs or research official docs and PyPI metadata live.

        Args:
            topic: Library, API, or bug/technology topic.
            package_name: Optional PyPI package name to check compatibility & metadata.

        Returns:
            Cached knowledge/specs and optional live research + PyPI metadata.
        """
        from tools.tech_learning import get_implementation_spec, get_learned_knowledge, research_technology

        arch = ArchitectureKnowledgeStore()
        try:
            learned = get_learned_knowledge(topic)
            spec = get_implementation_spec(topic)
            if learned or spec:
                for entry in learned:
                    _track_unique("knowledge_consumed", str(entry.get("key", topic)))
                return {"source": "cached", "learned": learned[:3], "specs": spec[:2]}
        finally:
            arch.close()

        res = research_technology(topic=topic, package_name=package_name, max_pages=2)
        _track_unique("knowledge_consumed", f"live:{package_name or topic[:40]}")
        return {"source": "live_research", "result": res}

    def wt_install_package(package_name: str, version: str = "", import_name: str = "") -> dict[str, Any]:
        """Check PyPI compatibility, install an approved package into repo .venv, and verify import.

        Args:
            package_name: Exact PyPI package name (e.g. 'pypdf', 'python-docx', 'requests').
            version: Optional pinned version string.
            import_name: Optional Python module name if different from PyPI name.

        Returns:
            Structured compatibility, installation, and import-verification status.
        """
        set_progress(f"Checking & installing {package_name}...", active=True)
        res = verify_and_install_dependency(
            package_name,
            version=version,
            import_name=import_name,
            store=store,
            change_id=change_id,
        )
        _track_unique("commands_executed", f"pip_install:{package_name}")
        dev_run["dependency_changes"] = [
            d for d in dev_run.get("dependency_changes", [])
            if d.get("package") != package_name.strip()
        ] + [res]
        dev_ledger.save_run(dev_run)
        return res

    def wt_inspect_diff() -> str:
        """Return the current staged Git diff inside the candidate worktree."""
        try:
            return store.diff_text(change_id, max_chars=8000)
        except (SelfDevError, OSError) as exc:
            return f"Could not render diff: {exc}"

    def wt_validate_and_test(test_target: str = "") -> dict[str, Any]:
        """Run static checks, verify missing imports, and execute targeted or full unittest suite.

        Args:
            test_target: Targeted test file/module (e.g. 'tests/test_x.py') during repair, or '' for full suite.

        Returns:
            Structured validation, parsed test pass/fail breakdown, and error locations.
        """
        from tools.self_engineer import _ensure_packages, _scan_missing_packages

        set_progress("Validating candidate code...", active=True)
        val: dict[str, Any] = {"static_checks": [], "errors": [], "changed_files": []}
        try:
            val = store.validate(change_id)
        except SelfDevError as exc:
            if test_target.strip() and "no changes" in str(exc).lower():
                val = {"static_checks": ["baseline_precheck"], "errors": [], "changed_files": []}
            else:
                _track_unique("errors_encountered", str(exc))
                return {"validation": {"errors": [str(exc)]}, "tests": None}
        if val.get("errors"):
            for err in val["errors"]:
                _track_unique("errors_encountered", str(err))
            return {"validation": val, "tests": None}

        missing = _scan_missing_packages(workspace, val.get("changed_files", []))
        if missing:
            _ensure_packages(missing)

        set_progress(f"Running tests ({test_target or 'full suite'})...", active=True)
        _track_unique("commands_executed", f"unittest:{test_target or 'discover'}")
        t_res = store.run_tests(change_id, gate, test_target=test_target)
        parsed = parse_unittest_failures(str(t_res.get("output") or ""))
        dev_run["tests_passed"] = parsed["passed_tests"]
        dev_run["tests_failed"] = parsed["failed_tests"]
        if t_res.get("status") != "passed":
            for exc_line in parsed.get("exceptions") or []:
                _track_unique("errors_encountered", exc_line)
        dev_ledger.save_run(dev_run)
        t_res["parsed"] = parsed
        return {"validation": val, "tests": t_res}

    def wt_record_discovery(title: str, content: str, category: str = "discovery") -> dict[str, Any]:
        """Persist a verified technical insight or error-fix pattern in ArchitectureKnowledgeStore.

        Args:
            title: Short title describing the learned API detail or fix.
            content: Verified behavior, signatures, or error resolution.
            category: Category such as 'discovery', 'error_pattern', or 'implementation'.

        Returns:
            Saved record confirmation.
        """
        arch = ArchitectureKnowledgeStore()
        try:
            return arch.record(title=title, content=content, category=category)
        finally:
            arch.close()

    return [
        wt_list_files,
        wt_inspect_module,
        wt_search_code,
        wt_read_file,
        wt_edit_file,
        wt_apply_multi_patch,
        wt_write_module,
        wt_get_research_context,
        wt_install_package,
        wt_inspect_diff,
        wt_validate_and_test,
        wt_record_discovery,
    ]


def run_autonomous_engineering(
    request: str,
    *,
    target_files: list[str] | None = None,
    verify_full_suite: bool = True,
    max_repair_rounds: int = 4,
    force_develop: bool = False,
) -> dict[str, Any]:
    """End-to-end Phase 3 autonomous engineering pipeline (decision -> research -> code -> test -> repair -> handoff)."""
    cleaned = " ".join((request or "").split())
    if not cleaned:
        return {"status": "error", "error": "Describe the capability, modification, or bug fix to engineer."}

    gate = get_safety_gate()
    with gate.task_scope():
        return _run_autonomous_engineering_impl(
            cleaned,
            target_files=target_files,
            verify_full_suite=verify_full_suite,
            max_repair_rounds=max_repair_rounds,
            force_develop=force_develop,
        )


def _run_autonomous_engineering_impl(
    request: str,
    *,
    target_files: list[str] | None = None,
    verify_full_suite: bool = True,
    max_repair_rounds: int = 4,
    force_develop: bool = False,
) -> dict[str, Any]:
    from tools.self_engineer import _ensure_packages, _require_repo_root, _scan_missing_packages

    set_progress("Evaluating capability & architecture gaps...", active=True)
    analysis = analyze_engineering_request(request)
    if analysis.get("error"):
        return {"status": "error", "error": analysis["error"]}

    if not analysis.get("should_write_code") and not force_develop:
        return {
            "status": "reused_existing",
            "strategy": analysis["strategy"],
            "existing_capabilities": analysis["existing_capabilities"],
            "ready_for_integration": False,
            "message": analysis["reasoning"],
        }

    try:
        root = _require_repo_root()
    except RuntimeError as exc:
        return {
            "status": "blocked_read_only",
            "error": str(exc),
            "strategy": analysis["strategy"],
            "ready_for_integration": False,
            "remaining_limitations": [
                "No editable Git source checkout was found (standalone packaged executable is read-only without ULTRON_REPO_DIR)."
            ],
        }

    try:
        provider = get_coding_provider()
    except CodeProviderError as exc:
        return {"status": "error", "error": f"No coding provider is ready: {exc}", "ready_for_integration": False}

    dev_ledger = DevelopmentLedgerStore()
    try:
        dev_run = dev_ledger.create_run(request=request, strategy=str(analysis["strategy"]))
        dev_run["affected_dependents"] = list(analysis.get("affected_dependents") or [])
        dev_ledger.save_run(dev_run)

        set_progress("Gathering Phase 2 research & specs...", active=True)
        dev_run["status"] = "researching"
        research_context, consumed = _gather_research_brief(request, analysis)
        dev_run["knowledge_consumed"] = consumed
        dev_ledger.save_run(dev_run)

        store = SelfDevelopmentStore(root)
        try:
            record = store.create(request)
        except (SelfDevError, OSError, subprocess.SubprocessError) as exc:
            dev_run["status"] = "failed"
            dev_run["errors_encountered"].append(str(exc))
            dev_ledger.save_run(dev_run)
            return {"status": "error", "run_id": dev_run["run_id"], "error": f"Could not stage worktree: {exc}", "ready_for_integration": False}

        change_id = record["change_id"]
        dev_run["change_id"] = change_id
        dev_run["status"] = "coding"
        dev_run["candidate_checkpoint"] = {
            "branch": record["branch"],
            "base_sha": record["base_sha"],
            "workspace": record["workspace"],
            "commit_sha": None,
        }
        dev_ledger.save_run(dev_run)

        gate = get_safety_gate()
        workspace = Path(record["workspace"]).resolve()
        wt_tools = build_engineering_toolchain(store, change_id, gate, dev_ledger, dev_run)

        from core.selfdev import SourceIndex

        idx = SourceIndex(workspace).build()
        editable_records = [
            s for s in idx.records
            if s.path.split("/", 1)[0] in EDITABLE_ROOTS and s.path not in PROTECTED_PATHS
        ]
        inventory = "\n".join(
            f"- {item.path} ({item.line_count}L): {item.summary}; symbols: {', '.join(item.symbols[:10])}"
            for item in editable_records
        )
        hinted_files = [
            p for p in (list(target_files or []) + list(analysis.get("target_modules") or []))
            if p and p not in PROTECTED_PATHS
        ]

        coding_system = (
            "You are Ultron's autonomous Phase 3 software engineer working inside an isolated Git worktree.\n"
            "WORKFLOW EFFICIENCY & CORRECTNESS:\n"
            "- If modifying or repairing existing files: inspect them via `wt_read_file` and `wt_inspect_module` first, "
            "then edit surgically with `wt_edit_file` / `wt_apply_multi_patch`. Preserve all security controls "
            "(SSRF validation, URL/path checks, SafetyGate) and update/add targeted tests cleanly using `unittest.mock.patch.object` on imported modules.\n"
            "- If creating a BRAND NEW capability in `tools/<name>.py`: do NOT waste calls reading unrelated modules! "
            "Immediately write `tools/<name>.py` and `tests/test_<name>.py` via `wt_write_module`, then verify via `wt_validate_and_test('tests/test_<name>.py')`.\n"
            "- Prefer Python stdlib (`urllib.request`, `urllib.error`, `json`, `re`, `io`) or already-installed `.venv` packages (`requests`, `pypdf`, `docx`) rather than uninstalled libraries (e.g., avoid `httpx` unless installed via `wt_install_package`).\n"
            "HARD RULES:\n"
            "- Never modify UI/QML/shaders/themes or `[PROTECTED]` files.\n"
            "- Every public function in `tools/*.py` MUST have complete type hints and Google-style docstrings.\n"
            "- For NEW `tools/*.py`: NEVER import `os`, `sys`, `pathlib`, `subprocess`, `shutil`, or `tempfile`, NEVER call builtin `open()`, and place zero runtime calls at module top level (literal constants and `try: import ...` only).\n"
            "- Use `unittest` in `tests/test_<name>.py` (standard library `unittest.TestCase`, zero external test runners needed) and run `wt_validate_and_test` until passed."
        )
        user_prompt = (
            f"ENGINEERING REQUEST:\n{request}\n\n"
            f"DECISION STRATEGY: {analysis['strategy']} — {analysis['reasoning']}\n"
            f"HINTED FILES: {hinted_files or '(auto-select from inventory)'}\n"
            f"AFFECTED DEPENDENTS:\n{json.dumps(analysis.get('affected_dependents') or [], indent=2)[:2500]}\n\n"
            f"PHASE 2 RESEARCH & SPECS:\n{research_context or '(none cached; call wt_get_research_context if needed)'}\n\n"
            f"WORKTREE INVENTORY:\n{inventory[:9500]}"
        )

        store.set_plan(change_id, f"[{analysis['strategy']}] {request[:280]}")
        try:
            set_progress("Engineering candidate implementation & tests...", active=True)
            summary = provider.run_coding_session(coding_system, user_prompt, tools=wt_tools, max_remote_calls=28)
            if isinstance(summary, str) and summary.strip():
                store.set_plan(change_id, summary[:2000])
        except Exception as exc:
            dev_run["errors_encountered"].append(f"coding_session:{exc}")
            logger.warning("Autonomous coding session error (%s): %s", change_id, exc)

        changed = store._changed_paths(store.get(change_id))
        if not changed:
            store.cleanup_empty_draft(change_id)
            dev_run["status"] = "no_changes"
            dev_run["ready_for_integration"] = False
            dev_ledger.save_run(dev_run)
            return {
                "status": "no_changes",
                "run_id": dev_run["run_id"],
                "change_id": change_id,
                "ready_for_integration": False,
                "message": "No candidate source changes were produced in the isolated worktree.",
            }

        def _refresh_changed_breakdown() -> None:
            latest = store._changed_paths(store.get(change_id))
            c_list: list[str] = []
            m_list: list[str] = []
            for rel in latest:
                existed = (
                    subprocess.run(
                        ["git", "cat-file", "-e", f"{record['base_sha']}:{rel}"],
                        cwd=str(workspace),
                        capture_output=True,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    ).returncode
                    == 0
                )
                (m_list if existed else c_list).append(rel)
            dev_run["files_created"] = c_list
            dev_run["files_modified"] = m_list
            dev_run["tests_created"] = [p for p in c_list if p.startswith("tests/")]
            dev_ledger.save_run(dev_run)

        _refresh_changed_breakdown()

        # Iterative static validation + test verification + autonomous repair loop
        validation: dict[str, Any] = {}
        test_result: dict[str, Any] | None = None
        seen_signatures: set[str] = set()

        def _resolve_targeted_tests() -> list[str]:
            targets: list[str] = list(dev_run.get("tests_created") or [])
            for raw_rel in re.findall(r"tests/[A-Za-z0-9_]+\.py", request + " " + " ".join(target_files or [])):
                if raw_rel not in targets and (workspace / raw_rel).is_file():
                    targets.append(raw_rel)
            for rel in list(dev_run.get("files_modified") or []) + list(dev_run.get("files_created") or []):
                if rel.startswith("tests/") and rel not in targets and (workspace / rel).is_file():
                    targets.append(rel)
                else:
                    stem = Path(rel).stem
                    cand_test = f"tests/test_{stem}.py"
                    if cand_test not in targets and (workspace / cand_test).is_file():
                        targets.append(cand_test)
            return targets

        for attempt in range(max(1, int(max_repair_rounds)) + 1):
            dev_run["status"] = "testing" if attempt == 0 else "repairing"
            dev_ledger.save_run(dev_run)
            try:
                validation = store.validate(change_id)
            except SelfDevError as exc:
                validation = {"errors": [str(exc)], "changed_files": changed}

            if not validation.get("errors"):
                missing = _scan_missing_packages(workspace, validation.get("changed_files", []))
                if missing:
                    _ensure_packages(missing)
                targeted_list = _resolve_targeted_tests()
                target_to_run = targeted_list[0] if targeted_list else ""
                test_result = store.run_tests(change_id, gate, test_target=target_to_run)
                if test_result.get("status") == "passed" and len(targeted_list) > 1 and not verify_full_suite:
                    for extra_t in targeted_list[1:]:
                        extra_res = store.run_tests(change_id, gate, test_target=extra_t)
                        if extra_res.get("status") != "passed":
                            test_result = extra_res
                            break
                parsed = parse_unittest_failures(str(test_result.get("output") or ""))
                dev_run["tests_passed"] = parsed["passed_tests"]
                dev_run["tests_failed"] = parsed["failed_tests"]
                if test_result.get("status") in {"passed", "no_tests", "denied"}:
                    if target_to_run and verify_full_suite and test_result.get("status") == "passed":
                        test_result = store.run_tests(change_id, gate, test_target="")
                        parsed_full = parse_unittest_failures(str(test_result.get("output") or ""))
                        dev_run["tests_passed"] = parsed_full["passed_tests"]
                        dev_run["tests_failed"] = parsed_full["failed_tests"]
                    if test_result.get("status") in {"passed", "no_tests", "denied"}:
                        break
                failure_detail = str(test_result.get("output") or test_result.get("message") or "")[-3500:]
            else:
                failure_detail = f"Static validation errors: {validation['errors']}"

            if attempt >= max_repair_rounds:
                break

            sig = f"{validation.get('errors')}|{failure_detail[-400:]}"
            repeated_warning = (
                "WARNING: The exact same error signature occurred before; change strategy instead of repeating the same edit."
                if sig in seen_signatures
                else ""
            )
            seen_signatures.add(sig)
            dev_run["repair_attempts"].append(
                {
                    "attempt": attempt + 1,
                    "failure_excerpt": failure_detail[:700],
                    "repeated_signature": bool(repeated_warning),
                }
            )
            dev_ledger.save_run(dev_run)

            set_progress(f"Repairing candidate failure (round {attempt + 1}/{max_repair_rounds})...", active=True)
            try:
                diff_preview = store.diff_text(change_id, max_chars=5500)
                repair_prompt = (
                    f"Repair round {attempt + 1}. Diagnose the EXACT root cause from the traceback/validation error below, "
                    f"read the implicated source lines, fix the implementation (NEVER weaken tests), and verify cleanly.\n"
                    f"{repeated_warning}\n"
                    f"ORIGINAL REQUEST: {request}\n"
                    f"FAILURE DETAIL:\n{failure_detail}\n\nCURRENT DIFF:\n{diff_preview}"
                )
                provider.run_coding_session(coding_system, repair_prompt, tools=wt_tools, max_remote_calls=18)
                _refresh_changed_breakdown()
            except Exception as exc:
                dev_run["errors_encountered"].append(f"repair_round_{attempt + 1}:{exc}")

        if validation.get("errors") or not test_result or test_result.get("status") != "passed":
            dev_run["status"] = "failed"
            dev_run["ready_for_integration"] = False
            limitations = list(validation.get("errors") or [])
            if test_result and test_result.get("status") != "passed":
                limitations.append(f"test_status={test_result.get('status')}")
            dev_run["remaining_limitations"] = limitations
            dev_ledger.save_run(dev_run)
            return {
                "status": "failed",
                "run_id": dev_run["run_id"],
                "change_id": change_id,
                "strategy": analysis["strategy"],
                "files_created": dev_run["files_created"],
                "files_modified": dev_run["files_modified"],
                "tests_created": dev_run["tests_created"],
                "tests_passed": dev_run["tests_passed"],
                "tests_failed": dev_run["tests_failed"],
                "repair_attempts": dev_run["repair_attempts"],
                "errors_encountered": dev_run["errors_encountered"],
                "remaining_limitations": limitations,
                "ready_for_integration": False,
                "test_output": (test_result or {}).get("output", "")[-2500:],
            }

        try:
            commit_sha = store.commit_candidate(change_id)
        except (SelfDevError, OSError, subprocess.SubprocessError) as exc:
            dev_run["status"] = "failed"
            dev_run["errors_encountered"].append(f"commit_candidate:{exc}")
            dev_run["ready_for_integration"] = False
            dev_ledger.save_run(dev_run)
            return {"status": "error", "run_id": dev_run["run_id"], "change_id": change_id, "error": str(exc), "ready_for_integration": False}

        dev_run["status"] = "validated"
        dev_run["ready_for_integration"] = True
        dev_run["candidate_checkpoint"]["commit_sha"] = commit_sha
        dev_run["next_phase_handoff"] = {
            "change_id": change_id,
            "run_id": dev_run["run_id"],
            "branch": record["branch"],
            "commit_sha": commit_sha,
            "files_created": dev_run["files_created"],
            "files_modified": dev_run["files_modified"],
            "dependency_changes": dev_run["dependency_changes"],
            "tests_created": dev_run["tests_created"],
            "tests_passed": dev_run["tests_passed"],
            "tests_failed": dev_run["tests_failed"],
            "ready_for_integration": True,
            "requires_promotion_confirmation": True,
            "note": "Validated candidate isolated on branch; call promote_self_change(change_id) for live integration.",
        }
        dev_ledger.save_run(dev_run)
        append_development_event(
            "phase3-candidate",
            f"Candidate {change_id} ({analysis['strategy']}) validated for: {request[:140]}",
            {
                "run_id": dev_run["run_id"],
                "files_created": dev_run["files_created"],
                "files_modified": dev_run["files_modified"],
                "commit_sha": commit_sha,
            },
        )
        return {
            "status": "validated",
            "run_id": dev_run["run_id"],
            "change_id": change_id,
            "strategy": analysis["strategy"],
            "files_created": dev_run["files_created"],
            "files_modified": dev_run["files_modified"],
            "dependency_changes": dev_run["dependency_changes"],
            "tests_created": dev_run["tests_created"],
            "tests_passed": dev_run["tests_passed"],
            "tests_failed": dev_run["tests_failed"],
            "repair_attempts": dev_run["repair_attempts"],
            "remaining_limitations": [],
            "candidate_checkpoint": dev_run["candidate_checkpoint"],
            "ready_for_integration": True,
            "next_phase_handoff": dev_run["next_phase_handoff"],
        }
    finally:
        dev_ledger.close()
