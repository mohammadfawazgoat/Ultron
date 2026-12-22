"""Persistent, resumable task plans stored in Ultron's existing SQLite preferences."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.memory import MemoryStore

_PREFIX = "task_run:"
_VALID_STEP_STATES = {"pending", "in_progress", "completed", "blocked", "failed", "awaiting_approval"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class TaskRunStore:
    """Stores ordered plans and step outcomes for multi-turn task resumption."""

    def __init__(self, db_path: Path | None = None, memory: MemoryStore | None = None) -> None:
        self._owns_memory = memory is None
        self.memory = memory or MemoryStore(db_path=db_path)

    def create(
        self,
        goal: str,
        steps: list[str],
        *,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cleaned_goal = goal.strip()
        cleaned_steps = [step.strip() for step in steps if step.strip()]
        if not cleaned_goal:
            raise ValueError("Task goal must not be empty.")
        if len(cleaned_goal) > 2000:
            raise ValueError("Task goal exceeds the 2000 character limit.")
        if not cleaned_steps or len(cleaned_steps) > 12:
            raise ValueError("A task plan must contain between 1 and 12 non-empty steps.")
        if any(len(step) > 500 for step in cleaned_steps):
            raise ValueError("Each task step must be 500 characters or fewer.")
        run_id = uuid.uuid4().hex[:12]
        timestamp = _now()
        run: dict[str, Any] = {
            "run_id": run_id,
            "goal": cleaned_goal,
            "status": "planned",
            "created_at": timestamp,
            "updated_at": timestamp,
            "summary": "",
            "metadata": dict(metadata or {}),
            "steps": [
                {"index": i, "description": text, "status": "pending", "result": ""}
                for i, text in enumerate(cleaned_steps, 1)
            ],
        }
        self.memory.set_preference(_PREFIX + run_id, run)
        return run

    def get(self, run_id: str) -> dict[str, Any] | None:
        normalized = run_id.strip().lower()
        if not normalized or len(normalized) != 12 or any(c not in "0123456789abcdef" for c in normalized):
            return None
        run = self.memory.get_preference(_PREFIX + normalized)
        return run if isinstance(run, dict) else None

    def checkpoint(self, run_id: str, *, status: str | None = None, summary: str | None = None, metadata_updates: dict[str, Any] | None = None) -> dict[str, Any]:
        """Persist resumable metadata, ledger snapshots, and task state after intermediate progress."""
        run = self.get(run_id)
        if run is None:
            raise ValueError("Task plan not found.")
        if status:
            run["status"] = status
        if summary is not None:
            run["summary"] = summary.strip()[:2000]
        if metadata_updates:
            meta = dict(run.get("metadata") or {})
            meta.update(metadata_updates)
            run["metadata"] = meta
        run["updated_at"] = _now()
        self.memory.set_preference(_PREFIX + run["run_id"], run)
        return run

    def list_active(self, limit: int = 20) -> list[dict[str, Any]]:
        items = self.memory.get_all_preferences()
        runs = [
            value for key, value in items.items()
            if key.startswith(_PREFIX)
            and isinstance(value, dict)
            and value.get("status") in {"planned", "in_progress", "paused", "interrupted", "awaiting_approval"}
        ]
        runs.sort(key=lambda item: str(item.get("updated_at", "")), reverse=True)
        return runs[: max(1, min(50, int(limit)))]

    def update_step(self, run_id: str, step_index: int, status: str, result: str = "") -> dict[str, Any]:
        run = self.get(run_id)
        if run is None:
            raise ValueError("Task plan not found.")
        if run.get("status") in {"completed", "failed"}:
            raise ValueError("This task plan is closed; create a new plan to continue.")
        step_status = status.strip().lower()
        if step_status not in _VALID_STEP_STATES:
            raise ValueError(f"Invalid step status. Choose: {', '.join(sorted(_VALID_STEP_STATES))}.")
        step = next((item for item in run["steps"] if int(item["index"]) == int(step_index)), None)
        if step is None:
            raise ValueError("Task step index is outside this plan.")
        step["status"] = step_status
        step["result"] = result.strip()[:2000]
        run["updated_at"] = _now()
        states = [item["status"] for item in run["steps"]]
        if all(item == "completed" for item in states):
            run["status"] = "completed"
        elif any(item == "awaiting_approval" for item in states):
            run["status"] = "awaiting_approval"
        elif any(item in {"blocked", "failed"} for item in states):
            run["status"] = "paused"
        elif any(item in {"in_progress", "completed"} for item in states):
            run["status"] = "in_progress"
        else:
            run["status"] = "planned"
        self.memory.set_preference(_PREFIX + run["run_id"], run)
        return run

    def finish(self, run_id: str, success: bool, summary: str) -> dict[str, Any]:
        run = self.get(run_id)
        if run is None:
            raise ValueError("Task plan not found.")
        if success and any(step.get("status") != "completed" for step in run.get("steps", [])):
            raise ValueError("Cannot mark this plan complete while steps remain unfinished.")
        run["status"] = "completed" if success else "paused"
        run["summary"] = summary.strip()[:2000]
        run["updated_at"] = _now()
        self.memory.set_preference(_PREFIX + run["run_id"], run)
        return run

    def close(self) -> None:
        if self._owns_memory:
            self.memory.close()
