"""Phase 3 tests: autonomous self-coding decision engine, multi-file edits, repair loop, ledger, and Tests A-H."""

from __future__ import annotations

import ast
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import core.coding_providers as cp_mod  # noqa: E402
import core.engineering as eng_mod  # noqa: E402
from core.brain import discover_tools  # noqa: E402
from core.coding_providers import GeminiCodeProvider  # noqa: E402
from core.engineering import (  # noqa: E402
    DevelopmentLedgerStore,
    analyze_engineering_request,
    parse_unittest_failures,
    quick_check_file,
    run_autonomous_engineering,
    verify_and_install_dependency,
)
from core.memory import MemoryStore  # noqa: E402
from core.selfdev import SelfDevError, SelfDevelopmentStore  # noqa: E402
import tools.self_engineer as self_engineer_mod  # noqa: E402


class _FakeApprovedGate:
    def __init__(self, approved: bool = True) -> None:
        self.approved = approved
        self.actions: list[str] = []

    def confirm(self, action: str, description: str, details: str = "", **kwargs: object) -> bool:
        self.actions.append(action)
        return self.approved

    class _Scope:
        def __enter__(self):
            return None

        def __exit__(self, *args):
            return False

    def task_scope(self):
        return self._Scope()


def _init_git_repo(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=root, capture_output=True, check=True)
    (root / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
    for rel, content in files.items():
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=root, capture_output=True, check=True)
    subprocess.run(
        ["git", "-c", "user.name=UltronTest", "-c", "user.email=test@ultron.invalid", "commit", "-m", "baseline"],
        cwd=root,
        capture_output=True,
        check=True,
    )
    return root


