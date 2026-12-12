from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock


class ImprovementScanTests(unittest.TestCase):
    def test_reports_todos_missing_tests_and_persists_latest_scan(self) -> None:
        from core.improvement import latest_improvement_scan, scan_improvement_opportunities

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            (repo / "tools").mkdir(parents=True)
            (repo / "tests").mkdir()
            (repo / "main.py").write_text("# fixture\n", encoding="utf-8")
            (repo / "tools" / "__init__.py").write_text("", encoding="utf-8")
            (repo / "tools" / "fixture_tool.py").write_text(
                '"""Fixture tool module."""\n\n'
                "def exposed(value: str) -> str:\n"
                "    # TODO: add validation\n"
                "    return value\n",
                encoding="utf-8",
            )
            data_dir = Path(tmp) / "data"
            with mock.patch.dict(
                os.environ, {"ULTRON_REPO_DIR": str(repo), "ULTRON_DATA_DIR": str(data_dir)}
            ):
                result = scan_improvement_opportunities()
                kinds = {item["kind"] for item in result["items"]}
                self.assertIn("todo", kinds)
                self.assertIn("missing-docstring", kinds)
                self.assertIn("missing-tests", kinds)
                saved = latest_improvement_scan()
                self.assertEqual(saved["total"], result["total"])

    def test_focus_filter_limits_results(self) -> None:
        from core.improvement import scan_improvement_opportunities

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            (repo / "tools").mkdir(parents=True)
            (repo / "main.py").write_text("# fixture\n", encoding="utf-8")
            (repo / "tools" / "alpha.py").write_text(
                '"""Alpha."""\n\ndef run() -> None:\n    """Run."""\n',
                encoding="utf-8",
            )
            with mock.patch.dict(
                os.environ,
                {"ULTRON_REPO_DIR": str(repo), "ULTRON_DATA_DIR": str(Path(tmp) / "data")},
            ):
                result = scan_improvement_opportunities(focus="does-not-exist")
                self.assertEqual(result["total"], 0)


if __name__ == "__main__":
    unittest.main()
