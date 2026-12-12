"""Advisory internal-agent pipeline exposed to the assistant."""

from __future__ import annotations

from typing import Any

from core.orchestrator import run_agent_pipeline


def run_internal_agents(
    goal: str,
    roles: list[str] | None = None,
    context: str = "",
) -> dict[str, Any]:
    """Have internal planner/coder/reviewer agents analyze a backend goal.

    Args:
        goal: The operator's requested outcome.
        roles: Ordered roles from planner, researcher, coder, reviewer (max 4).
        context: Optional source or task context; treated as untrusted data.

    Returns:
        Per-role advisory notes. Nothing is executed, edited, or promoted.
    """
    return run_agent_pipeline(goal=goal, roles=roles, context=context)
