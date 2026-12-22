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


def evaluate_request_strategy(request: str) -> dict[str, Any]:
    """Evaluate a request across live capabilities, stored knowledge, dev history, and task runs.

    Args:
        request: Natural-language user request or goal to classify.

    Returns:
        Unified Phase 5 decision dictionary containing primary_mode, rationale,
        matched capabilities, reusable knowledge/runs, and ordered subtasks.
    """
    from core.autonomy import evaluate_unified_request

    return evaluate_unified_request(request, allow_llm_planning=False)


def execute_autonomous_goal(goal: str, allow_llm_planning: bool = True) -> dict[str, Any]:
    """Plan and run an autonomous multi-step Phase 5 workflow cleanly within bounded limits.

    Args:
        goal: Complete natural-language goal for Ultron to accomplish.
        allow_llm_planning: Whether to allow Gemini semantic task decomposition.

    Returns:
        Execution result including run_id, final status, artifacts, and reply summary.
    """
    from core.autonomy import AutonomousOrchestrator
    from core.brain import UltronBrain
    from core.memory import MemoryStore

    mem = MemoryStore()
    try:
        brain = UltronBrain(memory=mem)
        orchestrator = AutonomousOrchestrator(brain, memory=mem)
        return orchestrator.run_goal(goal, allow_llm_planning=allow_llm_planning)
    finally:
        mem.close()


def resume_autonomous_task(run_id: str) -> dict[str, Any]:
    """Resume a persisted, paused, interrupted, or awaiting-approval autonomous task run.

    Args:
        run_id: Task run identifier previously persisted in TaskRunStore.

    Returns:
        Resumed execution result and final task plan status.
    """
    from core.autonomy import AutonomousOrchestrator
    from core.brain import UltronBrain
    from core.memory import MemoryStore

    mem = MemoryStore()
    try:
        brain = UltronBrain(memory=mem)
        orchestrator = AutonomousOrchestrator(brain, memory=mem)
        return orchestrator.resume_task(run_id)
    finally:
        mem.close()