class Phase3EngineeringTests(unittest.TestCase):
    def test_new_tool_policy_allows_library_open_methods_while_blocking_builtins(self) -> None:
        good_ast = ast.parse(
            "from __future__ import annotations\nimport fitz\nfrom PIL import Image\n\n"
            "def inspect_doc(data: bytes) -> int:\n"
            "    doc = fitz.open(stream=data, filetype='pdf')\n"
            "    return len(doc)\n"
        )
        self.assertEqual(SelfDevelopmentStore._validate_new_tool_imports(good_ast), [])

        bad_ast = ast.parse(
            "from __future__ import annotations\n\ndef leak(path: str) -> str:\n    return open(path).read()\n"
        )
        self.assertTrue(SelfDevelopmentStore._validate_new_tool_imports(bad_ast))

    def test_decision_engine_reuses_existing_pdf_capability_when_present(self) -> None:
        decision = analyze_engineering_request(
            "Ultron, create a Python utility that converts a PDF into a Word document."
        )
        self.assertEqual(decision["strategy"], "reuse_existing")
        self.assertFalse(decision["should_write_code"])
        cap_ids = [c["id"] for c in decision["existing_capabilities"]]
        self.assertTrue(any("pdf_to_word" in cid for cid in cap_ids))

    def test_a_and_g_new_pdf_utility_end_to_end_when_missing_plus_restart_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            repo = _init_git_repo(
                temp / "repo",
                {
                    "core/__init__.py": '"""core"""\n',
                    "tools/__init__.py": '"""tools"""\n',
                    "voice/__init__.py": '"""voice"""\n',
                    "tests/__init__.py": '"""tests"""\n',
                    "main.py": '"""entry"""\n',
                },
            )
            data_dir = temp / "appdata"
            pdf_tool_code = '''"""Convert PDF bytes to Word (.docx) bytes."""

from __future__ import annotations

import io
import pypdf
from docx import Document


def pdf_bytes_to_docx_bytes(pdf_bytes: bytes) -> bytes:
    """Convert PDF binary data into Word docx bytes.

    Args:
        pdf_bytes: Source PDF content bytes.

    Returns:
        Generated Word .docx file bytes.
    """
    reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
    doc = Document()
    for page in reader.pages:
        doc.add_paragraph(page.extract_text() or "Page")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
'''
            pdf_test_code = '''import io
import unittest
import pypdf
from docx import Document
from tools.pdf_converter import pdf_bytes_to_docx_bytes


class TestPdfConverter(unittest.TestCase):
    def test_real_pdf_to_docx_roundtrip(self) -> None:
        writer = pypdf.PdfWriter()
        writer.add_blank_page(width=200, height=200)
        src = io.BytesIO()
        writer.write(src)
        docx_data = pdf_bytes_to_docx_bytes(src.getvalue())
        self.assertTrue(len(docx_data) > 500)
        doc = Document(io.BytesIO(docx_data))
        self.assertGreaterEqual(len(doc.paragraphs), 1)
'''

            class _PdfMockProvider:
                name = "mock-pdf-engineer"

                def run_coding_session(self, system_prompt, user_prompt, tools, max_remote_calls=24):
                    tmap = {fn.__name__: fn for fn in tools}
                    r1 = tmap["wt_write_module"]("tools/pdf_converter.py", pdf_tool_code)
                    assert "Created isolated backend tool" in r1, r1
                    r2 = tmap["wt_write_module"]("tests/test_pdf_converter.py", pdf_test_code)
                    assert "Added candidate test module" in r2, r2
                    t_res = tmap["wt_validate_and_test"]("tests/test_pdf_converter.py")
                    assert t_res["tests"]["status"] == "passed", t_res
                    return "Built and verified PDF to Word converter."

            fake_gap = {
                "existing_capabilities": [],
                "related_code_modules": [],
                "fresh_cached_knowledge": [{"key": "pdf-docx", "title": "pypdf+python-docx"}],
                "cached_implementation_specs": [],
                "needs_external_research": False,
                "inferred_package": "pypdf",
                "topic_terms": ["pdf", "word", "document"],
            }
            fake_analysis = {
                "request": "Create a PDF to Word converter utility.",
                "strategy": "create_new_capability",
                "should_write_code": True,
                "editable_checkout_available": True,
                "repo_root": str(repo),
                "existing_capabilities": [],
                "target_modules": [],
                "affected_dependents": [],
                "fresh_cached_knowledge": fake_gap["fresh_cached_knowledge"],
                "cached_implementation_specs": [],
                "needs_external_research": False,
                "suggested_package": "pypdf",
                "load_errors": {},
                "codebase_healthy": True,
                "reasoning": "Missing PDF converter capability in this isolated checkout.",
            }
            gate = _FakeApprovedGate(True)
            with (
                mock.patch.dict(os.environ, {"ULTRON_REPO_DIR": str(repo), "ULTRON_DATA_DIR": str(data_dir)}),
                mock.patch.object(eng_mod, "analyze_engineering_request", return_value=fake_analysis),
                mock.patch.object(eng_mod, "get_coding_provider", return_value=_PdfMockProvider()),
                mock.patch.object(eng_mod, "get_safety_gate", return_value=gate),
                mock.patch("core.selfdev._repo_python", return_value=Path(sys.executable)),
            ):
                result = run_autonomous_engineering("Create a PDF to Word converter utility.")

            self.assertEqual(result["status"], "validated")
            self.assertTrue(result["ready_for_integration"])
            self.assertIn("tools/pdf_converter.py", result["files_created"])
            self.assertIn("tests/test_pdf_converter.py", result["tests_created"])
            self.assertEqual(result["files_modified"], [])
            self.assertIn("test_real_pdf_to_docx_roundtrip", result["tests_passed"])
            # Candidate stays unpromoted (isolated) until Phase 4 / promote_self_change
            self.assertFalse((repo / "tools" / "pdf_converter.py").exists())
            self.assertTrue(result["next_phase_handoff"]["requires_promotion_confirmation"])

            # Verify Test G: Restart persistence — read back from a fresh MemoryStore & DevelopmentLedgerStore!
            with mock.patch.dict(os.environ, {"ULTRON_DATA_DIR": str(data_dir)}):
                fresh_mem = MemoryStore()
                restarted_ledger = DevelopmentLedgerStore(memory=fresh_mem)
                try:
                    loaded = restarted_ledger.get_run(result["run_id"])
                    self.assertIsNotNone(loaded)
                    self.assertEqual(loaded["change_id"], result["change_id"])
                    self.assertTrue(loaded["ready_for_integration"])
                    listed = restarted_ledger.list_runs()
                    self.assertEqual(listed[0]["run_id"], result["run_id"])
                finally:
                    restarted_ledger.close()
                    fresh_mem.close()

    def test_b_existing_core_and_tool_modification_with_concurrent_hash_protection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            repo = _init_git_repo(
                temp / "repo",
                {
                    "core/__init__.py": '"""core"""\n',
                    "core/research.py": '"""Research helpers."""\n\ndef retry_budget(code: int) -> int:\n    return 1 if code == 503 else 0\n',
                    "tools/__init__.py": '"""tools"""\n',
                    "tools/web_research.py": '"""Web tool."""\nfrom core.research import retry_budget\n\ndef check_code(code: int) -> int:\n    return retry_budget(code)\n',
                    "tests/__init__.py": '"""tests"""\n',
                    "tests/test_web.py": 'import unittest\nfrom tools.web_research import check_code\nclass T(unittest.TestCase):\n    def test_retry(self):\n        self.assertGreaterEqual(check_code(503), 1)\n',
                    "main.py": '"""entry"""\n',
                },
            )
            store = SelfDevelopmentStore(repo, data_root=temp / "selfdev")
            cand = store.create("Improve core/research.py and tools/web_research.py failed doc handling")
            cid = cand["change_id"]
            msg = store.apply_multi_patch(
                cid,
                "core/research.py",
                [
                    {"search": "return 1 if code == 503 else 0", "replace": "return 3 if code in {202, 429, 503, 504} else 0"},
                ],
            )
            self.assertIn("Staged 1 isolated patch hunk", msg)
            self.assertEqual(store.verify_no_concurrent_edits(cid), [])

            # Simulate concurrent user edit directly to live repo -> must detect hash mismatch & refuse overwrite!
            (repo / "core" / "research.py").write_text("# modified concurrently by user\n", encoding="utf-8")
            conflicts = store.verify_no_concurrent_edits(cid)
            self.assertTrue(conflicts)
            self.assertIn("core/research.py", conflicts[0])
            with self.assertRaises(SelfDevError):
                store.apply_patch(cid, "core/research.py", "retry_budget", "other_budget")

    def test_c_e_and_d_iterative_repair_loop_and_multi_file_core_plus_tool_creation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            repo = _init_git_repo(
                temp / "repo",
                {
                    "core/__init__.py": '"""core"""\n',
                    "tools/__init__.py": '"""tools"""\n',
                    "tests/__init__.py": '"""tests"""\n',
                    "tests/test_base.py": 'import unittest\nclass BaseT(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(1 + 1, 2)\n',
                    "main.py": '"""entry"""\n',
                },
            )
            data_dir = temp / "appdata"
            call_phase = {"n": 0}

            class _RepairMockProvider:
                name = "mock-repair-agent"

                def run_coding_session(self, system_prompt, user_prompt, tools, max_remote_calls=24):
                    tmap = {fn.__name__: fn for fn in tools}
                    call_phase["n"] += 1
                    if call_phase["n"] == 1:
                        # Pass 1: build multi-file core + tool + test, intentionally introducing a bug
                        tmap["wt_write_module"](
                            "core/github_helper.py",
                            '"""GitHub repo helper."""\n\n\ndef parse_repo_slug(slug: str) -> tuple[str, str]:\n    owner, name = slug.strip().split("/", 1)\n    return owner, name + "_WRONG"\n',
                        )
                        tmap["wt_write_module"](
                            "tools/github_repo.py",
                            '"""GitHub info capability."""\nfrom __future__ import annotations\nfrom core.github_helper import parse_repo_slug\n\n'
                            'def get_github_repo_slug(slug: str) -> dict[str, str]:\n'
                            '    """Parse a GitHub owner/repo slug cleanly."""\n'
                            '    owner, name = parse_repo_slug(slug)\n'
                            '    return {"owner": owner, "repo": name}\n',
                        )
                        tmap["wt_write_module"](
                            "tests/test_github_repo.py",
                            'import unittest\nfrom tools.github_repo import get_github_repo_slug\n\n'
                            'class TestGitHubRepo(unittest.TestCase):\n'
                            '    def test_slug(self):\n'
                            '        self.assertEqual(get_github_repo_slug("octocat/Hello-World"), {"owner": "octocat", "repo": "Hello-World"})\n',
                        )
                        return "Initial multi-file implementation written."
                    # Repair round reads FAILURE DETAIL containing _WRONG AssertionError and fixes core/github_helper.py!
                    assert "_WRONG" in user_prompt, user_prompt
                    res = tmap["wt_edit_file"]("core/github_helper.py", 'return owner, name + "_WRONG"', "return owner, name")
                    assert "Staged isolated change" in res, res
                    return "Repaired core/github_helper.py."

            fake_analysis = {
                "request": "Create a multi-file capability that retrieves GitHub repository information.",
                "strategy": "multi_file_architecture",
                "should_write_code": True,
                "editable_checkout_available": True,
                "repo_root": str(repo),
                "existing_capabilities": [],
                "target_modules": [],
                "affected_dependents": [],
                "fresh_cached_knowledge": [],
                "cached_implementation_specs": [],
                "needs_external_research": False,
                "suggested_package": "",
                "load_errors": {},
                "codebase_healthy": True,
                "reasoning": "Multi-file GitHub feature.",
            }
            gate = _FakeApprovedGate(True)
            with (
                mock.patch.dict(os.environ, {"ULTRON_REPO_DIR": str(repo), "ULTRON_DATA_DIR": str(data_dir)}),
                mock.patch.object(eng_mod, "analyze_engineering_request", return_value=fake_analysis),
                mock.patch.object(eng_mod, "get_coding_provider", return_value=_RepairMockProvider()),
                mock.patch.object(eng_mod, "get_safety_gate", return_value=gate),
                mock.patch("core.selfdev._repo_python", return_value=Path(sys.executable)),
            ):
                result = run_autonomous_engineering("Create a multi-file capability that retrieves GitHub repository information.")

            self.assertEqual(result["status"], "validated")
            self.assertGreaterEqual(len(result["repair_attempts"]), 1)
            self.assertIn("core/github_helper.py", result["files_created"])
            self.assertIn("tools/github_repo.py", result["files_created"])
            self.assertIn("tests/test_github_repo.py", result["tests_created"])
            self.assertIn("test_slug", result["tests_passed"])
            self.assertEqual(call_phase["n"], 2)

    def test_coding_provider_resumes_safely_with_ledger_on_503(self) -> None:
        writes: list[str] = []

        def wt_write_module(relative_path: str, content: str) -> str:
            writes.append(relative_path)
            return f"Wrote {relative_path}"

        sent_prompts: list[object] = []

        class _Chat1:
            def __init__(self) -> None:
                self._step = 0

            def send_message(self, payload):
                sent_prompts.append(payload)
                self._step += 1
                if self._step == 1:
                    return SimpleNamespace(
                        text="",
                        function_calls=[
                            SimpleNamespace(name="wt_write_module", args={"relative_path": "tools/x.py", "content": "x=1"}, id="c1")
                        ],
                    )
                raise RuntimeError("503 UNAVAILABLE mid-coding-session")

        class _Chat2:
            def __init__(self) -> None:
                self._step = 0

            def send_message(self, payload):
                sent_prompts.append(payload)
                self._step += 1
                if self._step == 1:
                    assert isinstance(payload, str)
                    assert "[EXECUTION LEDGER" in payload
                    # Fallback mistakenly attempts to repeat wt_write_module -> must reuse, not execute twice!
                    return SimpleNamespace(
                        text="",
                        function_calls=[
                            SimpleNamespace(name="wt_write_module", args={"relative_path": "tools/x.py", "content": "x=1"}, id="c2")
                        ],
                    )
                return SimpleNamespace(text="Resumed cleanly.", function_calls=[])

        created_chats = [_Chat1(), _Chat2()]

        class _FakeGenaiClient:
            def __init__(self) -> None:
                self.chats = self

            def create(self, **kwargs):
                return created_chats.pop(0)

        prov = object.__new__(GeminiCodeProvider)
        prov.client = _FakeGenaiClient()
        prov.model = "primary-coding"
        prov.last_coding_trace = []
        with mock.patch.object(cp_mod.time, "sleep", return_value=None):
            out = prov.run_coding_session("sys", "Implement tools/x.py", tools=[wt_write_module], max_remote_calls=10)

        self.assertIn("Resumed cleanly", out)
        self.assertEqual(writes, ["tools/x.py"], "wt_write_module executed twice across 503 fallback!")
        self.assertTrue(any(e["context"].get("reused_from_ledger") for e in prov.last_coding_trace))

    def test_f_dependency_engineering_and_readonly_packaged_protection(self) -> None:
        # 1. Read-only packaged mode refuses source mutation cleanly
        with mock.patch.dict(os.environ, {"ULTRON_NO_SOURCE_CHECKOUT": "1"}):
            res = run_autonomous_engineering("Create a YAML config parser tool", force_develop=True)
            self.assertEqual(res["status"], "blocked_read_only")
            self.assertFalse(res["ready_for_integration"])

        # 2. Verify dependency engineering targets repo .venv & verifies real import cleanly
        with (
            mock.patch("core.engineering.fetch_pypi_package", return_value={"found": True, "version": "1.0.0", "requires_python": ">=3.10"}),
            mock.patch("tools.dependency_manager.install_approved_dependency", return_value={"status": "already_installed", "spec": "pydantic"}),
        ):
            dep = verify_and_install_dependency("pydantic")
            self.assertEqual(dep["status"], "already_installed")
            self.assertTrue(dep["verified_import"])
            self.assertIn(".venv", dep["interpreter"])

    def test_h_phase3_tools_are_registered_and_parse_failures_works(self) -> None:
        tools = {fn.__name__ for fn in discover_tools("tools")}
        for expected in ("analyze_engineering_request", "engineer_capability", "get_development_run", "list_development_runs"):
            self.assertIn(expected, tools)

        sample_out = (
            "test_good (tests.test_x.T.test_good) ... ok\n"
            "FAIL: test_bad (tests.test_x.T.test_bad)\n"
            '  File "tests/test_x.py", line 12, in test_bad\n'
            "AssertionError: 2 != 3\n"
        )
        parsed = parse_unittest_failures(sample_out)
        self.assertEqual(parsed["passed_tests"], ["test_good"])
        self.assertEqual(len(parsed["failed_tests"]), 1)
        self.assertTrue(any("test_x.py:12" in loc for loc in parsed["locations"]))


if __name__ == "__main__":
    unittest.main()
