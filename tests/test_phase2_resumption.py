"""Tests for Phase 2 Closure: safe per-turn orchestration resumption across model fallbacks."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import core.brain as brain_mod  # noqa: E402
from core.brain import MAX_ORCHESTRATION_STEPS, UltronBrain  # noqa: E402
from core.execution_ledger import TurnExecutionLedger  # noqa: E402
from core.memory import MemoryStore  # noqa: E402


class _FakeCall:
    def __init__(self, name: str, args: dict | None = None, call_id: str | None = None) -> None:
        self.name = name
        self.args = dict(args or {})
        self.id = call_id or f"call_{name}"


class _FakeResponse:
    def __init__(self, *, function_calls: list | None = None, text: str = "") -> None:
        self.function_calls = function_calls or []
        self.text = text


class _ScriptedChat:
    """One fake Gemini chat instance whose scripted responses can return tool calls, text, or raise."""

    def __init__(self, model: str, script: list, sent_log: list[tuple[str, object]]) -> None:
        self.model = model
        self._script = script
        self._sent_log = sent_log
        self._idx = 0

    def send_message(self, payload, config=None):
        self._sent_log.append((self.model, payload))
        if self._idx >= len(self._script):
            raise AssertionError(f"Script exhausted for model {self.model} at step {self._idx}")
        action = self._script[self._idx]
        self._idx += 1
        if callable(action):
            action = action(self.model, payload)
        if isinstance(action, BaseException):
            raise action
        return action


class _ScriptedClient:
    """Fake google-genai client tracking chat creation and per-model scripts."""

    def __init__(self, scripts_by_model: dict[str, list]) -> None:
        self.scripts_by_model = scripts_by_model
        self.model_creation_counts: dict[str, int] = {}
        self.sent_log: list[tuple[str, object]] = []
        self.chats = self

    def create(self, *, model: str, config=None, history=None):
        count = self.model_creation_counts.get(model, 0)
        self.model_creation_counts[model] = count + 1
        model_script_or_runs = self.scripts_by_model.get(model)
        if model_script_or_runs is None:
            raise AssertionError(f"Unexpected model requested: {model}")
        if (
            model_script_or_runs
            and isinstance(model_script_or_runs[0], list)
        ):
            idx = min(count, len(model_script_or_runs) - 1)
            script = model_script_or_runs[idx]
        else:
            script = model_script_or_runs
        return _ScriptedChat(model, script, self.sent_log)


def _make_test_brain(tmp_dir: Path, tools: list, client: _ScriptedClient) -> UltronBrain:
    mem = MemoryStore(tmp_dir / "test_ultron.db")
    brain = object.__new__(UltronBrain)
    brain.memory = mem
    brain.session_id = "test_session"
    brain.model_name = "primary-model"
    brain.tools = list(tools)
    brain._client = client
    brain._chat = object()
    brain._chat_config = object()
    brain._chat_config_deep = object()
    brain._no_tools_config = object()
    brain._cooldown_until = 0.0
    brain._failure_streak = 0
    brain._last_request_at = 0.0
    brain._last_user_text = ""
    brain._last_reply = ""
    brain._last_user_at = 0.0
    brain._request_times = deque()
    brain._request_lock = __import__("threading").RLock()
    brain._tool_source_state = ()
    brain._runtime_tool_names = set()
    brain._capability_records = []
    brain._arch_store = None
    brain._preserve_active_chat = False
    brain.last_execution_trace = []
    return brain


def _patch_brain_env(client: _ScriptedClient):
    """Context manager stack patching network/API settings while running real UltronBrain orchestration."""
    return (
        patch.object(brain_mod, "FALLBACK_MODELS", ("fallback-model", "backup-model")),
        patch.object(brain_mod, "MIN_REQUEST_INTERVAL", 0.0),
        patch.object(brain_mod, "get_api_key", return_value="test-key"),
        patch.object(brain_mod, "load_settings", return_value={}),
        patch.object(brain_mod, "save_settings", return_value=None),
        patch.object(brain_mod.time, "sleep", return_value=None),
        patch.object(brain_mod.genai, "Client", return_value=client),
        patch.object(UltronBrain, "_refresh_tool_registry_if_changed", return_value=False),
    )


class Phase2ResumptionTests(unittest.TestCase):
    def test_provider_failure_after_read_does_not_reexecute_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            target = tmp_path / "notes.txt"
            target.write_text("alpha-beta-gamma", encoding="utf-8")

            read_calls: list[str] = []

            def read_text_file(file_path: str) -> str:
                """Read text file content."""
                read_calls.append(file_path)
                return Path(file_path).read_text(encoding="utf-8")

            client = _ScriptedClient(
                {
                    "primary-model": [
                        _FakeResponse(function_calls=[_FakeCall("read_text_file", {"file_path": str(target)})]),
                        RuntimeError("503 UNAVAILABLE: transient upstream overload"),
                    ],
                    "fallback-model": [
                        # Deliberately attempt the exact same read again to verify ledger reuse blocks re-execution
                        _FakeResponse(function_calls=[_FakeCall("read_text_file", {"file_path": str(target)})]),
                        _FakeResponse(text="File contains alpha-beta-gamma."),
                    ],
                }
            )
            brain = _make_test_brain(tmp_path, [read_text_file], client)
            patches = _patch_brain_env(client)
            try:
                with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7]:
                    reply = brain.ask("Read notes.txt and tell me what is inside.")

                self.assertIn("alpha-beta-gamma", reply)
                self.assertEqual(len(read_calls), 1, "read_text_file executed more than once across fallback")
                reused = [e for e in brain.last_execution_trace if e["context"].get("reused_from_ledger")]
                self.assertEqual(len(reused), 1)
                self.assertEqual(reused[0]["output"], "alpha-beta-gamma")
            finally:
                brain.memory.close()

    def test_provider_failure_after_file_write_prevents_double_write_and_protects_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out_file = tmp_path / "report.txt"
            write_calls: list[tuple[str, str]] = []

            def write_text_file(file_path: str, content: str, append: bool = False) -> str:
                """Write or append text content."""
                write_calls.append((file_path, content))
                mode = "a" if append else "w"
                with open(file_path, mode, encoding="utf-8") as fh:
                    fh.write(content)
                return f"Wrote {len(content)} chars to {file_path}"

            client = _ScriptedClient(
                {
                    "primary-model": [
                        _FakeResponse(
                            function_calls=[
                                _FakeCall(
                                    "write_text_file",
                                    {"file_path": str(out_file), "content": "FINAL_REPORT_V1", "append": False},
                                )
                            ]
                        ),
                        RuntimeError("503 UNAVAILABLE: transient upstream drop after write"),
                    ],
                    "fallback-model": [
                        # Fallback tries both exact repeat and slightly modified write targeting the same path
                        _FakeResponse(
                            function_calls=[
                                _FakeCall(
                                    "write_text_file",
                                    {"file_path": str(out_file), "content": "DUPLICATE_OVERWRITE", "append": False},
                                )
                            ]
                        ),
                        _FakeResponse(text="Saved report.txt once without overwriting."),
                    ],
                }
            )
            brain = _make_test_brain(tmp_path, [write_text_file], client)
            patches = _patch_brain_env(client)
            try:
                with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7]:
                    reply = brain.ask("Create report.txt cleanly.")

                self.assertIn("report.txt", reply)
                self.assertEqual(len(write_calls), 1, "write_text_file executed twice after provider failure!")
                self.assertEqual(out_file.read_text(encoding="utf-8"), "FINAL_REPORT_V1")
                reused = [e for e in brain.last_execution_trace if e["context"].get("idempotency_protected")]
                self.assertTrue(reused)
            finally:
                brain.memory.close()

    def test_provider_504_after_research_reuses_result_and_passes_ledger_to_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            research_calls: list[str] = []

            def research_technology(topic: str, official_url: str = "") -> dict:
                """Research a technical topic and return verified findings."""
                research_calls.append(topic)
                return {
                    "status": "ok",
                    "topic": topic,
                    "summary": "OAuth2 device flow uses polling endpoint /device/token.",
                    "sources": ["https://example.org/docs/device-flow"],
                }

            captured_fallback_prompt: list[str] = []

            def inspect_fallback_prompt(model: str, payload):
                if isinstance(payload, str):
                    captured_fallback_prompt.append(payload)
                return _FakeResponse(
                    function_calls=[_FakeCall("research_technology", {"topic": "GitHub Device Flow"})]
                )

            client = _ScriptedClient(
                {
                    "primary-model": [
                        _FakeResponse(
                            function_calls=[_FakeCall("research_technology", {"topic": "GitHub Device Flow"})]
                        ),
                        RuntimeError("504 DEADLINE_EXCEEDED: upstream timeout"),
                    ],
                    "fallback-model": [
                        inspect_fallback_prompt,
                        _FakeResponse(text="Using /device/token from the reused research output."),
                    ],
                }
            )
            brain = _make_test_brain(tmp_path, [research_technology], client)
            patches = _patch_brain_env(client)
            try:
                with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7]:
                    reply = brain.ask("Research GitHub Device Flow.")

                self.assertIn("/device/token", reply)
                self.assertEqual(len(research_calls), 1, "research_technology should execute only once")
                self.assertEqual(len(captured_fallback_prompt), 1)
                resume_text = captured_fallback_prompt[0]
                self.assertIn("[EXECUTION LEDGER", resume_text)
                self.assertIn("research_technology", resume_text)
                self.assertIn("/device/token", resume_text)
            finally:
                brain.memory.close()

    def test_genuinely_failed_tool_can_be_retried_or_adapted_on_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            attempts: list[dict] = []

            def fetch_config(env_name: str, fallback: bool = False) -> dict:
                """Fetch configuration with optional fallback."""
                attempts.append({"env_name": env_name, "fallback": fallback})
                if len(attempts) == 1:
                    raise TimeoutError("simulated transient network error")
                return {"status": "ok", "env": env_name, "value": 42}

            def check_fallback_sees_error(model: str, payload):
                self.assertIsInstance(payload, str)
                self.assertIn("status=error", payload)
                self.assertIn("TimeoutError", payload)
                # Retry the failed call on fallback pass and succeed
                return _FakeResponse(
                    function_calls=[_FakeCall("fetch_config", {"env_name": "prod", "fallback": False})]
                )

            client = _ScriptedClient(
                {
                    "primary-model": [
                        _FakeResponse(
                            function_calls=[_FakeCall("fetch_config", {"env_name": "prod", "fallback": False})]
                        ),
                        RuntimeError("503 UNAVAILABLE after failed tool"),
                    ],
                    "fallback-model": [
                        check_fallback_sees_error,
                        _FakeResponse(text="Recovered value=42 on fallback."),
                    ],
                }
            )
            brain = _make_test_brain(tmp_path, [fetch_config], client)
            patches = _patch_brain_env(client)
            try:
                with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7]:
                    reply = brain.ask("Fetch prod config.")

                self.assertIn("42", reply)
                self.assertEqual(len(attempts), 2)
                statuses = [e["status"] for e in brain.last_execution_trace]
                self.assertEqual(statuses, ["error", "success"])
            finally:
                brain.memory.close()

    def test_interrupted_or_uncertain_operation_is_not_blindly_repeated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            side_effect_count = {"count": 0}
            inspect_count = {"count": 0}

            def deploy_action(target: str) -> str:
                """Perform a sensitive deployment step."""
                side_effect_count["count"] += 1
                return f"deployed:{target}"

            def verify_target(target: str) -> str:
                """Inspect current target state."""
                inspect_count["count"] += 1
                return f"verified:{target}"

            ledger = TurnExecutionLedger(max_steps=24)
            brain = _make_test_brain(tmp_path, [deploy_action, verify_target], _ScriptedClient({"primary-model": []}))
            try:
                # Simulate Pass 1 where deploy_action started and stayed in_flight when an abnormal interruption happened
                entry = ledger.begin_call(
                    step=1,
                    tool="deploy_action",
                    module="test",
                    args={"target": "service-a"},
                )
                self.assertEqual(entry.status, "in_flight")

                # Fallback transition marks unfinished in-flight work as 'uncertain'
                ledger.begin_fallback_pass()
                resume_prompt = ledger.build_resume_prompt("Deploy service-a")
                self.assertIn("status=uncertain", resume_prompt)

                # Fallback pass tries to blindly repeat deploy_action -> blocked cleanly without execution!
                blocked_env = brain._execute_tool_call(
                    {"deploy_action": deploy_action, "verify_target": verify_target},
                    "deploy_action",
                    {"target": "service-a"},
                    {},
                    2,
                    ledger=ledger,
                )
                self.assertEqual(blocked_env["status"], "blocked")
                self.assertTrue(blocked_env["context"].get("uncertain_blocked"))
                self.assertEqual(side_effect_count["count"], 0)

                # Verification tool runs cleanly because it is distinct and read/inspect
                verify_env = brain._execute_tool_call(
                    {"deploy_action": deploy_action, "verify_target": verify_target},
                    "verify_target",
                    {"target": "service-a"},
                    {},
                    2,
                    ledger=ledger,
                )
                self.assertEqual(verify_env["status"], "success")
                self.assertEqual(inspect_count["count"], 1)

                # Also verify real _execute_tool_call catches BaseException (e.g. KeyboardInterrupt) -> status=uncertain
                def interrupting_tool() -> str:
                    raise KeyboardInterrupt("aborted mid-execution")

                with self.assertRaises(KeyboardInterrupt):
                    brain._execute_tool_call(
                        {"interrupting_tool": interrupting_tool},
                        "interrupting_tool",
                        {},
                        {},
                        3,
                        ledger=ledger,
                    )
                self.assertEqual(ledger.entries[-1].status, "uncertain")
                self.assertTrue(ledger.entries[-1].context.get("interrupted"))
            finally:
                brain.memory.close()

    def test_independent_new_turns_do_not_leak_previous_turn_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            target = tmp_path / "counter.txt"
            target.write_text("turn-content", encoding="utf-8")
            read_calls: list[str] = []

            def read_text_file(file_path: str) -> str:
                """Read text file content."""
                read_calls.append(file_path)
                return Path(file_path).read_text(encoding="utf-8")

            client = _ScriptedClient(
                {
                    "primary-model": [
                        # Turn 1 script (fails to fallback)
                        [
                            _FakeResponse(function_calls=[_FakeCall("read_text_file", {"file_path": str(target)})]),
                            RuntimeError("503 UNAVAILABLE turn 1"),
                        ],
                        # Turn 2 script (runs after fallback changed model_name; explicitly reset model below too)
                        [
                            _FakeResponse(function_calls=[_FakeCall("read_text_file", {"file_path": str(target)})]),
                            _FakeResponse(text="Turn 2 fresh read completed."),
                        ],
                    ],
                    "fallback-model": [
                        # Turn 1 fallback completes without repeating read
                        [_FakeResponse(text="Turn 1 fallback completed.")],
                        # Turn 2 script if model stayed fallback-model
                        [
                            _FakeResponse(function_calls=[_FakeCall("read_text_file", {"file_path": str(target)})]),
                            _FakeResponse(text="Turn 2 fresh read completed."),
                        ],
                    ],
                }
            )
            brain = _make_test_brain(tmp_path, [read_text_file], client)
            patches = _patch_brain_env(client)
            try:
                with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7]:
                    reply1 = brain.ask("First turn read counter.txt")
                    self.assertIn("Turn 1 fallback completed", reply1)
                    self.assertEqual(len(read_calls), 1)

                    # Turn 2: strictly new turn MUST execute read_text_file freshly and receive no Turn 1 ledger banner
                    reply2 = brain.ask("Second turn read counter.txt again")
                    self.assertIn("Turn 2 fresh read completed", reply2)
                    self.assertEqual(len(read_calls), 2, "Second independent turn incorrectly reused Turn 1 ledger")
                    last_prompts = [p for _, p in client.sent_log if isinstance(p, str)]
                    self.assertNotIn("[EXECUTION LEDGER", last_prompts[-1])
            finally:
                brain.memory.close()

    def test_cumulative_24_step_limit_preserved_across_fallback(self) -> None:
        ledger = TurnExecutionLedger(max_steps=MAX_ORCHESTRATION_STEPS)
        self.assertEqual(MAX_ORCHESTRATION_STEPS, 24)
        for _ in range(20):
            ledger.consume_round()
        self.assertEqual(ledger.remaining_rounds(), 4)
        ledger.begin_fallback_pass()
        # Only 4 steps remain on the fallback model — not a fresh 24-step budget
        self.assertEqual(ledger.remaining_rounds(), 4)
        for _ in range(4):
            ledger.consume_round()
        self.assertEqual(ledger.remaining_rounds(), 0)


if __name__ == "__main__":
    unittest.main()
