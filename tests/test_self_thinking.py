"""Tests for self-thinking intent fallback and self-window actions."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from core.brain import UltronBrain
from core.intents import try_local_intent
from tools.app_control import window_action


class SelfThinkingRoutingTests(unittest.TestCase):
    def test_failed_window_action_falls_back_to_brain(self) -> None:
        with patch("core.intents.window_action", return_value="No open window found matching 'nonexistent_xyz'."):
            self.assertIsNone(try_local_intent("minimize nonexistent_xyz"))

    def test_window_action_targets_ultron_window_for_yourself(self) -> None:
        minimized: list[str] = []
        fake_win = SimpleNamespace(
            title="Ultron",
            minimize=lambda: minimized.append("Ultron"),
            maximize=lambda: None,
            restore=lambda: None,
            isMinimized=False,
        )
        with patch("tools.app_control.gw.getAllWindows", return_value=[fake_win]):
            result = window_action("yourself", action="minimize")
        self.assertEqual(minimized, ["Ultron"])
        self.assertIn("Minimized 'Ultron'", result)

    def test_brain_attaches_tools_for_learning_and_capability_gap_prompts(self) -> None:
        self.assertTrue(UltronBrain._request_needs_tools("minimize yourself if you cant just write that code"))
        self.assertTrue(UltronBrain._request_needs_tools("learn how to analyze Excel files"))
        self.assertTrue(UltronBrain._request_needs_tools("promote candidate abc123"))

    def test_safety_gate_allows_safe_window_and_app_close_without_keyword_false_positives(self) -> None:
        import logging
        import tempfile
        from pathlib import Path
        from core.safety import RiskLevel, SafetyGate

        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"ULTRON_DATA_DIR": tmp}):
            gate = SafetyGate(safe_mode=True, mode="cli")
            prompts: list[str] = []
            gate.set_cli_callback(lambda action, desc, details: prompts.append(action) or False)
            try:
                self.assertTrue(
                    gate.confirm(
                        "close_window",
                        "Close open window",
                        details="How to delete a shell script - Google Chrome",
                        risk_hint=RiskLevel.SAFE,
                    )
                )
                self.assertTrue(
                    gate.confirm(
                        "close_app_or_process",
                        "Terminate chrome.exe",
                        details="chrome.exe (PID 9999)",
                        risk_hint=RiskLevel.SAFE,
                    )
                )
                self.assertEqual(prompts, [])
                self.assertFalse(gate.confirm("run_shell_command", "Run shell", details="echo hi"))
                self.assertEqual(prompts, ["run_shell_command"])
            finally:
                safety_logger = logging.getLogger("ultron.safety")
                for handler in list(safety_logger.handlers):
                    if isinstance(handler, logging.FileHandler) and Path(handler.baseFilename).is_relative_to(Path(tmp)):
                        safety_logger.removeHandler(handler)
                        handler.close()


if __name__ == "__main__":
    unittest.main()
