"""Autonomous learning, multi-provider technical research, and persistent specification tools."""

from __future__ import annotations

import re
from typing import Any

from core.architecture import ArchitectureKnowledgeStore
from core.capabilities import get_live_capabilities
from core.codebase import get_codebase_index
from core.paths import get_bundle_dir, get_source_repo_dir
from core.research import (
    analyze_source_findings,
    classify_source_url,
    fetch_pypi_package,
    infer_package_candidate,
    search_github_repositories,
    utc_now_iso,
)
from tools.web_research import fetch_webpage, multi_provider_search

_STOPWORDS = frozenset(
    {
        "ultron", "please", "learn", "how", "the", "this", "that", "what", "with", "for",
        "into", "your", "from", "about", "does", "work", "works", "want", "need", "find",
        "out", "research", "investigate", "can", "you", "and", "are", "use", "using",
        "integrate", "integration", "automate", "architecture", "remember", "explain",
        "library", "package", "module", "tool", "feature", "create", "build", "write",
        "python", "api", "sdk", "docs", "documentation", "official", "latest",
    }
)


def _inspect_root():
    repo = get_source_repo_dir()
    return repo.resolve() if repo is not None else get_bundle_dir().resolve()


def _extract_topic_terms(text: str) -> list[str]:
    terms: list[str] = []
    for tok in re.findall(r"[A-Za-z][A-Za-z0-9_.-]{2,}", text or ""):
        low = tok.lower().strip(".-_")
        if low and low not in _STOPWORDS and low not in terms:
            terms.append(low)
    return terms[:8]


def detect_knowledge_gaps(request: str) -> dict[str, Any]:
    """Analyze a request against live capabilities, codebase, and stored technical knowledge.

    Determines what Ultron already supports, whether fresh verified technical knowledge or
    an implementation spec is already cached, and whether external research is required.

    Args:
        request: Natural-language user request or technical topic.

    Returns:
        Structured gap analysis with existing_capabilities, cached_knowledge, stale_entries, and needs_research flag.
    """
    cleaned = request.strip()
    terms = _extract_topic_terms(cleaned)
    caps = get_live_capabilities(query="", include_retired=False, refresh=False)
    matched_caps: list[dict[str, str]] = []
    for rec in caps:
        if rec.get("status") != "active":
            continue
        hay = f"{rec.get('name', '')} {rec.get('module', '')} {rec.get('description', '')}".lower()
        if any(t in hay for t in terms):
            matched_caps.append(
                {
                    "id": str(rec.get("id", "")),
                    "module": str(rec.get("module", "")),
                    "description": str(rec.get("description", "")),
                }
            )
            if len(matched_caps) >= 12:
                break

    idx = get_codebase_index(_inspect_root())
    code_hits = [
        {"path": item["path"], "summary": item["summary"], "score": item["score"]}
        for term in terms[:3]
        for item in idx.locate_implementation(term, limit=2)
    ]
    seen_paths: set[str] = set()
    unique_code_hits: list[dict[str, Any]] = []
    for ch in code_hits:
        if ch["path"] not in seen_paths:
            seen_paths.add(ch["path"])
            unique_code_hits.append(ch)

    store = ArchitectureKnowledgeStore()
    try:
        cached_tech = store.list_technical_knowledge(query=cleaned, category="tech_knowledge", include_stale=True, limit=5)
        cached_specs = store.list_technical_knowledge(query=cleaned, category="impl_spec", include_stale=True, limit=5)
    finally:
        store.close()

    fresh_tech = [
        {"key": e["key"], "title": e["title"], "verification_status": e.get("verification_status"), "age_days": e.get("age_days")}
        for e in cached_tech
        if not e.get("needs_revalidation")
    ]
    stale_tech = [
        {"key": e["key"], "title": e["title"], "verification_status": e.get("verification_status"), "age_days": e.get("age_days")}
        for e in cached_tech
        if e.get("needs_revalidation")
    ]
    specs_summary = [
        {"key": e["key"], "title": e["title"], "verification_status": e.get("verification_status"), "is_stale": e.get("is_stale")}
        for e in cached_specs
    ]

    pkg_guess = infer_package_candidate(cleaned)
    needs_research = (not fresh_tech) and (not matched_caps or bool(stale_tech))
    if stale_tech:
        recommended_action = "Revalidate stale/conflicting cached knowledge via research_technology()."
    elif fresh_tech:
        recommended_action = "Reuse existing verified technical knowledge from ArchitectureKnowledgeStore before researching again."
    elif not matched_caps:
        recommended_action = "Knowledge and capability gap detected: call research_technology() on official documentation, then save_learned_knowledge() and save_implementation_spec()."
    else:
        recommended_action = "Existing capabilities may cover part of this request; verify whether external technical docs are still needed."

    return {
        "request": cleaned,
        "topic_terms": terms,
        "inferred_package": pkg_guess,
        "existing_capabilities": matched_caps,
        "related_code_modules": unique_code_hits[:6],
        "fresh_cached_knowledge": fresh_tech,
        "stale_or_conflicting_knowledge": stale_tech,
        "cached_implementation_specs": specs_summary,
        "needs_external_research": needs_research,
        "recommended_action": recommended_action,
    }


