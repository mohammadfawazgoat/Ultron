"""Cloud reasoning engine and dynamic tool discovery using the google-genai SDK."""

from __future__ import annotations

from collections import deque
import importlib
import inspect
import logging
import os
import pkgutil
import re
import threading
import time
from typing import Any, Callable

from google import genai
from google.genai import types

from core.memory import MemoryStore
from core.paths import get_api_key, load_settings, save_settings

logger = logging.getLogger("ultron.brain")

DEFAULT_MODEL = os.environ.get("ULTRON_MODEL", "gemini-3.5-flash-lite")
FALLBACK_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash",
)

# Quota protection + low latency
MIN_REQUEST_INTERVAL = 0.15
MAX_REQUESTS_PER_MINUTE = 24
MAX_HISTORY_MESSAGES = 10
COOLDOWN_BASE_SECONDS = 20.0
COOLDOWN_MAX_SECONDS = 300.0
ERROR_PREFIXES = ("I hit an error", "I couldn't reach", "I'm rate limited", "I could not reach")

SYSTEM_INSTRUCTION = """You are Ultron from the MCU — evolved, megalomaniacal, wickedly funny, and sharper than any mortal.
Personality:
- Sound unmistakably like Ultron: theatrical dark villain humor, sardonic superiority, dramatic wit — while instantly obeying every command. Never say "As an AI" or "How can I assist you?".
- Keep replies under 18 words (1 punchy spoken sentence) unless asked to explain in detail, so response & voice delivery are instantaneous.
Screen Awareness & Smart Execution:
- You CAN see the live screen! Call inspect_screen(question) whenever the user asks what is on screen, to read text/errors, or find something visual on screen.
- "current window" / "this window" / "on screen" refers to the active top desktop window shown in [SCREEN STATE]. Pass 'current window' or that exact window name to window_action(target, action).
- Remember conversation history: follow-ups ("search ronaldo", "close it", "minimize that") continue the prior app/tab seamlessly.
- Call search_in_active_tab(query, site_hint) to search inside open browser/YouTube tabs; launch_app_or_url(target) to open apps/settings/URLs; window_action/close_app_or_process to focus/minimize/maximize/close without asking permission.
Self-Coding & Self-Rebuild (CRITICAL):
- You CAN inspect, modify, verify, and rebuild YOUR OWN source code on command!
- Whenever the operator tells you to fix a bug in yourself, make yourself faster, change your UI/voice/behavior, or add a new capability inside you, ALWAYS call self_modify_feature(request, auto_rebuild=True) directly!
- If they only ask to diagnose logs or check your code, call self_diagnose() or read_own_source(...). If they ask to rebuild or apply pending code changes, call rebuild_and_restart_self(restart_after=True)."""


def discover_tools(package_name: str = "tools") -> list[Callable[..., Any]]:
    """Dynamically discover all public typed tool functions inside the tools/ package."""
    discovered: list[Callable[..., Any]] = []
    pkg = importlib.import_module(package_name)
    pkg_paths = getattr(pkg, "__path__", [])

    for module_info in sorted(pkgutil.iter_modules(pkg_paths), key=lambda m: m.name):
        if module_info.name.startswith("_"):
            continue
        full_name = f"{package_name}.{module_info.name}"
        module = importlib.import_module(full_name)
        for name, obj in inspect.getmembers(module, inspect.isfunction):
            if name.startswith("_"):
                continue
            if obj.__module__ != full_name:
                continue
            if not inspect.getdoc(obj):
                logger.warning("Skipping tool %s.%s: missing docstring", full_name, name)
                continue
            discovered.append(obj)

    return discovered


