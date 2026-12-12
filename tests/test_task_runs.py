from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.task_runs import TaskRunStore


class TaskRunStoreTests(unittest.TestCase):
    def test_plan_persists_step_progress_and_resumes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "task-memory.sqlite3"
            store = TaskRunStore(db_path=db)
            run = store.create("Prepare a report", ["Collect sources", "Draft report", "Verify facts"])
            run_id = run["run_id"]
            self.assertEqual(run["status"], "planned")

            in_progress = store.update_step(run_id, 1, "completed", "Three sources collected.")
            self.assertEqual(in_progress["status"], "in_progress")
            paused = store.update_step(run_id, 2, "blocked", "Waiting for approval to write file.")
            self.assertEqual(paused["status"], "paused")

            store.close()
            resumed = TaskRunStore(db_path=db)
            loaded = resumed.get(run_id)
            self.assertEqual(loaded["steps"][0]["result"], "Three sources collected.")
            self.assertEqual(loaded["steps"][1]["status"], "blocked")
            resumed.update_step(run_id, 2, "completed", "Draft saved.")
            done = resumed.update_step(run_id, 3, "completed", "Checked against sources.")
            self.assertEqual(done["status"], "completed")
            final = resumed.finish(run_id, True, "Report verified and saved.")
            self.assertEqual(final["status"], "completed")
            resumed.close()

    def test_plan_limits_and_rejects_invalid_step_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = TaskRunStore(db_path=Path(tmp) / "task-memory.sqlite3")
            with self.assertRaises(ValueError):
                store.create("empty", [])
            run = store.create("Do one thing", ["Step one"])
            with self.assertRaises(ValueError):
                store.update_step(run["run_id"], 1, "launched")
            with self.assertRaises(ValueError):
                store.update_step(run["run_id"], 8, "completed")
            store.close()


if __name__ == "__main__":
    unittest.main()
