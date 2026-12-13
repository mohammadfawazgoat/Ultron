from __future__ import annotations

import unittest
from urllib.parse import quote

from tools.web_research import _SearchResultsParser, _decode_result_url


class WebResearchParsingTests(unittest.TestCase):
    def test_extracts_only_search_result_fields(self) -> None:
        html = """
        <div class='result results_links'>
          <div class='result__body'>
            <a class='result__a' href='https://docs.python.org/3/library/pathlib.html'><span>Pathlib documentation</span></a>
            <a class='result__snippet'>Object-oriented filesystem paths for Python.</a>
          </div>
        </div>
        """
        parser = _SearchResultsParser()
        parser.feed(html)
        self.assertEqual(len(parser.results), 1)
        self.assertEqual(parser.results[0]["title"], "Pathlib documentation")
        self.assertEqual(parser.results[0]["url"], "https://docs.python.org/3/library/pathlib.html")
        self.assertIn("filesystem paths", parser.results[0]["snippet"])

    def test_extracts_ddg_lite_search_result_fields(self) -> None:
        html = """
        <table>
          <tr><td><a rel="nofollow" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fpypi.org%2Fproject%2Fpypdf%2F" class="result-link">pypdf PyPI</a></td></tr>
          <tr><td class="result-snippet">Pure-python PDF library.</td></tr>
        </table>
        """
        parser = _SearchResultsParser()
        parser.feed(html)
        parser._finish_result()
        self.assertEqual(len(parser.results), 1)
        self.assertEqual(parser.results[0]["title"], "pypdf PyPI")
        self.assertEqual(parser.results[0]["url"], "https://pypi.org/project/pypdf/")
        self.assertIn("PDF library", parser.results[0]["snippet"])

    def test_decodes_provider_redirect_and_rejects_non_http_targets(self) -> None:
        target = "https://docs.python.org/3/"
        redirect = "https://duckduckgo.com/l/?uddg=" + quote(target, safe="")
        self.assertEqual(_decode_result_url(redirect), target)
        self.assertEqual(_decode_result_url("file:///C:/Users/private.txt"), "")


if __name__ == "__main__":
    unittest.main()
