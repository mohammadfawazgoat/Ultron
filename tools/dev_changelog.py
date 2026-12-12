"""Read-only access to Ultron's local development history."""

from __future__ import annotations

from typing import Any

from core.dev_changelog import recent_development_events


def read_development_history(limit: int = 20) -> list[dict[str, Any]]:
    """List recent self-development, dependency, and improvement events.

    Args:
        limit: Maximum number of newest events to return (1-100).

    Returns:
        Timestamped events with category, summary, and metadata.
    """
    return recent_development_events(limit)
