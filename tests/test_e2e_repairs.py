"""End-to-end verification tests reproducing the diagnosed Ultron runtime failures."""

from __future__ import annotations

import ast
import importlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core.brain import UltronBrain, discover_tools, prefer_editable_source_checkout
from core.capabilities import CapabilityRegistry, unregister_activation_hook
from core.memory import MemoryStore
from core.paths import get_source_repo_dir
from core.selfdev import SelfDevelopmentStore
import tools.code_runner as code_runner_mod
import tools.self_engineer as self_engineer_mod
import tools.web_research as web_research_mod


class FakeApprovedGate:
    """Permissive test gate mirroring explicit user approvals inside task scope."""

    def __init__(self, approved: bool = True) -> None:
        self.approved = approved
        self.actions: list[str] = []

    def confirm(self, action: str, description: str, details: str = "", **kwargs: object) -> bool:
        self.actions.append(action)
        return self.approved


class E2EDesktopAndVoiceTests(unittest.TestCase):
    def test_voice_listener_suppresses_post_tts_tail_and_near_duplicates(self) -> None:
        from voice.listener import VoiceListener

        dispatched: list[str] = []
        listener = VoiceListener(on_command=dispatched.append, always_listen=True)
        listener._dispatch("Open Notepad and write hello")
        listener._dispatch("Open Notepad and write hello!")  # exact/norm duplicate within 4s
        listener._dispatch("Open Notepad and write hellos")  # near-duplicate >= 0.86 within 4s
        listener._last_speaking_ended_at = time.monotonic()
        listener._dispatch("Okay.")  # short post-TTS tail ghost within 0.5s
        self.assertEqual(dispatched, ["Open Notepad and write hello"])

    def test_live_notepad_launch_focus_and_clean_tab_keyboard_entry(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows desktop GUI test")
        import psutil
        from tools.app_control import _verify_foreground_window, launch_app_or_url
        from tools.system_ops import keyboard_action

        before_pids = {
            p.info["pid"]
            for p in psutil.process_iter(["pid", "name"])
            if "notepad" in (p.info.get("name") or "").lower()
        }
        try:
            launch_msg = launch_app_or_url("notepad")
            self.assertIn("Launched", launch_msg)

            # Rapid duplicate voice command within 2.5s must focus existing instance, not spawn another.
            dup_msg = launch_app_or_url("notepad")
            self.assertIn("Focused already-launched", dup_msg)

            # Verify keyboard input checks focus & opens a clean Untitled tab when prior tabs existed.
            type_msg = keyboard_action(
                text="Ultron E2E Focus OK",
                target_window="notepad",
                new_document=True,
            )
            self.assertIn("Typed 19 characters", type_msg)
            self.assertIn("Notepad", type_msg)
            fg_ok, _hwnd, fg_title = _verify_foreground_window(query_terms=["notepad"])
            self.assertTrue(fg_ok, f"Expected Notepad foreground focus, got {fg_title!r}")
        finally:
            # Close Notepad tab without saving dirty Untitled text and terminate only test-spawned PIDs.
            import gc
            try:
                import pyautogui

                pyautogui.hotkey("ctrl", "w")
                time.sleep(0.15)
                pyautogui.press("right")
                pyautogui.press("enter")
            except Exception:
                pass
            for p in psutil.process_iter(["pid", "name"]):
                if "notepad" in (p.info.get("name") or "").lower() and p.info["pid"] not in before_pids:
                    try:
                        p.terminate()
                        p.wait(timeout=3)
                    except Exception:
                        pass
            gc.collect()


class E2EWebResearchTests(unittest.TestCase):
    def test_web_research_handles_http_202_challenge_and_falls_back(self) -> None:
        class _FakeResp:
            def __init__(self, status: int, body: bytes, url: str, ctype: str = "text/html") -> None:
                self.status = status
                self._body = body
                self._url = url
                self.headers = SimpleNamespace(get_content_type=lambda: ctype)

            def geturl(self) -> str:
                return self._url

            def read(self, n: int = -1) -> bytes:
                return self._body[:n] if n >= 0 else self._body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def _fake_urlopen(req, timeout=8):
            url = req.full_url
            if "duckduckgo.com" in url:
                return _FakeResp(202, b"<html><div class='anomaly-modal'>Bot check</div></html>", url)
            if "wikipedia.org" in url:
                payload = {
                    "query": {
                        "search": [
                            {"title": "Python (programming language)", "snippet": "Python <span>3.15.3</span> released."}
                        ]
                    }
                }
                return _FakeResp(200, json.dumps(payload).encode("utf-8"), url, ctype="application/json")
            return _FakeResp(200, b'{"items":[]}', url, ctype="application/json")

        with mock.patch("tools.web_research.urlopen", side_effect=_fake_urlopen), mock.patch("tools.web_research.time.sleep"):
            results = web_research_mod.web_research("latest Python release", max_results=3, timeout_seconds=5)

        self.assertTrue(results)
        self.assertNotIn("error", results[0])
        self.assertIn("wikipedia.org", results[0]["url"])

        # When all providers fail, explicit HTTP 202 challenge error must be surfaced.
        with (
            mock.patch("tools.web_research.urlopen", side_effect=lambda req, timeout=8: _FakeResp(202, b"<html>challenge</html>", req.full_url)),
            mock.patch("tools.web_research.time.sleep"),
        ):
            err_results = web_research_mod.web_research("latest Python release", max_results=3, timeout_seconds=5)
        self.assertEqual(len(err_results), 1)
        self.assertIn("HTTP 202", err_results[0]["error"])

    def test_fetch_webpage_blocks_ssrf_and_reads_live_official_python_org(self) -> None:
        blocked = web_research_mod.fetch_webpage("http://127.0.0.1:8080/secret")
        self.assertIn("error", blocked)

        live = web_research_mod.fetch_webpage("https://www.python.org/downloads/latest/", max_chars=4000, timeout_seconds=10)
        if live.get("error"):
            self.skipTest(f"External python.org unreachable in this environment: {live['error']}")
        self.assertEqual(live["status"], 200)
        self.assertIn("python.org", live["url"])
        self.assertIn("Python", live["content"])
        self.assertRegex(live["content"], r"3\.\d+\.\d+")


class E2EFrozenRunnerAndPrecedenceTests(unittest.TestCase):
    def test_frozen_code_runner_uses_venv_python_not_ultron_exe(self) -> None:
        repo = get_source_repo_dir()
        self.assertIsNotNone(repo)
        fake_exe = str(repo / "dist_new" / "Ultron" / "Ultron.exe")
        with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(sys, "executable", fake_exe):
            py_exe, resolved_repo = code_runner_mod._resolve_python_executable()
            self.assertIsNotNone(py_exe)
            self.assertNotIn("ultron.exe", py_exe.lower())
            self.assertEqual(resolved_repo, repo.resolve())

            with mock.patch("tools.code_runner.get_safety_gate", return_value=FakeApprovedGate(True)):
                res = code_runner_mod.run_python_script("import sys; print('PY_OK:' + sys.executable)")
            self.assertEqual(res["exit_code"], 0, res)
            self.assertIn("PY_OK:", res["stdout"])
            self.assertNotIn("Ultron.exe", res["stdout"])

    def test_editable_source_overrides_cached_internal_modules_in_frozen_mode(self) -> None:
        repo = get_source_repo_dir()
        self.assertIsNotNone(repo)
        fake_internal_file = str((repo / "dist_new" / "Ultron" / "_internal" / "tools" / "system_ops.py").resolve())
        stale_mod = SimpleNamespace(__file__=fake_internal_file, __name__="tools.system_ops")
        original = sys.modules.get("tools.system_ops")
        tools_pkg = importlib.import_module("tools")
        try:
            sys.modules["tools.system_ops"] = stale_mod  # type: ignore[assignment]
            prefer_editable_source_checkout()
            self.assertNotIn("tools.system_ops", sys.modules)
            loaded = discover_tools("tools", force_source_reload=True)
            sys_fn = next(fn for fn in loaded if fn.__name__ == "get_system_stats")
            self.assertEqual(
                Path(sys_fn.__code__.co_filename).resolve(),
                (repo / "tools" / "system_ops.py").resolve(),
            )
            self.assertIn("fetch_webpage", {fn.__name__ for fn in loaded})
        finally:
            if original is not None:
                sys.modules["tools.system_ops"] = original
                setattr(tools_pkg, "system_ops", original)


class E2ESelfDevIterativeAndImmediateActivationTests(unittest.TestCase):
    def _init_temp_repo(self, root: Path) -> Path:
        root.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-b", "main"], cwd=root, capture_output=True, check=True)
        for folder in ("core", "tools", "voice", "tests"):
            (root / folder).mkdir()
            (root / folder / "__init__.py").write_text('"""pkg"""\n', encoding="utf-8")
        (root / "core" / "__init__.py").write_text('"""core"""\n', encoding="utf-8")
        (root / "tools" / "helper.py").write_text(
            '"""Existing helper."""\n\n\ndef ping_value(x: int) -> int:\n    """Return x plus one."""\n    return x + 1\n',
            encoding="utf-8",
        )
        (root / "main.py").write_text('"""entry"""\n', encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=root, capture_output=True, check=True)
        subprocess.run(
            ["git", "-c", "user.name=T", "-c", "user.email=t@e.invalid", "commit", "-m", "baseline"],
            cwd=root,
            capture_output=True,
            check=True,
        )
        return root

    def test_selfdev_allows_optional_import_try_block_and_repairs_broken_module_iteratively(self) -> None:
        # 1) Verify safe top-level optional-import pattern passes static validation.
        opt_ast = ast.parse(
            "try:\n    import json as _j\nexcept ImportError:\n    _j = None\n\ndef ok(x: int) -> int:\n    return x\n"
        )
        self.assertEqual(SelfDevelopmentStore._validate_new_tool_imports(opt_ast), [])

        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            repo = self._init_temp_repo(temp / "repo")
            gate = FakeApprovedGate(True)

            class _IterativeMockProvider:
                name = "mock-iterative"

                def __init__(self) -> None:
                    self.calls = 0

                def run_coding_session(self, system_prompt: str, user_prompt: str, tools: list, max_remote_calls: int = 24) -> str:
                    tmap = {fn.__name__: fn for fn in tools}
                    self.calls += 1
                    # First attempt writes an intentional bug in tools/triple_utils.py, tests it, sees AssertionError, and fixes it.
                    assert tmap["wt_list_files"]()
                    assert "ping_value" in "\n".join(tmap["wt_search_code"]("ping_value"))
                    assert "def ping_value" in tmap["wt_read_file"]("tools/helper.py")

                    # Edit existing non-protected file too!
                    edit_res = tmap["wt_edit_file"]("tools/helper.py", "return x + 1", "return x + 2")
                    assert "Staged isolated change" in edit_res, edit_res

                    tmap["wt_write_module"](
                        "tools/triple_utils.py",
                        'from __future__ import annotations\n\n\ndef triple_number(n: int) -> int:\n    """Return n multiplied by three."""\n    return n * 2\n',
                    )
                    tmap["wt_write_module"](
                        "tests/test_triple_utils.py",
                        "import unittest\nfrom tools.triple_utils import triple_number\nfrom tools.helper import ping_value\n\n"
                        "class TestTriple(unittest.TestCase):\n"
                        "    def test_triple_and_ping(self) -> None:\n"
                        "        self.assertEqual(triple_number(7), 21)\n"
                        "        self.assertEqual(ping_value(3), 5)\n",
                    )
                    failed_run = tmap["wt_validate_and_test"]("tests/test_triple_utils.py")
                    assert failed_run["tests"]["status"] == "failed", failed_run
                    assert "14 != 21" in failed_run["tests"]["output"]

                    # Iterative repair based on test failure output:
                    tmap["wt_edit_file"]("tools/triple_utils.py", "return n * 2", "return n * 3")
                    fixed_run = tmap["wt_validate_and_test"]("tests/test_triple_utils.py")
                    assert fixed_run["tests"]["status"] == "passed", fixed_run
                    return "Fixed tools/triple_utils.py and updated tools/helper.py."

            data_dir = temp / "appdata"
            orig_sys_path = list(sys.path)
            saved_tool_mods = {k: v for k, v in sys.modules.items() if k == "tools" or k.startswith("tools.")}
            try:
                with (
                    mock.patch.dict(os.environ, {"ULTRON_REPO_DIR": str(repo), "ULTRON_DATA_DIR": str(data_dir)}),
                    mock.patch.object(self_engineer_mod, "get_coding_provider", return_value=_IterativeMockProvider()),
                    mock.patch.object(self_engineer_mod, "get_safety_gate", return_value=gate),
                    mock.patch("core.selfdev._repo_python", return_value=Path(sys.executable)),
                ):
                    res = self_engineer_mod._self_modify_feature_impl("Add triple_number tool and update helper ping_value.")
                    self.assertIn("Validated self-development candidate", res)
                    self.assertIn("tools/triple_utils.py", res)
                    self.assertIn("tools/helper.py", res)

                    # Before promotion, live repo still untouched.
                    self.assertFalse((repo / "tools" / "triple_utils.py").exists())
                    prom = self_engineer_mod.promote_self_change("")
                    self.assertEqual(prom["status"], "promoted")
                    self.assertTrue((repo / "tools" / "triple_utils.py").is_file())
                    self.assertIn("return x + 2", (repo / "tools" / "helper.py").read_text(encoding="utf-8"))

                    # Immediate CapabilityRegistry sync inside promote_self_change
                    reg = CapabilityRegistry()
                    try:
                        rec = reg.get("tools.triple_utils.triple_number")
                    finally:
                        reg.close()
                    self.assertIsNotNone(rec)
                    self.assertEqual(rec["status"], "active")
            finally:
                for k in list(sys.modules):
                    if k == "tools" or k.startswith("tools."):
                        sys.modules.pop(k, None)
                sys.modules.update(saved_tool_mods)
                sys.path[:] = orig_sys_path
                prefer_editable_source_checkout()

    def test_immediate_same_turn_capability_activation_and_restart_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            repo = self._init_temp_repo(temp / "repo")
            data_dir = temp / "appdata"
            tools_pkg = importlib.import_module("tools")
            original_pkg_paths = list(tools_pkg.__path__)

            # Build a fake Gemini Chat that (1) promotes tools/cube_utils.py on step 1, then
            # (2) verifies the SAME brain.ask() turn receives cube_number in config.tools and calls it in step 2!
            observed_tool_sets: list[set[str]] = []

            class _FakeChat:
                def __init__(self, initial_config: object) -> None:
                    self._config = initial_config
                    self._step = 0

                def send_message(self, message, config=None):
                    cfg = config or self._config
                    names = {fn.__name__ for fn in (getattr(cfg, "tools", None) or [])}
                    observed_tool_sets.append(names)
                    self._step += 1
                    if self._step == 1:
                        # Ask brain to call our staged promote action inside the active turn
                        return SimpleNamespace(
                            text="",
                            function_calls=[SimpleNamespace(name="install_cube_and_promote", args={}, id="call-1")],
                        )
                    if self._step == 2:
                        # Immediately invoke newly activated tool inside the SAME user turn!
                        self.assert_msg = "cube_number must already be registered in config.tools mid-turn!"
                        assert "cube_number" in names, f"cube_number missing from mid-turn tools: {sorted(names)}"
                        return SimpleNamespace(
                            text="",
                            function_calls=[SimpleNamespace(name="cube_number", args={"n": 4}, id="call-2")],
                        )
                    return SimpleNamespace(text="Cube of 4 is 64 (verified immediately).", function_calls=[])

            orig_sys_path = list(sys.path)
            saved_tool_mods = {k: v for k, v in sys.modules.items() if k == "tools" or k.startswith("tools.")}
            mem = None
            mem2 = None
            brain = None
            brain2 = None
            try:
                with mock.patch.dict(
                    os.environ,
                    {"ULTRON_REPO_DIR": str(repo), "ULTRON_DATA_DIR": str(data_dir), "GEMINI_API_KEY": "test-key"},
                ):
                    with mock.patch("core.brain.genai.Client") as mock_client_cls:
                        mem = MemoryStore()
                        brain = UltronBrain(memory=mem)

                        def install_cube_and_promote() -> dict[str, object]:
                            """Write and activate a new cube_number tool mid-turn."""
                            cube_path = repo / "tools" / "cube_utils.py"
                            cube_path.write_text(
                                'from __future__ import annotations\n\n\n'
                                'def cube_number(n: int) -> int:\n'
                                '    """Return n cubed."""\n'
                                '    return n * n * n\n',
                                encoding="utf-8",
                            )
                            from core.capabilities import activate_promoted_capabilities

                            return activate_promoted_capabilities(memory=mem)

                        # Attach the bootstrap helper tool and verify cube_number does NOT exist yet.
                        brain.tools.append(install_cube_and_promote)
                        self.assertNotIn("cube_number", {fn.__name__ for fn in brain.tools})

                        fake_chat_holder: list[_FakeChat] = []

                        def _make_chat(*, model, config, history=None):
                            chat = _FakeChat(config)
                            fake_chat_holder.append(chat)
                            return chat

                        fake_client = SimpleNamespace(chats=SimpleNamespace(create=_make_chat))
                        mock_client_cls.return_value = fake_client
                        brain._client = fake_client

                        reply = brain.ask("Learn how to cube numbers and tell me the cube of 4")
                        self.assertIn("64", reply)
                        self.assertEqual(len(observed_tool_sets), 3)
                        self.assertNotIn("cube_number", observed_tool_sets[0])
                        self.assertIn("cube_number", observed_tool_sets[1])  # Same turn!

                        # Simulate full restart: brand-new MemoryStore + UltronBrain from same repo & appdata
                        mem2 = MemoryStore()
                        brain2 = UltronBrain(memory=mem2)
                        self.assertIn("cube_number", {fn.__name__ for fn in brain2.tools})
                        reg2 = CapabilityRegistry(memory=mem2)
                        try:
                            persisted = reg2.get("tools.cube_utils.cube_number")
                            self.assertIsNotNone(persisted)
                            self.assertEqual(persisted["status"], "active")
                        finally:
                            reg2.close()
            finally:
                if brain is not None:
                    unregister_activation_hook(brain._on_capabilities_promoted)
                if brain2 is not None:
                    unregister_activation_hook(brain2._on_capabilities_promoted)
                if mem is not None:
                    mem.close()
                if mem2 is not None:
                    mem2.close()
                sys.path[:] = orig_sys_path
                for k in list(sys.modules):
                    if k == "tools" or k.startswith("tools."):
                        sys.modules.pop(k, None)
                sys.modules.update(saved_tool_mods)
                tools_pkg.__path__[:] = original_pkg_paths
                prefer_editable_source_checkout()


if __name__ == "__main__":
    unittest.main()
