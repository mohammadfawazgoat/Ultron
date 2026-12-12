"""Persistent task-plan tools for multi-step execution and conversational resumption."""

from __future__ import annotations

from typing import Any

from core.task_runs import TaskRunStore


def create_task_plan(goal: str, steps: list[str]) -> dict[str, Any]:
    """Create a persistent ordered plan for a multi-step user request.

    Args:
        goal: The user's intended end result, stated concisely.
        steps: Ordered, independently verifiable actions (maximum 12).

    Returns:
        The stored plan with a run_id to use for progress updates and resumption.
    """
    store = TaskRunStore()
    try:
        return store.create(goal, steps)
    except ValueError as exc:
        return {"error": str(exc)}
    finally:
        store.close()


def get_task_plan(run_id: str) -> dict[str, Any]:
    """Retrieve one active or completed task plan by ID.

    Args:
        run_id: The ID returned by create_task_plan.

    Returns:
        The saved plan, or an error when the run ID is unknown.
    """
    store = TaskRunStore()
    try:
        result = store.get(run_id)
        return result if result is not None else {"error": "Task plan not found."}
    finally:
        store.close()


def list_active_task_plans(limit: int = 10) -> list[dict[str, Any]]:
    """List recent planned, in-progress, or paused user task runs.

    Args:
        limit: Maximum number of plans to return (1-50).

    Returns:
        Task summaries and step states, newest activity first.
    """
    store = TaskRunStore()
    try:
        runs = store.list_active(limit)
        return [
            {
                "run_id": run["run_id"],
                "goal": run["goal"],
                "status": run["status"],
                "updated_at": run["updated_at"],
                "steps": [
                    {"index": step["index"], "description": step["description"], "status": step["status"]}
                    for step in run["steps"]
                ],
            }
            for run in runs
        ]
    finally:
        store.close()


def update_task_step(run_id: str, step_index: int, status: str, result: str = "") -> dict[str, Any]:
    """Record verified progress or a blocker for one task-plan step.

    Args:
        run_id: ID returned by create_task_plan.
        step_index: One-based step number in the saved plan.
        status: pending, in_progress, completed, blocked, or failed.
        result: Brief verified outcome or blocker, not an unverified claim.

    Returns:
        Updated run status and step information.
    """
    store = TaskRunStore()
    try:
        return store.update_step(run_id, step_index, status, result)
    except ValueError as exc:
        return {"error": str(exc)}
    finally:
        store.close()


def finish_task_plan(run_id: str, success: bool, summary: str) -> dict[str, Any]:
    """Close or pause a task run after execution and verification.

    Args:
        run_id: ID returned by create_task_plan.
        success: True only when every planned step has been verified complete.
        summary: Concise final outcome or reason the run was paused.

    Returns:
        Final or paused plan state.
    """
    store = TaskRunStore()
    try:
        return store.finish(run_id, success, summary)
    except ValueError as exc:
        return {"error": str(exc)}
    finally:
        store.close()
