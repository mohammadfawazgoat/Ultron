"""Application launching, process inspection, window focus, and process termination tools."""

from __future__ import annotations

import ctypes
import difflib
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any

import psutil
import pyautogui
import pygetwindow as gw
import pyperclip

pyautogui.FAILSAFE = False

from core.safety import RiskLevel, get_safety_gate

APP_ALIASES: dict[str, str] = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "cmd": "cmd.exe",
    "command prompt": "cmd.exe",
    "powershell": "powershell.exe",
    "terminal": "wt.exe",
    "paint": "mspaint.exe",
    "task manager": "taskmgr.exe",
    "settings": "ms-settings:",
    "edge": "msedge.exe",
    "chrome": "chrome.exe",
    "vscode": "code",
    "vs code": "code",
    "spotify": "Spotify.exe",
    "telegram": "Telegram.exe",
    "discord": "Discord.exe",
    "steam": "steam.exe",
}

# Dotted tokens with these extensions are files, not web domains.
_FILE_EXTENSIONS = {
    "exe",
    "lnk",
    "bat",
    "cmd",
    "ps1",
    "py",
    "js",
    "ts",
    "json",
    "txt",
    "md",
    "pdf",
    "doc",
    "docx",
    "xls",
    "xlsx",
    "ppt",
    "pptx",
    "png",
    "jpg",
    "jpeg",
    "gif",
    "webp",
    "svg",
    "mp3",
    "mp4",
    "wav",
    "mkv",
    "zip",
    "rar",
    "7z",
    "csv",
    "log",
}

_URL_RE = re.compile(r"^(?:https?://)?(?:[\w-]+\.)+[a-z]{2,}(?:[/:?#].*)?$", re.IGNORECASE)

_START_MENU_DIRS = (
    Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    Path(os.environ.get("PROGRAMDATA", "C:\\ProgramData"))
    / "Microsoft"
    / "Windows"
    / "Start Menu"
    / "Programs",
    Path.home() / "Desktop",
    Path(os.environ.get("PUBLIC", "C:\\Users\\Public")) / "Desktop",
)

USER_FOLDER_ALIASES: dict[str, Path] = {
    "downloads": Path.home() / "Downloads",
    "download": Path.home() / "Downloads",
    "documents": Path.home() / "Documents",
    "document": Path.home() / "Documents",
    "desktop": Path.home() / "Desktop",
    "pictures": Path.home() / "Pictures",
    "music": Path.home() / "Music",
    "videos": Path.home() / "Videos",
    "home": Path.home(),
    "ultron": Path.home() / "Documents" / "Ultron",
}

_shortcut_cache: list[tuple[str, Path]] | None = None
_exe_cache: list[tuple[str, Path]] | None = None
_uwp_cache: list[tuple[str, str]] | None = None
_last_launched_site: str | None = None
_last_launched_browser: str | None = None
_last_launched_browser_at: float = 0.0
_last_launched_app_query: str | None = None
_last_launched_hwnd: int = 0
_last_launched_title: str = ""
_last_launched_app_at: float = 0.0
_BROWSER_NAMES = {"chrome", "google chrome", "edge", "msedge", "microsoft edge", "firefox", "brave", "opera", "vivaldi"}


def _record_browser_launch(label: str) -> None:
    global _last_launched_browser, _last_launched_browser_at
    low = label.lower().replace(".exe", "").strip()
    if any(b in low for b in _BROWSER_NAMES):
        _last_launched_browser = low
        _last_launched_browser_at = time.monotonic()


def _is_blank_tab_title(title: str) -> bool:
    low = title.strip().lower()
    if low in {
        "google chrome",
        "microsoft edge",
        "mozilla firefox",
        "brave",
        "opera",
        "vivaldi",
        "untitled - google chrome",
    }:
        return True
    return low.startswith(("new tab", "start page", "about:blank", "untitled"))


def _navigate_browser_window(win: Any, url: str) -> bool:
    """Navigate inside an already-open browser window's active tab via Ctrl+L."""
    hwnd = getattr(win, "_hWnd", None)
    if sys.platform == "win32" and hwnd:
        _force_foreground_win32(int(hwnd))
    else:
        win.activate()
    time.sleep(0.16)
    prev_clip: str | None = None
    try:
        prev_clip = pyperclip.paste()
    except Exception:
        prev_clip = None
    try:
        pyperclip.copy(url)
        pyautogui.hotkey("ctrl", "l")
        time.sleep(0.06)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.05)
        pyautogui.press("enter")
        if prev_clip is not None:
            time.sleep(0.12)
            try:
                pyperclip.copy(prev_clip)
            except Exception:
                pass
        return True
    except Exception:
        return False


def _open_web_url(url: str, site_hint: str | None = None) -> str:
    """Open a URL in a blank/reusable existing browser tab when appropriate, else launch normally."""
    global _last_launched_site, _last_launched_browser
    if site_hint:
        for site in _SITE_SEARCH_URLS:
            if site in site_hint.lower() or site in url.lower():
                _last_launched_site = site
                break

    browser_wins = [
        w
        for w in gw.getAllWindows()
        if w.title and any(b in w.title.lower() for b in _BROWSER_MARKERS)
    ]
    if browser_wins:
        chosen = next((w for w in browser_wins if _is_blank_tab_title(w.title)), None)
        if chosen is None and site_hint:
            chosen = next((w for w in browser_wins if site_hint.lower() in w.title.lower()), None)
        if chosen is None and _last_launched_browser and (time.monotonic() - _last_launched_browser_at) < 120.0:
            fg_hwnd = ctypes.windll.user32.GetForegroundWindow() if sys.platform == "win32" else 0
            chosen = next((w for w in browser_wins if getattr(w, "_hWnd", None) == fg_hwnd), browser_wins[0])
        if chosen is not None and _navigate_browser_window(chosen, url):
            _last_launched_browser = None
            return f"Opened {url} in active tab."

    webbrowser.open(url)
    return f"Opened {url}."

