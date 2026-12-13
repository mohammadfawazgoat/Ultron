"""Runtime path resolution and first-launch data migration for Ultron."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from dotenv import dotenv_values, load_dotenv

APP_NAME = "Ultron"


def get_bundle_dir() -> Path:
    """Return the read-only application/bundle root directory."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent.parent


def get_user_data_dir() -> Path:
    """Return the writable OS user app-data directory for Ultron."""
    override = os.environ.get("ULTRON_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()

    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return base / APP_NAME

    xdg_data = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg_data) if xdg_data else Path.home() / ".local" / "share"
    return base / APP_NAME


def get_themes_dir() -> Path:
    """Return the user-editable themes directory inside app-data."""
    return get_user_data_dir() / "themes"


def get_logs_dir() -> Path:
    """Return the logs directory inside app-data."""
    return get_user_data_dir() / "logs"


def get_data_dir() -> Path:
    """Return the persistent data directory inside app-data."""
    return get_user_data_dir() / "data"


def get_models_dir() -> Path:
    """Return the local CPU speech models cache directory inside app-data."""
    return get_user_data_dir() / "models"


def get_backups_dir() -> Path:
    """Return the backups directory for self-modification rollbacks."""
    return get_user_data_dir() / "backups"


def get_selfdev_dir() -> Path:
    """Return the isolated self-development workspaces and change metadata directory."""
    return get_user_data_dir() / "selfdev"


def get_source_repo_dir() -> Path | None:
    """Locate the editable Ultron source repository root (works from source or packaged .exe)."""
    if os.environ.get("ULTRON_NO_SOURCE_CHECKOUT", "").strip().lower() in {"1", "true", "yes"}:
        return None
    if os.environ.get("ULTRON_STANDALONE", "").strip().lower() in {"1", "true", "yes"}:
        return None

    override = os.environ.get("ULTRON_REPO_DIR", "").strip()
    if override:
        if override.lower() in {"none", "null", "disabled"}:
            return None
        p = Path(override).expanduser().resolve()
        if (p / "main.py").is_file() and (p / "tools").is_dir():
            return p

    if not getattr(sys, "frozen", False):
        here = Path(__file__).resolve().parent.parent
        if (here / "main.py").is_file() and (here / "tools").is_dir():
            return here

    # Search parents of sys.executable (e.g. dist_new\Ultron\Ultron.exe -> Ultron repo root)
    exe_path = Path(sys.executable).resolve()
    for parent in exe_path.parents:
        if (parent / "main.py").is_file() and (parent / "tools").is_dir():
            return parent

    for candidate in (
        Path.home() / "Documents" / "Ultron",
        Path("C:/Users/hp/Documents/Ultron"),
    ):
        if (candidate / "main.py").is_file() and (candidate / "tools").is_dir():
            return candidate
    return None


def get_db_path() -> Path:
    """Return the SQLite database path inside app-data."""
    return get_data_dir() / "ultron.db"


def get_settings_path() -> Path:
    """Return the JSON user settings path inside app-data."""
    return get_data_dir() / "settings.json"


def get_env_path() -> Path:
    """Return the user .env file path inside app-data."""
    return get_user_data_dir() / ".env"


def ensure_user_data_dirs() -> Path:
    """Create app-data subdirectories and migrate bundled default themes if missing."""
    root = get_user_data_dir()
    for subdir in (
        root,
        get_themes_dir(),
        get_logs_dir(),
        get_data_dir(),
        get_models_dir(),
        get_backups_dir(),
        get_selfdev_dir(),
    ):
        subdir.mkdir(parents=True, exist_ok=True)

    bundled_themes = get_bundle_dir() / "themes"
    user_themes = get_themes_dir()
    obsolete_themes = {
        "stealth_mono.json",
        "ultron_cognitive_blue.json",
        "ultron_overdrive_crimson.json",
        "ultron_quantum_emerald.json",
        "jarvis_cyan.json",
        "ultron_crimson.json",
    }
    for obsolete in obsolete_themes:
        obsolete_path = user_themes / obsolete
        if obsolete_path.exists():
            try:
                obsolete_path.unlink()
            except OSError:
                pass
    if bundled_themes.is_dir():
        for theme_file in bundled_themes.glob("*.json"):
            dest = user_themes / theme_file.name
            if not dest.exists():
                shutil.copy2(theme_file, dest)
            else:
                # Merge newly added theme schema keys while preserving user edits
                try:
                    bundled_data = json.loads(theme_file.read_text(encoding="utf-8"))
                    user_data = json.loads(dest.read_text(encoding="utf-8"))
                    if isinstance(bundled_data, dict) and isinstance(user_data, dict):
                        changed = False
                        for k, v in bundled_data.items():
                            if k not in user_data:
                                user_data[k] = v
                                changed = True
                        if changed:
                            dest.write_text(json.dumps(user_data, indent=2), encoding="utf-8")
                except (OSError, json.JSONDecodeError):
                    pass

    user_env = get_env_path()
    if not user_env.exists():
        user_env.write_text("GEMINI_API_KEY=\n", encoding="utf-8")

    return root


