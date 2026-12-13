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

    def test_progress_tracker_reports_active_and_completed_states(self) -> None:
        from core.progress import get_progress_summary, set_progress

        seen: list[str] = []
        from core.progress import register_progress_listener

        register_progress_listener(seen.append)
        set_progress("Installing pdf2docx...", active=True)
        self.assertIn("Still working on: Installing pdf2docx...", get_progress_summary())
        self.assertIn("Still working on: Installing pdf2docx...", try_local_intent("is it working") or "")
        set_progress("Ready.", active=False)
        self.assertIn("Last task finished: Ready.", get_progress_summary())
        self.assertTrue(any(m.startswith("Working:") for m in seen))
        self.assertTrue(any(m.startswith("Completed:") for m in seen))

    def test_discover_tools_isolates_broken_tool_module(self) -> None:
        import sys
        import tempfile
        from pathlib import Path
        from core import brain

        with tempfile.TemporaryDirectory() as tmp:
            pkg_dir = Path(tmp) / "fake_tools_pkg"
            pkg_dir.mkdir()
            (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
            (pkg_dir / "good_mod.py").write_text(
                'def healthy_tool() -> str:\n    """Return ok."""\n    return "ok"\n',
                encoding="utf-8",
            )
            (pkg_dir / "broken_mod.py").write_text(
                "import nonexistent_pkg_for_test_12345\n",
                encoding="utf-8",
            )
            sys.path.insert(0, tmp)
            try:
                loaded = brain.discover_tools("fake_tools_pkg")
                names = [fn.__name__ for fn in loaded]
                self.assertIn("healthy_tool", names)
                self.assertIn("fake_tools_pkg.broken_mod", brain.LAST_TOOL_LOAD_ERRORS)
                self.assertIn(
                    "nonexistent_pkg_for_test_12345",
                    brain.LAST_TOOL_LOAD_ERRORS["fake_tools_pkg.broken_mod"],
                )
            finally:
                for mod_name in list(sys.modules):
                    if mod_name == "fake_tools_pkg" or mod_name.startswith("fake_tools_pkg."):
                        sys.modules.pop(mod_name, None)
                if tmp in sys.path:
                    sys.path.remove(tmp)

    def test_scan_missing_packages_maps_docx_and_pypdf(self) -> None:
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from tools import self_engineer

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tools_dir = root / "tools"
            tools_dir.mkdir()
            (tools_dir / "sample_pdf.py").write_text(
                "import pypdf\nfrom docx import Document\n",
                encoding="utf-8",
            )
            with patch("tools.self_engineer.importlib.util.find_spec", return_value=None):
                missing = self_engineer._scan_missing_packages(root, ["tools/sample_pdf.py"])
            self.assertEqual(missing, ["python-docx", "pypdf"])

    def test_auto_heal_runtime_error_installs_missing_package(self) -> None:
        from unittest.mock import patch
        from tools import self_engineer

        with patch(
            "tools.dependency_manager.install_approved_dependency",
            return_value={"status": "installed", "package": "python-docx"},
        ) as mock_install:
            result = self_engineer.auto_heal_runtime_error(
                "No module named 'docx'",
                user_command="convert report.pdf to word",
            )
        mock_install.assert_called_once_with("python-docx")
        self.assertTrue(result.get("healed"))
        self.assertEqual(result.get("action"), "installed_dependency")
        self.assertEqual(result.get("package"), "python-docx")

    def test_pdf_to_word_loads_with_venv_site_packages(self) -> None:
        import importlib
        from core import brain

        brain._attach_repo_venv_site_packages()
        mod = importlib.import_module("tools.pdf_to_word")
        self.assertTrue(hasattr(mod, "convert_pdf_to_word"))

    def test_safety_gate_task_and_session_grants_skip_repeat_prompts_but_keep_lifecycle_gated(self) -> None:
        import logging
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"ULTRON_DATA_DIR": tmp}):
            from core.safety import SafetyGate

            gate = SafetyGate(safe_mode=True, mode="cli")
            try:
                prompts: list[str] = []
                gate.set_cli_callback(lambda action, desc, details: prompts.append(action) or True)

                with gate.task_scope():
                    self.assertTrue(gate.confirm("run_shell_command", "Run 1", details="echo 1"))
                    self.assertTrue(gate.confirm("run_shell_command", "Run 2", details="echo 2"))
                    self.assertTrue(gate.confirm("run_python_script", "Py 1", details="print(1)"))
                    self.assertTrue(gate.confirm("selfdev_run_tests", "Test 1"))
                    self.assertTrue(gate.confirm("selfdev_run_tests", "Test 2"))
                    self.assertTrue(gate.confirm("self_promote_code", "Promote 1"))
                    self.assertTrue(gate.confirm("self_promote_code", "Promote 2"))

                self.assertEqual(
                    prompts,
                    ["run_shell_command", "selfdev_run_tests", "self_promote_code", "self_promote_code"],
                )

                prompts.clear()
                gate.grant_session_execution("test")
                self.assertTrue(gate.confirm("run_shell_command", "Session Run"))
                self.assertTrue(gate.confirm("self_rebuild", "Rebuild"))
                self.assertEqual(prompts, ["self_rebuild"])
            finally:
                safety_logger = logging.getLogger("ultron.safety")
                for handler in list(safety_logger.handlers):
                    if isinstance(handler, logging.FileHandler) and Path(handler.baseFilename).is_relative_to(Path(tmp)):
                        safety_logger.removeHandler(handler)
                        handler.close()

    def test_install_approved_dependency_skips_prompt_when_already_installed(self) -> None:
        from pathlib import Path
        from unittest.mock import patch
        from tools import dependency_manager

        fake_root = Path("C:/UltronRepo")
        fake_py = fake_root / ".venv" / "Scripts" / "python.exe"
        with (
            patch("tools.dependency_manager.get_source_repo_dir", return_value=fake_root),
            patch("tools.dependency_manager._venv_python", return_value=fake_py),
            patch("tools.dependency_manager._installed_venv_version", return_value="2025.01.01"),
            patch("tools.dependency_manager.get_safety_gate") as mock_gate,
        ):
            res = dependency_manager.install_approved_dependency("yt-dlp")
        self.assertEqual(res.get("status"), "already_installed")
        mock_gate.assert_not_called()

    def test_apply_model_plan_overwrites_existing_candidate_tool_and_test(self) -> None:
        import subprocess
        import tempfile
        from pathlib import Path
        from core.selfdev import SelfDevelopmentStore
        from tools.self_engineer import _apply_model_plan

        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            repo = temp / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-b", "main"], cwd=repo, capture_output=True, check=True)
            for folder in ("core", "tools", "voice", "tests"):
                (repo / folder).mkdir()
                (repo / folder / "__init__.py").write_text('"""pkg"""\n', encoding="utf-8")
            (repo / "main.py").write_text('"""entry"""\n', encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=repo, capture_output=True, check=True)
            subprocess.run(
                ["git", "-c", "user.name=T", "-c", "user.email=t@e.invalid", "commit", "-m", "base"],
                cwd=repo, capture_output=True, check=True,
            )

            store = SelfDevelopmentStore(repo, data_root=temp / "selfdev")
            rec = store.create("Test repair overwrite")
            cid = rec["change_id"]
            store.add_tool_module(cid, "tools/demo_mod.py", 'def f() -> int:\n    """v1"""\n    return 1\n')
            store.add_test_module(cid, "tests/test_demo_mod.py", "import unittest\n")

            res = _apply_model_plan(
                store,
                cid,
                {
                    "new_tool": {"path": "tools/demo_mod.py", "content": 'def f() -> int:\n    """v2"""\n    return 2\n'},
                    "new_tests": [{"path": "tests/test_demo_mod.py", "content": "import unittest\n# v2\n"}],
                },
            )
            self.assertTrue(all(not str(item).startswith(("Rejected", "Could not")) for item in res), res)
            self.assertIn("return 2", (Path(rec["workspace"]) / "tools" / "demo_mod.py").read_text(encoding="utf-8"))
            self.assertIn("# v2", (Path(rec["workspace"]) / "tests" / "test_demo_mod.py").read_text(encoding="utf-8"))

    def test_set_windows_setting_resolution_routes_and_applies_via_safety_gate(self) -> None:
        from unittest.mock import patch
        from tools import system_ops

        with (
            patch("tools.system_ops.set_display_resolution", return_value="Display resolution changed to 1280x720 at 60 Hz.") as mock_res,
        ):
            res = system_ops.set_windows_setting("resolution", "720p")
        mock_res.assert_called_once_with(1280, 720)
        self.assertIn("1280x720", res)

    def test_select_audio_device_persists_and_triggers_reload(self) -> None:
        from unittest.mock import patch
        from tools import system_ops

        fake_devices = [
            {"name": "Microphone (TestMic)", "max_input_channels": 2, "max_output_channels": 0},
            {"name": "Speakers (TestSpk)", "max_input_channels": 0, "max_output_channels": 2},
        ]
        saved: dict = {}
        reloaded: list[tuple[str, str]] = []
        system_ops._register_audio_device_reload_callback(lambda m, s: reloaded.append((m, s)))
        try:
            with (
                patch("sounddevice.query_devices", return_value=fake_devices),
                patch("sounddevice.check_input_settings", return_value=None),
                patch("tools.system_ops.load_settings", return_value={"input_device": "", "output_device": ""}),
                patch("tools.system_ops.save_settings", side_effect=lambda d: saved.update(d)),
            ):
                msg = system_ops.select_audio_device("microphone", "TestMic")
                self.assertIn("Microphone (TestMic)", msg)
                self.assertEqual(saved["input_device"], "Microphone (TestMic)")
                self.assertEqual(reloaded[-1], ("Microphone (TestMic)", ""))
        finally:
            system_ops._register_audio_device_reload_callback(None)

    def test_voice_listener_processes_queued_frames_and_dispatches(self) -> None:
        from unittest.mock import MagicMock, patch
        import numpy as np
        from voice.listener import FRAME_SAMPLES, VoiceListener

        heard: list[str] = []

        class _FakeStream:
            def __enter__(self_stream):
                return self_stream

            def __exit__(self_stream, *args):
                return False

        with (
            patch("voice.listener.sd.query_devices", return_value={"name": "FakeMic", "max_input_channels": 1}),
            patch("voice.listener.sd.InputStream", return_value=_FakeStream()),
        ):
            listener = VoiceListener(on_command=heard.append, always_listen=True)
            listener._init_models = lambda: None
            listener._transcribe = lambda pcm: "open notepad"

            loud = np.full(FRAME_SAMPLES, 4000, dtype=np.int16)
            silent = np.zeros(FRAME_SAMPLES, dtype=np.int16)
            for _ in range(4):
                listener._audio_queue.put(loud)
            for _ in range(5):
                listener._audio_queue.put(silent)

            def _stop_after_dispatch(text: str) -> None:
                heard.append(text)
                listener._stop_event.set()

            listener.on_command = _stop_after_dispatch
            listener._run_loop()

        self.assertEqual(heard, ["open notepad"])

    def test_normalize_text_collapses_whisper_comma_repeats(self) -> None:
        from core.phrases import normalize_text

        self.assertEqual(normalize_text("Open settings, Open settings,"), "open settings")
        self.assertEqual(normalize_text("Open Chrome, Open Chrome."), "open chrome")
        self.assertEqual(normalize_text("Open Chrome, then search cats"), "open chrome then search cats")

    def test_cleanup_empty_draft_removes_abandoned_worktree(self) -> None:
        import subprocess
        import tempfile
        from pathlib import Path
        from core.selfdev import SelfDevelopmentStore

        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            repo = temp / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-b", "main"], cwd=repo, capture_output=True, check=True)
            for folder in ("core", "tools", "voice", "tests"):
                (repo / folder).mkdir()
                (repo / folder / "__init__.py").write_text('"""pkg"""\n', encoding="utf-8")
            (repo / "main.py").write_text('"""entry"""\n', encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=repo, capture_output=True, check=True)
            subprocess.run(
                ["git", "-c", "user.name=T", "-c", "user.email=t@e.invalid", "commit", "-m", "base"],
                cwd=repo, capture_output=True, check=True,
            )
            store = SelfDevelopmentStore(repo, data_root=temp / "selfdev")
            rec = store.create("Empty draft cleanup")
            ws = Path(rec["workspace"])
            self.assertTrue(ws.is_dir())
            store.cleanup_empty_draft(rec["change_id"])
            self.assertFalse(ws.exists())
            self.assertEqual(store.get(rec["change_id"])["status"], "discarded")

    def test_compound_commands_bypass_single_local_intent_interception(self) -> None:
        from core.intents import try_local_intent

        self.assertIsNone(
            try_local_intent("Check my current CPU usage, display resolution, and list my working microphones")
        )
        self.assertIsNone(try_local_intent("Take a screenshot and summarize what error is on screen"))
        self.assertIsNone(try_local_intent("Open notepad and minimize chrome"))









if __name__ == "__main__":
    unittest.main()
