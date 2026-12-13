"""Persistent dynamic capability catalogue derived from loaded backend tools."""

from __future__ import annotations

import ast
import hashlib
import inspect
import sys
import threading
from pathlib import Path
from typing import Any, Callable

from core.memory import MemoryStore
from core.paths import get_source_repo_dir

_PREFIX = "ultron.capability:"
_HOOK_LOCK = threading.Lock()
_ACTIVATION_HOOKS: list[Callable[[], list[str]]] = []
_CAPABILITY_GENERATION = 0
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
    if "bool" in name:
        return "boolean"
    if any(item in name for item in ("int", "float", "number")):
        return "number"
    if any(item in name for item in ("list", "tuple", "dict", "mapping")):
        return "array" if "list" in name or "tuple" in name else "object"
    return "string"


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


class CapabilityRegistry:
    """Stores source-derived IDs, schemas, dependencies, tests, and version hashes."""

    def __init__(self, memory: MemoryStore | None = None) -> None:
        self._owns_memory = memory is None
        self.memory = memory or MemoryStore()
        self.repo_root = get_source_repo_dir()

    def sync(self, functions: list[Callable[..., Any]]) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        current_ids: set[str] = set()
        for function in functions:
            module_name = function.__module__
            capability_id = f"{module_name}.{function.__name__}"
            current_ids.add(capability_id)
            signature = inspect.signature(function)
            parameters: list[dict[str, Any]] = []
            for parameter in signature.parameters.values():
                annotation = _type_name(parameter.annotation)
                parameters.append(
                    {
                        "name": parameter.name,
                        "type": annotation,
                        "json_type": _json_type(annotation),
                        "required": parameter.default is inspect.Signature.empty,
                    }
                )
            module = inspect.getmodule(function)
            file_path = Path(module.__file__).resolve() if module and module.__file__ else None
            relative = ""
            version_hash = ""
            test_path = ""
            if file_path and self.repo_root is not None:
                try:
                    relative = file_path.relative_to(self.repo_root).as_posix()
                except ValueError:
                    relative = file_path.name
                try:
                    version_hash = hashlib.sha256(file_path.read_bytes()).hexdigest()[:16]
                except OSError:
                    pass
                if relative.startswith("tools/"):
                    candidate_test = self.repo_root / "tests" / f"test_{file_path.stem}.py"
                    if candidate_test.is_file():
                        test_path = candidate_test.relative_to(self.repo_root).as_posix()
            doc = inspect.getdoc(function) or ""
            high_risk = any(marker in function.__name__.lower() for marker in _HIGH_RISK_MARKERS)
            record = {
                "id": capability_id,
                "description": doc.splitlines()[0] if doc else "",
                "module": module_name,
                "implementation": relative,
                "version": version_hash,
                "input_schema": parameters,
                "output_type": _type_name(signature.return_annotation),
                "dependencies": _module_imports(function),
                "tests": test_path,
                "permissions": "SafetyGate confirmation" if high_risk else "standard Ultron tool policy",
                "status": "active",
            }
            self.memory.set_preference(_PREFIX + capability_id, record)
            records.append(record)

        all_preferences = self.memory.get_all_preferences()
        for key, record in all_preferences.items():
            if not key.startswith(_PREFIX) or not isinstance(record, dict):
                continue
            capability_id = str(record.get("id", key[len(_PREFIX):]))
            if capability_id not in current_ids and record.get("status") == "active":
                record["status"] = "retired"
                self.memory.set_preference(key, record)
        return records

    def list(self, query: str = "", include_retired: bool = False) -> list[dict[str, Any]]:
        needle = query.strip().casefold()
        preferences = self.memory.get_all_preferences()
        records = [
            value for key, value in preferences.items()
            if key.startswith(_PREFIX) and isinstance(value, dict)
        ]
        records = [
            item for item in records
            if (include_retired or item.get("status") == "active")
            and (not needle or needle in f"{item.get('id', '')} {item.get('description', '')}".casefold())
        ]
        records.sort(key=lambda item: str(item.get("id", "")))
        return records

    def get(self, capability_id: str) -> dict[str, Any] | None:
        value = self.memory.get_preference(_PREFIX + capability_id.strip())
        return value if isinstance(value, dict) else None

    def close(self) -> None:
        if self._owns_memory:
            self.memory.close()


def capabilities_from_functions(functions: list[Callable[..., Any]], memory: MemoryStore | None = None) -> list[dict[str, Any]]:
    """Convenience helper used during brain startup and tool-registry refresh."""
    global _CAPABILITY_GENERATION
    registry = CapabilityRegistry(memory=memory)
    try:
        records = registry.sync(functions)
        _CAPABILITY_GENERATION += 1
        return records
    finally:
        registry.close()


def get_capability_generation() -> int:
    """Return the monotonic count of capability registry synchronizations."""
    return _CAPABILITY_GENERATION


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


def activate_promoted_capabilities(memory: MemoryStore | None = None) -> dict[str, Any]:
    """Immediately load promoted tools, sync CapabilityRegistry, and refresh active tool lists."""
    from core.brain import discover_tools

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

    functions = discover_tools("tools", force_source_reload=True)
    records = capabilities_from_functions(functions, memory=memory)
    active_ids = [str(rec.get("id", "")) for rec in records if rec.get("id")]
    return {
        "capability_count": len(records),
        "activated_capabilities": active_ids,
        "hook_updated": bool(hooks),
        "generation": _CAPABILITY_GENERATION,
    }
