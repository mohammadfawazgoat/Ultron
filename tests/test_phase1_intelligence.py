"""Unit and integration tests for Phase 1 Intelligence & Architecture Foundation."""

from __future__ import annotations

import logging
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core.architecture import ArchitectureKnowledgeStore
from core.brain import UltronBrain, _classify_tool_outcome
from core.capabilities import (
    CapabilityRegistry,
    register_runtime_tool,
    unregister_runtime_tool,
)
from core.codebase import CodebaseIndex
from core.intents import try_local_intent
from core.memory import MemoryStore


def _close_temp_log_handlers(temp_root: Path) -> None:
    for logger_name in ("ultron.safety", "ultron.main", "ultron.brain"):
        log = logging.getLogger(logger_name)
        for handler in list(log.handlers):
            base = getattr(handler, "baseFilename", "")
            if base:
                try:
                    if Path(base).resolve().is_relative_to(temp_root.resolve()):
                        log.removeHandler(handler)
                        handler.close()
                except (OSError, ValueError):
                    pass


class CodebaseIntelligenceTests(unittest.TestCase):
    def test_index_extracts_signatures_reverse_deps_and_refreshes_incrementally(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ("core", "tools", "voice", "tests"):
                (root / folder).mkdir()
                (root / folder / "__init__.py").write_text('"""pkg"""\n', encoding="utf-8")
            (root / "main.py").write_text(
                '"""Entry."""\nfrom core.helper import greet\n\ndef main() -> int:\n    return 0\n',
                encoding="utf-8",
            )
            (root / "core" / "helper.py").write_text(
                '"""Voice recognition helper."""\n\n\nclass Engine:\n    """Audio engine."""\n\n'
                '    def listen(self, rate: int = 16000) -> str:\n        """Listen at sample rate."""\n        return str(rate)\n\n\n'
                'def greet(name: str = "Ultron") -> str:\n    """Return greeting."""\n    return name\n',
                encoding="utf-8",
            )
            idx = CodebaseIndex(root)
            idx.refresh()

            mod = idx.inspect_module("core/helper.py")
            self.assertEqual(mod["module"], "core.helper")
            sigs = {s["name"]: s["signature"] for s in mod["symbols"]}
            self.assertIn("Engine.listen", sigs)
            self.assertIn("rate: int = 16000", sigs["Engine.listen"])
            self.assertIn("-> str", sigs["greet"])
            self.assertIn("main.py", mod["imported_by"])

            located = idx.locate_implementation("voice recognition")
            self.assertTrue(located)
            self.assertEqual(located[0]["path"], "core/helper.py")

            # Add module with unresolved internal & missing external imports -> incremental refresh catches both
            broken = root / "tools" / "broken_sample.py"
            broken.write_text(
                "import missing_nonexistent_pkg_xyz_123\nfrom core.does_not_exist import foo\n"
                "def ping() -> str:\n    return 'ok'\n",
                encoding="utf-8",
            )
            self.assertTrue(idx.refresh())
            health = idx.audit_health()
            self.assertFalse(health["healthy"])
            self.assertEqual(health["unresolved_internal_imports"][0]["path"], "tools/broken_sample.py")
            self.assertEqual(health["missing_required_packages"][0]["packages"], ["missing_nonexistent_pkg_xyz_123"])

            broken.unlink()
            self.assertTrue(idx.refresh())
            self.assertTrue(idx.audit_health()["healthy"])


class ArchitectureKnowledgeTests(unittest.TestCase):
    def test_persistent_architecture_store_is_separate_from_conversations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mem = MemoryStore(tmp_path / "arch.db")
            try:
                mem.add_message("user", "normal conversation line")
                store = ArchitectureKnowledgeStore(memory=mem)
                idx = CodebaseIndex()
                self.assertTrue(store.sync_with_codebase(idx))
                self.assertFalse(store.sync_with_codebase(idx))  # Same fingerprint skips rewrite

                store.record(
                    title="SafetyGate rule",
                    content="Always confirms shell execution and deletions.",
                    category="decision",
                    related_modules=["core/safety.py"],
                )
                store.record_error_pattern("tools.demo.run", "Timeout after 5s", resolution="Increase timeout")

                hits = store.retrieve_relevant("SafetyGate")
                self.assertTrue(any("SafetyGate" in h["title"] for h in hits))
                err_hits = store.retrieve_relevant("Timeout", category="error_pattern")
                self.assertEqual(len(err_hits), 1)
                self.assertEqual([m["content"] for m in mem.get_recent_messages()], ["normal conversation line"])
            finally:
                mem.close()


class OrchestrationAndIntentTests(unittest.TestCase):
    def test_intent_routing_does_not_hijack_architecture_or_codebase_search(self) -> None:
        self.assertIsNone(try_local_intent("Tell me about your memory architecture"))
        self.assertIsNone(try_local_intent("Search your own codebase for SafetyGate"))
        self.assertIsNone(try_local_intent("Search the latest stable Python release"))
        # Existing fast local intents still work cleanly
        with mock.patch("core.intents.get_system_stats", return_value={"cpu_percent": 5, "ram_percent": 40, "disk_percent": 50, "battery_percent": None}):
            self.assertIn("CPU 5", try_local_intent("what is my ram usage") or "")
        with mock.patch("core.intents.search_in_active_tab", return_value="Searched active tab") as mock_tab:
            res = try_local_intent("search ronaldo")
            self.assertIn("Searched active tab", res or "")
            mock_tab.assert_called_once()

    def test_tool_outcome_classification_and_duplicate_failure_guard(self) -> None:
        self.assertEqual(_classify_tool_outcome("File not found: C:/missing.txt")[0], "error")
        self.assertEqual(_classify_tool_outcome({"status": "failed", "stderr": "boom"})[0], "error")
        self.assertEqual(_classify_tool_outcome({"status": "denied", "stderr": "nope"})[0], "denied")
        self.assertEqual(_classify_tool_outcome([{"error": "HTTP 202"}])[0], "error")
        self.assertEqual(_classify_tool_outcome({"url": "https://python.org", "status": 200})[0], "success")

        brain = object.__new__(UltronBrain)
        brain.tools = []
        brain._arch_store = None
        calls = 0

        def flaky(mode: str = "fail") -> str:
            """Return an error or recovered output based on mode."""
            nonlocal calls
            calls += 1
            if mode == "fail":
                return "Error: Deliberate failure for test"
            return "Recovered successfully"

        tool_map = {"flaky": flaky}
        failed: dict[str, int] = {}

        env1 = brain._execute_tool_call(tool_map, "flaky", {"mode": "fail"}, failed, 1)
        self.assertEqual(env1["status"], "error")
        self.assertEqual(env1["tool"], "flaky")
        self.assertEqual(calls, 1)

        # Identical failing call on step 2 is blocked safely
        env2 = brain._execute_tool_call(tool_map, "flaky", {"mode": "fail"}, failed, 2)
        self.assertEqual(env2["status"], "blocked")
        self.assertTrue(env2["context"]["duplicate_blocked"])
        self.assertEqual(calls, 1)

        # Adapted call succeeds cleanly
        env3 = brain._execute_tool_call(tool_map, "flaky", {"mode": "ok"}, failed, 3)
        self.assertEqual(env3["status"], "success")
        self.assertEqual(env3["output"], "Recovered successfully")
        self.assertEqual(calls, 2)

    def test_dynamic_runtime_tool_activation_without_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"ULTRON_DATA_DIR": tmp, "GEMINI_API_KEY": ""}):
            mem = MemoryStore(Path(tmp) / "dyn.db")
            try:
                brain = UltronBrain(memory=mem)
                self.assertNotIn("live_probe_tool", {f.__name__ for f in brain.tools})

                def live_probe_tool(value: str) -> str:
                    """Dynamically registered live test capability."""
                    return f"PROBE_OK:{value}"

                register_runtime_tool(live_probe_tool)
                try:
                    self.assertIn("live_probe_tool", {f.__name__ for f in brain.tools})
                    from tools.capability_catalog import list_capabilities

                    found = list_capabilities(query="live_probe_tool")
                    self.assertEqual(len(found), 1)
                    self.assertEqual(found[0]["status"], "active")
                finally:
                    unregister_runtime_tool("live_probe_tool")
            finally:
                mem.close()
                _close_temp_log_handlers(Path(tmp))

    def test_desktop_path_resolution(self) -> None:
        from tools.file_ops import _resolve_path

        desktop = (Path.home() / "Desktop").resolve()
        if desktop.is_dir():
            self.assertEqual(_resolve_path("Desktop/phase1_probe.txt"), desktop / "phase1_probe.txt")

    def test_capability_module_inventory_and_inspect_screen_lookup(self) -> None:
        from tools.capability_catalog import list_capability_modules
        from tools.self_engineer import inspect_own_architecture, locate_implementation

        summary = list_capability_modules()
        mods = {m["module"]: m for m in summary["modules"]}
        self.assertEqual(summary["total_modules"], len(mods))
        self.assertGreaterEqual(summary["total_modules"], 16)
        self.assertIn("tools.math_utils", mods)
        self.assertIn("tools.code_runner", mods)
        self.assertIn("tools.dependency_manager", mods)
        self.assertIn("tools.dev_changelog", mods)

        arch = inspect_own_architecture()
        desktop_sub = next(s for s in arch["subsystems"] if s["subsystem"] == "desktop_and_os")
        sys_ops = next(m for m in desktop_sub["modules"] if m["path"] == "tools/system_ops.py")
        self.assertIn("inspect_screen", sys_ops["key_symbols"])
        hits = locate_implementation("inspect_screen")
        self.assertEqual(hits[0]["path"], "tools/system_ops.py")

    def test_standalone_inspection_fallback_and_restart_architecture_persistence(self) -> None:
        from core.paths import get_source_repo_dir

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "persist.db"
            m1 = MemoryStore(db_path)
            s1 = ArchitectureKnowledgeStore(memory=m1)
            s1.record(
                title="Closure Restart Probe",
                content="inspect_screen lives in tools/system_ops.py",
                category="discovery",
                related_modules=["tools/system_ops.py"],
            )
            m1.close()

            # Simulate restart by opening a fresh MemoryStore & ArchitectureKnowledgeStore
            m2 = MemoryStore(db_path)
            try:
                s2 = ArchitectureKnowledgeStore(memory=m2)
                found = s2.retrieve_relevant("Closure Restart Probe", category="discovery")
                self.assertEqual(len(found), 1)
                self.assertIn("tools/system_ops.py", found[0]["related_modules"])
            finally:
                m2.close()

            # Verify standalone mode cleanly disables source repo resolution while preserving bundle inspection
            with mock.patch.dict(os.environ, {"ULTRON_NO_SOURCE_CHECKOUT": "1"}):
                self.assertIsNone(get_source_repo_dir())
                from tools.self_engineer import _require_inspect_root

                self.assertTrue(_require_inspect_root().is_dir())


if __name__ == "__main__":
    unittest.main()
