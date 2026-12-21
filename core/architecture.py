"""Persistent architectural knowledge store separate from conversation chat history."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any

from core.codebase import CodebaseIndex, get_codebase_index
from core.memory import MemoryStore

VALID_CATEGORIES = frozenset(
    {
        "index",
        "implementation",
        "discovery",
        "limitation",
        "error_pattern",
        "decision",
        "tech_knowledge",
        "impl_spec",
    }
)
VALID_VERIFICATION_STATUSES = frozenset({"verified", "partial", "unverified", "conflicting"})


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _freshness_info(retrieved_at: str, ttl_days: int, verification_status: str) -> dict[str, Any]:
    age_days = 0.0
    is_stale = False
    if retrieved_at:
        try:
            ts = datetime.fromisoformat(retrieved_at.replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            age_days = max(0.0, (datetime.now(timezone.utc) - ts).total_seconds() / 86400.0)
            is_stale = age_days > max(1, int(ttl_days))
        except ValueError:
            is_stale = True
    needs_revalidation = is_stale or verification_status in {"unverified", "conflicting"}
    return {
        "age_days": round(age_days, 2),
        "ttl_days": int(ttl_days),
        "is_stale": is_stale,
        "needs_revalidation": needs_revalidation,
    }


def _slug(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_]+", "_", text.strip().lower()).strip("_")
    return cleaned[:48] or "entry"


class ArchitectureKnowledgeStore:
    """Retains project architecture maps, implementation locations, limitations, and error patterns."""

    def __init__(self, memory: MemoryStore | None = None) -> None:
        self._owns_memory = memory is None
        self.memory = memory or MemoryStore()

    def close(self) -> None:
        if self._owns_memory:
            self.memory.close()

    def sync_with_codebase(
        self,
        index: CodebaseIndex | None = None,
        capability_records: list[dict[str, Any]] | None = None,
        force: bool = False,
    ) -> bool:
        """Refresh stored architecture snapshot & implementation entries when source files change."""
        idx = index or get_codebase_index()
        idx.refresh()
        fp = idx.fingerprint
        existing = self.memory.get_architecture_entry("arch:snapshot")
        if not force and existing and existing.get("source_fingerprint") == fp:
            return False

        overview = idx.get_overview(
            capability_count=len(capability_records) if capability_records is not None else None
        )
        subsystem_lines: list[str] = []
        all_modules: list[str] = []
        for sub in overview.get("subsystems", []):
            mod_names = [m["path"] for m in sub.get("modules", [])]
            all_modules.extend(mod_names)
            subsystem_lines.append(f"- {sub['title']}: {', '.join(mod_names)}")
            self.memory.set_architecture_entry(
                key=f"impl:{sub['subsystem']}",
                category="implementation",
                title=sub["title"],
                content="; ".join(
                    f"{m['path']} ({m['lines']}L): {m['summary']} [symbols: {', '.join(m['key_symbols'][:6])}]"
                    for m in sub.get("modules", [])
                ),
                related_modules=mod_names,
                source_fingerprint=fp,
            )

        if capability_records is not None:
            by_mod: dict[str, list[str]] = {}
            for rec in capability_records:
                if rec.get("status") != "active":
                    continue
                mod = str(rec.get("implementation") or rec.get("module") or "runtime")
                by_mod.setdefault(mod, []).append(str(rec.get("name") or rec.get("id", "")).split(".")[-1])
            cap_summary = "; ".join(f"{mod}: {', '.join(fns)}" for mod, fns in sorted(by_mod.items()))
            self.memory.set_architecture_entry(
                key="arch:capability_map",
                category="index",
                title="Module to Capability Registry Map",
                content=cap_summary or "No capabilities synchronized.",
                related_modules=sorted(by_mod),
                source_fingerprint=fp,
            )

        health = overview.get("health", {})
        snapshot_text = (
            f"Repo root: {overview['repo_root']} | Files: {overview['total_project_files']} | "
            f"Python modules: {overview['total_python_modules']} | Healthy imports: {health.get('healthy')}\n"
            + "\n".join(subsystem_lines)
        )
        self.memory.set_architecture_entry(
            key="arch:snapshot",
            category="index",
            title="Ultron Backend Architecture Snapshot",
            content=snapshot_text,
            related_modules=all_modules[:40],
            source_fingerprint=fp,
        )
        return True

    def record(
        self,
        title: str,
        content: str,
        category: str = "discovery",
        related_modules: list[str] | None = None,
        key: str = "",
        source_fingerprint: str = "",
    ) -> dict[str, Any]:
        """Store or update an architectural knowledge item cleanly."""
        cat = category.strip().lower()
        if cat not in VALID_CATEGORIES:
            return {"error": f"Invalid category '{category}'. Choose from: {', '.join(sorted(VALID_CATEGORIES))}."}
        cleaned_title = title.strip()
        cleaned_content = content.strip()
        if not cleaned_title or not cleaned_content:
            return {"error": "Both title and content are required."}
        entry_key = key.strip() or f"{cat}:{_slug(cleaned_title)}"
        self.memory.set_architecture_entry(
            key=entry_key,
            category=cat,
            title=cleaned_title,
            content=cleaned_content,
            related_modules=related_modules,
            source_fingerprint=source_fingerprint,
        )
        return self.memory.get_architecture_entry(entry_key) or {"key": entry_key, "status": "saved"}

    def record_error_pattern(
        self,
        tool_name: str,
        error_text: str,
        *,
        context: str = "",
        resolution: str = "",
    ) -> None:
        """Persist a technical error pattern or workaround without touching chat history."""
        digest = hashlib.sha256(f"{tool_name}:{error_text[:200]}".encode("utf-8")).hexdigest()[:10]
        key = f"err:{_slug(tool_name)}:{digest}"
        body = f"Tool: {tool_name}\nError: {error_text.strip()[:500]}"
        if context:
            body += f"\nContext: {context.strip()[:400]}"
        if resolution:
            body += f"\nResolution: {resolution.strip()[:500]}"
        self.memory.set_architecture_entry(
            key=key,
            category="error_pattern",
            title=f"Error pattern in {tool_name}",
            content=body,
            related_modules=[tool_name],
        )

    def retrieve_relevant(
        self,
        query: str = "",
        category: str = "",
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Retrieve relevant architectural entries ranked by token overlap."""
        all_entries = self.memory.search_architecture_entries(query="", category=category, limit=100)
        q = query.strip()
        if not q:
            return all_entries[: max(1, min(30, int(limit)))]

        tokens = [
            tok for tok in re.findall(r"[a-z0-9_]+", q.lower())
            if len(tok) >= 3 and tok not in {"the", "and", "your", "how", "what", "does", "work", "with", "for"}
        ]
        if not tokens:
            return all_entries[: max(1, min(30, int(limit)))]

        scored: list[tuple[int, dict[str, Any]]] = []
        for entry in all_entries:
            mods = " ".join(entry.get("related_modules") or [])
            hay = f"{entry.get('key', '')} {entry.get('title', '')} {mods} {entry.get('content', '')}".lower()
            score = sum(3 if tok in (entry.get("title", "").lower() + " " + mods.lower()) else (1 if tok in hay else 0) for tok in tokens)
            if score > 0:
                scored.append((score, entry))
        scored.sort(key=lambda pair: (-pair[0], pair[1].get("updated_at", "")))
        return [item for _, item in scored[: max(1, min(30, int(limit)))]]

    def save_technical_knowledge(
        self,
        topic: str,
        payload: dict[str, Any],
        *,
        related_modules: list[str] | None = None,
        ttl_days: int = 30,
        source_fingerprint: str = "",
    ) -> dict[str, Any]:
        """Persist structured technical research knowledge with sources, verification status, and freshness TTL."""
        cleaned_topic = topic.strip()
        if not cleaned_topic:
            return {"error": "Topic is required."}
        ver_status = str(payload.get("verification_status", "partial")).strip().lower()
        if ver_status not in VALID_VERIFICATION_STATUSES:
            ver_status = "partial"

        retrieved_at = str(payload.get("retrieved_at") or _utc_now())
        record: dict[str, Any] = {
            "topic": cleaned_topic,
            "summary": str(payload.get("summary", "")).strip(),
            "how_it_works": str(payload.get("how_it_works", "")).strip(),
            "dependencies": list(payload.get("dependencies") or []),
            "installation": str(payload.get("installation", "")).strip(),
            "key_apis": list(payload.get("key_apis") or []),
            "auth_requirements": str(payload.get("auth_requirements", "none")).strip(),
            "io_formats": str(payload.get("io_formats", "")).strip(),
            "config_requirements": str(payload.get("config_requirements", "")).strip(),
            "examples": list(payload.get("examples") or []),
            "error_conditions": list(payload.get("error_conditions") or []),
            "version_compatibility": str(payload.get("version_compatibility", "")).strip(),
            "security_and_limitations": str(payload.get("security_and_limitations", "")).strip(),
            "ultron_integration": str(payload.get("ultron_integration", "")).strip(),
            "sources": list(payload.get("sources") or []),
            "conflicts_and_warnings": list(payload.get("conflicts_and_warnings") or []),
            "unverified_notes": list(payload.get("unverified_notes") or []),
            "verification_status": ver_status,
            "retrieved_at": retrieved_at,
            "ttl_days": max(1, min(365, int(ttl_days))),
        }
        key = f"tech:{_slug(cleaned_topic)}"
        encoded = json.dumps(record, ensure_ascii=False)
        self.memory.set_architecture_entry(
            key=key,
            category="tech_knowledge",
            title=cleaned_topic,
            content=encoded,
            related_modules=related_modules or [],
            source_fingerprint=source_fingerprint,
        )
        return self.get_technical_knowledge(cleaned_topic) or {"key": key, "status": "saved"}

    def _hydrate_structured_entry(self, entry: dict[str, Any]) -> dict[str, Any]:
        raw_content = entry.get("content", "")
        parsed: dict[str, Any] = {}
        if isinstance(raw_content, str) and raw_content.strip().startswith("{"):
            try:
                loaded = json.loads(raw_content)
                if isinstance(loaded, dict):
                    parsed = loaded
            except json.JSONDecodeError:
                parsed = {}
        out = dict(entry)
        out["data"] = parsed
        if parsed:
            ver_status = str(parsed.get("verification_status", "unverified"))
            retrieved_at = str(parsed.get("retrieved_at") or entry.get("updated_at") or "")
            ttl = int(parsed.get("ttl_days") or 30)
            fresh = _freshness_info(retrieved_at, ttl, ver_status)
            out["verification_status"] = ver_status
            out["retrieved_at"] = retrieved_at
            out.update(fresh)
        return out

    def get_technical_knowledge(
        self,
        topic_or_key: str,
        *,
        include_stale: bool = True,
    ) -> dict[str, Any] | None:
        """Retrieve one structured technical knowledge record with freshness flags."""
        cleaned = topic_or_key.strip()
        if not cleaned:
            return None
        direct = self.memory.get_architecture_entry(cleaned if cleaned.startswith("tech:") else f"tech:{_slug(cleaned)}")
        if direct is not None:
            hydrated = self._hydrate_structured_entry(direct)
            if include_stale or not hydrated.get("is_stale"):
                return hydrated
            return None
        matches = self.list_technical_knowledge(query=cleaned, category="tech_knowledge", include_stale=include_stale, limit=1)
        return matches[0] if matches else None

    def save_implementation_spec(
        self,
        feature_name: str,
        spec: dict[str, Any],
        *,
        related_modules: list[str] | None = None,
        source_fingerprint: str = "",
    ) -> dict[str, Any]:
        """Persist a Phase-3-ready structured implementation specification."""
        name = feature_name.strip()
        if not name:
            return {"error": "feature_name is required."}
        ver_status = str(spec.get("verification_status", "partial")).strip().lower()
        if ver_status not in VALID_VERIFICATION_STATUSES:
            ver_status = "partial"
        record: dict[str, Any] = {
            "feature_name": name,
            "user_objective": str(spec.get("user_objective", "")).strip(),
            "required_functionality": list(spec.get("required_functionality") or []),
            "existing_modules_to_modify": list(spec.get("existing_modules_to_modify") or []),
            "new_modules_needed": list(spec.get("new_modules_needed") or []),
            "required_dependencies": list(spec.get("required_dependencies") or []),
            "api_and_auth": str(spec.get("api_and_auth", "")).strip(),
            "integration_points": list(spec.get("integration_points") or []),
            "expected_io": str(spec.get("expected_io", "")).strip(),
            "testing_requirements": list(spec.get("testing_requirements") or []),
            "risks_and_limitations": list(spec.get("risks_and_limitations") or []),
            "documentation_sources": list(spec.get("documentation_sources") or []),
            "linked_knowledge_key": str(spec.get("linked_knowledge_key", "")).strip(),
            "verification_status": ver_status,
            "retrieved_at": str(spec.get("retrieved_at") or _utc_now()),
            "ttl_days": max(1, min(365, int(spec.get("ttl_days") or 30))),
        }
        mods = sorted(
            set(related_modules or [])
            | {str(m) for m in record["existing_modules_to_modify"] if m}
            | {str(m) for m in record["new_modules_needed"] if m}
        )
        key = f"spec:{_slug(name)}"
        self.memory.set_architecture_entry(
            key=key,
            category="impl_spec",
            title=name,
            content=json.dumps(record, ensure_ascii=False),
            related_modules=mods,
            source_fingerprint=source_fingerprint,
        )
        return self.get_implementation_spec(name) or {"key": key, "status": "saved"}

    def get_implementation_spec(self, feature_or_key: str) -> dict[str, Any] | None:
        """Retrieve a persisted implementation specification by name, key, or keyword."""
        cleaned = feature_or_key.strip()
        if not cleaned:
            return None
        direct = self.memory.get_architecture_entry(cleaned if cleaned.startswith("spec:") else f"spec:{_slug(cleaned)}")
        if direct is not None:
            return self._hydrate_structured_entry(direct)
        matches = self.list_technical_knowledge(query=cleaned, category="impl_spec", include_stale=True, limit=1)
        return matches[0] if matches else None

    def list_technical_knowledge(
        self,
        query: str = "",
        category: str = "tech_knowledge",
        include_stale: bool = True,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """List stored technical knowledge or implementation specifications ranked by query relevance."""
        cat = category.strip().lower()
        entries = self.memory.search_architecture_entries(query="", category=cat, limit=100)
        hydrated = [self._hydrate_structured_entry(e) for e in entries]
        if not include_stale:
            hydrated = [e for e in hydrated if not e.get("is_stale")]
        q = query.strip()
        if not q:
            return hydrated[: max(1, min(50, int(limit)))]

        tokens = [
            tok for tok in re.findall(r"[a-z0-9_]+", q.lower())
            if len(tok) >= 2 and tok not in {"the", "and", "how", "what", "does", "work", "with", "for", "api", "use", "learn", "about"}
        ]
        if not tokens:
            tokens = [q.lower()]
        scored: list[tuple[int, dict[str, Any]]] = []
        for item in hydrated:
            mods = " ".join(item.get("related_modules") or [])
            title_low = str(item.get("title", "")).lower()
            hay = f"{item.get('key', '')} {title_low} {mods} {item.get('content', '')}".lower()
            score = 0
            for tok in tokens:
                if tok in title_low:
                    score += 5
                elif tok in mods.lower():
                    score += 3
                elif tok in hay:
                    score += 1
            if score > 0:
                scored.append((score, item))
        scored.sort(key=lambda pair: (-pair[0], pair[1].get("updated_at", "")))
        return [item for _, item in scored[: max(1, min(50, int(limit)))]]

    def record_recovery_pattern(
        self,
        source_component: str,
        failure_kind: str,
        recovery_action: str,
        *,
        outcome: str = "recovered",
    ) -> None:
        """Persist a verified research/provider error recovery pattern."""
        self.record_error_pattern(
            source_component,
            failure_kind,
            resolution=f"{recovery_action} (outcome={outcome})",
        )