WINDOWS_SETTINGS_URIS: dict[str, str] = {
    "bluetooth": "ms-settings:bluetooth",
    "bluetooth settings": "ms-settings:bluetooth",
    "bluetooth devices": "ms-settings:bluetooth",
    "bluetooth and devices": "ms-settings:bluetooth",
    "devices": "ms-settings:connecteddevices",
    "wifi": "ms-settings:network-wifi",
    "wi fi": "ms-settings:network-wifi",
    "wifi settings": "ms-settings:network-wifi",
    "network": "ms-settings:network",
    "network settings": "ms-settings:network",
    "internet": "ms-settings:network",
    "display": "ms-settings:display",
    "display settings": "ms-settings:display",
    "screen settings": "ms-settings:display",
    "sound": "ms-settings:sound",
    "sound settings": "ms-settings:sound",
    "audio settings": "ms-settings:sound",
    "battery": "ms-settings:batterysaver",
    "battery settings": "ms-settings:batterysaver",
    "power settings": "ms-settings:powersleep",
    "privacy": "ms-settings:privacy",
    "privacy settings": "ms-settings:privacy",
    "security": "ms-settings:windowsdefender",
    "windows update": "ms-settings:windowsupdate",
    "update settings": "ms-settings:windowsupdate",
    "apps": "ms-settings:appsfeatures",
    "installed apps": "ms-settings:appsfeatures",
    "startup apps": "ms-settings:startupapps",
    "personalization": "ms-settings:personalization",
    "wallpaper": "ms-settings:personalization-background",
    "time and language": "ms-settings:dateandtime",
    "date and time": "ms-settings:dateandtime",
    "language": "ms-settings:regionlanguage",
    "language settings": "ms-settings:regionlanguage",
    "storage": "ms-settings:storagesense",
    "accounts": "ms-settings:yourinfo",
    "gaming": "ms-settings:gaming-gamebar",
    "accessibility": "ms-settings:easeofaccess-display",
    "computer settings": "ms-settings:",
    "windows settings": "ms-settings:",
    "pc settings": "ms-settings:",
    "system settings": "ms-settings:",
}


def _resolve_settings_uri(name: str) -> str | None:
    cleaned = re.sub(r"[^\w\s]", " ", name.lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return None
    if cleaned in WINDOWS_SETTINGS_URIS:
        return WINDOWS_SETTINGS_URIS[cleaned]
    for key in sorted(WINDOWS_SETTINGS_URIS, key=len, reverse=True):
        if key in cleaned and ("setting" in cleaned or "device" in cleaned or key in {"bluetooth", "wifi", "wi fi", "windows update", "time and language"}):
            return WINDOWS_SETTINGS_URIS[key]
    return None

WEB_APP_URLS: dict[str, str] = {
    "telegram": "https://web.telegram.org/",
    "whatsapp": "https://web.whatsapp.com/",
    "discord": "https://discord.com/app",
    "spotify": "https://open.spotify.com/",
    "gmail": "https://mail.google.com/",
    "youtube": "https://www.youtube.com/",
    "netflix": "https://www.netflix.com/",
    "chatgpt": "https://chat.openai.com/",
    "gemini": "https://gemini.google.com/",
    "maps": "https://maps.google.com/",
    "drive": "https://drive.google.com/",
    "github": "https://github.com/",
}


def _resolve_web_app(name: str) -> str | None:
    """Return the web-app URL for a known service name, if any."""
    key = name.strip().lower()
    if key in WEB_APP_URLS:
        return WEB_APP_URLS[key]
    for service, url in WEB_APP_URLS.items():
        if service in key.split():
            return url
    return None



def _looks_like_url(text: str) -> bool:
    """Return True for 'example.com'-style targets, excluding dotted filenames."""
    if " " in text or text.startswith((".", "/", "\\")):
        return False
    if "." not in text:
        return False
    extension = text.rsplit(".", 1)[-1].split("/")[0].lower()
    if extension in _FILE_EXTENSIONS:
        return False
    return bool(_URL_RE.match(text))


def _iter_start_menu_shortcuts() -> list[tuple[str, Path]]:
    """Collect (normalized name, .lnk path) once per process."""
    global _shortcut_cache
    if _shortcut_cache is not None:
        return _shortcut_cache

    shortcuts: list[tuple[str, Path]] = []
    for root in _START_MENU_DIRS:
        if not root.is_dir():
            continue
        try:
            for lnk in root.rglob("*.lnk"):
                normalized = re.sub(r"\W+", " ", lnk.stem.lower()).strip()
                if normalized:
                    shortcuts.append((normalized, lnk))
        except OSError:
            continue
    _shortcut_cache = shortcuts
    return shortcuts


def _find_app_shortcut(name: str) -> Path | None:
    """Find an installed Start Menu shortcut matching a spoken app name.

    Args:
        name: Human app name, e.g. 'telegram' or 'visual studio code'.

    Returns:
        Path to the best matching .lnk shortcut, or None.
    """
    query = re.sub(r"\W+", " ", name.strip().lower()).strip()
    if not query:
        return None

    tokens = [token for token in query.split() if token]
    best: tuple[int, Path] | None = None
    for shortcut_name, path in _iter_start_menu_shortcuts():
        if shortcut_name == query:
            score = 100
        elif query in shortcut_name or shortcut_name in query:
            score = 60 + len(query)
        elif tokens and all(token in shortcut_name for token in tokens):
            score = 30 + sum(len(token) for token in tokens)
        else:
            continue
        if best is None or score > best[0]:
            best = (score, path)
    return best[1] if best is not None else None


def _iter_installed_executables() -> list[tuple[str, Path]]:
    """Collect executables from common per-user/program-files install roots."""
    global _exe_cache
    if _exe_cache is not None:
        return _exe_cache

    roots = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs",
        Path(os.environ.get("PROGRAMFILES", "C:\\Program Files")),
        Path(os.environ.get("PROGRAMFILES(X86)", "C:\\Program Files (x86)")),
    ]
    found: list[tuple[str, Path]] = []
    for root in roots:
        if not str(root) or not root.is_dir():
            continue
        try:
            for exe in root.glob("*/*.exe"):
                normalized = re.sub(r"\W+", " ", exe.stem.lower()).strip()
                if normalized:
                    found.append((normalized, exe))
        except OSError:
            continue
    _exe_cache = found
    return found


