"""Automated tests for Phase 2 Autonomous Learning, Research & Persistent Technical Knowledge."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from core.architecture import ArchitectureKnowledgeStore
from core.memory import MemoryStore
from core.research import (
    RichDocParser,
    analyze_source_findings,
    classify_source_url,
    fetch_pypi_package,
    infer_package_candidate,
)
from tools import tech_learning, web_research


class ResearchEngineTests(unittest.TestCase):
    def test_rich_doc_parser_extracts_headings_code_and_doc_links(self) -> None:
        html = """
        <html><head><title>python-pptx Docs</title></head><body>
          <h1>Getting Started</h1>
          <p>Install via pip.</p>
          <pre><code>from pptx import Presentation\nprs = Presentation()</code></pre>
          <a href="/en/latest/user/quickstart.html">Quickstart Guide</a>
          <a href="/assets/logo.png">Logo</a>
          <a href="https://example.com/unrelated">Buy shoes</a>
        </body></html>
        """
        parser = RichDocParser(base_url="https://python-pptx.readthedocs.io/en/latest/")
        parser.feed(html)
        self.assertEqual(parser.extracted_title(), "python-pptx Docs")
        self.assertIn("Getting Started", parser.headings)
        self.assertEqual(len(parser.code_blocks), 1)
        self.assertIn("Presentation()", parser.code_blocks[0])
        links = parser.relevant_doc_links()
        self.assertTrue(any("quickstart.html" in l["url"] for l in links))
        self.assertFalse(any("logo.png" in l["url"] for l in links))

    def test_source_classification_and_package_inference(self) -> None:
        self.assertEqual(classify_source_url("https://python-pptx.readthedocs.io/en/latest/")[0], "official_docs")
        self.assertEqual(classify_source_url("https://pypi.org/project/httpx/")[0], "official_docs")
        self.assertEqual(classify_source_url("https://github.com/scanny/python-pptx")[0], "official_repo")
        self.assertEqual(classify_source_url("https://stackoverflow.com/questions/123")[0], "secondary")
        self.assertEqual(infer_package_candidate("Learn how to use python-pptx"), "python-pptx")

    def test_outdated_and_conflicting_documentation_detection(self) -> None:
        analysis = analyze_source_findings(
            pypi_meta={"version": "2.4.0", "url": "https://pypi.org/project/demo/"},
            fetched_pages=[
                {
                    "url": "https://docs.example.org/old-guide",
                    "source_type": "official_docs",
                    "title": "Old Guide",
                    "content": "This tutorial targets version 1.2.0. Note: legacy api is deprecated and removed in 2.0.",
                }
            ],
            github_repos=[{"url": "https://github.com/org/demo", "archived": True}],
        )
        self.assertEqual(analysis["verification_status"], "conflicting")
        self.assertTrue(any("1.2.0" in c and "2.4.0" in c for c in analysis["conflicts"]))
        self.assertTrue(any("deprecated" in w.lower() for w in analysis["warnings"]))
        self.assertTrue(any("ARCHIVED" in w for w in analysis["warnings"]))

    def test_multi_provider_search_recovers_after_ddg_failure(self) -> None:
        with (
            mock.patch("tools.web_research._query_ddg_endpoint", return_value=(202, [], "HTTP 202 challenge")),
            mock.patch("tools.web_research._fallback_wikipedia_search", return_value=[]),
            mock.patch(
                "tools.web_research._fallback_stackexchange_search",
                return_value=[{"title": "SO Answer", "url": "https://stackoverflow.com/q/1", "snippet": "fix"}],
            ),
            mock.patch(
                "tools.web_research.search_github_repositories",
                return_value={
                    "status": 200,
                    "results": [{"title": "GitHub: org/pptx", "url": "https://github.com/org/pptx", "snippet": "repo", "source_type": "official_repo"}],
                },
            ),
            mock.patch("tools.web_research.time.sleep"),
        ):
            out = web_research.multi_provider_search("python-pptx", max_results=5, timeout_seconds=4)
        self.assertTrue(out["results"])
        self.assertTrue(out["snippet_only"])
        self.assertTrue(any("StackExchange" in e for e in out["recovery_events"]))
        self.assertTrue(any("GitHub" in e for e in out["recovery_events"]))
        self.assertEqual(out["results"][0]["source_type"], "official_repo")  # ranked above secondary


class PersistentTechnicalKnowledgeTests(unittest.TestCase):
    def test_tech_knowledge_impl_spec_freshness_and_restart_survival(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "p2.db"
            m1 = MemoryStore(db_path)
            s1 = ArchitectureKnowledgeStore(memory=m1)
            old_ts = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
            s1.save_technical_knowledge(
                "old-lib",
                {
                    "summary": "Legacy library",
                    "installation": "pip install old-lib",
                    "sources": ["https://pypi.org/project/old-lib/"],
                    "verification_status": "verified",
                    "retrieved_at": old_ts,
                },
                ttl_days=14,
            )
            s1.save_technical_knowledge(
                "python-pptx",
                {
                    "summary": "Create and update PowerPoint (.pptx) files",
                    "installation": "pip install python-pptx",
                    "key_apis": ["Presentation", "slide_layouts", "add_slide"],
                    "sources": ["https://pypi.org/project/python-pptx/", "https://python-pptx.readthedocs.io/en/latest/"],
                    "verification_status": "verified",
                },
                related_modules=["tools/tech_learning.py"],
                ttl_days=30,
            )
            s1.save_implementation_spec(
                "PowerPoint Automation",
                {
                    "user_objective": "Create PowerPoint presentations programmatically",
                    "required_functionality": ["create deck", "add slides"],
                    "existing_modules_to_modify": [],
                    "new_modules_needed": ["tools/pptx_ops.py"],
                    "required_dependencies": ["python-pptx"],
                    "api_and_auth": "Local library; no authentication required.",
                    "integration_points": ["tools/", "core.capabilities.CapabilityRegistry"],
                    "expected_io": "Input title/slides JSON; output .pptx path.",
                    "testing_requirements": ["Create deck and reopen via Presentation()"],
                    "risks_and_limitations": ["Requires lxml/Pillow dependencies"],
                    "documentation_sources": ["https://python-pptx.readthedocs.io/en/latest/"],
                    "linked_knowledge_key": "tech:python_pptx",
                    "verification_status": "verified",
                },
            )
            m1.close()

            # Simulate fresh restart
            m2 = MemoryStore(db_path)
            try:
                s2 = ArchitectureKnowledgeStore(memory=m2)
                stale = s2.get_technical_knowledge("old-lib")
                self.assertIsNotNone(stale)
                self.assertTrue(stale["is_stale"])
                self.assertTrue(stale["needs_revalidation"])

                fresh = s2.get_technical_knowledge("python-pptx")
                self.assertIsNotNone(fresh)
                self.assertFalse(fresh["is_stale"])
                self.assertEqual(fresh["verification_status"], "verified")
                self.assertIn("https://pypi.org/project/python-pptx/", fresh["data"]["sources"])

                spec = s2.get_implementation_spec("PowerPoint Automation")
                self.assertIsNotNone(spec)
                self.assertEqual(spec["data"]["new_modules_needed"], ["tools/pptx_ops.py"])
                self.assertEqual(spec["data"]["required_dependencies"], ["python-pptx"])
                self.assertEqual(m2.get_recent_messages(), [])  # separate from chat history
            finally:
                m2.close()

    def test_live_pypi_and_detect_knowledge_gaps_reuse_cached_knowledge(self) -> None:
        meta = fetch_pypi_package("python-pptx", timeout_seconds=10)
        if meta.get("error"):
            self.skipTest(f"Live PyPI unreachable: {meta['error']}")
        self.assertTrue(meta["verified"])
        self.assertEqual(meta["install_command"], "pip install python-pptx")
        self.assertTrue(meta["version"])

        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"ULTRON_DATA_DIR": tmp}):
            gap_before = tech_learning.detect_knowledge_gaps("Learn how to use python-pptx for PowerPoint presentations")
            self.assertTrue(gap_before["needs_external_research"])

            tech_learning.save_learned_knowledge(
                topic="python-pptx",
                summary=meta["summary"],
                how_it_works="Generates OOXML .pptx archives via Presentation API.",
                dependencies=meta["dependencies"][:5],
                installation=meta["install_command"],
                key_apis=["Presentation", "Presentation.save"],
                sources=[meta["url"]],
                verification_status="verified",
            )
            gap_after = tech_learning.detect_knowledge_gaps("Learn how to use python-pptx for PowerPoint presentations")
            self.assertFalse(gap_after["needs_external_research"])
            self.assertTrue(gap_after["fresh_cached_knowledge"])


if __name__ == "__main__":
    unittest.main()
