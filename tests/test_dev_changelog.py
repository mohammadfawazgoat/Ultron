from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock


class DevelopmentChangelogTests(unittest.TestCase):
    def test_appends_and_reads_newest_events_without_dirtying_source(self) -> None:
        from core.dev_changelog import append_development_event, recent_development_events

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"ULTRON_DATA_DIR": tmp}):
                self.assertTrue(append_development_event("promotion", "Promoted a change.", {"id": "abc"}))
                self.assertTrue(append_development_event("rollback", "Rolled it back."))
                events = recent_development_events(limit=1)
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]["kind"], "rollback")
                self.assertEqual(recent_development_events(limit=10)[0]["details"], {"id": "abc"})

    def test_empty_summary_is_rejected(self) -> None:
        from core.dev_changelog import append_development_event

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"ULTRON_DATA_DIR": tmp}):
                self.assertFalse(append_development_event("promotion", "   "))


if __name__ == "__main__":
    unittest.main()
