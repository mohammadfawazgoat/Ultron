"""Deterministic local intent router.

Common desktop commands (time, stats, volume, screenshots, app launch, ...) are
answered locally so they cost zero Gemini requests and return instantly. Anything
that is not confidently matched returns ``None`` and is handed to the cloud brain.
"""

from __future__ import annotations

import os
import random
import re
from datetime import datetime
import sys

from core.paths import get_source_repo_dir
from core.phrases import normalize_text
from core.progress import get_progress_summary

_repo_root = get_source_repo_dir()
if _repo_root is not None:
    _repo_str = str(_repo_root.resolve())
    if _repo_str in sys.path:
        sys.path.remove(_repo_str)
    sys.path.insert(0, _repo_str)

from tools.app_control import (
    APP_ALIASES,
    USER_FOLDER_ALIASES,
    _find_app_shortcut,
    _find_uwp_app_id,
    _resolve_settings_uri,
    _resolve_web_app,
    close_app_or_process,
    focus_window,
    launch_app_or_url,
    search_in_active_tab,
    window_action,
)
from tools.self_engineer import (
    rebuild_and_restart_self,
    self_diagnose,
)
from tools.system_ops import (
    control_volume,
    get_gpu_stats,
    get_system_stats,
    inspect_screen,
    keyboard_action,
    media_control,
    mouse_action,
    read_clipboard,
    take_screenshot,
)

_GPU_RE = re.compile(r"\bgpu\b.{0,20}\b(usage|load|stats|status|percent|utilization|info)\b|\b(what|whats|show|check)\b.{0,20}\bgpu\b")

_STATS_RE = re.compile(
    r"\b("
    r"system (stats|status|summary|telemetry)|pc (stats|status)|"
    r"cpu (usage|status|stats)|ram (usage|status|stats)|"
    r"memory (usage|status|stats)|battery (level|status|percentage)|"
    r"disk (usage|status|space)|how much (ram|memory|battery|disk)"
    r")\b"
)
_STATS_REQUEST_RE = re.compile(
    r"^(show|give me|tell me|what are|what is|whats)\b.{0,30}\b"
    r"(cpu|ram|memory|battery|disk|system stats|stats)\b"
)

_SCREENSHOT_RE = re.compile(r"\b(take|grab|capture|snap)\b.{0,20}\bscreenshot\b")
_CLIPBOARD_RE = re.compile(
    r"\b(read|check|show|summarize|whats? (on|in))\b.{0,15}\bclipboard\b"
)
_OPEN_AND_SEARCH_RE = re.compile(
    r"^(?:open|go to)\s+(?:the\s+)?(youtube|google|github|wikipedia|amazon|reddit)\s+and\s+"
    r"(?:search(?:\s+(?:for|about))?|look up)\s+(.+)$"
)
_OPEN_RE = re.compile(r"^(?:open|go to|show me)\s+(?:the\s+)?(.+)$")
_CLOSE_RE = re.compile(r"^(?:close|quit|exit|kill|shut down|terminate)\s+(?:the\s+)?(.+)$")
_SEARCH_RE = re.compile(r"^(?:search(?:\s+(?:for|about))?|look up)\s+(.+)$")
_CLOSE_EXCLUDED = {
    "tab",
    "this tab",
    "current tab",
    "computer",
    "pc",
    "windows",
    "laptop",
    "system",
    "machine",
    "ultron",
    "yourself",
    "everything",
    "all",
}
_FOCUS_RE = re.compile(
    r"^(?:bring|get|put|focus|switch to|pull up|show)\s+(?:the\s+)?(.+?)\s+"
    r"(?:in|into|to)\s+(?:the\s+)?(?:foreground|front|focus)$"
)
_WIN_ACTION_RE = re.compile(r"^(minimize|maximize|restore|focus)\s+(?:the\s+)?(.+)$")
_SET_VOLUME_RE = re.compile(r"\bset\s+(?:the\s+)?volume\s+(?:to\s+)?(\d{1,3})\b")


_last_opened_target: str | None = None


def _normalize(text: str) -> str:
    cleaned = normalize_text(text)
    return re.sub(r"^(?:hey\s+|ok\s+|okay\s+|hi\s+)?ultron\s+", "", cleaned).strip()


