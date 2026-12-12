"""Static improvement discovery and opt-in background scan scheduling."""

from __future__ import annotations

from typing import Any

from core.improvement import (
    get_improvement_scheduler,
    latest_improvement_scan,
    scan_improvement_opportunities,
)
from core.paths import load_settings, save_settings


def scan_backend_improvements(focus: str = "") -> dict[str, Any]:
    """Statically scan backend source for maintainability gaps and risks.

    Args:
        focus: Optional case-insensitive path filter such as 'tools' or 'voice'.

    Returns:
        Findings with kind, path, detail, and priority. Nothing is edited or executed.
    """
    return scan_improvement_opportunities(focus)


def get_latest_improvement_scan() -> dict[str, Any]:
    """Return the most recently persisted static improvement scan.

    Returns:
        The saved scan, or a short message when no scan has been run.
    """
    result = latest_improvement_scan()
    return result if result is not None else {"message": "No improvement scan has been recorded yet."}


def start_improvement_scheduler(interval_hours: float = 24) -> dict[str, Any]:
    """Enable periodic local static scans while Ultron is running.

    Args:
        interval_hours: Scan interval in hours (1-168).

    Returns:
        Scheduler status. Scans are read-only, local, and never call a model.
    """
    hours = max(1.0, min(168.0, float(interval_hours)))
    settings = load_settings()
    settings["improvement_scan_enabled"] = True
    settings["improvement_scan_interval_hours"] = hours
    save_settings(settings)
    return get_improvement_scheduler().start(hours)


def stop_improvement_scheduler() -> dict[str, Any]:
    """Disable the background improvement scanner and stop its thread.

    Returns:
        Scheduler status after stopping.
    """
    settings = load_settings()
    settings["improvement_scan_enabled"] = False
    save_settings(settings)
    return get_improvement_scheduler().stop()
