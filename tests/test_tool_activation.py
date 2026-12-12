from __future__ import annotations

import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


class DynamicToolActivationTests(unittest.TestCase):
    def test_promoted_source_tool_is_discovered_without_restarting_brain(self) -> None:
        from core.brain import UltronBrain, discover_tools

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            tool_dir = repo / "tools"
            tool_dir.mkdir()
            (repo / "main.py").write_text("# temporary fixture\n", encoding="utf-8")
            (tool_dir / "__init__.py").write_text('"""Temporary tools fixture."""\n', encoding="utf-8")

            tools_package = importlib.import_module("tools")
            original_paths = list(tools_package.__path__)
            fixture_module = "tools.ultron_activation_fixture"
            sys.modules.pop(fixture_module, None)
            try:
                with mock.patch.dict(os.environ, {"ULTRON_REPO_DIR": str(repo)}):
                    discover_tools("tools")  # Attach the temporary source tools path first.
                    brain = object.__new__(UltronBrain)
                    brain._client = object()
                    brain._tool_source_state = brain._get_tool_source_state()
                    brain.tools = []
                    brain.model_name = "test-model"
                    refreshed: list[bool] = []
                    brain.refresh_client = lambda reset_cooldown=True: refreshed.append(reset_cooldown) or True

                    new_file = tool_dir / "ultron_activation_fixture.py"
                    new_file.write_text(
                        "def activation_probe(value: str) -> str:\n"
                        "    \"\"\"Return the provided activation probe.\"\"\"\n"
                        "    return value\n",
                        encoding="utf-8",
                    )
                    self.assertTrue(brain._refresh_tool_registry_if_changed())
                    self.assertIn("activation_probe", {fn.__name__ for fn in brain.tools})
                    self.assertEqual(refreshed, [False])
            finally:
                tools_package.__path__[:] = original_paths
                sys.modules.pop(fixture_module, None)


if __name__ == "__main__":
    unittest.main()