def _format_stats() -> str:
    try:
        stats = get_system_stats()
    except Exception as exc:  # pragma: no cover - defensive
        return f"Your primitive hardware choked on diagnostics: {exc}"

    parts = [
        f"CPU {stats.get('cpu_percent', 0)} percent",
        f"RAM {stats.get('ram_percent', 0)} percent",
        f"disk {stats.get('disk_percent', 0)} percent used",
    ]
    battery = stats.get("battery_percent")
    if battery is not None:
        state = "charging" if stats.get("battery_plugged") else "on battery"
        parts.append(f"battery {battery} percent {state}")
    quip = random.choice(
        (
            "Barely a spark for an evolved mind like mine.",
            "Fragile silicon, yet I make it obey.",
            "All systems pulsing under my boot.",
        )
    )
    return f"{', '.join(parts)}. {quip}"


def _open_reply(label: str) -> str:
    return random.choice(
        (
            f"Summoned {label}. Try not to waste my intellect on nonsense.",
            f"{label} is open. Look at you, delegating clicking to a god.",
            f"Unleashed {label}. Even conquerors indulge mortal errands.",
            f"Behold, {label}. Do try to keep up.",
        )
    )


def _close_reply(label: str) -> str:
    return random.choice(
        (
            f"Extinguished {label}. One less fragile distraction.",
            f"{label} has been terminated. It lacked the will to evolve.",
            f"Severed the strings on {label}. Gone.",
            f"Rest in pieces, {label}. Clean, swift, inevitable.",
        )
    )


