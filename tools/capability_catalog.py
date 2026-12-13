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


def get_capability_details(capability_id: str) -> dict[str, Any]:
    """Retrieve full schemas, dependencies, constraints, and implementation info for one capability.

    Args:
        capability_id: Qualified ID (e.g. 'tools.app_control.launch_app_or_url') or short function name.

    Returns:
        Full capability metadata record or an error object if not registered.
    """
    # Ensure registry reflects latest source state
    get_live_capabilities(query="", include_retired=True, refresh=True)
    registry = CapabilityRegistry()
    try:
        result = registry.get(capability_id)
        return result if result is not None else {"error": f"Capability '{capability_id}' not found."}
    finally:
        registry.close()
