"""Persistent dynamic capability catalogue derived from loaded backend tools."""

from __future__ import annotations

import ast
import hashlib
import importlib
import importlib.util
import inspect
import logging
import re
import sys
import threading
from pathlib import Path
from typing import Any, Callable

from core.memory import MemoryStore
from core.paths import get_bundle_dir, get_source_repo_dir

logger = logging.getLogger("ultron.capabilities")

_PREFIX = "ultron.capability:"
_HOOK_LOCK = threading.Lock()
_ACTIVATION_HOOKS: list[Callable[[], list[str]]] = []
_LIVE_REFRESH_HOOK: Callable[[bool], list[dict[str, Any]]] | None = None
_RUNTIME_TOOLS: dict[str, Callable[..., Any]] = {}
_CAPABILITY_GENERATION = 0
_STDLIB_MODULES: frozenset[str] = getattr(sys, "stdlib_module_names", frozenset())
_HIGH_RISK_MARKERS = (
    "delete", "overwrite", "shell", "python_script", "close_app", "registry",
    "install", "modify_system", "self_promote", "self_rollback", "self_rebuild",
)


def _type_name(annotation: Any) -> str:
    if annotation is inspect.Signature.empty:
        return "unknown"
    if isinstance(annotation, str):
        return annotation
    return getattr(annotation, "__name__", str(annotation).replace("typing.", ""))


def _json_type(annotation_name: str) -> str:
    name = annotation_name.lower()
    if "list" in name or "tuple" in name or "sequence" in name or "set" in name:
        return "array"
    if "dict" in name or "mapping" in name:
        return "object"
    if "bool" in name:
        return "boolean"
    if any(item in name for item in ("int", "float", "number")):
        return "number"
    return "string"


def _parse_docstring_sections(doc: str) -> tuple[str, dict[str, str], str]:
    """Extract summary+body description, Args map, and Returns text from Google-style docstring."""
    if not doc:
        return "", {}, ""
    lines = doc.splitlines()
    summary_lines: list[str] = []
    arg_docs: dict[str, str] = {}
    returns_lines: list[str] = []
    section = "body"
    current_arg = ""

    for raw in lines:
        stripped = raw.strip()
        low = stripped.lower()
        if low in {"args:", "arguments:", "parameters:"}:
            section = "args"
            current_arg = ""
            continue
        if low in {"returns:", "return:"}:
            section = "returns"
            current_arg = ""
            continue
        if low in {"raises:", "notes:", "note:", "examples:", "example:"}:
            section = "other"
            current_arg = ""
            continue

        if section == "body":
            if stripped:
                summary_lines.append(stripped)
        elif section == "args":
            m = re.match(r"^\*{0,2}([A-Za-z_][A-Za-z0-9_]*)(?:\s*\([^)]*\))?\s*:\s*(.*)$", stripped)
            if m:
                current_arg = m.group(1)
                arg_docs[current_arg] = m.group(2).strip()
            elif current_arg and stripped:
                arg_docs[current_arg] = f"{arg_docs[current_arg]} {stripped}".strip()
        elif section == "returns":
            if stripped:
                returns_lines.append(stripped)

    desc = " ".join(summary_lines[:3])
    return desc, arg_docs, " ".join(returns_lines)


def _infer_constraints(
    fn_name: str,
    doc: str,
    deps: list[str],
    high_risk: bool,
) -> list[str]:
    constraints: list[str] = []
    if high_risk or "requires confirmation" in doc.lower() or "confirmation" in doc.lower():
        constraints.append("Requires SafetyGate confirmation when safe/task guard requires it")
    if any(pkg in deps for pkg in ("ctypes", "winreg", "win32gui", "pygetwindow")) or "windows" in doc.lower():
        constraints.append("Targets Windows OS environment")
    if any(pkg in deps for pkg in ("urllib", "requests", "httpx")):
        constraints.append("Requires public network access; treats remote data as untrusted")
    if "git" in doc.lower() or "worktree" in doc.lower():
        constraints.append("Requires clean Git checkout")
    return constraints


def _module_imports(function: Callable[..., Any]) -> list[str]:
    module = inspect.getmodule(function)
    source_path = getattr(module, "__file__", None) if module else None
    if not source_path:
        return []
    try:
        tree = ast.parse(Path(source_path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeError):
        return []
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".", 1)[0])
    return sorted(roots)


def _safe_default_repr(val: Any) -> str | None:
    if val is inspect.Signature.empty:
        return None
    if isinstance(val, (str, int, float, bool)) or val is None:
        return repr(val)
    return str(val)[:80]


