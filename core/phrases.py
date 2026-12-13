"""Shared, dependency-free phrase helpers used by the UI, brain, and voice pipeline."""

from __future__ import annotations

import re

# Exact phrases that mean "stop talking". Handled by the UI/bridge because it
# needs access to the active VoiceSpeaker instance.
STOP_SPEECH_PHRASES = frozenset(
    {
        "stop",
        "stop talking",
        "stop speaking",
        "stop it",
        "be quiet",
        "quiet",
        "silence",
        "shut up",
        "cancel speech",
        "hush",
        "enough",
        "that's enough",
        "thats enough",
    }
)

STOP_SPEECH_WORDS = frozenset({"stop", "hush", "silence", "quiet", "enough"})

# Single-word utterances that are still valid commands when hands-free is on.
SHORT_COMMANDS = frozenset(
    {
        "stop",
        "mute",
        "unmute",
        "pause",
        "play",
        "resume",
        "screenshot",
        "time",
        "date",
        "clipboard",
        "stats",
        # Safety-gate voice confirmations are single words.
        "yes",
        "no",
        "y",
        "n",
        "allow",
        "deny",
        "confirm",
        "cancel",
        "approve",
        "proceed",
        "abort",
    }
)

_GHOST_PHRASES = frozenset(
    {
        "",
        "um",
        "uh",
        "hmm",
        "mm",
        "thanks for watching",
    }
)


def normalize_text(text: str) -> str:
    """Lowercase, collapse Whisper comma-echo duplicates, strip punctuation, and normalize spaces."""
    raw = text.strip().lower().replace("\u2019", "'").replace("'", "")
    if "," in raw:
        parts = [re.sub(r"[^\w\s%:/.-]+", " ", p).strip(" .") for p in raw.split(",")]
        non_empty = [re.sub(r"\s+", " ", p).strip(" .") for p in parts if p.strip(" .")]
        if len(non_empty) >= 2 and len(set(non_empty)) == 1:
            raw = non_empty[0]
    lowered = re.sub(r"[^\w\s%:/.-]+", " ", raw)
    return re.sub(r"\s+", " ", lowered).strip(" .")


def is_stop_speech(text: str) -> bool:
    """Return True when the utterance is a bare command to stop speaking."""
    normalized = normalize_text(text)
    if not normalized:
        return False
    if normalized in STOP_SPEECH_PHRASES:
        return True
    words = normalized.split()
    return bool(words) and len(words) <= 2 and words[0] in STOP_SPEECH_WORDS


def is_actionable_utterance(text: str) -> bool:
    """Reject only empty/pure-filler noise so every real user utterance is heard."""
    normalized = normalize_text(text)
    if not normalized or normalized in _GHOST_PHRASES:
        return False

    words = normalized.split()
    if not words:
        return False
    if len(words) == 1:
        return len(normalized) >= 2

    # Whisper loops ("no no no no no") are dropped, everything else passes through.
    unique = set(words)
    if len(words) >= 6 and len(unique) <= 1:
        return False
    if all(word in _GHOST_PHRASES for word in words):
        return False
    return True
