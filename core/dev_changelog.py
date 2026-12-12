"""Append-only development history stored under the user data directory.

Keeping the log outside the Git checkout means recording promotions, rollbacks,
dependency installs, and improvement scans never dirties the source tree and
never blocks a later isolated promotion.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.paths import ensure_user_data_dirs, get_data_dir

logger = logging.getLogger("ultron.dev_changelog")

MAX_LOG_BYTES = 2_000_000
KEEP_LINES_ON_ROTATE = 400
_MAX_SUMMARY_CHARS = 600

_write_lock = threading.Lock()


def _log_path() -> Path:
    ensure_user_data_dirs()
    return get_data_dir() / "development_history.jsonl"


def _rotate_if_needed(path: Path) -> None:
    try:
        if not path.is_file() or path.stat().st_size <= MAX_LOG_BYTES:
            return
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        path.write_text("\n".join(lines[-KEEP_LINES_ON_ROTATE:]) + "\n", encoding="utf-8")
    except OSError:
        logger.warning("Could not rotate the development history log.", exc_info=True)


def append_development_event(
    kind: str,
    summary: str,
    details: dict[str, Any] | None = None,
) -> bool:
    """Append one timestamped development event to the local history log.

    Args:
        kind: Short category such as 'promotion', 'rollback', or 'improvement-scan'.
        summary: One-line human-readable description.
        details: Optional JSON-serializable metadata.

    Returns:
        True when the event was persisted, otherwise False.
    """
    cleaned_kind = str(kind).strip()[:64] or "event"
    cleaned_summary = " ".join(str(summary).split())[:_MAX_SUMMARY_CHARS]
    if not cleaned_summary:
        return False
    record = {
        "at": datetime.now(timezone.utc).isoformat(),
        "kind": cleaned_kind,
        "summary": cleaned_summary,
        "details": details if isinstance(details, dict) else {},
    }
    path = _log_path()
    try:
        with _write_lock:
            _rotate_if_needed(path)
            with path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return True
    except (OSError, TypeError, ValueError):
        logger.warning("Could not append a development history event.", exc_info=True)
        return False


def recent_development_events(limit: int = 20) -> list[dict[str, Any]]:
    """Read the newest development history entries, oldest first.

    Args:
        limit: Maximum number of entries to return (1-100).

    Returns:
        Parsed events; malformed lines are skipped rather than raising.
    """
    count = max(1, min(100, int(limit)))
    path = _log_path()
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    events: list[dict[str, Any]] = []
    for line in lines[-count:]:
        try:
            value = json.loads(line)
        except (ValueError, TypeError):
            continue
        if isinstance(value, dict):
            events.append(value)
    return events