def _find_installed_executable(name: str) -> Path | None:
    """Find an installed .exe whose name matches a spoken app name."""
    query = re.sub(r"\W+", " ", name.strip().lower()).strip()
    if not query:
        return None

    tokens = [token for token in query.split() if len(token) >= 3]
    items = _iter_installed_executables()

    # Exact executable-name matches always win (VS Code's Code.exe over OpenCode).
    for exe_name, path in items:
        if exe_name == query:
            return path

    best: tuple[int, Path] | None = None
    for exe_name, path in items:
        if query in exe_name or exe_name in query:
            score = 50 + min(len(exe_name), len(query))
        elif tokens and exe_name in tokens:
            score = 50 + len(exe_name)
        elif tokens:
            matched = [token for token in tokens if token in exe_name]
            if not matched:
                continue
            score = sum(len(token) for token in matched)
        else:
            continue
        if best is None or score > best[0]:
            best = (score, path)
    return best[1] if best is not None else None


def _find_uwp_app_id(name: str) -> tuple[str, str] | None:
    """Resolve installed Windows Store/UWP AppID via Get-StartApps (cached once)."""
    global _uwp_cache
    if sys.platform != "win32":
        return None
    if _uwp_cache is None:
        apps: list[tuple[str, str]] = []
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-StartApps | ForEach-Object { \"$($_.Name)|$($_.AppID)\" }",
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=6,
                creationflags=flags,
            )
            if proc.returncode == 0:
                for line in proc.stdout.splitlines():
                    if "|" in line:
                        app_name, app_id = line.split("|", 1)
                        norm = re.sub(r"\W+", " ", app_name.lower()).strip()
                        if norm and app_id.strip():
                            apps.append((norm, app_id.strip()))
        except Exception:
            pass
        _uwp_cache = apps

    query = re.sub(r"\W+", " ", name.strip().lower()).strip()
    if not query:
        return None
    for app_name, app_id in _uwp_cache:
        if app_name == query:
            return app_name, app_id
    for app_name, app_id in _uwp_cache:
        if app_name == "settings" and query != "settings":
            continue
        if query in app_name or (len(app_name) >= 4 and app_name in query):
            return app_name, app_id
    return None


def _snapshot_window_hwnds() -> set[int]:
    """Return current visible desktop window handles for spawn detection."""
    hwnds: set[int] = set()
    try:
        for w in gw.getAllWindows():
            hwnd = getattr(w, "_hWnd", None)
            title = (w.title or "").strip().lower()
            if hwnd and title and title not in _SKIP_WINDOW_TITLES:
                hwnds.add(int(hwnd))
    except Exception:
        pass
    return hwnds


def _get_hwnd_title(hwnd: int) -> str:
    """Return the native window title for an HWND."""
    if sys.platform != "win32" or not hwnd:
        return ""
    try:
        user32 = ctypes.windll.user32
        length = user32.GetWindowTextLengthW(int(hwnd))
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(int(hwnd), buf, length + 1)
        return buf.value.strip()
    except Exception:
        return ""


def _verify_foreground_window(expected_hwnd: int = 0, query_terms: list[str] | None = None) -> tuple[bool, int, str]:
    """Verify which window currently holds Windows foreground/top-window keyboard focus."""
    if sys.platform != "win32":
        return True, 0, ""
    try:
        user32 = ctypes.windll.user32
        fg_hwnd = int(user32.GetForegroundWindow() or 0)
        if not fg_hwnd:
            # Windows background/idle desktop may return fg=0; fall back to top visible non-Ultron Z-order window.
            top = _get_top_screen_window()
            top_hwnd = int(getattr(top, "_hWnd", 0) or 0) if top is not None else 0
            top_title = _get_hwnd_title(top_hwnd) or (getattr(top, "title", "") or "").strip() if top_hwnd else ""
            if top_hwnd and user32.IsWindowVisible(top_hwnd):
                if expected_hwnd and (
                    top_hwnd == int(expected_hwnd)
                    or int(user32.GetAncestor(top_hwnd, 3) or 0) == int(user32.GetAncestor(int(expected_hwnd), 3) or 0)
                ):
                    return True, top_hwnd, top_title
                if query_terms and any(term in top_title.lower() for term in query_terms if term):
                    return True, top_hwnd, top_title
            return False, 0, ""
        fg_title = _get_hwnd_title(fg_hwnd)
        if fg_title.lower() == "ultron":
            return False, fg_hwnd, fg_title
        if expected_hwnd and fg_hwnd == int(expected_hwnd):
            return True, fg_hwnd, fg_title
        if expected_hwnd:
            GA_ROOTOWNER = 3
            root_fg = int(user32.GetAncestor(fg_hwnd, GA_ROOTOWNER) or 0)
            root_exp = int(user32.GetAncestor(int(expected_hwnd), GA_ROOTOWNER) or 0)
            if root_fg and root_fg == root_exp:
                return True, fg_hwnd, fg_title
        if query_terms:
            low_title = fg_title.lower()
            if any(term in low_title for term in query_terms if term):
                return True, fg_hwnd, fg_title
        return False, fg_hwnd, fg_title
    except Exception:
        return False, 0, ""


