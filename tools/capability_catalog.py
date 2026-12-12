"""Read-only queries over Ultron's persistent dynamic capability registry."""

from __future__ import annotations

from typing import Any

from core.capabilities import CapabilityRegistry


def list_capabilities(query: str = "", include_retired: bool = False) -> list[dict[str, Any]]:
    """List registered tool capabilities and their source, schema, dependencies, and status.

    Args:
        query: Optional substring to match capability IDs or descriptions.
        include_retired: Include capabilities no longer present in the loaded tool registry.

    Returns:
        Persistent capability metadata records.
    """
    registry = CapabilityRegistry()
    try:
        return registry.list(query=query, include_retired=include_retired)
    finally:
        registry.close()


def get_capability_details(capability_id: str) -> dict[str, Any]:
    """Retrieve the implementation metadata and schemas for one capability.

    Args:
        capability_id: Qualified ID such as 'tools.app_control.launch_app_or_url'.

    Returns:
        Capability record or an error object if it is not registered.
    """
    registry = CapabilityRegistry()
    try:
        result = registry.get(capability_id)
        return result if result is not None else {"error": "Capability not found."}
    finally:
        registry.close()
