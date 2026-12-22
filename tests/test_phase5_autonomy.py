"""Automated Phase 5 tests for Unified Autonomous Intelligence, Orchestration & Resumption."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import autonomy
from core.architecture import ArchitectureKnowledgeStore
from core.brain import LAST_TOOL_LOAD_ERRORS, UltronBrain
from core.execution_ledger import TurnExecutionLedger
from core.memory import MemoryStore
from core.task_runs import TaskRunStore


class _DummyMemoryBrain:
    """Minimal brain stub with MemoryStore for unit orchestration tests."""

    def __init__(self, memory: MemoryStore, replies: list[tuple[str, list[dict] | Exception]]) -> None:
        self.memory = memory
        self._queue = list(replies)
        self.calls: list[dict] = []
        self.last_execution_trace: list[dict] = []

    def ask(
        self,
        user_text: str,
        *,
        ledger: TurnExecutionLedger | None = None,
        on_step_checkpoint=None,
    ) -> str:
        self.calls.append({"prompt": user_text, "prior_entries": len(ledger.entries) if ledger else 0})
        if not self._queue:
            return "Done."
        outcome, trace_or_exc = self._queue.pop(0)
        if isinstance(trace_or_exc, Exception):
            if ledger is not None:
                e = ledger.begin_call(step=1, tool="write_text_file", module="tools.file_ops", args={"path": "a.txt", "content": "x"})
                ledger.finalize_call(e, status="success", output="Wrote a.txt", error="", duration_ms=5)
                if on_step_checkpoint:
                    on_step_checkpoint(ledger)
            raise trace_or_exc
        if ledger is not None:
            for idx, item in enumerate(trace_or_exc, 1):
                decision, prior = ledger.preflight_lookup(item["tool"], item.get("args") or {})
                if decision == "reuse" and prior is not None:
                    ledger.record_synthetic(
                        step=idx,
                        tool=item["tool"],
                        module="tools.mock",
                        args=item.get("args") or {},
                        status="success",
                        output=prior.output,
                        error="",
                        extra_context={"reused_from_ledger": True},
                    )
                    continue
                entry = ledger.begin_call(step=idx, tool=item["tool"], module="tools.mock", args=item.get("args") or {})
                ledger.finalize_call(
                    entry,
                    status=item.get("status", "success"),
                    output=item.get("output"),
                    error=item.get("error", ""),
                    duration_ms=2,
                )
            if on_step_checkpoint:
                on_step_checkpoint(ledger)
            self.last_execution_trace = ledger.snapshot_trace()
        return outcome


class TestPhase5Autonomy(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_appdata = os.environ.get("ULTRON_DATA_DIR")
        os.environ["ULTRON_DATA_DIR"] = self._tmp.name
        self.memory = MemoryStore(Path(self._tmp.name) / "test_phase5.db")

    def tearDown(self) -> None:
        self.memory.close()
        if self._orig_appdata is None:
            os.environ.pop("ULTRON_DATA_DIR", None)
        else:
            os.environ["ULTRON_DATA_DIR"] = self._orig_appdata
        self._tmp.cleanup()

    def test_unified_decision_engine_discriminates_all_modes(self) -> None:
        # 1. Direct execution using existing healthy tool
        d1 = autonomy.evaluate_unified_request("get system stats for cpu and ram", memory=self.memory)
        self.assertEqual(d1["primary_mode"], "direct_execution")
        self.assertFalse(d1["requires_engineering"])

        # 2. Multi-tool workflow
        d2 = autonomy.evaluate_unified_request(
            "check system stats and list open windows, then write a summary file to desktop",
            memory=self.memory,
        )
        self.assertEqual(d2["primary_mode"], "multi_tool_execution")
        self.assertGreaterEqual(len(d2["subtasks"]), 2)

        # 3. Research unfamiliar library before executing
        d3 = autonomy.evaluate_unified_request(
            "research official documentation for python httpx async client",
            memory=self.memory,
        )
        self.assertEqual(d3["primary_mode"], "research_before_execution")
        self.assertTrue(d3["requires_research"])

        # 4. Reuse fresh verified learned knowledge without re-researching
        arch = ArchitectureKnowledgeStore(memory=self.memory)
        arch.save_technical_knowledge(
            "httpx",
            {
                "summary": "Modern sync/async HTTP client for Python.",
                "sources": ["https://www.python-httpx.org/"],
                "verification_status": "verified",
            },
        )
        d4 = autonomy.evaluate_unified_request(
            "research official documentation for python httpx async client",
            memory=self.memory,
        )
        self.assertEqual(d4["primary_mode"], "reuse_learned_knowledge")
        self.assertFalse(d4["requires_research"])
        self.assertTrue(d4["reused_knowledge_keys"])

        # 5. Create new capability when missing
        d5 = autonomy.evaluate_unified_request(
            "create a new capability to parse yaml frontmatter invoices",
            memory=self.memory,
        )
        self.assertEqual(d5["primary_mode"], "create_new_capability")
        self.assertTrue(d5["requires_engineering"])

        # 6. Multi-file engineering when multiple modules / integration affected
        d6 = autonomy.evaluate_unified_request(
            "create a new integration workflow across brain and research modules for prometheus metrics",
            memory=self.memory,
        )
        self.assertEqual(d6["primary_mode"], "multi_file_engineering")
        self.assertTrue(d6["requires_engineering"])

        # 7. Modify existing source
        d7 = autonomy.evaluate_unified_request(
            "update tools/web_research.py error formatting behavior",
            memory=self.memory,
        )
        self.assertEqual(d7["primary_mode"], "modify_existing_source")

        # 8. Repair broken capability prioritized over duplicate creation
        with patch.dict(LAST_TOOL_LOAD_ERRORS, {"tools.broken_csv": "SyntaxError: invalid syntax"}, clear=False):
            d8 = autonomy.evaluate_unified_request("fix broken_csv utility crash", memory=self.memory)
        self.assertEqual(d8["primary_mode"], "repair_existing_capability")
        self.assertIn("tools.broken_csv", d8["broken_modules"])

        # 9. Promote / integrate awaiting candidate
        from core.engineering import DevelopmentLedgerStore

        dev_store = DevelopmentLedgerStore(memory=self.memory)
        run = dev_store.create_run(request="create yaml frontmatter tool", strategy="create_new_capability")
        run["change_id"] = "chg-demo-1"
        run["status"] = "validated"
        run["integration_state"] = "awaiting_approval"
        dev_store.save_run(run)
        d9 = autonomy.evaluate_unified_request("promote and integrate yaml frontmatter candidate", memory=self.memory)
        self.assertEqual(d9["primary_mode"], "integrate_and_activate")
        self.assertIn("chg-demo-1", d9["awaiting_candidates"])

        # 10. Controlled restart resumption
        from core.engineering import create_pending_task

        create_pending_task(
            memory=self.memory,
            original_request="generate monthly yaml frontmatter digest",
            change_id="chg-demo-1",
            expected_capabilities=["parse_yaml_frontmatter"],
            reason="core restart required",
        )
        d10 = autonomy.evaluate_unified_request("generate monthly yaml frontmatter digest", memory=self.memory)
        self.assertEqual(d10["primary_mode"], "controlled_restart_resumption")

    def test_error_classification_categories(self) -> None:
        self.assertEqual(
            autonomy.classify_tool_error("fetch_data", {}, "ModuleNotFoundError: No module named 'pyyaml'")["category"],
            "missing_dependency",
        )
        self.assertEqual(
            autonomy.classify_tool_error("missing_tool", {}, "Tool 'missing_tool' is not registered")["category"],
            "missing_capability",
        )
        self.assertEqual(
            autonomy.classify_tool_error("brain", {}, "503 UNAVAILABLE from Gemini provider")["category"],
            "provider_failure",
        )
        self.assertEqual(
            autonomy.classify_tool_error("write_text_file", {"path": "x.txt"}, "FileNotFoundError: file not found")["category"],
            "invalid_arguments",
        )
        self.assertEqual(
            autonomy.classify_tool_error("calc_tax", {"file_path": "tools/calc_tax.py"}, "NameError: name 'foo' is not defined")["category"],
            "broken_implementation",
        )

    def test_ledger_snapshot_rehydration_and_task_resumption_no_duplicate_mutations(self) -> None:
        mut_calls: list[dict] = []

        def _write_once_tool(path: str, content: str) -> str:
            mut_calls.append({"path": path, "content": content})
            return f"Wrote {path}"

        ledger = TurnExecutionLedger(max_steps=10)
        e1 = ledger.begin_call(step=1, tool="write_text_file", module="tools.file_ops", args={"path": "out.txt", "content": "hi"})
        ledger.finalize_call(e1, status="success", output=_write_once_tool("out.txt", "hi"), error="", duration_ms=4)
        snap = ledger.export_state()

        rehydrated = TurnExecutionLedger.from_state(snap)
        decision, prior = rehydrated.preflight_lookup("write_text_file", {"path": "out.txt", "content": "different"})
        self.assertEqual(decision, "reuse")
        self.assertIsNotNone(prior)
        self.assertEqual(len(mut_calls), 1)

        # Interruption mid-orchestrator -> fresh TaskRunStore / Brain -> resume cleanly
        brain1 = _DummyMemoryBrain(
            self.memory,
            replies=[
                ("ok", TimeoutError("Simulated mid-task timeout")),
            ],
        )
        orch1 = autonomy.AutonomousOrchestrator(brain1, memory=self.memory)
        with patch.object(
            autonomy,
            "evaluate_unified_request",
            return_value={
                "request": "create note then verify",
                "primary_mode": "multi_tool_execution",
                "rationale": "Multi-step test",
                "subtasks": [
                    {"index": 1, "title": "Execute step 1", "kind": "execute", "depends_on": []},
                    {"index": 2, "title": "Record verified discovery", "kind": "record", "depends_on": [1]},
                ],
                "context_snapshot": {},
            },
        ):
            res1 = orch1.run_goal("create note then verify", allow_llm_planning=False)
        self.assertEqual(res1["status"], "interrupted")
        run_id = res1["run_id"]

        # Simulate restart by reloading TaskRunStore on the same SQLite DB & a brand-new brain instance
        brain2 = _DummyMemoryBrain(
            self.memory,
            replies=[
                (
                    "Verified completion of resumed multi-step task.",
                    [{"tool": "write_text_file", "args": {"path": "a.txt", "content": "x"}, "status": "success"}],
                ),
            ],
        )
        orch2 = autonomy.AutonomousOrchestrator(brain2, memory=self.memory)
        res2 = orch2.resume_task(run_id)
        self.assertEqual(res2["status"], "completed")
        self.assertEqual(brain2.calls[0]["prior_entries"], 1)
        reused = [e for e in brain2.last_execution_trace if e.get("context", {}).get("reused_from_ledger")]
        self.assertEqual(len(reused), 1)

    def test_outcome_verification_guard_and_knowledge_persistence(self) -> None:
        unverified = autonomy.record_verified_outcome(
            "failed goal",
            decision={"primary_mode": "direct_execution", "context_snapshot": {}},
            verified=False,
            output_summary="Should not be saved",
            memory=self.memory,
        )
        self.assertFalse(unverified["recorded"])

        verified = autonomy.record_verified_outcome(
            "check gpu free stats",
            decision={"primary_mode": "direct_execution", "context_snapshot": {}},
            verified=True,
            output_summary="Verified system telemetry via get_system_stats.",
            tools_used=["get_system_stats"],
            recoveries=[{"tool": "get_system_stats", "error": "transient", "strategy": "retried cleanly"}],
            memory=self.memory,
        )
        self.assertTrue(verified["recorded"])
        ctx = autonomy.gather_unified_knowledge_context("check gpu free stats", memory=self.memory)
        self.assertTrue(ctx["discoveries"])

    def test_budget_exhaustion_pauses_cleanly(self) -> None:
        brain = _DummyMemoryBrain(self.memory, replies=[])
        orch = autonomy.AutonomousOrchestrator(brain, memory=self.memory)
        res = orch.run_goal("check system stats", max_steps=0, allow_llm_planning=False)
        self.assertEqual(res["status"], "partial")
        self.assertEqual(res["reason"], "budget_or_timeout_exhausted")

    def test_safety_gate_approval_and_activation_resumption(self) -> None:
        class _BlockingGate:
            def __init__(self, allow: bool) -> None:
                self.allow = allow

            def task_scope(self):
                from contextlib import nullcontext

                return nullcontext()

        brain = _DummyMemoryBrain(
            self.memory,
            replies=[
                ("Executed newly activated capability cleanly.", [{"tool": "parse_demo", "args": {}, "status": "success"}]),
            ],
        )
        orch = autonomy.AutonomousOrchestrator(brain, memory=self.memory)

        with (
            patch.object(
                autonomy,
                "evaluate_unified_request",
                return_value={
                    "request": "create parse_demo capability",
                    "primary_mode": "create_new_capability",
                    "rationale": "Missing parse_demo",
                    "subtasks": [
                        {"index": 1, "title": "Engineer parse_demo", "kind": "engineer", "depends_on": []},
                        {"index": 2, "title": "Integrate parse_demo", "kind": "integrate", "depends_on": [1]},
                        {"index": 3, "title": "Execute goal", "kind": "execute", "depends_on": [2]},
                        {"index": 4, "title": "Record outcome", "kind": "record", "depends_on": [3]},
                    ],
                },
            ),
            patch.object(
                autonomy,
                "run_autonomous_engineering",
                return_value={"status": "validated", "run_id": "dev-1", "change_id": "chg-1"},
            ),
            patch.object(
                autonomy,
                "integrate_and_activate_candidate",
                side_effect=[
                    {"status": "denied", "reason": "Waiting for user click"},
                    {
                        "status": "promoted",
                        "integration_state": "activated",
                        "activated_capabilities": ["parse_demo"],
                    },
                ],
            ),
            patch.object(autonomy, "record_final_task_execution", return_value={"recorded": True}),
        ):
            r1 = orch.run_goal("create parse_demo capability", safety_gate=_BlockingGate(False), allow_llm_planning=False)
            self.assertEqual(r1["status"], "awaiting_approval")

            r2 = orch.resume_task(r1["run_id"], safety_gate=_BlockingGate(True))
            self.assertEqual(r2["status"], "completed")
            self.assertIn("parse_demo", r2["artifacts"]["integration"]["activated_capabilities"])

    def test_llm_semantic_plan_grounding(self) -> None:
        arch = ArchitectureKnowledgeStore(memory=self.memory)
        arch.save_technical_knowledge(
            "pandas",
            {
                "summary": "Data analysis DataFrame library for Python.",
                "sources": ["https://pandas.pydata.org/docs/"],
                "verification_status": "verified",
            },
        )

        class _FakeResp:
            def __init__(self, text: str) -> None:
                self.text = text

        class _FakeModels:
            def __init__(self, payload: str) -> None:
                self.payload = payload

            def generate_content(self, **_kwargs):
                return _FakeResp(self.payload)

        class _FakeClient:
            def __init__(self, payload: str) -> None:
                self.models = _FakeModels(payload)

        # Case A: LLM proposes creating new tool even though get_system_stats exists -> grounded to direct_execution
        brain_a = type(
            "B",
            (),
            {
                "_client": _FakeClient(
                    '{"primary_mode": "create_new_capability", "rationale": "maybe new", "subtasks": [{"title": "x", "kind": "execute", "depends_on": []}]}'
                ),
                "model_name": "gemini-3.5-flash-lite",
            },
        )()
        da = autonomy.evaluate_unified_request(
            "get system stats cpu usage",
            memory=self.memory,
            brain=brain_a,
            allow_llm_planning=True,
        )
        self.assertEqual(da["primary_mode"], "direct_execution")

        # Case B: LLM proposes fresh research even though verified pandas knowledge is fresh -> reuse_learned_knowledge
        brain_b = type(
            "B",
            (),
            {
                "_client": _FakeClient(
                    '{"primary_mode": "research_before_execution", "rationale": "research pandas", "subtasks": [{"title": "reuse", "kind": "reuse_knowledge", "depends_on": []}]}'
                ),
                "model_name": "gemini-3.5-flash-lite",
            },
        )()
        db = autonomy.evaluate_unified_request(
            "how does pandas dataframe work",
            memory=self.memory,
            brain=brain_b,
            allow_llm_planning=True,
        )
        self.assertEqual(db["primary_mode"], "reuse_learned_knowledge")

    def test_brain_error_classification_and_checkpoint_callback(self) -> None:
        brain = UltronBrain(memory=self.memory)

        def _failing_tool() -> str:
            raise ModuleNotFoundError("No module named 'openpyxl'")

        env = brain._execute_tool_call({"fail_demo": _failing_tool}, "fail_demo", {}, {}, 1)
        self.assertEqual(env["status"], "error")
        self.assertEqual(env["context"].get("error_category"), "missing_dependency")
        self.assertIn("openpyxl", env["context"].get("recovery_strategy", ""))

        # Simulate _send_once invoking on_step_checkpoint cleanly
        class _Call:
            def __init__(self, name: str, args: dict, cid: str) -> None:
                self.name = name
                self.args = args
                self.id = cid

        class _Resp:
            def __init__(self, calls=None, text="") -> None:
                self.function_calls = calls or []
                self.text = text

        class _FakeChat:
            def __init__(self) -> None:
                self.step = 0

            def send_message(self, *_args, **_kwargs):
                self.step += 1
                if self.step == 1:
                    return _Resp(calls=[_Call("get_system_stats", {}, "c1")])
                return _Resp(text="All stats retrieved.")

        brain._chat = _FakeChat()
        checkpoints: list[int] = []
        ledger = TurnExecutionLedger(max_steps=8)
        out = brain._send_once(
            "check stats",
            ledger=ledger,
            on_step_checkpoint=lambda lg: checkpoints.append(len(lg.entries)),
        )
        self.assertIn("stats retrieved", out.lower())
        self.assertEqual(checkpoints, [1])

    def test_narration_without_tool_call_retries_and_verifies(self) -> None:
        brain = _DummyMemoryBrain(
            self.memory,
            replies=[
                ("*(Executing diagnostic scan...)*", []),
                ("CPU is 4.2%, RAM is 48.0%.", [{"tool": "get_system_stats", "args": {}, "status": "success"}]),
            ],
        )
        orch = autonomy.AutonomousOrchestrator(brain, memory=self.memory)
        res = orch.run_goal("check my cpu and ram stats", allow_llm_planning=False)
        self.assertEqual(res["status"], "completed")
        self.assertEqual(len(brain.calls), 2)
        self.assertIn("ACTION REQUIRED", brain.calls[1]["prompt"])
        self.assertIn("get_system_stats", res["artifacts"]["tools_used"])

    def test_task_management_tools_schema_compliance(self) -> None:
        from core.capabilities import capabilities_from_functions
        from tools import task_management

        fns = [
            task_management.evaluate_request_strategy,
            task_management.execute_autonomous_goal,
            task_management.resume_autonomous_task,
        ]
        recs = capabilities_from_functions(fns, memory=self.memory)
        self.assertEqual(len(recs), 3)
        for rec in recs:
            self.assertEqual(rec["status"], "active")
            self.assertTrue(rec["description"])


if __name__ == "__main__":
    unittest.main()