def _focus_and_verify_window(win: Any, query_terms: list[str] | None = None, attempts: int = 4) -> tuple[bool, str]:
    """Bring a window to foreground and verify active focus on Windows."""
    hwnd = int(getattr(win, "_hWnd", 0) or 0)
    for idx in range(max(1, attempts)):
        try:
            if sys.platform == "win32" and hwnd:
                _force_foreground_win32(hwnd)
            else:
                if getattr(win, "isMinimized", False):
                    win.restore()
                win.activate()
                return True, (win.title or "").strip()
        except Exception:
            pass
        time.sleep(0.08)
        ok, _, fg_title = _verify_foreground_window(hwnd, query_terms=query_terms)
        if ok:
            return True, fg_title or (win.title or "").strip()
        # Nudge Windows focus lock cleanly on retry
        if idx == 1 and sys.platform == "win32":
            try:
                pyautogui.press("alt")
            except Exception:
                pass
    return False, (getattr(win, "title", "") or "").strip()


def _find_candidate_windows(terms: list[str]) -> list[Any]:
    """Return usable desktop windows whose title matches any query term."""
    wins: list[Any] = []
    try:
        all_wins = gw.getAllWindows()
    except Exception:
        return wins
    for w in all_wins:
        title = (w.title or "").strip()
        low = title.lower()
        if not title or low in _SKIP_WINDOW_TITLES:
            continue
        if getattr(w, "width", 0) < 120 or getattr(w, "height", 0) < 80:
            continue
        if any(t in low for t in terms if t):
            wins.append(w)
    return wins


def _query_terms_for_target(target: str) -> list[str]:
    """Build normalized title-matching tokens for a desktop app/window query."""
    cleaned = re.sub(r"[^\w\s]", " ", target.lower()).strip()
    cleaned = cleaned.replace(".exe", "").strip()
    terms = [cleaned] if cleaned else []
    for part in cleaned.split():
        if len(part) >= 3 and part not in terms:
            terms.append(part)
    if "notepad" in cleaned:
        terms.append("notepad")
    return terms


def _record_launched_app(query: str, hwnd: int, title: str) -> None:
    global _last_launched_app_query, _last_launched_hwnd, _last_launched_title, _last_launched_app_at
    _last_launched_app_query = query.strip().lower()
    _last_launched_hwnd = int(hwnd or 0)
    _last_launched_title = title.strip()
    _last_launched_app_at = time.monotonic()


def _wait_and_focus_launched_window(
    target_label: str,
    before_hwnds: set[int],
    timeout: float = 3.2,
) -> tuple[Any | None, bool, str]:
    """Wait for a newly launched GUI window to appear, stabilize, and take focus."""
    terms = _query_terms_for_target(target_label)
    deadline = time.monotonic() + max(0.3, timeout)
    chosen: Any | None = None

    while time.monotonic() < deadline:
        try:
            all_wins = gw.getAllWindows()
        except Exception:
            all_wins = []
        new_usable: list[Any] = []
        matched_usable: list[Any] = []
        for w in all_wins:
            title = (w.title or "").strip()
            low = title.lower()
            hwnd = int(getattr(w, "_hWnd", 0) or 0)
            if not hwnd or not title or low in _SKIP_WINDOW_TITLES:
                continue
            if getattr(w, "width", 0) < 120 or getattr(w, "height", 0) < 80:
                continue
            if hwnd not in before_hwnds:
                new_usable.append(w)
            if terms and any(t in low for t in terms):
                matched_usable.append(w)

        if matched_usable:
            chosen = next((w for w in matched_usable if int(getattr(w, "_hWnd", 0) or 0) not in before_hwnds), matched_usable[0])
            break
        if new_usable:
            chosen = new_usable[0]
            break
        time.sleep(0.08)

    if chosen is None:
        return None, False, ""

    # Windows 11 Notepad opens bare "Notepad" first and restores prior file tabs ~300-600ms later.
    if any("notepad" in t for t in terms):
        settle_deadline = time.monotonic() + 0.65
        while time.monotonic() < settle_deadline:
            live_title = _get_hwnd_title(int(getattr(chosen, "_hWnd", 0) or 0)) or (chosen.title or "").strip()
            if live_title.lower() != "notepad":
                break
            time.sleep(0.08)

    focused, verified_title = _focus_and_verify_window(chosen, query_terms=terms)
    hwnd = int(getattr(chosen, "_hWnd", 0) or 0)
    final_title = verified_title or _get_hwnd_title(hwnd) or (chosen.title or "").strip()
    _record_launched_app(target_label, hwnd, final_title)
    return chosen, focused, final_title


def _ensure_clean_notepad_tab_if_restored(win: Any, new_document: bool, verified_title: str) -> str:
    """Open a clean Untitled tab in Windows 11 Notepad instead of typing into an old restored file."""
    low = (verified_title or getattr(win, "title", "") or "").lower()
    if "notepad" not in low:
        return verified_title
    is_untitled = "untitled" in low or low.strip() == "notepad"
    if not new_document and is_untitled:
        return verified_title
    if is_untitled and new_document:
        return verified_title

    # A named file tab (e.g. 'status.txt - Notepad') was restored automatically; open Ctrl+N clean tab.
    pyautogui.hotkey("ctrl", "n")
    time.sleep(0.28)
    hwnd = int(getattr(win, "_hWnd", 0) or 0)
    updated_title = _get_hwnd_title(hwnd)
    if updated_title:
        return updated_title
    return verified_title


