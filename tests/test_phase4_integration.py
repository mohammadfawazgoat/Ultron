"""Phase 4 Self-Integration, Live Activation, Rollback & Continuation Acceptance Tests (Tests A-G)."""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core.architecture import ArchitectureKnowledgeStore
from core.brain import LAST_TOOL_LOAD_ERRORS, UltronBrain, discover_tools, prefer_editable_source_checkout
from core.capabilities import (
    CapabilityRegistry,
    activate_promoted_capabilities,
    register_runtime_tool,
    unregister_activation_hook,
    unregister_runtime_tool,
)
from core.engineering import (
    DevelopmentLedgerStore,
    analyze_engineering_request,
    check_candidate_compatibility,
    integrate_and_activate_candidate,
    list_pending_tasks,
    run_autonomous_engineering,
)
from core.memory import MemoryStore
from core.selfdev import SelfDevError, SelfDevelopmentStore


class _ApprovalGate:
    """Configurable SafetyGate test double preserving explicit confirmation semantics."""

    def __init__(self, *, allow_tests: bool = True, allow_promote: bool = True, allow_rollback: bool = True) -> None:
        self.allow_tests = allow_tests
        self.allow_promote = allow_promote
        self.allow_rollback = allow_rollback
        self.calls: list[tuple[str, str]] = []

    def task_scope(self):
        from contextlib import nullcontext

        return nullcontext()

    def confirm(self, action: str, description: str, details: str = "", **kwargs: object) -> bool:
        self.calls.append((action, description))
        if action == "selfdev_run_tests":
            return self.allow_tests
        if action == "self_promote_code":
            return self.allow_promote
        if action == "self_rollback_code":
            return self.allow_rollback
        return True


class _ScriptedWorktreeProvider:
    """Minimal provider invoking real Phase 3 worktree tools without mocking the integration engine."""

    name = "scripted-phase4-fixture"

    def __init__(self, script_fn) -> None:
        self.script_fn = script_fn

    def is_available(self) -> bool:
        return True

    def generate(self, system_instruction: str, prompt: str, **kwargs: object) -> str:
        return "fixture"

    def run_coding_session(
        self,
        system_instruction: str,
        prompt: str,
        *,
        tools: list,
        max_remote_calls: int = 20,
    ) -> str:
        tmap = {fn.__name__: fn for fn in tools}
        return str(self.script_fn(tmap, prompt))


