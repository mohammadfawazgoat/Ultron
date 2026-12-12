from __future__ import annotations

import ast
import logging
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.selfdev import (
    PROTECTED_PATHS,
    SelfDevError,
    SelfDevelopmentStore,
    SourceIndex,
    validate_editable_relative_path,
)


class FakeGate:
    def __init__(self, approved: bool) -> None:
        self.approved = approved
        self.calls: list[tuple[str, str, str]] = []

    def confirm(self, action: str, description: str, details: str = "", **kwargs: object) -> bool:
        self.calls.append((action, description, details))
        return self.approved


class SelfDevTests(unittest.TestCase):
    def _git(self, repo: Path, *args: str) -> str:
        result = subprocess.run(
            ["git", *args], cwd=repo, capture_output=True, text=True, check=True
        )
        return result.stdout.strip()

    def _make_repo(self, root: Path) -> Path:
        root.mkdir(parents=True, exist_ok=True)
        self._git_init(root)
        (root / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
        for folder in ("core", "tools", "voice"):
            (root / folder).mkdir()
            (root / folder / "__init__.py").write_text("\"\"\"test module\"\"\"\n", encoding="utf-8")
        (root / "core" / "sample.py").write_text(
            "\"\"\"Sample module.\"\"\"\n\ndef answer() -> int:\n    return 1\n",
            encoding="utf-8",
        )
        (root / "main.py").write_text("\"\"\"Entrypoint.\"\"\"\n", encoding="utf-8")
        self._git(root, "add", "-A")
        self._git(root, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "baseline")
        return root

    def _git_init(self, root: Path) -> None:
        subprocess.run(["git", "init", "-b", "main"], cwd=root, capture_output=True, text=True, check=True)

    def test_source_index_is_static_and_maps_symbols(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(Path(tmp) / "repo")
            index = SourceIndex(repo).build()
            rendered = index.summary()
            self.assertIn("core/sample.py", rendered)
            self.assertIn("answer@3", rendered)
            self.assertTrue(index.search("return 1"))

    def test_edit_allowlist_blocks_ui_and_safety_controls(self) -> None:
        self.assertEqual(validate_editable_relative_path("tools/feature.py"), "tools/feature.py")
        for path in (
            "ui/Orb.qml", "themes/theme.json", "core/safety.py", "main.py",
            "core/improvement.py", "tools/dependency_manager.py",
            "tools/system_ops.py", "tools/file_ops.py", "tools/code_runner.py", "../outside.py",
        ):
            with self.subTest(path=path), self.assertRaises(SelfDevError):
                validate_editable_relative_path(path)
        self.assertIn("core/safety.py", PROTECTED_PATHS)

    def test_new_tool_policy_rejects_process_io_and_safety_downgrades(self) -> None:
        allowed = ast.parse(
            "from __future__ import annotations\nimport re\n\ndef answer(value: str) -> str:\n    return value.upper()\n"
        )
        self.assertEqual(SelfDevelopmentStore._validate_new_tool_imports(allowed), [])
        blocked_samples = (
            "import subprocess\n",
            "from pathlib import Path\n",
            "from core.safety import get_safety_gate\nget_safety_gate().set_safe_mode(False)\n",
            "from tools.code_runner import run_shell_command\nresult = run_shell_command('whoami')\n",
        )
        for source in blocked_samples:
            with self.subTest(source=source):
                errors = SelfDevelopmentStore._validate_new_tool_imports(ast.parse(source))
                self.assertTrue(errors)

    def test_candidate_isolated_until_explicit_promotion_and_can_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            repo = self._make_repo(temp / "repo")
            store = SelfDevelopmentStore(repo, data_root=temp / "selfdev")
            candidate = store.create("Change the sample answer")
            workspace_file = Path(candidate["workspace"]) / "core" / "sample.py"
            source_file = repo / "core" / "sample.py"
            before = source_file.read_text(encoding="utf-8")
            store.apply_patch(
                candidate["change_id"],
                "core/sample.py",
                "return 1",
                "return 2",
            )
            self.assertEqual(source_file.read_text(encoding="utf-8"), before)
            validation = store.validate(candidate["change_id"])
            self.assertFalse(validation["errors"])
            store.commit_candidate(candidate["change_id"])
            candidate_diff = store.diff_text(candidate["change_id"])
            self.assertIn("return 2", candidate_diff)
            self.assertEqual(source_file.read_text(encoding="utf-8"), before)

            approved = FakeGate(True)
            promoted = store.promote(candidate["change_id"], approved)
            self.assertEqual(promoted["status"], "promoted")
            self.assertIn("return 2", source_file.read_text(encoding="utf-8"))
            self.assertEqual(approved.calls[0][0], "self_promote_code")

            rolled_back = store.rollback(candidate["change_id"], FakeGate(True))
            self.assertEqual(rolled_back["status"], "rolled_back")
            self.assertEqual(source_file.read_text(encoding="utf-8"), before)
            self.assertTrue(workspace_file.is_file())

    def test_failed_approval_does_not_promote(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            repo = self._make_repo(temp / "repo")
            store = SelfDevelopmentStore(repo, data_root=temp / "selfdev")
            candidate = store.create("Change the sample answer")
            store.apply_patch(candidate["change_id"], "core/sample.py", "return 1", "return 3")
            self.assertFalse(store.validate(candidate["change_id"])["errors"])
            store.commit_candidate(candidate["change_id"])
            result = store.promote(candidate["change_id"], FakeGate(False))
            self.assertEqual(result["status"], "denied")
            self.assertIn("return 1", (repo / "core" / "sample.py").read_text(encoding="utf-8"))

    def test_high_risk_confirm_cannot_be_bypassed_by_safe_mode_off_or_safe_hint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict("os.environ", {"ULTRON_DATA_DIR": tmp}):
            from core.safety import RiskLevel, SafetyGate

            gate = SafetyGate(safe_mode=False, mode="cli")
            try:
                decisions: list[tuple[str, str, str]] = []
                gate.set_cli_callback(
                    lambda action, desc, details: decisions.append((action, desc, details)) or False
                )
                self.assertFalse(
                    gate.confirm("run_shell_command", "Run command", details="echo test", risk_hint=RiskLevel.SAFE)
                )
                self.assertFalse(gate.confirm("self_promote_code", "Promote candidate"))
                self.assertEqual(len(decisions), 2)
            finally:
                safety_logger = logging.getLogger("ultron.safety")
                for handler in list(safety_logger.handlers):
                    if isinstance(handler, logging.FileHandler) and Path(handler.baseFilename).is_relative_to(Path(tmp)):
                        safety_logger.removeHandler(handler)
                        handler.close()


if __name__ == "__main__":
    unittest.main()