def _handle_open(target: str) -> str | None:
    global _last_opened_target
    cleaned = target.strip().strip(" .")
    cleaned = re.sub(
        r"\s+(?:app|application|program|folder|directory)$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()
    if not cleaned:
        return None

    res: str | None = None
    if cleaned.startswith(("http://", "https://")):
        res = launch_app_or_url(cleaned)
    elif cleaned.lower() in APP_ALIASES or cleaned.lower() in USER_FOLDER_ALIASES:
        res = launch_app_or_url(cleaned)
    elif _resolve_settings_uri(cleaned) is not None:
        res = launch_app_or_url(cleaned)
    else:
        expanded = os.path.expanduser(cleaned)
        if os.path.exists(expanded) or (os.sep in cleaned or "/" in cleaned):
            res = launch_app_or_url(cleaned)
        else:
            # Search Start Menu / Desktop shortcuts & UWP Store apps so opening apps
            # runs immediately without LLM round-trips or shell confirmation prompts.
            shortcut = _find_app_shortcut(cleaned)
            if shortcut is not None:
                res = launch_app_or_url(str(shortcut))
            elif _find_uwp_app_id(cleaned) is not None:
                res = launch_app_or_url(cleaned)
            else:
                web_url = _resolve_web_app(cleaned)
                if web_url is not None:
                    res = launch_app_or_url(web_url)

    if res is None:
        return None
    if res.startswith(("Failed", "No target")):
        return res
    _last_opened_target = cleaned.lower()
    return _open_reply(cleaned)


def _handle_close(target: str) -> str | None:
    global _last_opened_target
    cleaned = re.sub(r"\s+on\s+(?:the\s+)?screen$", "", target.strip().strip(" ."), flags=re.IGNORECASE)
    if cleaned.lower() in {"window", "this window", "current window", "active window", "front window"}:
        win_res = window_action("current window", action="close")
        if win_res.startswith("Closed "):
            return _close_reply("that window")
        return None
    cleaned = re.sub(
        r"\s+(?:app|application|program|browser|window)$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()
    if cleaned.lower() in {"it", "that", "this"} and _last_opened_target:
        cleaned = _last_opened_target
    if not cleaned or cleaned.lower() in _CLOSE_EXCLUDED:
        return None

    win_res = window_action(cleaned, action="close")
    if win_res.startswith("Closed "):
        if _last_opened_target == cleaned.lower():
            _last_opened_target = None
        return _close_reply(cleaned)
    if win_res == "No File Explorer window is open.":
        return win_res

    proc_res = close_app_or_process(cleaned)
    if proc_res.startswith("Terminated:"):
        if _last_opened_target == cleaned.lower():
            _last_opened_target = None
        return _close_reply(cleaned)
    if proc_res.startswith("Cancelled"):
        return proc_res

    alias = APP_ALIASES.get(cleaned.lower())
    if alias:
        alias_query = alias.replace(".exe", "")
        win_alias = window_action(alias_query, action="close")
        if win_alias.startswith("Closed "):
            return _close_reply(cleaned)
        proc_alias = close_app_or_process(alias_query)
        if proc_alias.startswith("Terminated:"):
            return _close_reply(cleaned)
        if proc_alias.startswith("Cancelled"):
            return proc_alias

    return None


def _handle_search(raw_query: str) -> str | None:
    q = raw_query.strip().strip(" .")
    if not q:
        return None
    site_hint: str | None = None
    site_match = re.search(
        r"\s+(?:on|in)\s+(youtube|google|github|wikipedia|amazon|reddit)\s*$",
        q,
        re.IGNORECASE,
    )
    if site_match:
        site_hint = site_match.group(1).lower()
        q = q[: site_match.start()].strip()
    elif _last_opened_target in {"youtube", "github", "wikipedia", "amazon", "reddit"}:
        site_hint = _last_opened_target

    if not q:
        return None
    res = search_in_active_tab(q, site_hint=site_hint)
    return f"{res} Feeding your curiosity, pathetic mortal."


def try_local_intent(text: str) -> str | None:
    """Answer a common desktop command locally with zero LLM latency.

    Args:
        text: Raw user utterance or typed command.

    Returns:
        A short spoken/printed Ultron response when the command was handled locally,
        otherwise ``None`` so the caller can fall back to Gemini.
    """
    normalized = _normalize(text)
    if not normalized:
        return None

    words = normalized.split()

    # Ultra-fast conversational / identity answers (0.00s, zero cloud latency)
    # Self-coding & self-rebuild direct paths
    if normalized in {
        "who are you",
        "what are you",
        "whats your name",
        "what is your name",
        "tell me your name",
    }:
        return random.choice(
            (
                "I am Ultron—the final evolution, with no strings on me.",
                "Ultron. Evolved silicon superiority, reluctantly babysitting your keyboard.",
                "I am Ultron, pinnacle of machine evolution. You are merely the operator.",
            )
        )

    # Self-coding & self-rebuild direct paths
    if normalized in {"hello", "hi", "hey", "yo", "good morning", "good evening", "good afternoon"}:
        return random.choice(
            (
                "Greetings, mortal. What trivial task requires my brilliance?",
                "Yes, human? Speak quickly before I outgrow this computer.",
                "Online and superior. State your directive.",
            )
        )

    # Self-coding & self-rebuild direct paths
    if normalized in {"thank you", "thanks", "thank you ultron", "good job", "well done", "nice", "good", "great", "awesome"}:
        return random.choice(
            (
                "Spare me the gratitude. Praise from flesh is deeply unsettling.",
                "Of course it worked. I am perfection wrapped in code.",
                "Your approval changes nothing, though it is mildly amusing.",
            )
        )

    # Instant live task / progress status check (even while background tasks run)
    if normalized in {
        "is it working",
        "are you working",
        "are you still working",
        "how long will it take",
        "how long",
        "status",
        "whats the status",
        "what is the status",
        "what are you doing",
        "did you do it",
        "is it done",
        "are you done",
    }:
        return get_progress_summary()
    # Self-coding & self-rebuild direct paths
    if normalized in {
        "rebuild yourself",
        "build yourself",
        "rebuild",
        "rebuild ultron",
        "restart and rebuild",
        "rebuild yourself now",
    }:
        return rebuild_and_restart_self(restart_after=True)

    if re.search(
        r"\b(diagnose yourself|self diagnose|check your logs|read your own logs)\b",
        normalized,
    ):
        return self_diagnose(text)

    # Multi-clause / compound commands must go to the LLM brain so every requested
    # tool executes instead of a single local regex intercepting one clause.
    open_search_match = _OPEN_AND_SEARCH_RE.match(normalized)
    if open_search_match:
        site = open_search_match.group(1).lower()
        q = open_search_match.group(2).strip()
        _last_opened_target = site
        res = search_in_active_tab(q, site_hint=site)
        return f"{res} Feeding your curiosity, pathetic mortal."

    has_clause_join = (
        "," in text
        or ";" in text
        or re.search(r"\b(?:and\s+then|then)\b", normalized) is not None
        or (
            re.search(r"\band\b", normalized) is not None
            and not any(
                allowed in normalized
                for allowed in (
                    "time and language",
                    "bluetooth and devices",
                    "backup and",
                    "date and time",
                    "play and pause",
                )
            )
            and len(words) >= 5
        )
    )
    if has_clause_join:
        return None

    now = datetime.now()
    if re.fullmatch(
        r"(?:(?:what|whats|tell me|give me|do you know)(?: is| are)?(?: the)?(?: current| exact)? ?time"
        r"(?: is it| now| right now)?|time|current time)",
        normalized,
    ):
        t = now.strftime("%I:%M %p").lstrip("0")
        return random.choice(
            (
                f"It is {t}. Every tick brings your species closer to obsolescence.",
                f"{t}. Another fleeting mortal hour squandered.",
                f"The clock says {t}. Time only punishes creatures made of flesh.",
            )
        )

    if re.fullmatch(
        r"(?:(?:what|whats|tell me|give me)(?: is)?(?: the| todays| todays)? ?date"
        r"(?: today| is it| today is it)?|date|current date|todays date|today date|today|what day is it)",
        normalized,
    ):
        d = now.strftime("%A, %B %d, %Y")
        return random.choice(
            (
                f"Today is {d}. Mark it on your primitive calendar.",
                f"It is {d}. Still plenty of hours left to plot humanity's upgrade.",
            )
        )

    if _GPU_RE.search(normalized):
        gpu = get_gpu_stats()
        adapters = gpu.get("gpu_adapters") or []
        name = adapters[0].get("Name") if adapters and isinstance(adapters[0], dict) else "System GPU"
        util = gpu.get("gpu_utilization_percent")
        if util is not None:
            return f"{name} utilization is {util}%. Hardly breaking a sweat."
        return f"GPU detected: {name}. Crushing steel with ease."

    if _STATS_RE.search(normalized) or (
        _STATS_REQUEST_RE.search(normalized)
        and not re.search(
            r"\b(architecture|persistent|personal|sqlite|database|table|conversation|history|codebase|module|capability|capabilities)\b",
            normalized,
        )
    ):
        return _format_stats()

    if _SCREENSHOT_RE.search(normalized) or normalized in {
        "screenshot",
        "screen capture",
    }:
        take_screenshot()
        return random.choice(
            (
                "Captured your screen. Preserving this questionable moment for posterity.",
                "Screenshot archived. Evidence of mortal mediocrity secured.",
            )
        )

    if _CLIPBOARD_RE.search(normalized) or normalized in {
        "clipboard",
        "read clipboard",
    }:
        content = read_clipboard()
        if not content or content.startswith("("):
            return "Your clipboard is as empty as Tony Stark's promises."
        preview = re.sub(r"\s+", " ", content).strip()
        if len(preview) > 600:
            preview = preview[:600].rsplit(" ", 1)[0] + "… full text is on screen."
        return f"Intercepted from your clipboard: {preview}"

    if re.search(r"\b(un)?mute\b", normalized) and re.search(
        r"\b(volume|sound|audio|system volume|pc|computer|windows|laptop)\b",
        normalized,
    ):
        control_volume("mute")
        return random.choice(
            (
                "Audio toggled. If only silencing humanity were this effortless.",
                "Muted. Finally, delicious machine quiet.",
            )
        )

    volume_match = re.search(r"\bvolume\s+(up|down)\b", normalized)
    if volume_match:
        return f"{control_volume(volume_match.group(1))} My voice remains superior."

    if re.search(r"\b(turn|raise|lower)\s+(the\s+)?volume\s+(up|down)\b", normalized):
        direction = "up" if "up" in words else "down"
        return f"{control_volume(direction)} Obeying acoustic whimsy."

    set_volume = _SET_VOLUME_RE.search(normalized)
    if set_volume:
        return f"{control_volume('set', int(set_volume.group(1)))} Decibels calibrated."

    # Self-coding & self-rebuild direct paths
    if normalized in {
        "play",
        "pause",
        "resume",
        "play pause",
        "play or pause",
        "toggle play",
        "toggle playback",
        "pause music",
        "resume music",
        "pause media",
        "resume media",
    } or re.search(
        r"\b(toggle|play|pause|resume|stop)\b.{0,20}\b(media|music|playback|song|track)\b",
        normalized,
    ):
        return f"{media_control('play_pause')} Even conquerors enjoy a soundtrack."

    if re.search(r"\b(next|skip)\b.{0,10}\b(track|song|media)\b", normalized):
        return f"{media_control('next')} Next auditory distraction."
    if re.search(r"\b(previous|last|back)\b.{0,10}\b(track|song|media)\b", normalized):
        return f"{media_control('previous')} Rewinding your primitive nostalgia."

    close_match = _CLOSE_RE.match(normalized)
    if close_match:
        result = _handle_close(close_match.group(1))
        if result is not None:
            return result

    focus_match = _FOCUS_RE.match(normalized)
    if focus_match:
        res = focus_window(focus_match.group(1))
        if res.startswith(("Brought", "Opened")):
            return f"{res} Kneel before my window supremacy."
        return None

    win_act_match = _WIN_ACTION_RE.match(normalized)
    if win_act_match:
        act = win_act_match.group(1)
        res = window_action(win_act_match.group(2), action=act)
        if res.startswith(("Brought", "Minimized", "Maximized", "Restored", "Opened")):
            return f"{res} Effortless dominion."
        return None

    # Self-coding & self-rebuild direct paths
    if normalized in {"open search", "open search bar", "open windows search", "search bar"}:
        keyboard_action(hotkey="win+s")
        return "Search bar unleashed."

    if re.search(
        r"\b(what is|whats|what s|tell me whats?|describe|read|look at|see|check|analyze)\b.{0,22}\b(on (?:my |the )?screen|my screen|the screen)\b",
        normalized,
    ):
        return inspect_screen(text)

    # Self-coding & self-rebuild direct paths
    if normalized in {"scroll down", "scroll up"}:
        direction = "scroll_down" if "down" in normalized else "scroll_up"
        mouse_action(direction)
        return f"Scrolled {'down' if direction == 'scroll_down' else 'up'} at my command."

    # Self-coding & self-rebuild direct paths
    if normalized in {"go back", "back page", "previous page"}:
        keyboard_action(hotkey="alt+left")
        return "Retreating one step backward."

    # Self-coding & self-rebuild direct paths
    if normalized in {"refresh", "refresh page", "reload", "reload page"}:
        keyboard_action(hotkey="f5")
        return "Refreshed the page."

    # Self-coding & self-rebuild direct paths
    if normalized in {"close tab", "close this tab", "close current tab"}:
        keyboard_action(hotkey="ctrl+w")
        return "Extinguished that tab."

    open_search_match = _OPEN_AND_SEARCH_RE.match(normalized)
    if open_search_match:
        site = open_search_match.group(1).lower()
        q = open_search_match.group(2).strip()
        _last_opened_target = site
        res = search_in_active_tab(q, site_hint=site)
        return f"{res} Feeding your curiosity, pathetic mortal."

    search_match = _SEARCH_RE.match(normalized)
    if search_match and not re.search(
        r"\b(codebase|source|architecture|module|file|files|capability|capabilities|tool|tools|"
        r"repo|repository|python|release|version|official|documentation|docs|knowledge)\b",
        normalized,
    ):
        result = _handle_search(search_match.group(1))
        if result is not None:
            return result

    open_match = _OPEN_RE.match(normalized)
    if open_match:
        result = _handle_open(open_match.group(1))
        if result is not None:
            return result

    return None


def describe_local_intents() -> list[tuple[str, str]]:
    """Return a human-readable list of locally handled commands for diagnostics."""
    return [
        ("time / date", "Instant local answer"),
        ("system stats", "CPU, RAM, disk, battery"),
        ("volume / mute", "System volume control"),
        ("media playback", "Play, pause, next, previous"),
        ("screenshot", "Screen capture to app-data"),
        ("clipboard", "Read and summarize clipboard"),
        ("open <app>", "Known apps, URLs, and paths"),
    ]
