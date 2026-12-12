"""Thread-safe live progress tracker for background AI and self-development tasks."""

from __future__ import annotations

import threading
import time
from typing import Callable

_lock = threading.Lock()
_active: bool = False
_stage: str = ""
_started_at: float = 0.0
_last_completed: str = ""
_listeners: list[Callable[[str], None]] = []


def register_progress_listener(callback: Callable[[str], None]) -> None:
    """Register a UI/bridge callback notified whenever progress text changes."""
    with _lock:
        if callback not in _listeners:
            _listeners.append(callback)


def set_progress(stage: str, active: bool = True) -> None:
    """Update the active background task status and notify listeners."""
    global _active, _stage, _started_at, _last_completed
    with _lock:
        if active:
            if not _active:
                _started_at = time.monotonic()
            _active = True
            _stage = stage.strip()
            msg = f"Working: {_stage}" if _stage else "Working..."
        else:
            _active = False
            _stage = ""
            _last_completed = stage.strip() or "Completed"
            msg = f"Completed: {_last_completed}" if not _last_completed.startswith(("Completed", "Failed", "✓")) else _last_completed
        listeners = list(_listeners)
    for cb in listeners:
        try:
            cb(msg)
        except Exception:
            pass


def get_progress_summary() -> str:
    """Return a concise spoken/text summary of current or last task status."""
    with _lock:
        if _active:
            elapsed = max(1, int(round(time.monotonic() - _started_at)))
            return f"Still working on: {_stage or 'your request'} ({elapsed}s elapsed)."
        if _last_completed:
            return f"Not currently busy. Last task finished: {_last_completed}."
        return "Idle and ready for your command."