def load_user_env() -> None:
    """Load environment variables from app-data .env, falling back to local dev .env."""
    ensure_user_data_dirs()
    user_env = get_env_path()
    if user_env.exists():
        user_values = dotenv_values(user_env)
        user_key = (user_values.get("GEMINI_API_KEY") or "").strip()
        load_dotenv(dotenv_path=user_env, override=bool(user_key))

    current_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not current_key or current_key == "your_gemini_api_key_here":
        dev_env = get_bundle_dir() / ".env"
        if dev_env.exists() and dev_env.resolve() != user_env.resolve():
            values = dotenv_values(dev_env)
            dev_key = (values.get("GEMINI_API_KEY") or "").strip()
            if dev_key and dev_key != "your_gemini_api_key_here":
                os.environ["GEMINI_API_KEY"] = dev_key


def get_api_key() -> str:
    """Return the configured Gemini API key, or empty string if unset/placeholder."""
    load_user_env()
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if key == "your_gemini_api_key_here":
        return ""
    return key


def save_api_key(api_key: str) -> Path:
    """Persist GEMINI_API_KEY into the OS app-data .env file and update os.environ."""
    ensure_user_data_dirs()
    cleaned = api_key.strip()
    env_path = get_env_path()

    lines: list[str] = []
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()

    updated = False
    new_lines: list[str] = []
    for line in lines:
        if line.strip().startswith("GEMINI_API_KEY="):
            new_lines.append(f"GEMINI_API_KEY={cleaned}")
            updated = True
        else:
            new_lines.append(line)
    if not updated:
        new_lines.append(f"GEMINI_API_KEY={cleaned}")

    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    os.environ["GEMINI_API_KEY"] = cleaned
    return env_path


def load_settings() -> dict[str, Any]:
    """Load persisted Ultron settings from app-data."""
    ensure_user_data_dirs()
    path = get_settings_path()
    defaults: dict[str, Any] = {
        "settings_version": 4,
        "active_theme": "ultron_skull_crimson",
        "safe_mode": True,
        "wake_word": "hey_ultron",
        "always_listen": True,
        "tts_enabled": True,
        "tts_voice": "bm_george",
        "input_device": "",
        "output_device": "",
        "whisper_model": "tiny.en",
        "gemini_model": "gemini-3.5-flash-lite",
        "coding_provider": "auto",
        "coding_gemini_model": "gemini-3.5-flash-lite",
        "coding_local_model": "qwen2.5-coder:7b",
        "auto_update": True,
        "update_check_timeout": 8,
    }
    if not path.exists():
        return defaults
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            if int(data.get("settings_version", 1)) < 4 or data.get("active_theme") != "ultron_skull_crimson":
                data["active_theme"] = "ultron_skull_crimson"
                data["tts_voice"] = "bm_george"
                data["whisper_model"] = "tiny.en"
                data["always_listen"] = True
                data["settings_version"] = 4
                defaults.update(data)
                save_settings(defaults)
                return defaults
            defaults.update(data)
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return defaults


def save_settings(settings: dict[str, Any]) -> None:
    """Persist Ultron settings JSON into app-data."""
    ensure_user_data_dirs()
    path = get_settings_path()
    path.write_text(json.dumps(settings, indent=2), encoding="utf-8")
