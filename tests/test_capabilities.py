from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.capabilities import CapabilityRegistry
from core.memory import MemoryStore


def sample_capability(count: int, enabled: bool = True) -> str:
    """Return a simple typed capability for registry metadata tests."""
    return str(count) if enabled else "disabled"


class CapabilityRegistryTests(unittest.TestCase):
    def test_records_schema_dependencies_version_and_retirement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            memory = MemoryStore(Path(tmp) / "capabilities.sqlite3")
            registry = CapabilityRegistry(memory=memory)
            active = registry.sync([sample_capability])[0]
            self.assertEqual(active["id"], f"{sample_capability.__module__}.sample_capability")
            self.assertEqual(active["status"], "active")
            self.assertTrue(active["version"])
            self.assertEqual(active["input_schema"][0]["json_type"], "number")
            self.assertEqual(registry.get(active["id"])["version"], active["version"])
            registry.sync([])
            self.assertEqual(registry.list(include_retired=True)[0]["status"], "retired")
            memory.close()


if __name__ == "__main__":
    unittest.main()
