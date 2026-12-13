"""Persistent architectural knowledge store separate from conversation chat history."""

from __future__ import annotations

import hashlib
import re
from typing import Any

from core.codebase import CodebaseIndex, get_codebase_index
from core.memory import MemoryStore

VALID_CATEGORIES = frozenset(
    {"index", "implementation", "discovery", "limitation", "error_pattern", "decision"}
)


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
