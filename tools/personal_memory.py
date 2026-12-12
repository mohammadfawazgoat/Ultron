"""Explicit, persistent personal facts stored in Ultron's existing SQLite preferences."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from core.memory import MemoryStore
from core.safety import RiskLevel, get_safety_gate

_PREFIX = "personal_memory:"
_SECRET_RE = re.compile(r"\b(password|passphrase|api[ _-]?key|secret|access token|private key|recovery code)\b", re.I)
_ALLOWED_CATEGORIES = {"general", "preference", "profile", "project", "accessibility"}


def _normalize_name(name: str) -> str:
    normalized = re.sub(r"[^a-z0-9 _-]", "", name.strip().lower())
    normalized = re.sub(r"\s+", "_", normalized).strip("_-")
    if not normalized or len(normalized) > 80:
        raise ValueError("Memory name must be 1-80 letters, numbers, spaces, underscores, or hyphens.")
    return normalized


def remember_personal_fact(name: str, value: str, category: str = "general") -> str:
    """Store a user-requested personal fact or preference across Ultron sessions.

    Call only when the user explicitly asks Ultron to remember something. Do not
    store passwords, API keys, tokens, private keys, or recovery codes.

    Args:
        name: Short stable label, such as 'preferred_editor' or 'home_city'.
        value: Fact value, up to 1000 characters.
        category: One of general, preference, profile, project, or accessibility.

    Returns:
        Confirmation or a safe validation error.
    """
    try:
        key = _normalize_name(name)
    except ValueError as exc:
        return str(exc)
    cleaned_value = value.strip()
    if not cleaned_value:
        return "I need a non-empty fact to remember."
    if len(cleaned_value) > 1000:
        return "That memory is too long; keep each fact under 1000 characters."
    if _SECRET_RE.search(f"{name} {cleaned_value}"):
        return "I won't store credentials or recovery secrets in personal memory."
    normalized_category = category.strip().lower()
    if normalized_category not in _ALLOWED_CATEGORIES:
        return f"Choose a memory category from: {', '.join(sorted(_ALLOWED_CATEGORIES))}."

    memory = MemoryStore()
    try:
        memory.set_preference(
            _PREFIX + key,
            {
                "name": name.strip()[:80],
                "value": cleaned_value,
                "category": normalized_category,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
        )
    finally:
        memory.close()
    return f"Remembered '{name.strip()}'. You can ask me to recall or forget it later."


def recall_personal_facts(query: str = "", category: str = "") -> list[dict[str, str]]:
    """Retrieve explicitly stored personal memories matching a query/category.

    Args:
        query: Optional substring to match against memory labels and values.
        category: Optional category filter (general, preference, profile, project, accessibility).

    Returns:
        Matching saved memories, with a maximum of 20 entries.
    """
    needle = query.strip().casefold()
    category_filter = category.strip().lower()
    memory = MemoryStore()
    try:
        saved = memory.get_all_preferences()
    finally:
        memory.close()

    results: list[dict[str, str]] = []
    for key, raw in sorted(saved.items()):
        if not key.startswith(_PREFIX) or not isinstance(raw, dict):
            continue
        label = str(raw.get("name", key[len(_PREFIX):]))
        value = str(raw.get("value", ""))
        saved_category = str(raw.get("category", "general"))
        if category_filter and category_filter != saved_category:
            continue
        if needle and needle not in f"{label} {value}".casefold():
            continue
        results.append(
            {
                "name": label,
                "value": value,
                "category": saved_category,
                "updated_at": str(raw.get("updated_at", "")),
            }
        )
        if len(results) >= 20:
            break
    return results


def forget_personal_fact(name: str) -> str:
    """Delete one explicitly named personal memory after confirmation.

    Args:
        name: The label used when saving the memory.

    Returns:
        Deletion result; cancellation leaves the stored memory unchanged.
    """
    try:
        key = _PREFIX + _normalize_name(name)
    except ValueError as exc:
        return str(exc)

    memory = MemoryStore()
    try:
        existing: Any = memory.get_preference(key)
        if existing is None:
            return f"I don't have a saved memory named '{name.strip()}'."
        approved = get_safety_gate().confirm(
            "forget_personal_memory",
            f"Forget personal memory '{name.strip()}'",
            details="This deletes one saved fact from Ultron's local SQLite memory.",
            risk_hint=RiskLevel.CONFIRM_REQUIRED,
        )
        if not approved:
            return "I kept that memory; deletion was not approved."
        memory.delete_preference(key)
        return f"Forgot '{name.strip()}'."
    finally:
        memory.close()
