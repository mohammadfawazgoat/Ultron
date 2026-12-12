from __future__ import annotations

import unittest
from unittest import mock

from core.orchestrator import run_agent_pipeline


class FakeProvider:
    name = "fake"

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def generate(self, prompt: str, temperature: float = 0.1, max_tokens: int = 4096) -> str:
        self.prompts.append(prompt)
        return f"advice-{len(self.prompts)}"


class AgentOrchestratorTests(unittest.TestCase):
    def test_runs_bounded_roles_in_order(self) -> None:
        provider = FakeProvider()
        with mock.patch("core.orchestrator.get_coding_provider", return_value=provider):
            result = run_agent_pipeline("Add a small backend helper.", roles=["planner", "reviewer"])
        self.assertEqual([turn["role"] for turn in result["turns"]], ["planner", "reviewer"])
        self.assertEqual(result["provider"], "fake")
        self.assertTrue(result["advisory_only"])
        self.assertIn("PRIOR AGENT NOTES", provider.prompts[1])

    def test_rejects_unknown_roles_and_long_goals(self) -> None:
        self.assertIn("error", run_agent_pipeline("goal", roles=["hacker"]))
        self.assertIn("error", run_agent_pipeline("x" * 4001, roles=["planner"]))
        self.assertIn("error", run_agent_pipeline("   "))


if __name__ == "__main__":
    unittest.main()