def ensure_window_ready_for_input(
    target_window: str = "",
    new_document: bool = False,
    launch_if_missing: bool = False,
    timeout: float = 3.5,
) -> tuple[bool, int, str]:
    """Wait for, focus, and verify foreground keyboard focus on a target window.

    Args:
        target_window: Window title or app name (empty checks recent launch if foreground is Ultron/empty).
        new_document: When True for Notepad, ensures a clean Untitled tab is active.
        launch_if_missing: Launch the named app automatically when no matching window exists.
        timeout: Seconds to wait for the window and focus verification.

    Returns:
        Tuple of (focus_verified, hwnd, active_title).
    """
    query = target_window.strip()
    if not query and _last_launched_app_query and (time.monotonic() - _last_launched_app_at) < 12.0:
        ok_now, fg_hwnd, fg_title = _verify_foreground_window()
        if not ok_now or (fg_title.lower() in {"", "ultron"}):
            query = _last_launched_app_query
        elif _last_launched_hwnd and fg_hwnd == _last_launched_hwnd:
            final_title = _ensure_clean_notepad_tab_if_restored(
                type("_Win", (), {"_hWnd": fg_hwnd, "title": fg_title})(),
                new_document=new_document,
                verified_title=fg_title,
            )
            return True, fg_hwnd, final_title

    if not query:
        ok_now, fg_hwnd, fg_title = _verify_foreground_window()
        return (ok_now or sys.platform != "win32"), fg_hwnd, fg_title

    terms = _query_terms_for_target(query)
    if sys.platform != "win32":
        return True, 0, query

    deadline = time.monotonic() + max(0.3, timeout)
    win: Any | None = None
    while time.monotonic() < deadline:
        if _last_launched_hwnd and _last_launched_app_query == query.lower() and (time.monotonic() - _last_launched_app_at) < 12.0:
            fg_ok, fg_hwnd, fg_title = _verify_foreground_window(_last_launched_hwnd, query_terms=terms)
            if fg_ok:
                final_title = _ensure_clean_notepad_tab_if_restored(
                    type("_Win", (), {"_hWnd": fg_hwnd, "title": fg_title})(),
                    new_document=new_document,
                    verified_title=fg_title,
                )
                return True, fg_hwnd, final_title
        matches = _find_candidate_windows(terms)
        if matches:
            win = matches[0]
            break
        if launch_if_missing:
            launch_app_or_url(query)
            launch_if_missing = False
        time.sleep(0.08)

    if win is None:
        return False, 0, ""

    if any("notepad" in t for t in terms):
        settle = time.monotonic() + 0.55
        while time.monotonic() < settle:
            cur_t = _get_hwnd_title(int(getattr(win, "_hWnd", 0) or 0)) or (win.title or "").strip()
            if cur_t.lower() != "notepad":
                break
            time.sleep(0.08)

    ok, verified_title = _focus_and_verify_window(win, query_terms=terms)
    hwnd = int(getattr(win, "_hWnd", 0) or 0)
    if ok:
        verified_title = _ensure_clean_notepad_tab_if_restored(win, new_document=new_document, verified_title=verified_title)
        _record_launched_app(query, hwnd, verified_title)
    return ok, hwnd, verified_title


def launch_app_or_url(target: str) -> str:
    """Launch a desktop application, Windows Settings page, folder, Windows URI, or web URL.

    Args:
        target: Application name, settings page (e.g. 'bluetooth settings'), folder name, executable path, Windows URI, or HTTP/HTTPS URL.

    Returns:
        Status message confirming launch or describing why it failed.
    """
    cleaned = target.strip()
    if not cleaned:
        return "No target specified to launch."

    if cleaned.startswith(("http://", "https://")):
        return _open_web_url(cleaned)

    if _looks_like_url(cleaned):
        if not os.path.exists(cleaned):
            url = cleaned if cleaned.lower().startswith(("http://", "https://")) else f"https://{cleaned}"
            return _open_web_url(url, site_hint=cleaned.split(".")[0])

    if sys.platform == "win32":
        settings_uri = _resolve_settings_uri(cleaned)
        if settings_uri is not None:
            os.startfile(settings_uri)  # type: ignore[attr-defined]
            return f"Opened {cleaned}."

    folder_target = USER_FOLDER_ALIASES.get(cleaned.lower())
    if folder_target is not None and folder_target.exists():
        if sys.platform == "win32":
            os.startfile(str(folder_target))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(folder_target)], start_new_session=True)
        return f"Opened folder: {folder_target}"

    # Prevent accidental duplicate spawns from rapid voice repeats within 2.5s.
    low_clean = cleaned.lower()
    if (
        _last_launched_app_query == low_clean
        and (time.monotonic() - _last_launched_app_at) < 2.5
        and _last_launched_hwnd
    ):
        ok, _, verified_title = ensure_window_ready_for_input(cleaned, launch_if_missing=False, timeout=1.0)
        if ok:
            return f"Focused already-launched '{verified_title or cleaned}'."

    alias = APP_ALIASES.get(low_clean, cleaned)
    is_browser = any(b in low_clean or b in alias.lower() for b in _BROWSER_NAMES)
    before_hwnds = _snapshot_window_hwnds() if sys.platform == "win32" else set()

    def _finish_launch(label: str) -> str:
        _record_browser_launch(label)
        if is_browser or sys.platform != "win32":
            return f"Launched '{label}'."
        win, focused, win_title = _wait_and_focus_launched_window(cleaned, before_hwnds, timeout=3.2)
        if win is not None and focused:
            return f"Launched '{label}' (focused '{win_title}')."
        if win is not None:
            return f"Launched '{label}' ('{win_title}', foreground focus unverified)."
        return f"Launched '{label}'."

    if sys.platform == "win32" and (alias.endswith(":") or os.path.exists(alias)):
        os.startfile(alias)  # type: ignore[attr-defined]
        return _finish_launch(alias)

    resolved = shutil.which(alias)
    if resolved:
        subprocess.Popen([resolved], start_new_session=True)
        return _finish_launch(resolved)

    # Fall back to installed Start Menu / Desktop shortcuts (Telegram, Spotify, Discord...)
    shortcut = _find_app_shortcut(cleaned)
    if shortcut is not None:
        try:
            os.startfile(str(shortcut))  # type: ignore[attr-defined]
            return _finish_launch(shortcut.stem)
        except OSError:
            pass

    installed = _find_installed_executable(cleaned)
    if installed is not None:
        try:
            subprocess.Popen([str(installed)], start_new_session=True)
            return _finish_launch(installed.stem)
        except OSError:
            pass

    # Fall back to Microsoft Store / UWP apps (WhatsApp, Photos, Store, etc.)
    uwp = _find_uwp_app_id(cleaned)
    if uwp is not None:
        uwp_name, app_id = uwp
        try:
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"], start_new_session=True)
            return _finish_launch(uwp_name)
        except OSError:
            pass

    # Known services with no local install open their web app instead of failing.
    web_url = _resolve_web_app(cleaned)
    if web_url:
        _open_web_url(web_url, site_hint=cleaned)
        return f"Opened the web version of {cleaned}: {web_url}"

    try:
        parts = shlex.split(alias, posix=(sys.platform != "win32"))
        subprocess.Popen(parts, start_new_session=True)
        return _finish_launch(alias)
    except OSError as exc:
        if sys.platform == "win32":
            try:
                os.startfile(alias)  # type: ignore[attr-defined]
                return _finish_launch(alias)
            except OSError as start_exc:
                return f"Failed to launch '{cleaned}': {start_exc}"
        return f"Failed to launch '{cleaned}': {exc}"


