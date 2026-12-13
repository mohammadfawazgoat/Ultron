"""Live queries over Ultron's dynamic capability registry."""

from __future__ import annotations

from typing import Any

from core.capabilities import CapabilityRegistry, get_live_capabilities


def list_capabilities(
    query: str = "",
    include_retired: bool = False,
    detailed: bool = False,
) -> list[dict[str, Any]]:
    """List currently registered tool capabilities with descriptions, modules, schemas, and status.

    Refreshes against the live runtime tool registry when called so newly added,
    edited, runtime-registered, or unavailable tools are immediately reflected.

    Args:
        query: Optional substring matched against capability IDs, names, modules, or descriptions.
        include_retired: Include capabilities no longer present in the loaded tool registry.
        detailed: When True (or when query is non-empty), include full parameter schemas and constraints.

    Returns:
        Sorted live capability metadata records.
    """
    records = get_live_capabilities(query=query, include_retired=include_retired, refresh=True)
    if detailed or query.strip():
        return records
    return [
        {
            "id": rec.get("id", ""),
            "name": rec.get("name") or str(rec.get("id", "")).split(".")[-1],
            "module": rec.get("module", ""),
            "implementation": rec.get("implementation", ""),
            "description": rec.get("description", ""),
            "parameters": [
                f"{p['name']}: {p.get('type', 'unknown')}" + ("" if p.get("required") else f" = {p.get('default', 'optional')}")
                for p in (rec.get("input_schema") or [])
            ],
            "return_type": rec.get("output_type", "unknown"),
            "status": rec.get("status", "active"),
            "missing_dependencies": rec.get("missing_dependencies", []),
            "permissions": rec.get("permissions", ""),
        }
        for rec in records
    ]


def list_capability_modules(include_retired: bool = False) -> dict[str, Any]:
    """Return every active capability module grouped with exact counts and all tools inside it.

    Use this when summarizing or listing all currently available capabilities by module so no module
    or tool function is omitted or accidentally merged.

    Args:
        include_retired: Include retired capabilities if any exist.

    Returns:
        Dictionary with exact total_modules, total_active_capabilities, total_unavailable, and per-module tool lists.
    """
    records = get_live_capabilities(query="", include_retired=include_retired, refresh=True)
    grouped: dict[str, dict[str, Any]] = {}
    active_count = 0
    unavailable_count = 0

    for rec in records:
        status = str(rec.get("status", "active"))
        if status == "active":
            active_count += 1
        elif status == "unavailable":
            unavailable_count += 1
        mod = str(rec.get("module", "unknown"))
        impl = str(rec.get("implementation", "")) or mod.replace(".", "/") + ".py"
        bucket = grouped.setdefault(
            mod,
            {
                "module": mod,
                "implementation": impl,
                "tool_count": 0,
                "tools": [],
            },
        )
        bucket["tool_count"] += 1
        bucket["tools"].append(
            {
                "name": rec.get("name") or str(rec.get("id", "")).split(".")[-1],
                "id": rec.get("id", ""),
                "description": rec.get("description", ""),
                "status": status,
                "permissions": rec.get("permissions", ""),
            }
        )

    modules_list = sorted(grouped.values(), key=lambda m: str(m["module"]))
    return {
        "total_modules": len(modules_list),
        "total_active_capabilities": active_count,
        "total_unavailable": unavailable_count,
        "modules": modules_list,
    }


def get_capability_details(capability_id: str) -> dict[str, Any]:
    """Retrieve full schemas, dependencies, constraints, and implementation info for one capability.

    Args:
        capability_id: Qualified ID (e.g. 'tools.app_control.launch_app_or_url') or short function name.

    Returns:
        Full capability metadata record or an error object if not registered.
    """
    get_live_capabilities(query="", include_retired=True, refresh=True)
    registry = CapabilityRegistry()
    try:
        result = registry.get(capability_id)
        return result if result is not None else {"error": f"Capability '{capability_id}' not found."}
    finally:
        registry.close()
