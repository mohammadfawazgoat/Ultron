"""Autonomous technical research engine helpers: link extraction, PyPI/GitHub providers, conflict checks."""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import time
from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urljoin, urlparse, urlunparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

_MAX_JSON_BYTES = 2_500_000
_MAX_HTML_BYTES = 1_500_000
_USER_AGENT = "UltronAssistant/1.3 (autonomous-technical-research)"

_OFFICIAL_HOST_MARKERS = (
    "docs.python.org",
    "python.org",
    "peps.python.org",
    "pypi.org",
    "packaging.python.org",
    "readthedocs.io",
    "readthedocs.org",
    "developer.spotify.com",
    "docs.github.com",
    "learn.microsoft.com",
    "developer.mozilla.org",
    "fastapi.tiangolo.com",
    "docs.pydantic.dev",
    "playwright.dev",
    "pillow.readthedocs.io",
    "tesseract-ocr.github.io",
    "python-pptx.readthedocs.io",
    "python-docx.readthedocs.io",
    "openpyxl.readthedocs.io",
    "pandas.pydata.org",
    "numpy.org",
    "docs.scipy.org",
    "www.sqlite.org",
)
_SECONDARY_HOST_MARKERS = (
    "stackoverflow.com",
    "stackexchange.com",
    "en.wikipedia.org",
    "realpython.com",
    "geeksforgeeks.org",
)
_DOC_LINK_KEYWORDS = (
    "doc", "docs", "documentation", "api", "reference", "quickstart", "getting started",
    "install", "installation", "guide", "tutorial", "usage", "example", "examples",
    "auth", "authentication", "oauth", "changelog", "release", "migration", "readme",
)
_VERSION_RE = re.compile(r"\b(?:version|release|v)\s*[:=]?\s*(\d+\.\d+(?:\.\d+)?)\b", re.IGNORECASE)
_DEPRECATION_MARKERS = (
    "deprecated",
    "end-of-life",
    "end of life",
    "no longer supported",
    "no longer maintained",
    "unmaintained",
    "archived repository",
    "removed in",
    "legacy api",
    "superseded by",
)


def utc_now_iso() -> str:
    """Return current UTC ISO-8601 timestamp."""
    return datetime.now(timezone.utc).isoformat()