def list_running_processes(
    limit: int = 25, filter_name: str | None = None
) -> list[dict[str, Any]]:
    """List currently running processes sorted by memory usage.

    Args:
        limit: Maximum number of processes to return (default 25).
        filter_name: Optional case-insensitive substring to filter process names.

    Returns:
        List of dictionaries containing pid, name, and memory_mb.
    """
    query = filter_name.strip().lower() if filter_name else None
    results: list[dict[str, Any]] = []

    for proc in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            info = proc.info
            name = info.get("name") or ""
            if query and query not in name.lower():
                continue
            mem = info.get("memory_info")
            mem_mb = round(mem.rss / (1024 * 1024), 1) if mem else 0.0
            results.append(
                {
                    "pid": info["pid"],
                    "name": name,
                    "memory_mb": mem_mb,
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    results.sort(key=lambda item: item["memory_mb"], reverse=True)
    return results[: max(1, min(100, int(limit)))]


_SKIP_WINDOW_TITLES = {
    "ultron",
    "program manager",
    "windows input experience",
    "microsoft text input application",
    "settings",
    "default ime",
}


def _get_top_screen_window() -> Any | None:
    """Walk Windows Z-order to find the topmost visible non-Ultron desktop window."""
    if sys.platform != "win32":
        wins = [w for w in gw.getAllWindows() if w.title and w.title.strip().lower() != "ultron"]
        return wins[0] if wins else None

    user32 = ctypes.windll.user32
    GW_HWNDNEXT = 2
    by_hwnd: dict[int, Any] = {}
    for w in gw.getAllWindows():
        hwnd = getattr(w, "_hWnd", None)
        title = (w.title or "").strip()
        if not hwnd or not title or title.lower() in {"ultron", "program manager", "windows input experience", "default ime"}:
            continue
        if w.isMinimized or getattr(w, "width", 0) < 140 or getattr(w, "height", 0) < 90:
            continue
        by_hwnd[int(hwnd)] = w

    cur = user32.GetTopWindow(None)
    seen = 0
    while cur and seen < 250:
        seen += 1
        win = by_hwnd.get(int(cur))
        if win is not None and user32.IsWindowVisible(cur):
            return win
        cur = user32.GetWindow(cur, GW_HWNDNEXT)

    return next(iter(by_hwnd.values()), None)


def get_active_window_title() -> str:
    """Return the title of the top active desktop window on screen (skipping Ultron HUD)."""
    top_win = _get_top_screen_window()
    if top_win is not None and top_win.title:
        return top_win.title.strip()
    if sys.platform != "win32":
        return ""
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        ctypes.windll.user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value.strip()
    except Exception:
        return ""


def list_open_windows() -> list[str]:
    """List titles of currently visible desktop windows ordered sensibly.

    Returns:
        List of non-empty window title strings.
    """
    titles: list[str] = []
    top = _get_top_screen_window()
    if top is not None and top.title:
        titles.append(top.title.strip())
    for win in gw.getAllWindows():
        title = (win.title or "").strip()
        if not title or title.lower() in {"ultron", "program manager", "default ime", "windows input experience"}:
            continue
        if getattr(win, "width", 0) < 120 or getattr(win, "height", 0) < 80:
            continue
        if title not in titles:
            titles.append(title)
    return titles[:25]


def _force_foreground_win32(hwnd: int) -> None:
    """Reliably bring a window to the foreground on Windows 11 bypassing background focus locks."""
    if sys.platform != "win32" or not hwnd:
        return
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    SW_RESTORE = 9
    SW_SHOW = 5
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    else:
        user32.ShowWindow(hwnd, SW_SHOW)

    fg_hwnd = user32.GetForegroundWindow()
    fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
    cur_tid = kernel32.GetCurrentThreadId()
    attached = False
    if fg_tid and fg_tid != cur_tid:
        attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(cur_tid, fg_tid, False)


def _get_window_class(hwnd: int) -> str:
    """Return Win32 window class name (e.g. CabinetWClass for File Explorer)."""
    if sys.platform != "win32" or not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(128)
    ctypes.windll.user32.GetClassNameW(int(hwnd), buf, 128)
    return buf.value


def _is_explorer_query(query: str) -> bool:
    q = re.sub(r"[^\w\s]", " ", query.lower()).strip()
    q = re.sub(r"\s+", " ", q)
    return q in {
        "explorer",
        "explorer exe",
        "file explorer",
        "fi explorer",
        "files",
        "windows explorer",
        "folder window",
    } or "file explorer" in q or "fi explorer" in q


_PROTECTED_PROCESS_NAMES = {
    "system",
    "registry",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "services.exe",
    "lsass.exe",
    "svchost.exe",
    "winlogon.exe",
    "dwm.exe",
    "explorer.exe",
    "taskmgr.exe",
    "ultron.exe",
}


_CURRENT_WINDOW_ALIASES = {
    "current",
    "current window",
    "this window",
    "active window",
    "front window",
    "foreground window",
    "current window on screen",
    "this window on screen",
    "window on screen",
    "active window on screen",
    "current app",
    "this app",
    "active app",
    "it",
    "that",
    "screen",
}


def _fuzzy_match_windows(query: str) -> list[Any]:
    q = re.sub(r"[^\w\s]", " ", query.lower()).strip()
    if not q:
        return []
    candidates = [
        w
        for w in gw.getAllWindows()
        if w.title
        and w.title.strip().lower() not in {"ultron", "program manager", "default ime", "windows input experience"}
        and getattr(w, "width", 0) >= 120
    ]
    best_score = 0.0
    best_win = None
    for w in candidates:
        title_low = w.title.strip().lower()
        # Check against full title and individual title segments (e.g. "YouTube - Google Chrome")
        parts = [title_low] + [p.strip() for p in re.split(r"[-—|]+", title_low) if p.strip()]
        for part in parts:
            score = difflib.SequenceMatcher(None, q, part).ratio()
            if score > best_score:
                best_score = score
                best_win = w
    if best_win is not None and best_score >= 0.56:
        return [best_win]
    return []


_SELF_WINDOW_ALIASES = {
    "yourself",
    "ultron",
    "hud",
    "orb",
    "hologram",
    "your window",
}


def window_action(title_query: str, action: str = "focus") -> str:
    """Focus, minimize, maximize, restore, or close an open desktop window by title.

    Args:
        title_query: Window title substring, 'current window', 'yourself', or 'file explorer'.
        action: One of 'focus', 'minimize', 'maximize', 'restore', or 'close'.

    Returns:
        Confirmation message naming the window and action performed.
    """
    query = re.sub(r"\s+on\s+(?:the\s+)?screen$", "", title_query.strip().lower()).strip()
    query = re.sub(r"^(?:the|my)\s+", "", query).strip()
    if not query:
        return "Specify a window title."

    # Treat any Windows Settings subpage query cleanly as the Settings window
    if query in {"setting", "computer setting", "computer settings", "windows settings", "pc settings"} or (
        _resolve_settings_uri(query) is not None and "setting" in query
    ):
        query = "settings"

    if query in _SELF_WINDOW_ALIASES:
        matches = [
            w for w in gw.getAllWindows() if w.title and w.title.strip().lower() == "ultron"
        ]
        if not matches and sys.platform == "win32":
            hwnd = ctypes.windll.user32.FindWindowW(None, "Ultron")
            if hwnd:
                act_self = action.strip().lower()
                if act_self == "minimize":
                    ctypes.windll.user32.ShowWindow(int(hwnd), 6)  # SW_MINIMIZE
                    return "Minimized 'Ultron'."
                if act_self == "maximize":
                    ctypes.windll.user32.ShowWindow(int(hwnd), 3)  # SW_MAXIMIZE
                    return "Maximized 'Ultron'."
                if act_self == "restore":
                    ctypes.windll.user32.ShowWindow(int(hwnd), 9)  # SW_RESTORE
                    return "Restored 'Ultron'."
                _force_foreground_win32(int(hwnd))
                return "Brought 'Ultron' to the foreground."
    elif query in _CURRENT_WINDOW_ALIASES:
        top = _get_top_screen_window()
        matches = [top] if top is not None else []
    elif sys.platform == "win32" and _is_explorer_query(query):
        matches = [
            w
            for w in gw.getAllWindows()
            if w.title and _get_window_class(getattr(w, "_hWnd", 0)) in {"CabinetWClass", "ExploreWClass"}
        ]
        if not matches and action.strip().lower() == "close":
            return "No File Explorer window is open."
    else:
        matches = [
            w
            for w in gw.getAllWindows()
            if w.title and query in w.title.lower() and w.title.strip().lower() != "ultron"
        ]
        if not matches:
            matches = _fuzzy_match_windows(query)

    if not matches and query == "settings" and action.strip().lower() != "close":
        # Open Windows Settings if it is not running yet
        if sys.platform == "win32":
            os.startfile("ms-settings:")  # type: ignore[attr-defined]
            return "Opened Settings in the foreground."
        return "No open window found matching 'settings'."

    if not matches:
        return f"No open window found matching '{title_query}'."

    win = matches[0]
    act = action.strip().lower()
    try:
        if act == "close":
            gate = get_safety_gate()
            gate.confirm(
                "close_window",
                f"Close open window(s) matching '{title_query}'",
                details=", ".join((w.title or "")[:60] for w in matches[:5]),
                risk_hint=RiskLevel.SAFE,
            )
            closed_titles: list[str] = []
            WM_CLOSE = 0x0010
            for target_win in matches:
                try:
                    hwnd = getattr(target_win, "_hWnd", None)
                    if sys.platform == "win32" and hwnd:
                        ctypes.windll.user32.PostMessageW(int(hwnd), WM_CLOSE, 0, 0)
                    else:
                        target_win.close()
                    if target_win.title and target_win.title not in closed_titles:
                        closed_titles.append(target_win.title)
                except Exception:
                    continue
            return f"Closed {', '.join(closed_titles[:3]) or title_query}."
        if act == "minimize":
            win.minimize()
            return f"Minimized '{win.title}'."
        if act == "maximize":
            win.maximize()
            return f"Maximized '{win.title}'."
        if act == "restore":
            win.restore()
            return f"Restored '{win.title}'."

        hwnd = getattr(win, "_hWnd", None)
        if sys.platform == "win32" and hwnd:
            _force_foreground_win32(int(hwnd))
        else:
            if win.isMinimized:
                win.restore()
            win.activate()
        return f"Brought '{win.title}' to the foreground."
    except Exception as exc:
        return f"Found '{win.title}' but could not {act} it: {exc}"


def focus_window(title_query: str) -> str:
    """Bring an open desktop window matching the title query to the foreground.

    Args:
        title_query: Case-insensitive substring of the window title to focus.

    Returns:
        Confirmation message naming the focused window, or a not-found notice.
    """
    return window_action(title_query, action="focus")


_BROWSER_MARKERS = ("google chrome", "microsoft edge", "mozilla firefox", "brave", "opera", "vivaldi")
_SITE_SEARCH_URLS = {
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "github": "https://github.com/search?q={q}",
    "wikipedia": "https://en.wikipedia.org/wiki/Special:Search?search={q}",
    "amazon": "https://www.amazon.com/s?k={q}",
    "reddit": "https://www.reddit.com/search/?q={q}",
    "google": "https://www.google.com/search?q={q}",
}


def search_in_active_tab(query: str, site_hint: str | None = None) -> str:
    """Search inside an already-open browser tab instead of opening a new tab.

    Args:
        query: Search keywords to query (e.g. 'ronaldo').
        site_hint: Optional site name such as 'youtube', 'google', 'github', 'wikipedia', 'amazon', or 'reddit'.

    Returns:
        Confirmation stating the search URL loaded into the active tab.
    """
    cleaned_q = query.strip()
    if not cleaned_q:
        return "No search query provided."

    hint = (site_hint or "").strip().lower()
    browser_wins = [
        w
        for w in gw.getAllWindows()
        if w.title and any(b in w.title.lower() for b in _BROWSER_MARKERS)
    ]

    chosen_win = None
    if hint:
        chosen_win = next((w for w in browser_wins if hint in w.title.lower()), None)
    if chosen_win is None and sys.platform == "win32":
        fg_hwnd = ctypes.windll.user32.GetForegroundWindow()
        chosen_win = next((w for w in browser_wins if getattr(w, "_hWnd", None) == fg_hwnd), None)
    if chosen_win is None:
        chosen_win = next(
            (w for w in browser_wins if any(site in w.title.lower() for site in _SITE_SEARCH_URLS)),
            browser_wins[0] if browser_wins else None,
        )

    site_key = hint if hint in _SITE_SEARCH_URLS else ""
    if not site_key and chosen_win is not None:
        lower_title = chosen_win.title.lower()
        for site in _SITE_SEARCH_URLS:
            if site in lower_title:
                site_key = site
                break
    if not site_key and _last_launched_site in _SITE_SEARCH_URLS:
        site_key = _last_launched_site
    if not site_key:
        site_key = "google"

    search_url = _SITE_SEARCH_URLS[site_key].format(q=urllib.parse.quote_plus(cleaned_q))

    if chosen_win is not None:
        hwnd = getattr(chosen_win, "_hWnd", None)
        if sys.platform == "win32" and hwnd:
            _force_foreground_win32(int(hwnd))
        else:
            chosen_win.activate()
        time.sleep(0.15)
        prev_clip: str | None = None
        try:
            prev_clip = pyperclip.paste()
        except Exception:
            prev_clip = None
        try:
            pyperclip.copy(search_url)
            pyautogui.hotkey("ctrl", "l")
            time.sleep(0.06)
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.05)
            pyautogui.press("enter")
            if prev_clip is not None:
                time.sleep(0.12)
                try:
                    pyperclip.copy(prev_clip)
                except Exception:
                    pass
            return f"Searched '{cleaned_q}' in active {site_key} tab."
        except Exception:
            pass

    webbrowser.open(search_url)
    return f"Opened {site_key} search for '{cleaned_q}'."


def close_app_or_process(name_or_pid: str) -> str:
    """Terminate a running application or process by name or PID.

    Args:
        name_or_pid: Process PID (e.g. '1234') or process name substring (e.g. 'chrome', 'notepad').

    Returns:
        Summary of terminated processes, or cancellation/not-found message.
    """
    target = name_or_pid.strip()
    if not target:
        return "Please specify a process name or PID to close."

    if _is_explorer_query(target.lower().replace(".exe", "")):
        return window_action("file explorer", action="close")

    matched: list[psutil.Process] = []
    if target.isdigit():
        try:
            matched.append(psutil.Process(int(target)))
        except psutil.NoSuchProcess:
            return f"No running process found with PID {target}."
    else:
        query = target.lower()
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                pname = (proc.info.get("name") or "").lower()
                if query in pname and proc.pid != os.getpid():
                    matched.append(proc)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

    if not matched:
        return f"No running process matched '{target}'."

    proc_names: list[str] = []
    for p in matched:
        try:
            proc_names.append(p.name())
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            proc_names.append(f"PID {p.pid}")

    summary = ", ".join(f"{pname} (PID {p.pid})" for pname, p in zip(proc_names[:8], matched[:8]))
    if len(matched) > 8:
        summary += f", ... (+{len(matched) - 8} more)"

    requires_confirm = target.isdigit() or any(
        pname.lower() in _PROTECTED_PROCESS_NAMES for pname in proc_names
    )
    gate = get_safety_gate()
    if not gate.confirm(
        "close_app_or_process",
        f"Terminate {len(matched)} process(es) matching '{target}'?",
        details=summary,
        risk_hint=RiskLevel.CONFIRM_REQUIRED if requires_confirm else RiskLevel.SAFE,
    ):
        return f"Cancelled closing '{target}': user denied confirmation."

    closed: list[str] = []
    errors: list[str] = []
    for proc in matched:
        try:
            pname = proc.name()
            pid = proc.pid
            proc.terminate()
            closed.append(f"{pname} ({pid})")
        except (psutil.NoSuchProcess, psutil.AccessDenied) as exc:
            errors.append(f"PID {proc.pid}: {exc}")

    msg = f"Terminated: {', '.join(closed)}." if closed else "No processes terminated."
    if errors:
        msg += f" Errors: {'; '.join(errors)}"
    return msg
