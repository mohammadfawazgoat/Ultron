"""Static improvement scanning and an opt-in background scan scheduler.

The scanner is deliberately local and read-only: it inspects checked-out source
files and reports maintainability gaps. It never edits code, calls the network,
or installs dependencies. Background scheduling is disabled unless the operator
enables it in app-data settings.
"""

from __future__ import annotations

import ast
import logging
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.dev_changelog import append_development_event
from core.memory import MemoryStore
from core.paths import get_source_repo_dir, load_settings

logger = logging.getLogger("ultron.improvement")

_SCAN_PREFIX = "improvement:latest_scan"
_SCHEDULER_PREFIX = "improvement:scheduler"
_SCAN_DIRS = ("core", "tools", "voice", "tests")
_TODO_RE = re.compile(r"\b(TODO|FIXME|HACK|XXX)\b")
_MAX_ITEMS = 60
_MAX_FILE_BYTES = 400_000
_LARGE_FILE_LINES = 800
_MAX_SOURCE_FILES = 400


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _python_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for directory in _SCAN_DIRS:
        base = root / directory
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            if "__pycache__" in path.parts or path.name.startswith("."):
                continue
            try:
                if path.stat().st_size > _MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            files.append(path)
            if len(files) >= _MAX_SOURCE_FILES:
                return files
    return files


def scan_improvement_opportunities(focus: str = "") -> dict[str, Any]:
    """Statically scan the backend checkout for maintainability opportunities.

    Args:
        focus: Optional case-insensitive path filter such as 'tools' or 'voice'.

    Returns:
        Timestamped findings with kind, path, detail, and priority.
    """
    root = get_source_repo_dir()
    if root is None:
        return {"error": "No source checkout is available for scanning.", "items": []}
    needle = focus.strip().casefold()
    items: list[dict[str, Any]] = []

    for path in _python_files(root):
        relative = path.relative_to(root).as_posix()
        if needle and needle not in relative.casefold():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        line_count = text.count("\n") + 1
        if line_count > _LARGE_FILE_LINES:
            items.append(
                {
                    "kind": "large-file",
                    "path": relative,
                    "detail": f"{line_count} lines; consider splitting responsibilities.",
                    "priority": "medium",
                }
            )
        for line_number, raw_line in enumerate(text.splitlines(), start=1):
            stripped = raw_line.strip()
            comment_part = stripped.split("#", 1)[1] if "#" in stripped else ""
            if comment_part and _TODO_RE.search(comment_part):
                items.append(
                    {
                        "kind": "todo",
                        "path": relative,
                        "line": line_number,
                        "detail": stripped[:180],
                        "priority": "low",
                    }
                )
                if len(items) >= _MAX_ITEMS:
                    break

        if relative.startswith("tools/") and path.name != "__init__.py":
            try:
                tree = ast.parse(text)
            except SyntaxError:
                continue
            public_functions = [
                node for node in tree.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and not node.name.startswith("_")
            ]
            missing_docs = [node.name for node in public_functions if ast.get_docstring(node) is None]
            if missing_docs:
                items.append(
                    {
                        "kind": "missing-docstring",
                        "path": relative,
                        "detail": f"Public tool functions without docstrings: {', '.join(missing_docs[:5])}.",
                        "priority": "medium",
                    }
                )
            test_path = root / "tests" / f"test_{path.stem}.py"
            if public_functions and not test_path.is_file():
                items.append(
                    {
                        "kind": "missing-tests",
                        "path": relative,
                        "detail": f"No dedicated test module at tests/test_{path.stem}.py.",
                        "priority": "high" if path.stem in {"task_management", "web_research"} else "medium",
                    }
                )
        if len(items) >= _MAX_ITEMS:
            break

    priority_order = {"high": 0, "medium": 1, "low": 2}
    items.sort(key=lambda item: (priority_order.get(str(item.get("priority")), 3), item["path"]))
    result = {
        "generated_at": _now(),
        "focus": focus.strip(),
        "total": len(items),
        "items": items[:_MAX_ITEMS],
        "note": "Static read-only findings; nothing was changed or executed.",
    }

    memory = MemoryStore()
    try:
        memory.set_preference(_SCAN_PREFIX, result)
    finally:
        memory.close()
    append_development_event(
        "improvement-scan",
        f"Scanned backend source; {result['total']} opportunity item(s) reported.",
        {"focus": result["focus"], "top": [item["path"] for item in result["items"][:5]]},
    )
    return result


def latest_improvement_scan() -> dict[str, Any] | None:
    """Return the most recently persisted static scan, if any."""
    memory = MemoryStore()
    try:
        value = memory.get_preference(_SCAN_PREFIX)
        return value if isinstance(value, dict) else None
    finally:
        memory.close()


class ImprovementScheduler:
    """Opt-in daemon that periodically runs the local static scanner."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, interval_hours: float) -> dict[str, Any]:
        hours = max(1.0, min(168.0, float(interval_hours)))
        with self._lock:
            if self.running:
                return {"status": "already_running", "interval_hours": hours}
            self._stop = threading.Event()
            self._thread = threading.Thread(
                target=self._run, args=(hours,), name="ultron-improvement-scanner", daemon=True
            )
            self._thread.start()
        self._record(True, hours)
        append_development_event("improvement-scheduler", f"Enabled static scan every {hours:g} hour(s).")
        return {"status": "started", "interval_hours": hours}

    def stop(self) -> dict[str, Any]:
        with self._lock:
            was_running = self.running
            self._stop.set()
            thread = self._thread
            self._thread = None
        if thread is not None:
            thread.join(timeout=2.0)
        self._record(False, 0.0)
        if was_running:
            append_development_event("improvement-scheduler", "Disabled the background improvement scanner.")
        return {"status": "stopped" if was_running else "not_running"}

    def _run(self, interval_hours: float) -> None:
        interval_seconds = interval_hours * 3600.0
        while not self._stop.wait(interval_seconds):
            try:
                scan_improvement_opportunities()
            except Exception:
                logger.warning("Scheduled improvement scan failed.", exc_info=True)

    @staticmethod
    def _record(enabled: bool, interval_hours: float) -> None:
        memory = MemoryStore()
        try:
            memory.set_preference(
                _SCHEDULER_PREFIX,
                {"enabled": enabled, "interval_hours": interval_hours, "updated_at": _now()},
            )
        finally:
            memory.close()


_SCHEDULER = ImprovementScheduler()


def get_improvement_scheduler() -> ImprovementScheduler:
    """Return the process-wide improvement scheduler singleton."""
    return _SCHEDULER


def start_scheduler_from_settings() -> bool:
    """Start the scanner when app-data settings opt in; safe to call repeatedly."""
    try:
        settings = load_settings()
        if not settings.get("improvement_scan_enabled"):
            return False
        hours = float(settings.get("improvement_scan_interval_hours", 24) or 24)
    except (TypeError, ValueError, OSError):
        return False
    scheduler = get_improvement_scheduler()
    if scheduler.running:
        return True
    scheduler.start(hours)
    return True
