from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.dependency_manager import install_approved_dependency, list_installed_packages


class DependencyManagerTests(unittest.TestCase):
    def test_rejects_unsafe_package_and_version_strings(self) -> None:
        self.assertIn("error", install_approved_dependency("pkg; rm -rf /"))
        self.assertIn("error", install_approved_dependency("--upgrade"))
        self.assertIn("error", install_approved_dependency("validpkg", version="1.0 && whoami"))

    def test_refuses_without_a_local_virtualenv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "tools").mkdir()
            (repo / "main.py").write_text("# fixture\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"ULTRON_REPO_DIR": str(repo)}):
                result = install_approved_dependency("requests", "2.32.0")
                self.assertIn("error", result)

    def test_lists_installed_packages(self) -> None:
        packages = list_installed_packages("py")
        self.assertTrue(all("py" in item["name"].casefold() for item in packages))


if __name__ == "__main__":
    unittest.main()