def lookup_pypi_package(package_name: str, timeout_seconds: int = 10) -> dict[str, Any]:
    """Retrieve authoritative version, dependencies, Python compatibility, and docs URLs from PyPI.

    Args:
        package_name: PyPI distribution name such as 'python-pptx', 'httpx', or 'pytesseract'.
        timeout_seconds: Network timeout in seconds (2-20).

    Returns:
        Structured PyPI metadata dictionary including install_command, dependencies, and project_urls.
    """
    return fetch_pypi_package(package_name, timeout_seconds=timeout_seconds)


def research_technology(
    topic: str,
    package_name: str = "",
    include_github: bool = True,
    follow_doc_links: bool = True,
    max_pages: int = 3,
    timeout_seconds: int = 10,
) -> dict[str, Any]:
    """Run resilient multi-provider technical research, fetch primary docs, follow links, and detect conflicts.

    Prioritizes official documentation (PyPI, ReadTheDocs, docs.*, developer.*, GitHub),
    never treats snippets alone as verified, follows relevant doc links, checks version
    discrepancies/deprecations across sources, and logs provider recovery patterns.

    Args:
        topic: Technology, API, library, or technical integration to investigate.
        package_name: Optional explicit PyPI package name for authoritative metadata lookup.
        include_github: Search GitHub public repositories if helpful or as fallback.
        follow_doc_links: Follow top relevant documentation links discovered on primary pages.
        max_pages: Maximum documentation pages to fetch and analyze (1-5).
        timeout_seconds: Per-request network timeout in seconds (2-15).

    Returns:
        Complete verified research bundle including sources, fetched pages, code blocks, conflicts, and status.
    """
    cleaned = topic.strip()
    if not cleaned:
        return {"error": "Research topic must not be empty.", "verification_status": "unverified"}

    page_cap = max(1, min(5, int(max_pages)))
    timeout = max(2, min(15, int(timeout_seconds)))
    providers_attempted: list[dict[str, Any]] = []
    recovery_events: list[str] = []

    pkg_target = package_name.strip() or infer_package_candidate(cleaned)
    pypi_meta: dict[str, Any] | None = None
    candidate_urls: list[tuple[int, str]] = []
    seen_urls: set[str] = set()

    def _enqueue(url: str, bonus: int = 0) -> None:
        u = (url or "").strip().split("#", 1)[0]
        if not u or u in seen_urls or not u.startswith(("http://", "https://")):
            return
        seen_urls.add(u)
        _, prio = classify_source_url(u)
        candidate_urls.append((prio + bonus, u))

    if pkg_target:
        pypi_meta = fetch_pypi_package(pkg_target, timeout_seconds=timeout)
        providers_attempted.append(
            {
                "provider": "pypi_json_api",
                "target": pkg_target,
                "status": 200 if not pypi_meta.get("error") else pypi_meta.get("status", 0),
                "error": str(pypi_meta.get("error") or ""),
            }
        )
        if not pypi_meta.get("error"):
            for label, u in (pypi_meta.get("project_urls") or {}).items():
                low_label = label.lower()
                if any(k in low_label for k in ("doc", "guide", "reference", "home")):
                    _enqueue(u, bonus=20)
                elif any(k in low_label for k in ("repo", "source", "github")):
                    _enqueue(u, bonus=10)
            _enqueue(str(pypi_meta.get("url") or ""), bonus=12)

    search_out = multi_provider_search(
        f"{cleaned} official documentation",
        max_results=6,
        timeout_seconds=min(12, timeout),
        include_github=include_github,
    )
    providers_attempted.extend(search_out.get("providers_attempted") or [])
    recovery_events.extend(search_out.get("recovery_events") or [])
    snippet_results = list(search_out.get("results") or [])
    github_repos = [r for r in snippet_results if r.get("provider") == "github_api" or "github.com/" in str(r.get("url", ""))]

    for res in snippet_results:
        _enqueue(str(res.get("url") or ""))

    if include_github and not github_repos:
        gh = search_github_repositories(cleaned, max_results=3, timeout_seconds=timeout)
        providers_attempted.append(
            {"provider": "github_api", "status": gh.get("status", 0), "count": len(gh.get("results") or []), "error": str(gh.get("error") or "")}
        )
        if gh.get("results"):
            github_repos = list(gh["results"])
            for repo in github_repos[:2]:
                _enqueue(str(repo.get("url") or ""), bonus=5)

    candidate_urls.sort(key=lambda pair: (-pair[0], pair[1]))
    fetched_pages: list[dict[str, Any]] = []
    followed_urls: set[str] = set()
    to_fetch = [u for _, u in candidate_urls]

    idx = 0
    while idx < len(to_fetch) and len([p for p in fetched_pages if not p.get("error")]) < page_cap:
        url = to_fetch[idx]
        idx += 1
        if url in followed_urls:
            continue
        followed_urls.add(url)
        page = fetch_webpage(
            url,
            max_chars=5500,
            timeout_seconds=timeout,
            include_links=follow_doc_links,
            include_code_blocks=True,
        )
        fetched_pages.append(page)
        if page.get("error"):
            recovery_events.append(f"Skipped failed page {url} ({page['error']}); continuing to next ranked source.")
            continue
        if follow_doc_links and len(to_fetch) < page_cap + 6:
            for link in (page.get("doc_links") or [])[:4]:
                lu = str(link.get("url") or "").split("#", 1)[0]
                if lu and lu not in followed_urls and lu not in to_fetch:
                    to_fetch.append(lu)
        if idx >= page_cap + 4:
            break

    analysis = analyze_source_findings(
        pypi_meta=pypi_meta,
        fetched_pages=fetched_pages,
        github_repos=github_repos,
    )

    if recovery_events:
        store = ArchitectureKnowledgeStore()
        try:
            for evt in recovery_events[:3]:
                store.record_recovery_pattern(
                    "tools.tech_learning.research_technology",
                    f"Research fallback during '{cleaned}'",
                    evt,
                    outcome=analysis["verification_status"],
                )
        finally:
            store.close()

    compact_pages = [
        {
            "url": p.get("url", ""),
            "title": p.get("title", ""),
            "source_type": p.get("source_type", "unknown"),
            "verified": bool(p.get("verified")),
            "retrieved_at": p.get("retrieved_at", ""),
            "headings": (p.get("headings") or [])[:10],
            "content": str(p.get("content") or "")[:3500],
            "code_blocks": (p.get("code_blocks") or [])[:4],
            "doc_links": (p.get("doc_links") or [])[:6],
            "error": p.get("error", ""),
        }
        for p in fetched_pages
    ]

    return {
        "topic": cleaned,
        "package_name": pkg_target,
        "verification_status": analysis["verification_status"],
        "canonical_version": analysis["canonical_version"],
        "conflicts": analysis["conflicts"],
        "warnings": analysis["warnings"],
        "retrieved_at": utc_now_iso(),
        "providers_attempted": providers_attempted,
        "recovery_events": recovery_events,
        "pypi_metadata": pypi_meta,
        "github_repositories": github_repos[:4],
        "fetched_pages": compact_pages,
        "snippet_only_results": [
            {"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("snippet", ""), "source_type": r.get("source_type", "")}
            for r in snippet_results[:6]
            if r.get("url") not in followed_urls
        ],
    }


def save_learned_knowledge(
    topic: str,
    summary: str,
    how_it_works: str,
    dependencies: list[str],
    installation: str,
    key_apis: list[str],
    auth_requirements: str = "none",
    io_formats: str = "",
    config_requirements: str = "",
    examples: list[str] | None = None,
    error_conditions: list[str] | None = None,
    version_compatibility: str = "",
    security_and_limitations: str = "",
    ultron_integration: str = "",
    sources: list[str] | None = None,
    conflicts_and_warnings: list[str] | None = None,
    unverified_notes: list[str] | None = None,
    verification_status: str = "partial",
    related_modules: list[str] | None = None,
    ttl_days: int = 30,
) -> dict[str, Any]:
    """Persist structured technical knowledge into ArchitectureKnowledgeStore for reuse across restarts.

    Args:
        topic: Technology, API, or library name (e.g. 'python-pptx', 'Spotify API').
        summary: What the technology does.
        how_it_works: Concise technical explanation of its architecture/workflow.
        dependencies: Required Python packages or system prerequisites.
        installation: Exact verified install command(s).
        key_apis: Important functions, classes, endpoints, or signatures.
        auth_requirements: Authentication flow/keys required (or 'none').
        io_formats: Input and output formats.
        config_requirements: Environment variables or config prerequisites.
        examples: Minimal working usage examples.
        error_conditions: Common failure modes or HTTP/runtime errors.
        version_compatibility: Latest verified version and Python/OS requirements.
        security_and_limitations: Security considerations and operational limits.
        ultron_integration: How this integrates cleanly with Ultron's backend architecture.
        sources: Source documentation URLs actually fetched/verified.
        conflicts_and_warnings: Detected version discrepancies or deprecation warnings.
        unverified_notes: Claims that remain assumed or unverified.
        verification_status: One of verified, partial, unverified, conflicting.
        related_modules: Related Ultron repository module paths.
        ttl_days: Freshness window in days before revalidation is recommended (default 30).

    Returns:
        Saved knowledge record with key, verification_status, retrieved_at, and freshness info.
    """
    store = ArchitectureKnowledgeStore()
    try:
        idx = get_codebase_index(_inspect_root())
        return store.save_technical_knowledge(
            topic,
            {
                "summary": summary,
                "how_it_works": how_it_works,
                "dependencies": dependencies,
                "installation": installation,
                "key_apis": key_apis,
                "auth_requirements": auth_requirements,
                "io_formats": io_formats,
                "config_requirements": config_requirements,
                "examples": examples or [],
                "error_conditions": error_conditions or [],
                "version_compatibility": version_compatibility,
                "security_and_limitations": security_and_limitations,
                "ultron_integration": ultron_integration,
                "sources": sources or [],
                "conflicts_and_warnings": conflicts_and_warnings or [],
                "unverified_notes": unverified_notes or [],
                "verification_status": verification_status,
                "retrieved_at": utc_now_iso(),
                "ttl_days": ttl_days,
            },
            related_modules=related_modules,
            ttl_days=ttl_days,
            source_fingerprint=idx.fingerprint,
        )
    finally:
        store.close()


def get_learned_knowledge(
    query: str = "",
    include_stale: bool = True,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Retrieve stored technical knowledge summaries and freshness metadata before re-researching.

    Args:
        query: Optional technology/topic substring or natural-language query.
        include_stale: Include entries past their freshness TTL (flagged with is_stale=True).
        limit: Maximum entries to return (1-50).

    Returns:
        Stored technical knowledge entries with sources, verification_status, age_days, and needs_revalidation.
    """
    store = ArchitectureKnowledgeStore()
    try:
        return store.list_technical_knowledge(
            query=query, category="tech_knowledge", include_stale=include_stale, limit=limit
        )
    finally:
        store.close()


def save_implementation_spec(
    feature_name: str,
    user_objective: str,
    required_functionality: list[str],
    existing_modules_to_modify: list[str],
    new_modules_needed: list[str],
    required_dependencies: list[str],
    api_and_auth: str,
    integration_points: list[str],
    expected_io: str,
    testing_requirements: list[str],
    risks_and_limitations: list[str],
    documentation_sources: list[str],
    linked_knowledge_key: str = "",
    verification_status: str = "partial",
) -> dict[str, Any]:
    """Persist a structured Phase-3-ready implementation specification derived from research.

    Args:
        feature_name: Short name for the planned capability/integration.
        user_objective: Clear statement of the user's goal.
        required_functionality: Required behaviors/operations.
        existing_modules_to_modify: Existing Ultron modules that may require edits.
        new_modules_needed: Proposed new modules (e.g. 'tools/pptx_ops.py').
        required_dependencies: PyPI packages or OS tools required.
        api_and_auth: Key APIs, endpoints, and authentication requirements.
        integration_points: How this plugs into Ultron (tools/, CapabilityRegistry, SafetyGate, etc.).
        expected_io: Input/output schemas and formats.
        testing_requirements: Automated and real E2E tests needed in Phase 3.
        risks_and_limitations: Security, rate-limit, compatibility, or operational risks.
        documentation_sources: Primary official source URLs supporting the spec.
        linked_knowledge_key: Optional 'tech:<slug>' key linking back to saved research.
        verification_status: One of verified, partial, unverified, conflicting.

    Returns:
        Persisted implementation specification record.
    """
    store = ArchitectureKnowledgeStore()
    try:
        idx = get_codebase_index(_inspect_root())
        return store.save_implementation_spec(
            feature_name,
            {
                "user_objective": user_objective,
                "required_functionality": required_functionality,
                "existing_modules_to_modify": existing_modules_to_modify,
                "new_modules_needed": new_modules_needed,
                "required_dependencies": required_dependencies,
                "api_and_auth": api_and_auth,
                "integration_points": integration_points,
                "expected_io": expected_io,
                "testing_requirements": testing_requirements,
                "risks_and_limitations": risks_and_limitations,
                "documentation_sources": documentation_sources,
                "linked_knowledge_key": linked_knowledge_key,
                "verification_status": verification_status,
                "retrieved_at": utc_now_iso(),
            },
            source_fingerprint=idx.fingerprint,
        )
    finally:
        store.close()


def get_implementation_spec(feature_or_query: str = "") -> dict[str, Any]:
    """Retrieve a saved Phase-3 implementation specification by name or query.

    Args:
        feature_or_query: Feature name, 'spec:<slug>' key, or empty string to list recent specs.

    Returns:
        Matching implementation specification or list of available specs.
    """
    store = ArchitectureKnowledgeStore()
    try:
        if not feature_or_query.strip():
            specs = store.list_technical_knowledge(query="", category="impl_spec", include_stale=True, limit=20)
            return {"count": len(specs), "specs": specs}
        spec = store.get_implementation_spec(feature_or_query)
        return spec if spec is not None else {"error": f"No implementation spec found matching '{feature_or_query}'."}
    finally:
        store.close()