class _DisposableRepoHarness:
    """Isolated disposable Git checkout + appdata + clean sys.modules['tools'] context."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.repo = self.root / "repo"
        self.appdata = self.root / "appdata"
        self._orig_sys_path = list(sys.path)
        self._saved_tool_mods = {
            k: v for k, v in sys.modules.items() if k == "tools" or k.startswith("tools.")
        }
        self._tools_pkg = importlib.import_module("tools")
        self._orig_pkg_paths = list(self._tools_pkg.__path__)
        self._env_patch = None

    def __enter__(self) -> "_DisposableRepoHarness":
        self.repo.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-b", "main"], cwd=self.repo, capture_output=True, check=True)
        (self.repo / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
        for folder in ("core", "tools", "voice", "tests"):
            (self.repo / folder).mkdir()
            (self.repo / folder / "__init__.py").write_text(f'"""{folder} pkg"""\n', encoding="utf-8")

        (self.repo / "main.py").write_text('"""entry"""\n', encoding="utf-8")
        (self.repo / "core" / "sample_helper.py").write_text(
            '"""Sample core helper."""\n\n\ndef core_version_tag() -> str:\n    return "v1"\n',
            encoding="utf-8",
        )
        (self.repo / "tools" / "baseline_ops.py").write_text(
            '"""Baseline healthy unrelated capability."""\n\n'
            'from __future__ import annotations\n\n\n'
            'def add_pair(a: int, b: int) -> int:\n'
            '    """Return the exact integer sum of two operands."""\n'
            '    return a + b\n',
            encoding="utf-8",
        )
        (self.repo / "tools" / "pricing_tools.py").write_text(
            '"""Pricing helpers."""\n\n'
            'from __future__ import annotations\n\n\n'
            'def compute_tax(amount: float) -> float:\n'
            '    """Compute standard 5% tax for an amount."""\n'
            '    return round(amount * 0.05, 2)\n',
            encoding="utf-8",
        )
        (self.repo / "tests" / "test_baseline_ops.py").write_text(
            'import unittest\n'
            'from tools.baseline_ops import add_pair\n\n'
            'class TestBaselineOps(unittest.TestCase):\n'
            '    def test_add_pair(self) -> None:\n'
            '        self.assertEqual(add_pair(10, 15), 25)\n',
            encoding="utf-8",
        )
        (self.repo / "tests" / "test_pricing_tools.py").write_text(
            'import unittest\n'
            'from tools.pricing_tools import compute_tax\n\n'
            'class TestPricingTools(unittest.TestCase):\n'
            '    def test_compute_tax(self) -> None:\n'
            '        self.assertEqual(compute_tax(100.0), 5.0)\n',
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "-A"], cwd=self.repo, capture_output=True, check=True)
        subprocess.run(
            ["git", "-c", "user.name=T", "-c", "user.email=t@e.invalid", "commit", "-m", "baseline"],
            cwd=self.repo,
            capture_output=True,
            check=True,
        )
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "ULTRON_REPO_DIR": str(self.repo),
                "ULTRON_DATA_DIR": str(self.appdata),
                "GEMINI_API_KEY": "test-key",
            },
        )
        self._env_patch.start()
        discover_tools("tools", force_source_reload=True)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._env_patch is not None:
            self._env_patch.stop()
        sys.path[:] = self._orig_sys_path
        for mod_name in list(sys.modules):
            if mod_name == "tools" or mod_name.startswith("tools."):
                sys.modules.pop(mod_name, None)
        sys.modules.update(self._saved_tool_mods)
        self._tools_pkg.__path__[:] = self._orig_pkg_paths
        prefer_editable_source_checkout()
        self._tmp.cleanup()


class Phase4IntegrationTests(unittest.TestCase):
    def test_a_and_g_new_capability_approval_activation_and_baseline_regression(self) -> None:
        """Test A & Test G: engineer new capability -> deny once -> approve -> integrate -> activate -> invoke + baseline works."""
        with _DisposableRepoHarness() as env:
            def _script(tmap, _prompt: str) -> str:
                tmap["wt_write_module"](
                    "tools/tempconv_tools.py",
                    '"""Temperature conversion helpers."""\n\n'
                    'from __future__ import annotations\n\n\n'
                    'def celsius_to_fahrenheit(celsius: float) -> float:\n'
                    '    """Convert Celsius temperature into degrees Fahrenheit."""\n'
                    '    return round((celsius * 9.0 / 5.0) + 32.0, 2)\n',
                )
                tmap["wt_write_module"](
                    "tests/test_tempconv_tools.py",
                    'import unittest\n'
                    'from tools.tempconv_tools import celsius_to_fahrenheit\n\n'
                    'class TestTempConv(unittest.TestCase):\n'
                    '    def test_boiling_point(self) -> None:\n'
                    '        self.assertEqual(celsius_to_fahrenheit(100.0), 212.0)\n',
                )
                res = tmap["wt_validate_and_test"]("tests/test_tempconv_tools.py")
                assert res["tests"]["status"] == "passed", res
                return "Created tempconv_tools."

            deny_gate = _ApprovalGate(allow_tests=True, allow_promote=False)
            approve_gate = _ApprovalGate(allow_tests=True, allow_promote=True)

            with (
                mock.patch("core.engineering.get_coding_provider", return_value=_ScriptedWorktreeProvider(_script)),
                mock.patch("core.engineering.get_safety_gate", return_value=deny_gate),
                mock.patch("core.selfdev._repo_python", return_value=Path(sys.executable)),
            ):
                eng = run_autonomous_engineering(
                    "Build a temperature converter capability celsius_to_fahrenheit",
                    force_develop=True,
                )
                self.assertEqual(eng["status"], "validated")
                cid = eng["change_id"]
                rid = eng["run_id"]
                self.assertFalse((env.repo / "tools" / "tempconv_tools.py").exists())

                # Rejected promotion leaves live repo untouched
                denied = integrate_and_activate_candidate(cid)
                self.assertEqual(denied["status"], "denied")
                self.assertEqual(denied["integration_state"], "promotion_denied")
                self.assertFalse((env.repo / "tools" / "tempconv_tools.py").exists())

            with (
                mock.patch("core.engineering.get_safety_gate", return_value=approve_gate),
                mock.patch("core.selfdev._repo_python", return_value=Path(sys.executable)),
            ):
                integrated = integrate_and_activate_candidate(
                    cid,
                    original_request="Convert 100 C to Fahrenheit",
                )
                self.assertEqual(integrated["status"], "promoted")
                self.assertEqual(integrated["integration_state"], "activated")
                self.assertFalse(integrated["restart_required"])
                self.assertIn("tools.tempconv_tools.celsius_to_fahrenheit", integrated["activated_capabilities"])
                self.assertTrue(integrated["smoke_test_results"]["ok"])
                self.assertEqual(integrated["post_integration_test_results"]["status"], "passed")

                # Execute newly activated tool AND Test G unrelated baseline tool in the same running process
                loaded = {fn.__name__: fn for fn in discover_tools("tools", force_source_reload=False)}
                self.assertIn("celsius_to_fahrenheit", loaded)
                self.assertEqual(loaded["celsius_to_fahrenheit"](100.0), 212.0)
                self.assertEqual(loaded["add_pair"](17, 25), 42)

                reg = CapabilityRegistry()
                try:
                    new_rec = reg.get("tools.tempconv_tools.celsius_to_fahrenheit")
                    base_rec = reg.get("tools.baseline_ops.add_pair")
                finally:
                    reg.close()
                self.assertEqual(new_rec["status"], "active")
                self.assertEqual(base_rec["status"], "active")

                ledger = DevelopmentLedgerStore()
                try:
                    persisted = ledger.get_run(rid)
                finally:
                    ledger.close()
                self.assertEqual(persisted["integration_state"], "activated")
                self.assertEqual(persisted["approval_state"], "approved")
                self.assertEqual(persisted["integration_commit"], integrated["commit"])

    def test_b_existing_capability_modification_replaces_cached_implementation(self) -> None:
        """Test B: modify already-imported existing capability -> reload without stale cache -> execute new behavior."""
        with _DisposableRepoHarness() as env:
            # Confirm old cached implementation runs in-process before candidate creation
            initial_tools = {fn.__name__: fn for fn in discover_tools("tools", force_source_reload=False)}
            self.assertEqual(initial_tools["compute_tax"](100.0), 5.0)
            import tools as tools_pkg
            self.assertEqual(tools_pkg.pricing_tools.compute_tax(100.0), 5.0)

            def _script(tmap, _prompt: str) -> str:
                tmap["wt_edit_file"](
                    "tools/pricing_tools.py",
                    "return round(amount * 0.05, 2)",
                    "return round(amount * 0.12, 2)",
                )
                tmap["wt_edit_file"](
                    "tests/test_pricing_tools.py",
                    "self.assertEqual(compute_tax(100.0), 5.0)",
                    "self.assertEqual(compute_tax(100.0), 12.0)",
                )
                res = tmap["wt_validate_and_test"]("tests/test_pricing_tools.py")
                assert res["tests"]["status"] == "passed", res
                return "Updated compute_tax to 12%."

            gate = _ApprovalGate(allow_tests=True, allow_promote=True)
            with (
                mock.patch("core.engineering.get_coding_provider", return_value=_ScriptedWorktreeProvider(_script)),
                mock.patch("core.engineering.get_safety_gate", return_value=gate),
                mock.patch("core.selfdev._repo_python", return_value=Path(sys.executable)),
            ):
                eng = run_autonomous_engineering(
                    "Modify tools/pricing_tools.py so compute_tax uses 12% instead of 5%",
                    target_files=["tools/pricing_tools.py", "tests/test_pricing_tools.py"],
                    verify_full_suite=False,
                    force_develop=True,
                )
                self.assertEqual(eng["status"], "validated")
                # Pre-promotion live runtime STILL retains 5%
                self.assertEqual(tools_pkg.pricing_tools.compute_tax(100.0), 5.0)

                integrated = integrate_and_activate_candidate(eng["change_id"])
                self.assertEqual(integrated["status"], "promoted")
                self.assertEqual(integrated["integration_state"], "activated")

                refreshed_tools = {fn.__name__: fn for fn in discover_tools("tools", force_source_reload=False)}
                self.assertEqual(refreshed_tools["compute_tax"](100.0), 12.0)
                self.assertEqual(tools_pkg.pricing_tools.compute_tax(100.0), 12.0)
                # Baseline unrelated capability stays intact
                self.assertEqual(refreshed_tools["add_pair"](3, 4), 7)

    def test_c_registration_or_smoke_failure_triggers_rollback_and_recovers_state(self) -> None:
        """Test C: post-integration activation failure reverts safely, refreshes imports/registry, and keeps unrelated files."""
        with _DisposableRepoHarness() as env:
            head_before = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=env.repo, capture_output=True, text=True, check=True
            ).stdout.strip()

            def _script(tmap, _prompt: str) -> str:
                # Candidate passes worktree unit tests on pricing_tools, while adding a runtime smoke failure later
                tmap["wt_edit_file"](
                    "tools/pricing_tools.py",
                    "return round(amount * 0.05, 2)",
                    "return round(amount * 0.99, 2)",
                )
                tmap["wt_edit_file"](
                    "tests/test_pricing_tools.py",
                    "self.assertEqual(compute_tax(100.0), 5.0)",
                    "self.assertEqual(compute_tax(100.0), 99.0)",
                )
                res = tmap["wt_validate_and_test"]("tests/test_pricing_tools.py")
                assert res["tests"]["status"] == "passed", res
                return "Modified pricing_tools cleanly in candidate."

            gate = _ApprovalGate(allow_tests=True, allow_promote=True)
            with (
                mock.patch("core.engineering.get_coding_provider", return_value=_ScriptedWorktreeProvider(_script)),
                mock.patch("core.engineering.get_safety_gate", return_value=gate),
                mock.patch("core.selfdev._repo_python", return_value=Path(sys.executable)),
            ):
                eng = run_autonomous_engineering(
                    "Modify tools/pricing_tools.py tax rate",
                    target_files=["tools/pricing_tools.py", "tests/test_pricing_tools.py"],
                    verify_full_suite=False,
                    force_develop=True,
                )
                self.assertEqual(eng["status"], "validated")

                # Deliberately fail post-integration smoke verification after promotion
                rb = integrate_and_activate_candidate(
                    eng["change_id"],
                    smoke_callback=lambda _recs, _fns: {"ok": False, "error": "Injected post-integration smoke failure"},
                )
                self.assertEqual(rb["status"], "rolled_back", rb)
                self.assertEqual(rb["integration_state"], "rolled_back", rb)
                self.assertTrue(rb["restored_verified"], f"restored_verified False; rb={rb}")
                self.assertNotEqual(rb["reverted_commit"], head_before)
                self.assertTrue(rb["rollback_commit"])

                # Previous implementation & unrelated files restored and live-reloaded cleanly
                tools_after = {fn.__name__: fn for fn in discover_tools("tools", force_source_reload=False)}
                self.assertEqual(tools_after["compute_tax"](100.0), 5.0)
                self.assertEqual(tools_after["add_pair"](8, 9), 17)
                self.assertIn("baseline", subprocess.run(
                    ["git", "log", "--oneline"], cwd=env.repo, capture_output=True, text=True, check=True
                ).stdout)

                ledger = DevelopmentLedgerStore()
                try:
                    run = ledger.get_run(eng["run_id"])
                finally:
                    ledger.close()
                self.assertEqual(run["status"], "rolled_back")
                self.assertEqual(run["integration_state"], "rolled_back")
                self.assertTrue(run["rollback_info"]["rolled_back"])
                self.assertTrue(run["rollback_info"]["restored_verified"])

                arch = ArchitectureKnowledgeStore()
                try:
                    err_hits = arch.retrieve_relevant("Injected post-integration smoke failure", category="error_pattern", limit=5)
                finally:
                    arch.close()
                self.assertTrue(err_hits)

            # Subtest 2: import/registration failure (broken module runtime raise on import) auto-rolls back & cleans registry
            # Stage and validate statically (using an allowed tools.* package name whose symbol does not exist at runtime),
            # commit cleanly, then promote with failing live import -> must trigger transactional rollback
            with mock.patch("core.engineering.get_safety_gate", return_value=gate):
                store2 = SelfDevelopmentStore(env.repo)
                rec2 = store2.create("Add broken import test module")
                store2.add_tool_module(
                    rec2["change_id"],
                    "tools/broken_import_cap.py",
                    '"""Passes AST allowlist statically but fails on runtime import."""\n\n'
                    'from __future__ import annotations\n\n'
                    'from tools import missing_subhelper_xyz_999\n\n\n'
                    'def broken_probe() -> str:\n'
                    '    """Never reaches execution."""\n'
                    '    return str(missing_subhelper_xyz_999)\n',
                )
                val2 = store2.validate(rec2["change_id"], python_exe=Path(sys.executable))
                self.assertFalse(val2["errors"])
                store2.commit_candidate(rec2["change_id"])

                rb2 = integrate_and_activate_candidate(rec2["change_id"], verify_regression=False)
                self.assertEqual(rb2["status"], "rolled_back")
                self.assertEqual(rb2["integration_state"], "rolled_back")
                self.assertTrue(rb2["restored_verified"])
                self.assertFalse((env.repo / "tools" / "broken_import_cap.py").exists())
                self.assertEqual(LAST_TOOL_LOAD_ERRORS, {})

    def test_d_conflict_protection_blocks_promotion_and_preserves_user_edits(self) -> None:
        """Test D: modifying a candidate target file after staging blocks promotion and preserves user edits."""
        with _DisposableRepoHarness() as env:
            def _script(tmap, _prompt: str) -> str:
                tmap["wt_edit_file"](
                    "tools/pricing_tools.py",
                    "return round(amount * 0.05, 2)",
                    "return round(amount * 0.10, 2)",
                )
                tmap["wt_edit_file"](
                    "tests/test_pricing_tools.py",
                    "self.assertEqual(compute_tax(100.0), 5.0)",
                    "self.assertEqual(compute_tax(100.0), 10.0)",
                )
                res = tmap["wt_validate_and_test"]("tests/test_pricing_tools.py")
                assert res["tests"]["status"] == "passed", res
                return "Staged 10% tax candidate."

            gate = _ApprovalGate(allow_tests=True, allow_promote=True)
            with (
                mock.patch("core.engineering.get_coding_provider", return_value=_ScriptedWorktreeProvider(_script)),
                mock.patch("core.engineering.get_safety_gate", return_value=gate),
                mock.patch("core.selfdev._repo_python", return_value=Path(sys.executable)),
            ):
                eng = run_autonomous_engineering(
                    "Modify tools/pricing_tools.py tax rate",
                    target_files=["tools/pricing_tools.py", "tests/test_pricing_tools.py"],
                    verify_full_suite=False,
                    force_develop=True,
                )
                self.assertEqual(eng["status"], "validated")

                # Simulate subsequent user edit directly on live checkout after candidate creation
                pricing_file = env.repo / "tools" / "pricing_tools.py"
                pricing_file.write_text(
                    '"""Pricing helpers."""\n\n'
                    'from __future__ import annotations\n\n\n'
                    'def compute_tax(amount: float) -> float:\n'
                    '    """User custom 8% rate."""\n'
                    '    return round(amount * 0.08, 2)\n',
                    encoding="utf-8",
                )

                compat = check_candidate_compatibility(eng["change_id"])
                self.assertFalse(compat["compatible"])

                with self.assertRaises(SelfDevError):
                    integrate_and_activate_candidate(eng["change_id"])

                # User edit preserved untouched
                self.assertIn("0.08", pricing_file.read_text(encoding="utf-8"))

    def test_e_restart_persistence_and_controlled_core_restart_continuation(self) -> None:
        """Test E: capability + history persist across fresh Brain instantiation, plus restart_required task resumption."""
        with _DisposableRepoHarness() as env:
            def _core_script(tmap, _prompt: str) -> str:
                tmap["wt_edit_file"](
                    "core/sample_helper.py",
                    'return "v1"',
                    'return "v2"',
                )
                tmap["wt_validate_and_test"]("tests/test_baseline_ops.py")
                return "Updated core_version_tag."

            gate = _ApprovalGate(allow_tests=True, allow_promote=True)
            with (
                mock.patch("core.engineering.get_coding_provider", return_value=_ScriptedWorktreeProvider(_core_script)),
                mock.patch("core.engineering.get_safety_gate", return_value=gate),
                mock.patch("core.selfdev._repo_python", return_value=Path(sys.executable)),
                mock.patch("core.brain.genai.Client"),
            ):
                eng = run_autonomous_engineering(
                    "Modify core/sample_helper.py to return v2",
                    target_files=["core/sample_helper.py"],
                    verify_full_suite=False,
                    force_develop=True,
                )
                self.assertEqual(eng["status"], "validated")

                integrated = integrate_and_activate_candidate(
                    eng["change_id"],
                    original_request="Verify baseline add_pair(3, 5) after core upgrade",
                    verify_regression=False,
                )
                self.assertEqual(integrated["status"], "promoted")
                self.assertEqual(integrated["integration_state"], "restart_required")
                self.assertTrue(integrated["restart_required"])
                self.assertTrue(integrated["pending_task_id"])

                pending = list_pending_tasks(status="pending_restart")
                self.assertEqual(len(pending), 1)

                # Simulate process restart with fresh MemoryStore and fresh UltronBrain
                mem2 = MemoryStore()
                brain2 = UltronBrain(memory=mem2)
                try:
                    unregister_activation_hook(brain2._on_capabilities_promoted)

                    def _fake_chat_create(*, model, config, history=None):
                        class _C:
                            def send_message(self, msg, config=None):
                                return SimpleNamespace(text="Resumed: add_pair(3, 5) = 8", function_calls=[])
                        return _C()

                    brain2._client = SimpleNamespace(chats=SimpleNamespace(create=_fake_chat_create))
                    resumed = brain2.process_pending_tasks()
                    self.assertEqual(len(resumed), 1)
                    self.assertEqual(resumed[0]["status"], "completed")
                    self.assertEqual(list_pending_tasks(memory=mem2, status="pending_restart"), [])

                    ledger2 = DevelopmentLedgerStore(memory=mem2)
                    run2 = ledger2.get_run(eng["run_id"])
                    self.assertEqual(run2["final_execution_result"]["verified"], True)
                    self.assertIn("baseline_ops", {fn.__module__.split(".")[-1] for fn in brain2.tools})
                    hist = ledger2.find_reusable_runs("sample_helper", limit=5)
                    self.assertTrue(hist["reusable_runs"])
                finally:
                    mem2.close()

    def test_f_original_request_continuation_executes_newly_integrated_tool_in_same_turn(self) -> None:
        """Test F: ULTRON engineers missing capability -> promotes/activates -> executes original request in same turn."""
        import tools.self_engineer as self_eng_mod

        engineer_capability = self_eng_mod.engineer_capability
        promote_self_change = self_eng_mod.promote_self_change
        record_task_completion = self_eng_mod.record_task_completion

        with _DisposableRepoHarness() as env:
            def _cagr_script(tmap, _prompt: str) -> str:
                tmap["wt_write_module"](
                    "tools/finance_calc.py",
                    '"""Compound financial calculations."""\n\n'
                    'from __future__ import annotations\n\n\n'
                    'def calculate_cagr(start_value: float, end_value: float, years: int) -> float:\n'
                    '    """Return compound annual growth rate percentage rounded to 2 decimals."""\n'
                    '    return round((((end_value / start_value) ** (1.0 / years)) - 1.0) * 100.0, 2)\n',
                )
                tmap["wt_write_module"](
                    "tests/test_finance_calc.py",
                    'import unittest\n'
                    'from tools.finance_calc import calculate_cagr\n\n'
                    'class TestFinanceCalc(unittest.TestCase):\n'
                    '    def test_cagr(self) -> None:\n'
                    '        self.assertAlmostEqual(calculate_cagr(100.0, 161.051, 5), 10.0, places=2)\n',
                )
                res = tmap["wt_validate_and_test"]("tests/test_finance_calc.py")
                assert res["tests"]["status"] == "passed", res
                return "Implemented calculate_cagr."

            gate = _ApprovalGate(allow_tests=True, allow_promote=True)
            captured_change_id: dict[str, str] = {"cid": "", "rid": ""}

            class _EndToEndChat:
                def __init__(self, initial_config: object) -> None:
                    self._config = initial_config
                    self._step = 0

                def send_message(self, message, config=None):
                    cfg = config or self._config
                    names = {fn.__name__ for fn in (getattr(cfg, "tools", None) or [])}
                    self._step += 1
                    if self._step == 1:
                        return SimpleNamespace(
                            text="",
                            function_calls=[
                                SimpleNamespace(
                                    name="engineer_capability",
                                    args={
                                        "request": "Create calculate_cagr(start_value, end_value, years) tool",
                                        "verify_full_suite": False,
                                        "force_develop": True,
                                    },
                                    id="c1",
                                )
                            ],
                        )
                    if self._step == 2:
                        cid = message[0].function_response.response["output"]["change_id"]
                        rid = message[0].function_response.response["output"]["run_id"]
                        captured_change_id["cid"] = cid
                        captured_change_id["rid"] = rid
                        return SimpleNamespace(
                            text="",
                            function_calls=[
                                SimpleNamespace(
                                    name="promote_self_change",
                                    args={
                                        "change_id": cid,
                                        "verify_regression": True,
                                        "original_request": "Calculate CAGR from 100 to 161.051 over 5 years",
                                    },
                                    id="c2",
                                )
                            ],
                        )
                    if self._step == 3:
                        assert "calculate_cagr" in names, f"Expected calculate_cagr in live turn tools, got {sorted(names)}"
                        return SimpleNamespace(
                            text="",
                            function_calls=[
                                SimpleNamespace(
                                    name="calculate_cagr",
                                    args={"start_value": 100.0, "end_value": 161.051, "years": 5},
                                    id="c3",
                                )
                            ],
                        )
                    if self._step == 4:
                        cagr_val = message[0].function_response.response["output"]
                        assert cagr_val == 10.0, f"Unexpected CAGR value: {cagr_val}"
                        return SimpleNamespace(
                            text="",
                            function_calls=[
                                SimpleNamespace(
                                    name="record_task_completion",
                                    args={
                                        "run_id": captured_change_id["rid"],
                                        "output_summary": f"CAGR={cagr_val}%",
                                        "verified": True,
                                    },
                                    id="c4",
                                )
                            ],
                        )
                    return SimpleNamespace(text="The compound annual growth rate (CAGR) is 10.0%.", function_calls=[])

            mem = None
            brain = None
            try:
                register_runtime_tool(engineer_capability)
                register_runtime_tool(promote_self_change)
                register_runtime_tool(record_task_completion)
                with (
                    mock.patch("core.engineering.get_coding_provider", return_value=_ScriptedWorktreeProvider(_cagr_script)),
                    mock.patch("core.engineering.get_safety_gate", return_value=gate),
                    mock.patch.object(self_eng_mod, "get_safety_gate", return_value=gate),
                    mock.patch("core.selfdev._repo_python", return_value=Path(sys.executable)),
                    mock.patch("core.brain.genai.Client") as mock_client_cls,
                ):
                    fake_client = SimpleNamespace(
                        chats=SimpleNamespace(create=lambda *, model, config, history=None: _EndToEndChat(config))
                    )
                    mock_client_cls.return_value = fake_client
                    mem = MemoryStore()
                    brain = UltronBrain(memory=mem)
                    brain._client = fake_client
                    reply = brain.ask("Calculate CAGR from 100 to 161.051 over 5 years")
                    self.assertIn("10.0%", reply)

                    ledger = DevelopmentLedgerStore(memory=mem)
                    run = ledger.get_run(captured_change_id["rid"])
                    self.assertEqual(run["integration_state"], "activated")
                    states = [entry["state"] for entry in run.get("state_history") or []]
                    for required_state in ("validated", "awaiting_approval", "approved", "integrated", "activated"):
                        self.assertIn(required_state, states)
                    self.assertEqual(run["final_execution_result"]["verified"], True)
                    self.assertIn("CAGR=10.0%", run["final_execution_result"]["output"])

                    # Reuse check: analyze_engineering_request now finds the active capability & run history
                    analysis = analyze_engineering_request("Calculate CAGR from 100 to 161.051 over 5 years", memory=mem)
                    self.assertEqual(analysis["strategy"], "reuse_existing")
                    self.assertTrue(analysis["development_history"]["reusable_runs"])
            finally:
                for rt_name in ("engineer_capability", "promote_self_change", "record_task_completion"):
                    unregister_runtime_tool(rt_name)
                if brain is not None:
                    unregister_activation_hook(brain._on_capabilities_promoted)
                if mem is not None:
                    mem.close()

    def test_objective9_standalone_packaged_readonly_refuses_integration_cleanly(self) -> None:
        """Objective 9: packaged read-only mode refuses mutation safely and explains cleanly."""
        with _DisposableRepoHarness():
            with (
                mock.patch.dict(os.environ, {"ULTRON_NO_SOURCE_CHECKOUT": "1", "ULTRON_REPO_DIR": ""}),
                mock.patch.object(sys, "frozen", True, create=True),
            ):
                compat = check_candidate_compatibility("deadbeef1234")
                self.assertFalse(compat["compatible"])
                self.assertEqual(compat["integration_state"], "integration_unavailable")

                prom = integrate_and_activate_candidate("deadbeef1234")
                self.assertEqual(prom["status"], "unavailable")
                self.assertEqual(prom["integration_state"], "integration_unavailable")
                self.assertEqual(prom["reason"], "packaged_readonly")
                self.assertIn("read-only", prom["message"].lower())


if __name__ == "__main__":
    unittest.main()