def is_public_http_url(raw_url: str) -> tuple[str, str]:
    """Validate that a target URL is public http/https and never targets private/local hosts."""
    parsed = urlparse((raw_url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return "", "Only public http:// and https:// URLs are permitted."
    host = parsed.hostname.strip().lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        return "", "Localhost and .local addresses are blocked."
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
            return "", "Private or loopback IP targets are blocked."
    except ValueError:
        try:
            infos = socket.getaddrinfo(
                host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM
            )
            for info in infos:
                addr = info[4][0].split("%", 1)[0]
                ip = ipaddress.ip_address(addr)
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
                    return "", "Resolved target points to a private or loopback network address."
        except OSError:
            pass
    return urlunparse(parsed), ""


class _SafeRedirectHandler(HTTPRedirectHandler):
    """Block HTTP redirects pointing to local/private or non-HTTP destinations."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        safe_url, err = is_public_http_url(newurl)
        if err or not safe_url:
            raise URLError(err or "Blocked redirect target.")
        return super().redirect_request(req, fp, code, msg, headers, safe_url)


def classify_source_url(url: str) -> tuple[str, int]:
    """Return (source_type, priority_score) for ranking primary docs over secondary sources."""
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return "unknown", 0
    if host == "pypi.org" or host.startswith("docs.") or host.endswith(".readthedocs.io") or host.endswith(".readthedocs.org"):
        return "official_docs", 95
    if host in _OFFICIAL_HOST_MARKERS or host.startswith("developer.") or host.startswith("api."):
        return "official_docs", 90
    if any(host == m or host.endswith("." + m) for m in ("github.com", "raw.githubusercontent.com")):
        return "official_repo", 82
    if any(host == m or host.endswith("." + m) for m in _SECONDARY_HOST_MARKERS):
        return "secondary", 55
    return "general_web", 35


class RichDocParser(HTMLParser):
    """Extract title, readable text, code blocks, headings, and documentation links from HTML."""

    _SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "template"})
    _BLOCK_TAGS = frozenset({"p", "div", "li", "tr", "br", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6"})

    def __init__(self, base_url: str = "") -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self._skip_depth = 0
        self._in_title = False
        self._in_pre = False
        self._in_heading = False
        self._link_href = ""
        self._link_text: list[str] = []
        self._current_code: list[str] = []
        self._current_heading: list[str] = []
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []
        self.headings: list[str] = []
        self.code_blocks: list[str] = []
        self.links: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        attr = {k.lower(): (v or "") for k, v in attrs}
        if low in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if low == "title":
            self._in_title = True
        elif low == "pre":
            self._in_pre = True
            self._current_code = []
            self.text_parts.append("\n")
        elif low in {"h1", "h2", "h3", "h4"}:
            self._in_heading = True
            self._current_heading = []
            self.text_parts.append("\n")
        elif low == "a":
            href = attr.get("href", "").strip()
            if href and not href.startswith(("#", "javascript:", "mailto:")):
                self._link_href = urljoin(self.base_url, href) if self.base_url else href
                self._link_text = []
        elif low in self._BLOCK_TAGS:
            self.text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if low == "title":
            self._in_title = False
        elif low == "pre" and self._in_pre:
            self._in_pre = False
            snippet = "".join(self._current_code).strip()
            if len(snippet) >= 8:
                self.code_blocks.append(snippet[:1200])
            self._current_code = []
            self.text_parts.append("\n")
        elif low in {"h1", "h2", "h3", "h4"} and self._in_heading:
            self._in_heading = False
            heading = " ".join("".join(self._current_heading).split())
            if heading and len(heading) <= 180:
                self.headings.append(heading)
            self._current_heading = []
            self.text_parts.append("\n")
        elif low == "a" and self._link_href:
            label = " ".join("".join(self._link_text).split())
            self.links.append({"text": label[:120], "url": self._link_href})
            self._link_href = ""
            self._link_text = []
        elif low in self._BLOCK_TAGS:
            self.text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._in_pre:
            self._current_code.append(data)
        if self._in_heading:
            self._current_heading.append(data)
        if self._link_href:
            self._link_text.append(data)
        self.text_parts.append(data)

    def extracted_title(self) -> str:
        return " ".join("".join(self.title_parts).split())

    def extracted_text(self) -> str:
        raw = "".join(self.text_parts)
        lines = [" ".join(line.split()) for line in raw.splitlines()]
        return "\n".join(line for line in lines if line)

    def relevant_doc_links(self, limit: int = 10) -> list[dict[str, str]]:
        """Return deduplicated public documentation links ranked by relevance."""
        seen: set[str] = set()
        scored: list[tuple[int, dict[str, str]]] = []
        base_host = (urlparse(self.base_url).hostname or "").lower()
        for item in self.links:
            url = item["url"].split("#", 1)[0].strip()
            if not url or url in seen or not url.startswith(("http://", "https://")):
                continue
            low_ext = urlparse(url).path.lower()
            if low_ext.endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".pdf", ".zip", ".whl", ".tar.gz")):
                continue
            seen.add(url)
            hay = f"{item['text']} {url}".lower()
            score = sum(4 for kw in _DOC_LINK_KEYWORDS if kw in hay)
            link_host = (urlparse(url).hostname or "").lower()
            if base_host and link_host == base_host:
                score += 6
            _, trust = classify_source_url(url)
            score += trust // 15
            if score >= 8:
                scored.append((score, {"text": item["text"], "url": url}))
        scored.sort(key=lambda pair: (-pair[0], pair[1]["url"]))
        return [entry for _, entry in scored[: max(1, min(25, int(limit)))]]


def _fetch_json_public(url: str, timeout: int = 10, accept: str = "application/json") -> dict[str, Any]:
    safe_url, err = is_public_http_url(url)
    if err:
        return {"error": err, "status": 0, "url": url}
    req = Request(
        safe_url,
        headers={"User-Agent": _USER_AGENT, "Accept": accept, "Accept-Language": "en-US,en;q=0.9"},
    )
    opener = build_opener(_SafeRedirectHandler())
    try:
        with opener.open(req, timeout=max(2, min(20, int(timeout)))) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            body = resp.read(_MAX_JSON_BYTES + 1)
            if len(body) > _MAX_JSON_BYTES:
                return {"error": "JSON response exceeded size limit.", "status": status, "url": safe_url}
            parsed = json.loads(body.decode("utf-8", errors="replace"))
            return {"status": status, "url": str(resp.geturl() or safe_url), "data": parsed}
    except HTTPError as exc:
        return {"error": f"HTTP {exc.code}: {exc.reason}", "status": int(exc.code or 0), "url": safe_url}
    except (OSError, URLError, TimeoutError, ValueError) as exc:
        return {"error": f"{exc.__class__.__name__}: {exc}", "status": 0, "url": safe_url}


def fetch_pypi_package(package_name: str, timeout_seconds: int = 10) -> dict[str, Any]:
    """Fetch authoritative metadata, dependencies, Python compatibility, and doc URLs from PyPI."""
    pkg = re.sub(r"[^A-Za-z0-9._-]", "", package_name.strip())
    if not pkg:
        return {"error": "Package name is required.", "source_type": "official_docs"}
    url = f"https://pypi.org/pypi/{quote(pkg)}/json"
    res = _fetch_json_public(url, timeout=timeout_seconds)
    if res.get("error"):
        return {
            "package": pkg,
            "url": url,
            "status": res.get("status", 0),
            "error": res["error"],
            "source_type": "official_docs",
            "retrieved_at": utc_now_iso(),
        }
    data = res.get("data") or {}
    info = data.get("info") or {}
    raw_urls = info.get("project_urls") or {}
    project_urls: dict[str, str] = {}
    if info.get("home_page"):
        project_urls["Homepage"] = str(info["home_page"])
    if isinstance(raw_urls, dict):
        for k, v in raw_urls.items():
            if v and str(v).startswith(("http://", "https://")):
                project_urls[str(k)] = str(v)

    latest_ver = str(info.get("version") or "")
    releases = data.get("releases") or {}
    latest_upload = ""
    if latest_ver and isinstance(releases.get(latest_ver), list) and releases[latest_ver]:
        latest_upload = str(releases[latest_ver][0].get("upload_time_iso_8601") or "")

    reqs = [str(r) for r in (info.get("requires_dist") or [])[:40]]
    classifiers = [str(c) for c in (info.get("classifiers") or []) if "Python :: 3." in str(c) or "License" in str(c)][:15]
    return {
        "package": str(info.get("name") or pkg),
        "version": latest_ver,
        "released_at": latest_upload,
        "summary": str(info.get("summary") or "").strip(),
        "requires_python": str(info.get("requires_python") or "").strip(),
        "license": str(info.get("license") or "").strip()[:120],
        "install_command": f"pip install {info.get('name') or pkg}",
        "dependencies": reqs,
        "project_urls": project_urls,
        "classifiers": classifiers,
        "url": f"https://pypi.org/project/{quote(str(info.get('name') or pkg))}/",
        "api_url": url,
        "source_type": "official_docs",
        "verified": True,
        "retrieved_at": utc_now_iso(),
    }


def search_github_repositories(query: str, max_results: int = 4, timeout_seconds: int = 10) -> dict[str, Any]:
    """Search public GitHub repositories via official REST API (handles 403/429 rate limits cleanly)."""
    cleaned = " ".join(query.strip().split())
    if not cleaned:
        return {"results": [], "error": "Empty query.", "status": 0}
    url = "https://api.github.com/search/repositories?" + urlencode(
        {"q": cleaned, "per_page": max(1, min(8, int(max_results))), "sort": "stars"}
    )
    res = _fetch_json_public(url, timeout=timeout_seconds, accept="application/vnd.github+json")
    if res.get("error"):
        return {"results": [], "error": res["error"], "status": res.get("status", 0), "url": url}
    items = (res.get("data") or {}).get("items") or []
    results: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        results.append(
            {
                "title": f"GitHub: {item.get('full_name', '')}",
                "url": str(item.get("html_url") or ""),
                "snippet": str(item.get("description") or "").strip()[:400],
                "stars": int(item.get("stargazers_count") or 0),
                "language": str(item.get("language") or ""),
                "archived": bool(item.get("archived")),
                "updated_at": str(item.get("pushed_at") or item.get("updated_at") or ""),
                "default_branch": str(item.get("default_branch") or "main"),
                "source_type": "official_repo",
            }
        )
    return {"results": results, "status": res.get("status", 200), "url": url, "retrieved_at": utc_now_iso()}


def extract_version_mentions(text: str) -> list[str]:
    """Extract unique version numbers mentioned in technical documentation text."""
    seen: list[str] = []
    for match in _VERSION_RE.finditer(text or ""):
        ver = match.group(1)
        if ver not in seen:
            seen.append(ver)
        if len(seen) >= 12:
            break
    return seen


def analyze_source_findings(
    *,
    pypi_meta: dict[str, Any] | None = None,
    fetched_pages: list[dict[str, Any]] | None = None,
    github_repos: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compare multi-source findings, flag outdated/conflicting versions, and assign verification status."""
    pages = fetched_pages or []
    repos = github_repos or []
    conflicts: list[str] = []
    warnings: list[str] = []
    observed_versions: dict[str, list[str]] = {}

    canonical_ver = ""
    if pypi_meta and not pypi_meta.get("error") and pypi_meta.get("version"):
        canonical_ver = str(pypi_meta["version"]).strip()
        observed_versions[pypi_meta.get("url", "pypi")] = [canonical_ver]

    canonical_major_minor = ".".join(canonical_ver.split(".")[:2]) if canonical_ver else ""

    for page in pages:
        if page.get("error"):
            warnings.append(f"Failed source fetch ({page.get('url', '')}): {page['error']}")
            continue
        url = str(page.get("url", ""))
        content = f"{page.get('title', '')}\n{page.get('content', '')}"
        low = content.lower()
        found_vers = extract_version_mentions(content)
        if found_vers:
            observed_versions[url] = found_vers
            if canonical_major_minor:
                for fv in found_vers:
                    fv_mm = ".".join(fv.split(".")[:2])
                    if fv_mm != canonical_major_minor and _is_likely_same_library_version(fv_mm, canonical_major_minor):
                        conflicts.append(
                            f"Version discrepancy: PyPI reports latest '{canonical_ver}', while '{url}' mentions version '{fv}'."
                        )
                        break
        for marker in _DEPRECATION_MARKERS:
            if marker in low:
                warnings.append(f"Deprecation/maintenance notice ('{marker}') detected on {url}.")
                break

    for repo in repos:
        if repo.get("archived"):
            warnings.append(f"Repository {repo.get('url')} is marked ARCHIVED on GitHub.")

    verified_pages = [p for p in pages if not p.get("error") and p.get("content")]
    official_verified = any(p.get("source_type") in {"official_docs", "official_repo"} for p in verified_pages)
    if pypi_meta and not pypi_meta.get("error"):
        official_verified = True

    if conflicts:
        status = "conflicting"
    elif official_verified and verified_pages:
        status = "verified"
    elif verified_pages or (pypi_meta and not pypi_meta.get("error")):
        status = "partial"
    else:
        status = "unverified"

    return {
        "verification_status": status,
        "canonical_version": canonical_ver,
        "observed_versions": observed_versions,
        "conflicts": conflicts,
        "warnings": warnings,
        "verified_page_count": len(verified_pages),
    }


def _is_likely_same_library_version(a_mm: str, b_mm: str) -> bool:
    """Filter out unrelated Python runtime versions (e.g. 3.11 vs library 1.0) during conflict checks."""
    try:
        am, an = (int(x) for x in a_mm.split(".")[:2])
        bm, bn = (int(x) for x in b_mm.split(".")[:2])
    except ValueError:
        return False
    if am == 3 and bm != 3:
        return False
    return abs(am - bm) <= 2


def infer_package_candidate(topic: str) -> str:
    """Heuristically extract a likely PyPI package identifier when the topic names one."""
    cleaned = topic.strip()
    m = re.search(r"\b(python-[a-z0-9_-]+|py[a-z0-9_-]{2,}|[a-z0-9]+-[a-z0-9_-]+)\b", cleaned, re.IGNORECASE)
    if m:
        return m.group(1).lower()
    tokens = [
        t.lower() for t in re.findall(r"[A-Za-z][A-Za-z0-9_.-]{1,}", cleaned)
        if t.lower() not in {
            "python", "library", "package", "module", "api", "sdk", "docs", "documentation",
            "how", "does", "work", "works", "learn", "use", "integrate", "automate", "with",
            "for", "into", "your", "architecture", "the", "official", "latest", "research",
            "install", "tutorial", "example", "examples", "guide", "about",
        }
    ]
    return tokens[0] if len(tokens) == 1 else ""