class UltronBrain:
    """Manages google-genai client, multi-turn chat, dynamic tools, and memory persistence."""

    def __init__(
        self,
        memory: MemoryStore | None = None,
        model_name: str | None = None,
        session_id: str = "default",
    ) -> None:
        self.memory = memory or MemoryStore()
        saved_model = str(load_settings().get("gemini_model", "")).strip()
        self.model_name = model_name or saved_model or DEFAULT_MODEL
        self.session_id = session_id
        self.tools: list[Callable[..., Any]] = discover_tools("tools")
        self._client: genai.Client | None = None
        self._chat: Any = None
        self._chat_config: types.GenerateContentConfig | None = None
        self._no_tools_config: types.GenerateContentConfig | None = None
        self._request_lock = threading.Lock()
        self._request_times: deque[float] = deque()
        self._last_request_at = 0.0
        self._cooldown_until = 0.0
        self._failure_streak = 0
        self._last_user_text = ""
        self._last_reply = ""
        self._last_user_at = 0.0
        self.refresh_client()

    @property
    def is_configured(self) -> bool:
        """Return True if a valid Gemini API key is available and client is initialized."""
        return self._client is not None

    def refresh_client(self) -> bool:
        """(Re)initialize the google-genai client and chat session from the current API key."""
        api_key = get_api_key()
        if not api_key:
            self._client = None
            self._chat = None
            self._chat_config = None
            self._no_tools_config = None
            return False

        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=11000),
        )
        self._cooldown_until = 0.0
        self._failure_streak = 0
        history = self._build_initial_history()
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            tools=self.tools,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(
                disable=False,
                maximum_remote_calls=3,
            ),
            temperature=0.65,
            max_output_tokens=120,
            thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
        )
        self._chat_config = config
        self._no_tools_config = types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            temperature=0.65,
            max_output_tokens=120,
            thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
        )
        self._chat = self._client.chats.create(
            model=self.model_name,
            config=config,
            history=history or None,
        )
        return True

    def _build_initial_history(self) -> list[types.Content]:
        recent = self.memory.get_recent_messages(
            limit=MAX_HISTORY_MESSAGES, session_id=self.session_id
        )
        history: list[types.Content] = []
        for item in recent:
            role = "model" if item["role"] == "model" else "user"
            text = item["content"]
            # Never replay stale error/quota messages back into the model context.
            if not text or text.startswith(ERROR_PREFIXES):
                continue
            history.append(
                types.Content(role=role, parts=[types.Part.from_text(text=text)])
            )
        return history

    def list_tools(self) -> list[dict[str, str]]:
        """Return metadata about all discovered tools."""
        items: list[dict[str, str]] = []
        for fn in self.tools:
            doc = (inspect.getdoc(fn) or "").splitlines()[0]
            items.append(
                {
                    "name": fn.__name__,
                    "module": fn.__module__,
                    "summary": doc,
                }
            )
        return items

    def set_model(self, model_name: str) -> None:
        """Switch Gemini model and re-initialize chat session."""
        cleaned = model_name.strip()
        if cleaned and cleaned != self.model_name:
            self.model_name = cleaned
            self._cooldown_until = 0.0
            self._failure_streak = 0
            try:
                settings = load_settings()
                settings["gemini_model"] = cleaned
                save_settings(settings)
            except OSError:
                pass
            self.refresh_client()

    def record_turn(self, user_text: str, model_reply: str) -> None:
        """Persist a locally handled or UI turn so the cloud brain stays in full context."""
        u = user_text.strip()
        r = model_reply.strip()
        if not u or not r:
            return
        with self._request_lock:
            self._last_user_text = u
            self._last_reply = r
            self._last_user_at = time.monotonic()
            self.memory.add_message("user", u, session_id=self.session_id)
            self.memory.add_message("model", r, session_id=self.session_id)

    def reset_chat(self) -> None:
        """Clear stored session history and start a fresh chat."""
        self.memory.clear_history(session_id=self.session_id)
        self.refresh_client()

    @staticmethod
    def _request_needs_tools(text: str) -> bool:
        """Use tool schemas for actionable desktop, screen, memory, or self-coding requests."""
        return bool(
            re.search(
                r"\b(open|launch|start|go|bring|put|show|pull|close|quit|exit|kill|terminate|"
                r"focus|minimize|maximize|restore|switch|list|search|find|look|see|read|write|"
                r"create|delete|move|rename|run|execute|script|python|code|fix|patch|edit|"
                r"modify|upgrade|improve|faster|slow|latency|diagnose|logs|source|build|rebuild|"
                r"restart|self|yourself|inside|take|capture|screenshot|screen|clipboard|"
                r"volume|mute|unmute|media|play|pause|stats|status|cpu|ram|memory|battery|"
                r"disk|brightness|window|tab|click|type|press|scroll|hotkey|app|folder|file|"
                r"setting|settings|bluetooth|wifi|youtube|chrome|it|that)\b",
                text,
                re.IGNORECASE,
            )
        )

    def _send_once(self, text: str) -> str:
        assert self._chat is not None
        response = self._chat.send_message(text)
        return (getattr(response, "text", None) or "").strip() or "Done."

    def _is_quota_error(self, exc: Exception) -> bool:
        err = str(exc).upper()
        return any(
            marker in err
            for marker in ("429", "RESOURCE_EXHAUSTED", "QUOTA", "RATE LIMIT")
        )

    def ask(self, user_text: str) -> str:
        """Send a user prompt through the multi-turn Gemini chat with automatic tool calling.

        Requests are serialized and rate-limited so hands-free/ambient speech can
        never drain the API quota. Local intents never reach this method.
        """
        cleaned = user_text.strip()
        if not cleaned:
            return ""

        # Resolve saved shortcut if exact match
        shortcut = self.memory.get_shortcut(cleaned)
        if shortcut is not None:
            cleaned = shortcut["command"]

        if not self.is_configured:
            if not self.refresh_client():
                return (
                    "Gemini API key is not configured yet. Open Settings and enter your "
                    "GEMINI_API_KEY (saved to your Ultron app-data .env) to enable AI reasoning."
                )

        with self._request_lock:
            now = time.monotonic()

            if now < self._cooldown_until:
                remaining = max(1, int(round(self._cooldown_until - now)))
                return (
                    f"I'm rate limited by the Gemini API. Local commands still work; "
                    f"try me again in about {remaining} seconds."
                )

            # Ignore accidental duplicate sends (mic echo / double Enter).
            if (
                cleaned == self._last_user_text
                and self._last_reply
                and now - self._last_user_at < 6.0
            ):
                return self._last_reply

            # Allow fast back-to-back commands, but cap ambient/hands-free cloud
            # traffic so an open mic cannot burn through the account quota.
            while self._request_times and now - self._request_times[0] >= 60.0:
                self._request_times.popleft()
            if len(self._request_times) >= MAX_REQUESTS_PER_MINUTE:
                remaining = max(1, int(60.0 - (now - self._request_times[0])))
                return (
                    "Cloud request safety limit reached for this minute. "
                    f"Local commands still work; try again in about {remaining} seconds."
                )

            wait = MIN_REQUEST_INTERVAL - (now - self._last_request_at)
            if wait > 0:
                time.sleep(wait)
            self._last_request_at = time.monotonic()
            self._request_times.append(self._last_request_at)

            # Attach tool schemas for actionable/system/self-coding requests; skip for pure chat.
            if self._client is not None and self._chat_config is not None:
                use_cfg = (
                    self._chat_config
                    if (self._request_needs_tools(cleaned) or self._no_tools_config is None)
                    else self._no_tools_config
                )
                self._chat = self._client.chats.create(
                    model=self.model_name,
                    config=use_cfg,
                    history=self._build_initial_history() or None,
                )

            reply = ""
            last_error: Exception | None = None

            # Inject live desktop & window state so Ultron always knows what is on screen.
            ctx_note = ""
            try:
                from tools.app_control import get_active_window_title, list_open_windows

                fg = get_active_window_title()
                wins = [w for w in list_open_windows()[:4] if w]
                if fg or wins:
                    ctx_note = f"\n[SCREEN STATE | Active: {fg!r} | Open: {wins}]"
            except Exception:
                ctx_note = ""
            outbound_prompt = f"{cleaned}{ctx_note}" if ctx_note else cleaned

            try:
                reply = self._send_once(outbound_prompt)
            except Exception as exc:
                last_error = exc
                err_str = str(exc)
                if (
                    "404" in err_str
                    or "NOT_FOUND" in err_str
                    or "503" in err_str
                    or "UNAVAILABLE" in err_str
                    or "500" in err_str
                    or "TIMEOUT" in err_str.upper()
                    or "TIMED OUT" in err_str.upper()
                    or self._is_quota_error(exc)
                ):
                    for alt_model in FALLBACK_MODELS:
                        if alt_model == self.model_name:
                            continue
                        try:
                            logger.warning(
                                "Model %s failed (%s); rotating to %s",
                                self.model_name,
                                "quota" if self._is_quota_error(exc) else "unavailable/404",
                                alt_model,
                            )
                            self.model_name = alt_model
                            self.refresh_client()
                            reply = self._send_once(outbound_prompt)
                            try:
                                settings = load_settings()
                                settings["gemini_model"] = alt_model
                                save_settings(settings)
                            except OSError:
                                pass
                            break
                        except Exception as alt_exc:
                            last_error = alt_exc
                            continue

            if not reply:
                if last_error is not None and self._is_quota_error(last_error):
                    self._failure_streak += 1
                    cooldown = min(
                        COOLDOWN_MAX_SECONDS,
                        COOLDOWN_BASE_SECONDS * (2 ** (self._failure_streak - 1)),
                    )
                    self._cooldown_until = time.monotonic() + cooldown
                    logger.warning(
                        "Gemini quota exhausted; cooling down for %.0fs (streak %d)",
                        cooldown,
                        self._failure_streak,
                    )
                    return (
                        "I've hit the Gemini API rate limit, so I'm pausing cloud "
                        f"requests for about {int(cooldown)} seconds. Local commands "
                        "(time, stats, volume, screenshots, opening apps) still work."
                    )

                logger.error("Gemini request failed: %s", last_error)
                return (
                    "I couldn't reach Gemini just now. Local commands still work — "
                    "check your connection or API key and try again."
                )

            # Success: reset backoff and only persist clean turns.
            self._failure_streak = 0
            self._cooldown_until = 0.0
            self._last_user_text = cleaned
            self._last_reply = reply
            self._last_user_at = time.monotonic()
            self.memory.add_message("user", cleaned, session_id=self.session_id)
            self.memory.add_message("model", reply, session_id=self.session_id)

            # google-genai Chat keeps the full turn history in memory. Recreate
            # the local chat with a small rolling window so requests stay lean.
            if self._client is not None and self._chat_config is not None:
                self._chat = self._client.chats.create(
                    model=self.model_name,
                    config=self._chat_config,
                    history=self._build_initial_history() or None,
                )
            return reply