class CapabilityRegistry:
    """Stores source-derived IDs, schemas, dependencies, availability, constraints, and version hashes."""

    def __init__(self, memory: MemoryStore | None = None) -> None:
        self._owns_memory = memory is None
        self.memory = memory or MemoryStore()
        self.repo_root = get_source_repo_dir()

    def sync(
        self,
        functions: list[Callable[..., Any]],
        *,
        load_errors: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        current_ids: set[str] = set()
        seen_names: set[str] = set()
        batch: list[tuple[str, Any]] = []

        for function in functions:
            if function.__name__ in seen_names:
                logger.warning("Duplicate capability name skipped: %s.%s", function.__module__, function.__name__)
                continue
            seen_names.add(function.__name__)
            module_name = function.__module__
            capability_id = f"{module_name}.{function.__name__}"
            current_ids.add(capability_id)

            signature = inspect.signature(function)
            doc = inspect.getdoc(function) or ""
            desc, arg_docs, return_desc = _parse_docstring_sections(doc)

            parameters: list[dict[str, Any]] = []
            for parameter in signature.parameters.values():
                annotation = _type_name(parameter.annotation)
                param_entry: dict[str, Any] = {
                    "name": parameter.name,
                    "type": annotation,
                    "json_type": _json_type(annotation),
                    "required": parameter.default is inspect.Signature.empty,
                }
                if parameter.default is not inspect.Signature.empty:
                    param_entry["default"] = _safe_default_repr(parameter.default)
                if parameter.name in arg_docs:
                    param_entry["description"] = arg_docs[parameter.name]
                parameters.append(param_entry)

            module = inspect.getmodule(function)
            file_path = Path(module.__file__).resolve() if module and module.__file__ else None
            relative = ""
            version_hash = ""
            test_path = ""
            line_no: int | None = None
            try:
                line_no = inspect.getsourcelines(function)[1]
            except (OSError, TypeError):
                line_no = getattr(getattr(function, "__code__", None), "co_firstlineno", None)

            inspect_root = self.repo_root or get_bundle_dir().resolve()
            if file_path:
                try:
                    relative = file_path.relative_to(inspect_root).as_posix()
                except ValueError:
                    relative = f"{module_name.replace('.', '/')}.py"
                try:
                    version_hash = hashlib.sha256(file_path.read_bytes()).hexdigest()[:16]
                except OSError:
                    pass
                if self.repo_root is not None and relative.startswith("tools/"):
                    candidate_test = self.repo_root / "tests" / f"test_{file_path.stem}.py"
                    if candidate_test.is_file():
                        test_path = candidate_test.relative_to(self.repo_root).as_posix()
            else:
                cand_rel = f"{module_name.replace('.', '/')}.py"
                cand_file = (inspect_root / cand_rel).resolve()
                relative = cand_rel if cand_file.is_file() else module_name
                if cand_file.is_file():
                    try:
                        version_hash = hashlib.sha256(cand_file.read_bytes()).hexdigest()[:16]
                    except OSError:
                        pass

            deps = _module_imports(function)
            third_party = [
                d for d in deps
                if d not in _STDLIB_MODULES and d not in {"__future__", "core", "tools", "voice", "ui", "tests"}
            ]
            missing_deps: list[str] = []
            for pkg in third_party:
                try:
                    if importlib.util.find_spec(pkg) is None:
                        missing_deps.append(pkg)
                except (ValueError, ImportError):
                    missing_deps.append(pkg)

            high_risk = any(marker in function.__name__.lower() for marker in _HIGH_RISK_MARKERS)
            constraints = _infer_constraints(function.__name__, doc, deps, high_risk)

            record = {
                "id": capability_id,
                "name": function.__name__,
                "description": doc.splitlines()[0] if doc else "",
                "detail": desc,
                "module": module_name,
                "implementation": relative,
                "line": line_no,
                "version": version_hash,
                "input_schema": parameters,
                "output_type": _type_name(signature.return_annotation),
                "return_format": return_desc or _type_name(signature.return_annotation),
                "dependencies": deps,
                "third_party_dependencies": third_party,
                "missing_dependencies": missing_deps,
                "tests": test_path,
                "constraints": constraints,
                "permissions": "SafetyGate confirmation" if high_risk else "standard Ultron tool policy",
                "status": "active",
            }
            batch.append((_PREFIX + capability_id, record))
            records.append(record)

        for mod_name, err_msg in sorted((load_errors or {}).items()):
            err_id = f"{mod_name}.__module__"
            current_ids.add(err_id)
            err_record = {
                "id": err_id,
                "name": mod_name,
                "description": f"Unavailable module (failed to import): {err_msg}",
                "module": mod_name,
                "implementation": mod_name.replace(".", "/") + ".py",
                "input_schema": [],
                "output_type": "error",
                "return_format": err_msg,
                "dependencies": [],
                "third_party_dependencies": [],
                "missing_dependencies": [],
                "tests": "",
                "constraints": ["Module failed to import at runtime"],
                "permissions": "unavailable",
                "status": "unavailable",
                "error": err_msg,
            }
            batch.append((_PREFIX + err_id, err_record))

        all_preferences = self.memory.get_all_preferences()
        for key, record in all_preferences.items():
            if not key.startswith(_PREFIX) or not isinstance(record, dict):
                continue
            capability_id = str(record.get("id", key[len(_PREFIX):]))
            if capability_id not in current_ids and record.get("status") in {"active", "unavailable"}:
                updated = dict(record)
                updated["status"] = "retired"
                batch.append((key, updated))

        self.memory.set_preferences_batch(batch)
        return records

    def list(
        self,
        query: str = "",
        include_retired: bool = False,
        include_unavailable: bool = True,
    ) -> list[dict[str, Any]]:
        needle = query.strip().casefold()
        preferences = self.memory.get_all_preferences()
        records = [
            value for key, value in preferences.items()
            if key.startswith(_PREFIX) and isinstance(value, dict)
        ]
        allowed_statuses = {"active"}
        if include_unavailable:
            allowed_statuses.add("unavailable")
        if include_retired:
            allowed_statuses.add("retired")
        records = [
            item for item in records
            if item.get("status") in allowed_statuses
            and (
                not needle
                or needle in (
                    f"{item.get('id', '')} {item.get('name', '')} {item.get('module', '')} "
                    f"{item.get('implementation', '')} {item.get('description', '')}"
                ).casefold()
            )
        ]
        records.sort(key=lambda item: str(item.get("id", "")))
        return records

    def get(self, capability_id: str) -> dict[str, Any] | None:
        cleaned = capability_id.strip()
        value = self.memory.get_preference(_PREFIX + cleaned)
        if isinstance(value, dict):
            return value
        # Allow short lookup by bare function name
        for rec in self.list(include_retired=True):
            if rec.get("name") == cleaned or str(rec.get("id", "")).endswith(f".{cleaned}"):
                return rec
        return None

    def close(self) -> None:
        if self._owns_memory:
            self.memory.close()


def capabilities_from_functions(
    functions: list[Callable[..., Any]],
    memory: MemoryStore | None = None,
    *,
    load_errors: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Convenience helper used during brain startup and tool-registry refresh."""
    global _CAPABILITY_GENERATION
    registry = CapabilityRegistry(memory=memory)
    try:
        records = registry.sync(functions, load_errors=load_errors)
        _CAPABILITY_GENERATION += 1
        return records
    finally:
        registry.close()


def get_capability_generation() -> int:
    """Return the monotonic count of capability registry synchronizations."""
    return _CAPABILITY_GENERATION


def register_live_refresh_hook(callback: Callable[[bool], list[dict[str, Any]]] | None) -> None:
    """Register the active UltronBrain capability catalog callback for live queries."""
    global _LIVE_REFRESH_HOOK
    with _HOOK_LOCK:
        _LIVE_REFRESH_HOOK = callback


def register_runtime_tool(func: Callable[..., Any]) -> dict[str, Any]:
    """Dynamically register an in-process typed callable tool without restarting Ultron."""
    if not callable(func) or not getattr(func, "__name__", None):
        raise ValueError("Capability must be a named callable function.")
    if not inspect.getdoc(func):
        raise ValueError(f"Dynamic tool '{func.__name__}' requires a docstring.")
    with _HOOK_LOCK:
        _RUNTIME_TOOLS[func.__name__] = func
    result = activate_promoted_capabilities()
    return {"registered": f"{func.__module__}.{func.__name__}", **result}


def unregister_runtime_tool(name: str) -> bool:
    """Remove a previously runtime-registered tool callable."""
    with _HOOK_LOCK:
        existed = _RUNTIME_TOOLS.pop(name.strip(), None) is not None
    if existed:
        activate_promoted_capabilities()
    return existed


def get_registered_runtime_tools() -> list[Callable[..., Any]]:
    """Return runtime-registered callable tools ordered by name."""
    with _HOOK_LOCK:
        return [fn for _, fn in sorted(_RUNTIME_TOOLS.items())]


def register_activation_hook(callback: Callable[[], list[str]]) -> None:
    """Register an active brain callback invoked immediately after a self-change promotion."""
    with _HOOK_LOCK:
        if callback not in _ACTIVATION_HOOKS:
            _ACTIVATION_HOOKS.append(callback)


def unregister_activation_hook(callback: Callable[[], list[str]]) -> None:
    """Remove an activation hook (useful when shutting down or isolating tests)."""
    with _HOOK_LOCK:
        if callback in _ACTIVATION_HOOKS:
            _ACTIVATION_HOOKS.remove(callback)


def activate_promoted_capabilities(
    memory: MemoryStore | None = None,
    *,
    target_modules: list[str] | None = None,
) -> dict[str, Any]:
    """Immediately load/reload promoted tools, sync CapabilityRegistry, and refresh active tool lists."""
    from core.brain import LAST_DUPLICATE_TOOLS, LAST_TOOL_LOAD_ERRORS, discover_tools

    functions = discover_tools("tools", force_source_reload=True, target_modules=target_modules)
    for rt_fn in get_registered_runtime_tools():
        if rt_fn.__name__ not in {f.__name__ for f in functions}:
            functions.append(rt_fn)
    load_errors = dict(LAST_TOOL_LOAD_ERRORS)
    duplicate_tools = list(LAST_DUPLICATE_TOOLS)
    records = capabilities_from_functions(functions, memory=memory, load_errors=load_errors)
    missing_deps = {
        rec["id"]: list(rec["missing_dependencies"])
        for rec in records
        if rec.get("missing_dependencies")
    }

    hook_ids: list[str] = []
    with _HOOK_LOCK:
        hooks = list(_ACTIVATION_HOOKS)
    for hook in hooks:
        try:
            ids = hook()
            for cid in ids:
                if cid and cid not in hook_ids:
                    hook_ids.append(cid)
        except Exception:
            continue

    # Keep ArchitectureKnowledgeStore synchronized if editable repo or bundle index exists.
    try:
        from core.architecture import ArchitectureKnowledgeStore
        from core.codebase import get_codebase_index

        arch = ArchitectureKnowledgeStore(memory=memory)
        try:
            idx = get_codebase_index()
            arch.sync_with_codebase(idx, capability_records=records, force=True)
        finally:
            arch.close()
    except Exception:
        pass

    active_ids = [str(rec.get("id", "")) for rec in records if rec.get("status") == "active" and rec.get("id")]
    healthy = not load_errors and not duplicate_tools and not missing_deps
    return {
        "capability_count": len(records),
        "activated_capabilities": active_ids,
        "load_errors": load_errors,
        "duplicate_tools": duplicate_tools,
        "missing_dependencies": missing_deps,
        "hook_updated": bool(hooks),
        "generation": _CAPABILITY_GENERATION,
        "healthy": healthy,
    }


def get_live_capabilities(
    query: str = "",
    include_retired: bool = False,
    refresh: bool = True,
) -> list[dict[str, Any]]:
    """Return the most up-to-date capabilities from the running brain or fresh discovery."""
    from core.brain import LAST_TOOL_LOAD_ERRORS, discover_tools

    with _HOOK_LOCK:
        live_hook = _LIVE_REFRESH_HOOK

    if refresh and live_hook is not None:
        try:
            live_records = live_hook(False)
            if isinstance(live_records, list) and not include_retired:
                needle = query.strip().casefold()
                filtered = [
                    item for item in live_records
                    if isinstance(item, dict)
                    and item.get("status") in {"active", "unavailable"}
                    and (
                        not needle
                        or needle in (
                            f"{item.get('id', '')} {item.get('name', '')} {item.get('module', '')} "
                            f"{item.get('implementation', '')} {item.get('description', '')}"
                        ).casefold()
                    )
                ]
                filtered.sort(key=lambda item: str(item.get("id", "")))
                return filtered
        except Exception:
            pass

    if live_hook is None and refresh:
        functions = discover_tools("tools", force_source_reload=True)
        for rt_fn in get_registered_runtime_tools():
            if rt_fn.__name__ not in {f.__name__ for f in functions}:
                functions.append(rt_fn)
        capabilities_from_functions(functions, load_errors=LAST_TOOL_LOAD_ERRORS)

    registry = CapabilityRegistry()
    try:
        return registry.list(query=query, include_retired=include_retired, include_unavailable=True)
    finally:
        registry.close()
