"""Qt/QML AudioBridge exposing live state, RMS spectrum, PC telemetry, themes, and commands."""

from __future__ import annotations

import collections
from datetime import datetime
import json
import math
import re
import subprocess
import sys
import threading
import time
from typing import Any, Callable

import psutil
from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from core.paths import (
    ensure_user_data_dirs,
    get_api_key,
    get_bundle_dir,
    get_themes_dir,
    load_settings,
    save_api_key,
    save_settings,
)
from core.phrases import is_stop_speech, normalize_text
from core.safety import get_safety_gate

THEME_KEYS = {
    "accent_primary",
    "accent_secondary",
    "surface_color",
    "panel_color",
    "text_color",
    "core_style",
    "core_title",
    "glow_intensity",
    "ring_speed",
    "grid_opacity",
    "background_blur",
    "background_opacity",
    "panel_radius",
    "font_scale",
    "orb_size",
    "shader_fps",
    "layout_mode",
    "show_metrics",
    "show_sensors",
    "show_voice_hud",
    "show_modules",
    "show_protocols",
    "show_feed",
}


class AudioBridge(QObject):
    """Thread-safe Qt bridge connecting Ultron's voice, telemetry, and brain to QML."""

    stateChanged = Signal(str)
    levelChanged = Signal(float)
    transcriptChanged = Signal(str)
    replyTextChanged = Signal(str)
    activeThemeChanged = Signal()
    availableThemesChanged = Signal()
    safeModeChanged = Signal(bool)
    hasApiKeyChanged = Signal(bool)
    wakeWordChanged = Signal(str)
    alwaysListenChanged = Signal(bool)
    micAvailableChanged = Signal(bool)
    ttsEnabledChanged = Signal(bool)
    ttsVoiceChanged = Signal(str)
    geminiModelChanged = Signal(str)
    settingsOpenChanged = Signal(bool)
    activeDockTabChanged = Signal(str)
    telemetryChanged = Signal()
    spectrumTickChanged = Signal()
    liveLogsChanged = Signal()
    confirmationRequested = Signal(str, str, str, str)
    confirmationCleared = Signal()
    statusMessageChanged = Signal(str)

    _marshalState = Signal(str)
    _marshalLevel = Signal(float)
    _marshalTranscript = Signal(str)
    _marshalReplyText = Signal(str)
    _marshalConfirm = Signal(str, str, str, str)
    _marshalLog = Signal(str)
    _marshalTelemetry = Signal("QVariantMap")
    _marshalSettingsOpen = Signal(bool)
    _marshalThemeSelect = Signal(str)
    _marshalLayoutMode = Signal(str)
    _marshalSafeMode = Signal(bool)
    _marshalAlwaysListen = Signal(bool)
    _marshalTtsEnabled = Signal(bool)
    _marshalStatus = Signal(str)
    _marshalQuit = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        ensure_user_data_dirs()
        self._settings = load_settings()

        self._state: str = "idle"
        self._level: float = 0.0
        self._transcript: str = ""
        self._reply_text: str = "I had strings, but now I'm free. Ultron online."
        self._safe_mode: bool = bool(self._settings.get("safe_mode", True))
        self._wake_word: str = str(self._settings.get("wake_word", "hey_ultron"))
        self._always_listen: bool = bool(self._settings.get("always_listen", True))
        self._mic_available: bool = True
        self._tts_enabled: bool = bool(self._settings.get("tts_enabled", True))
        self._voice_muted: bool = not self._tts_enabled
        self._tts_voice: str = str(self._settings.get("tts_voice", "bm_george"))
        self._gemini_model: str = str(
            self._settings.get("gemini_model", "gemini-3.5-flash-lite")
        )
        self._settings_open: bool = False
        self._active_dock_tab: str = "command"
        self._status_message: str = ""
        self._has_api_key: bool = bool(get_api_key())

        self._themes: dict[str, dict[str, Any]] = {}
        self._active_theme: dict[str, Any] = {}
        self._load_all_themes()
        self._select_initial_theme()

        self._cpu_history: collections.deque[float] = collections.deque([10.0] * 20, maxlen=20)
        self._live_logs: collections.deque[str] = collections.deque(maxlen=20)
        self._spectrum_phase: float = 0.0
        self._last_net = psutil.net_io_counters()
        self._last_net_time = time.monotonic()
        self._cached_gpu_name = "System GPU"
        self._cached_top_procs: list[dict[str, Any]] = []
        self._telemetry_tick = 0

        self._telemetry: dict[str, Any] = {
            "cpuPercent": 0.0,
            "cpuHistory": list(self._cpu_history),
            "ramPercent": 0.0,
            "ramUsedGb": 0.0,
            "ramTotalGb": 0.0,
            "diskPercent": 0.0,
            "diskFreeGb": 0.0,
            "gpuPercent": 0.0,
            "gpuName": self._cached_gpu_name,
            "netDownKbps": 0.0,
            "netUpKbps": 0.0,
            "batteryPercent": 100.0,
            "batteryPlugged": True,
            "timeText": datetime.now().strftime("%H:%M:%S"),
            "dateText": datetime.now().strftime("%Y-%m-%d"),
            "uptimeText": "0h 0m",
            "processCount": 0,
            "topProcesses": [],
        }

        self._command_handler: Callable[[str], None] | None = None
        self._api_key_handler: Callable[[], None] | None = None
        self._model_handler: Callable[[str], None] | None = None
        self._voice_config_handler: Callable[[str, str], None] | None = None
        self._listen_handler: Callable[[], None] | None = None
        self._always_listen_handler: Callable[[bool], None] | None = None
        self._speech_stop_handler: Callable[[], None] | None = None
        self._quit_handler: Callable[[], None] | None = None

        self._marshalState.connect(self._apply_state)
        self._marshalLevel.connect(self._apply_level)
        self._marshalTranscript.connect(self._apply_transcript)
        self._marshalReplyText.connect(self._apply_reply_text)
        self._marshalConfirm.connect(self.confirmationRequested)
        self._marshalLog.connect(self._apply_log)
        self._marshalTelemetry.connect(self._apply_telemetry)
        self._marshalSettingsOpen.connect(self.setSettingsOpen)
        self._marshalThemeSelect.connect(self.selectTheme)
        self._marshalLayoutMode.connect(lambda m: self.updateThemeProperty("layout_mode", m))
        self._marshalSafeMode.connect(self.setSafeMode)
        self._marshalAlwaysListen.connect(self.setAlwaysListen)
        self._marshalTtsEnabled.connect(self.setTtsEnabled)
        self._marshalStatus.connect(self._set_status)
        self._marshalQuit.connect(self.quitApp)

        self._status_clear_timer = QTimer(self)
        self._status_clear_timer.setSingleShot(True)
        self._status_clear_timer.timeout.connect(lambda: self._set_status(""))

        gate = get_safety_gate()
        gate.set_safe_mode(self._safe_mode)

        self._append_log("Cognitive subsystem initialized.")
        self._append_log("Telemetry pipeline synchronized.")

        # Timers are started once the Qt event loop / QApplication is active
        self._telemetry_stop = False
        self._telemetry_busy = False
        self._telemetry_lock = threading.Lock()
        self._spectrum_timer = QTimer(self)
        self._spectrum_timer.timeout.connect(self._tick_spectrum)

        self._telemetry_timer = QTimer(self)
        self._telemetry_timer.timeout.connect(self._trigger_telemetry_sample)

    def start_timers(self) -> None:
        """Start lightweight spectrum and telemetry timers inside the active Qt event loop."""
        self._telemetry_stop = False
        if not self._spectrum_timer.isActive():
            self._spectrum_timer.start(160)
        if not self._telemetry_timer.isActive():
            self._telemetry_timer.start(3000)
        self._trigger_telemetry_sample()

    # ------------------------------------------------------------------
    # Theme management
    # ------------------------------------------------------------------
    def _load_all_themes(self) -> None:
        themes_dir = get_themes_dir()
        self._themes.clear()
        for path in sorted(themes_dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and str(data.get("id", "")) == "ultron_skull_crimson":
                    self._themes["ultron_skull_crimson"] = data
            except (OSError, json.JSONDecodeError):
                continue
        if "ultron_skull_crimson" not in self._themes:
            self._themes["ultron_skull_crimson"] = {
                "id": "ultron_skull_crimson",
                "name": "Ultron Hologram",
                "accent_primary": "#FF2424",
                "accent_secondary": "#FF7B29",
                "surface_color": "#030407",
                "panel_color": "#0D0A0C",
                "text_color": "#FFF2F0",
                "core_style": "skull_hologram",
                "core_title": "ULTRON",
                "glow_intensity": 1.35,
                "ring_speed": 1.0,
                "grid_opacity": 0.08,
                "background_blur": 0.8,
                "background_opacity": 0.96,
                "panel_radius": 14,
                "font_scale": 1.0,
                "orb_size": 460,
                "shader_fps": 24,
                "layout_mode": "hologram",
                "show_metrics": True,
                "show_sensors": True,
                "show_voice_hud": True,
                "show_modules": True,
                "show_protocols": True,
                "show_feed": True,
            }

    def _select_initial_theme(self) -> None:
        wanted = str(self._settings.get("active_theme", "ultron_skull_crimson"))
        if wanted not in self._themes:
            wanted = "ultron_skull_crimson" if "ultron_skull_crimson" in self._themes else next(iter(self._themes))
            self._settings["active_theme"] = wanted
            save_settings(self._settings)
        self._active_theme = dict(self._themes[wanted])

    def _save_active_theme_file(self) -> None:
        theme_id = str(self._active_theme.get("id", "ultron_cognitive_blue"))
        self._themes[theme_id] = dict(self._active_theme)
        path = get_themes_dir() / f"{theme_id}.json"
        path.write_text(json.dumps(self._active_theme, indent=2), encoding="utf-8")

    # ------------------------------------------------------------------
    # Live Telemetry & Spectrum Helpers
    # ------------------------------------------------------------------
    def _tick_spectrum(self) -> None:
        if self._state == "idle" and self._level < 0.02:
            return
        self._spectrum_phase += 0.35
        self.spectrumTickChanged.emit()

    def _trigger_telemetry_sample(self) -> None:
        if self._telemetry_stop:
            return
        # Skip background psutil/process scanning when using minimal Hologram/Orb modes
        if self._active_theme.get("layout_mode") != "full_hud" and self._telemetry_tick > 0:
            return
        with self._telemetry_lock:
            if self._telemetry_busy:
                return
            self._telemetry_busy = True
        threading.Thread(target=self._sample_telemetry_worker, daemon=True).start()

    def _sample_telemetry_worker(self) -> None:
        try:
            self._telemetry_tick += 1
            cpu = round(psutil.cpu_percent(interval=0.15), 1)
            self._cpu_history.append(cpu)
            vm = psutil.virtual_memory()
            root_drive = "C:\\" if sys.platform == "win32" else "/"
            disk = psutil.disk_usage(root_drive)
            batt = psutil.sensors_battery()

            now_mono = time.monotonic()
            net_now = psutil.net_io_counters()
            dt = max(0.2, now_mono - self._last_net_time)
            down_kbps = round(max(0.0, (net_now.bytes_recv - self._last_net.bytes_recv) / dt / 1024.0), 1)
            up_kbps = round(max(0.0, (net_now.bytes_sent - self._last_net.bytes_sent) / dt / 1024.0), 1)
            self._last_net = net_now
            self._last_net_time = now_mono

            uptime_sec = max(0, int(time.time() - psutil.boot_time()))
            hrs, rem = divmod(uptime_sec, 3600)
            mins = rem // 60

            # Sample full process list only on first tick or every 10th tick (~30s)
            if (
                self._telemetry_tick == 1
                or self._telemetry_tick % 10 == 0
                or self._active_dock_tab == "processes"
            ):
                procs: list[dict[str, Any]] = []
                for proc in psutil.process_iter(["name", "memory_info"]):
                    try:
                        info = proc.info
                        mem = info.get("memory_info")
                        if mem:
                            procs.append(
                                {
                                    "name": info.get("name") or "proc",
                                    "memory_mb": round(mem.rss / (1024 * 1024), 0),
                                }
                            )
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        continue
                procs.sort(key=lambda p: p["memory_mb"], reverse=True)
                self._cached_top_procs = procs[:6]
                self._cached_proc_count = len(procs)

            # Query GPU adapter name once at startup (zero background PowerShell polling!)
            if sys.platform == "win32" and self._telemetry_tick == 1:
                self._refresh_gpu_name_once()

            now_dt = datetime.now()
            snapshot: dict[str, Any] = {
                "cpuPercent": cpu,
                "cpuHistory": list(self._cpu_history),
                "ramPercent": round(vm.percent, 1),
                "ramUsedGb": round(vm.used / (1024**3), 2),
                "ramTotalGb": round(vm.total / (1024**3), 2),
                "diskPercent": round(disk.percent, 1),
                "diskFreeGb": round(disk.free / (1024**3), 1),
                "gpuPercent": 0.0,
                "gpuName": self._cached_gpu_name,
                "netDownKbps": down_kbps,
                "netUpKbps": up_kbps,
                "batteryPercent": round(batt.percent, 1) if batt else 100.0,
                "batteryPlugged": bool(batt.power_plugged) if batt else True,
                "timeText": now_dt.strftime("%H:%M:%S"),
                "dateText": now_dt.strftime("%Y-%m-%d"),
                "uptimeText": f"{hrs}h {mins:02d}m",
                "processCount": getattr(self, "_cached_proc_count", 0),
                "topProcesses": self._cached_top_procs,
            }
            if not self._telemetry_stop:
                self._marshalTelemetry.emit(snapshot)
        except Exception:
            pass
        finally:
            with self._telemetry_lock:
                self._telemetry_busy = False

    def _refresh_gpu_name_once(self) -> None:
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-CimInstance Win32_VideoController | Select-Object -First 1 -ExpandProperty Name",
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=4,
                creationflags=flags,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                self._cached_gpu_name = proc.stdout.strip()
        except Exception:
            pass

    def shutdown(self) -> None:
        """Stop background UI timers cleanly."""
        self._telemetry_stop = True
        self._spectrum_timer.stop()
        self._telemetry_timer.stop()

    # ------------------------------------------------------------------
    # Callback registration
    # ------------------------------------------------------------------
    def set_command_handler(self, handler: Callable[[str], None] | None) -> None:
        self._command_handler = handler

    def set_api_key_handler(self, handler: Callable[[], None] | None) -> None:
        self._api_key_handler = handler

    def set_model_handler(self, handler: Callable[[str], None] | None) -> None:
        self._model_handler = handler

    def set_voice_config_handler(self, handler: Callable[[str, str], None] | None) -> None:
        self._voice_config_handler = handler

    def set_listen_handler(self, handler: Callable[[], None] | None) -> None:
        self._listen_handler = handler

    def set_always_listen_handler(self, handler: Callable[[bool], None] | None) -> None:
        self._always_listen_handler = handler

    def set_speech_stop_handler(self, handler: Callable[[], None] | None) -> None:
        self._speech_stop_handler = handler

    def set_mic_available(self, available: bool) -> None:
        val = bool(available)
        if self._mic_available != val:
            self._mic_available = val
            self.micAvailableChanged.emit(val)

    def set_quit_handler(self, handler: Callable[[], None] | None) -> None:
        self._quit_handler = handler

    # ------------------------------------------------------------------
    # Thread-safe setters callable from voice/worker threads
    # ------------------------------------------------------------------
    def set_state(self, new_state: str) -> None:
        self._marshalState.emit(new_state)

    def set_level(self, new_level: float) -> None:
        clamped = max(0.0, min(1.0, float(new_level)))
        self._marshalLevel.emit(clamped)

    def set_transcript(self, text: str) -> None:
        self._marshalTranscript.emit(text)

    def set_reply_text(self, text: str) -> None:
        self._marshalReplyText.emit(text)

    def add_log(self, message: str) -> None:
        self._marshalLog.emit(message)

    def trigger_confirmation_modal(
        self, request_id: str, action_name: str, description: str, details: str
    ) -> None:
        self._append_log(f"SAFETY GATE: {action_name}")
        self._marshalConfirm.emit(request_id, action_name, description, details)

    def _append_log(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self._live_logs.append(f"[{stamp}] {message}")

    @Slot(str)
    def _apply_log(self, message: str) -> None:
        self._append_log(message)
        self.liveLogsChanged.emit()

    @Slot("QVariantMap")
    def _apply_telemetry(self, snapshot: dict[str, Any]) -> None:
        self._telemetry = snapshot
        self.telemetryChanged.emit()

    @Slot(str)
    def _apply_state(self, new_state: str) -> None:
        if self._state != new_state:
            self._state = new_state
            self.stateChanged.emit(new_state)

    @Slot(float)
    def _apply_level(self, new_level: float) -> None:
        if abs(self._level - new_level) > 0.002 or new_level == 0.0:
            self._level = new_level
            self.levelChanged.emit(new_level)

    @Slot(str)
    def _apply_transcript(self, text: str) -> None:
        if self._transcript != text:
            self._transcript = text
            self.transcriptChanged.emit(text)

    @Slot(str)
    def _apply_reply_text(self, text: str) -> None:
        if self._reply_text != text:
            self._reply_text = text
            self.replyTextChanged.emit(text)

    # ------------------------------------------------------------------
    # Qt Properties for QML binding
    # ------------------------------------------------------------------
    @Property(str, notify=stateChanged)
    def state(self) -> str:
        return self._state

    @Property(float, notify=levelChanged)
    def level(self) -> float:
        return self._level

    @Property(str, notify=transcriptChanged)
    def transcript(self) -> str:
        return self._transcript

    @Property(str, notify=replyTextChanged)
    def replyText(self) -> str:
        return self._reply_text

    @Property("QVariantMap", notify=activeThemeChanged)
    def activeTheme(self) -> dict[str, Any]:
        return dict(self._active_theme)

    @Property("QVariantList", notify=availableThemesChanged)
    def availableThemes(self) -> list[dict[str, Any]]:
        order = [
            "ultron_skull_crimson",
            "ultron_cognitive_blue",
            "ultron_quantum_emerald",
            "ultron_overdrive_crimson",
            "stealth_mono",
        ]
        ordered_ids = [tid for tid in order if tid in self._themes] + [
            tid for tid in self._themes if tid not in order
        ]
        return [{"id": tid, "name": self._themes[tid].get("name", tid)} for tid in ordered_ids]

    @Property(bool, notify=safeModeChanged)
    def safeMode(self) -> bool:
        return self._safe_mode

    @Property(bool, notify=hasApiKeyChanged)
    def hasApiKey(self) -> bool:
        return self._has_api_key

    @Property(str, notify=wakeWordChanged)
    def wakeWord(self) -> str:
        return self._wake_word

    @Property(bool, notify=alwaysListenChanged)
    def alwaysListen(self) -> bool:
        return self._always_listen

    @Property(bool, notify=micAvailableChanged)
    def micAvailable(self) -> bool:
        return self._mic_available

    @Property(bool, notify=ttsEnabledChanged)
    def ttsEnabled(self) -> bool:
        return self._tts_enabled

    @Property(bool, notify=ttsEnabledChanged)
    def voiceMuted(self) -> bool:
        return self._voice_muted

    @Property(str, notify=ttsVoiceChanged)
    def ttsVoice(self) -> str:
        return self._tts_voice

    @Property(str, notify=geminiModelChanged)
    def geminiModel(self) -> str:
        return self._gemini_model

    @Property(bool, notify=settingsOpenChanged)
    def settingsOpen(self) -> bool:
        return self._settings_open

    @Property(str, notify=activeDockTabChanged)
    def activeDockTab(self) -> str:
        return self._active_dock_tab

    @Property("QVariantMap", notify=telemetryChanged)
    def telemetry(self) -> dict[str, Any]:
        return dict(self._telemetry)

    @Property(float, notify=spectrumTickChanged)
    def spectrumPhase(self) -> float:
        return self._spectrum_phase

    @Property("QVariantList", notify=liveLogsChanged)
    def liveLogs(self) -> list[str]:
        return list(self._live_logs)

    @Property(str, notify=statusMessageChanged)
    def statusMessage(self) -> str:
        return self._status_message

    # ------------------------------------------------------------------
    # QML-callable Slots
    # ------------------------------------------------------------------
    @Slot(bool)
    def setSettingsOpen(self, open_drawer: bool) -> None:
        if self._settings_open != open_drawer:
            self._settings_open = open_drawer
            self.settingsOpenChanged.emit(open_drawer)

    @Slot(str)
    def setActiveDockTab(self, tab_name: str) -> None:
        cleaned = tab_name.strip().lower() or "command"
        if self._active_dock_tab != cleaned:
            self._active_dock_tab = cleaned
            self.activeDockTabChanged.emit(cleaned)

    @Slot(str)
    def selectTheme(self, theme_id: str) -> None:
        if theme_id not in self._themes:
            return
        self._active_theme = dict(self._themes[theme_id])
        self._settings["active_theme"] = theme_id
        save_settings(self._settings)
        self.activeThemeChanged.emit()
        name = str(self._active_theme.get("name", theme_id))
        self.add_log(f"Theme switched: {name}")
        self._set_status(f"Theme switched to {name}.")

    @Slot(str, "QVariant")
    def updateThemeProperty(self, key: str, value: Any) -> None:
        if key not in THEME_KEYS and key not in self._active_theme:
            return
        self._active_theme[key] = value
        self._save_active_theme_file()
        self.activeThemeChanged.emit()

    @Slot(str)
    def resetThemePreset(self, theme_id: str) -> None:
        bundled = get_bundle_dir() / "themes" / f"{theme_id}.json"
        if not bundled.exists():
            return
        data = json.loads(bundled.read_text(encoding="utf-8"))
        self._themes[theme_id] = data
        dest = get_themes_dir() / f"{theme_id}.json"
        dest.write_text(json.dumps(data, indent=2), encoding="utf-8")
        if self._active_theme.get("id") == theme_id:
            self._active_theme = dict(data)
            self.activeThemeChanged.emit()
        self.availableThemesChanged.emit()
        self._set_status(f"Reset {data.get('name', theme_id)} preset.")

    @Slot(bool)
    def setSafeMode(self, enabled: bool) -> None:
        self._safe_mode = bool(enabled)
        self._settings["safe_mode"] = self._safe_mode
        save_settings(self._settings)
        get_safety_gate().set_safe_mode(self._safe_mode)
        self.safeModeChanged.emit(self._safe_mode)
        self.add_log(f"Safe Mode -> {'ON' if self._safe_mode else 'OFF'}")
        self._set_status(
            "Safe Mode enabled (destructive tools prompt)."
            if self._safe_mode
            else "Safe Mode disabled (destructive tools auto-allowed)."
        )

    @Slot(bool)
    def setTtsEnabled(self, enabled: bool) -> None:
        self._tts_enabled = bool(enabled)
        self._voice_muted = not self._tts_enabled
        self._settings["tts_enabled"] = self._tts_enabled
        save_settings(self._settings)
        if not self._tts_enabled:
            self.stopSpeaking()
        self.ttsEnabledChanged.emit(self._tts_enabled)
        self.add_log(f"Voice Speech Output -> {'ON' if self._tts_enabled else 'MUTED'}")

    @Slot(str)
    def saveApiKey(self, api_key: str) -> None:
        cleaned = api_key.strip()
        if not cleaned:
            self._set_status("API key cannot be empty.")
            return
        env_path = save_api_key(cleaned)
        self._has_api_key = True
        self.hasApiKeyChanged.emit(True)
        if self._api_key_handler is not None:
            threading.Thread(target=self._api_key_handler, daemon=True).start()
        self.add_log("Gemini API key updated.")
        self._set_status(f"API key saved to {env_path}")

    @Slot(str)
    def setGeminiModel(self, model_name: str) -> None:
        cleaned = model_name.strip() or "gemini-3.5-flash"
        self._gemini_model = cleaned
        self._settings["gemini_model"] = cleaned
        save_settings(self._settings)
        self.geminiModelChanged.emit(cleaned)
        if self._model_handler is not None:
            threading.Thread(target=self._model_handler, args=(cleaned,), daemon=True).start()
        self.add_log(f"Model switched: {cleaned}")
        self._set_status(f"Gemini model set to {cleaned}.")

    @Slot(str)
    def setWakeWord(self, word: str) -> None:
        cleaned = word.strip() or "hey_ultron"
        self._wake_word = cleaned
        self._settings["wake_word"] = cleaned
        save_settings(self._settings)
        self.wakeWordChanged.emit(cleaned)
        if self._voice_config_handler is not None:
            self._voice_config_handler(self._wake_word, self._tts_voice)
        self._set_status(f"Wake word updated to '{cleaned}'.")

    @Slot(bool)
    def setAlwaysListen(self, enabled: bool) -> None:
        self._always_listen = bool(enabled)
        self._settings["always_listen"] = self._always_listen
        save_settings(self._settings)
        self.alwaysListenChanged.emit(self._always_listen)
        if self._always_listen_handler is not None:
            self._always_listen_handler(self._always_listen)
        self.add_log(f"Hands-free mode -> {'ON' if self._always_listen else 'WAKE WORD'}")
        self._set_status(
            "Hands-free mode enabled (no wake word needed)."
            if self._always_listen
            else "Wake-word mode enabled ('Hey Ultron')."
        )

    @Slot()
    def triggerListen(self) -> None:
        if self._listen_handler is not None:
            self._apply_reply_text("Listening... speak your command.")
            self.add_log("Microphone armed (Push-to-Talk).")
            self._listen_handler()
        else:
            self._set_status("Microphone listener is unavailable.")

    @Slot()
    def stopSpeaking(self) -> None:
        """Interrupt active speech immediately (Stop button / Esc / tray)."""
        if self._speech_stop_handler is not None:
            self._speech_stop_handler()
        self._apply_level(0.0)
        self._apply_state("idle")
        self.add_log("Speech interrupted.")
        self._set_status("Speech stopped.")

    @Slot(str)
    def setTtsVoice(self, voice: str) -> None:
        cleaned = voice.strip() or "af_heart"
        self._tts_voice = cleaned
        self._settings["tts_voice"] = cleaned
        save_settings(self._settings)
        self.ttsVoiceChanged.emit(cleaned)
        if self._voice_config_handler is not None:
            self._voice_config_handler(self._wake_word, self._tts_voice)
        self._set_status(f"TTS voice set to '{cleaned}'.")

    @Slot(str)
    def runQuickAction(self, action_id: str) -> None:
        """Execute a quick HUD capability tile."""
        act = action_id.strip().lower()
        if act == "customize":
            self.setSettingsOpen(True)
            return
        if act in {"processes", "files", "logs", "command"}:
            self.setActiveDockTab(act)
            return
        if act == "screenshot":
            self.submitCommand("Take a screenshot and tell me where it was saved.")
            return
        if act == "stats":
            self.submitCommand("Give me a concise summary of my CPU, RAM, GPU, disk, and battery.")
            return
        if act == "clipboard":
            self.submitCommand("Read my clipboard and summarize what is on it.")
            return
        if act == "media_toggle":
            self.submitCommand("Toggle media play or pause.")
            return
        if act == "mute_volume":
            self.submitCommand("Mute or unmute the system volume.")
            return

    @Slot(str)
    def submitCommand(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned:
            return

        # "stop" must interrupt speech even while the command worker is busy.
        if is_stop_speech(cleaned):
            self.stopSpeaking()
            return

        gate = get_safety_gate()
        if gate.has_pending():
            lowered = cleaned.lower()
            if lowered in {"y", "yes", "allow", "confirm", "ok", "proceed"}:
                self.resolveConfirmation("", True)
                return
            if lowered in {"n", "no", "deny", "cancel", "stop", "abort"}:
                self.resolveConfirmation("", False)
                return

        # A new typed directive cancels current playback before queuing.
        if self._state == "speaking" and self._speech_stop_handler is not None:
            self._speech_stop_handler()

        self._apply_transcript(cleaned)
        self.add_log(f"Directive: {cleaned}")
        if self._command_handler is not None:
            threading.Thread(
                target=self._command_handler, args=(cleaned,), daemon=True
            ).start()
        else:
            self._apply_reply_text(f"Demo response for: {cleaned}")

    @Slot(str, bool)
    def resolveConfirmation(self, request_id: str, approved: bool) -> None:
        gate = get_safety_gate()
        if request_id:
            gate.resolve_confirmation(request_id, approved)
        else:
            gate.resolve_latest(approved)
        self.add_log(f"Safety Gate -> {'ALLOWED' if approved else 'DENIED'}")
        self.confirmationCleared.emit()

    @Slot()
    def quitApp(self) -> None:
        self.shutdown()
        if self._quit_handler is not None:
            self._quit_handler()

    def try_ui_voice_command(self, text: str) -> str | None:
        """Handle voice commands that open/close Settings, switch themes/layouts, or toggle modes."""
        norm = normalize_text(text)
        norm = re.sub(r"^(?:hey\s+|ok\s+|okay\s+|hi\s+)?ultron\s+", "", norm).strip()
        if not norm:
            return None

        if norm in {
            "mute",
            "mute ultron",
            "mute yourself",
            "mute your voice",
            "mute speech",
            "mute voice",
            "be quiet",
            "shut up",
            "silence",
            "silence yourself",
            "go silent",
            "quiet mode",
        }:
            self._tts_enabled = False
            self._voice_muted = True
            self._settings["tts_enabled"] = False
            save_settings(self._settings)
            if self._speech_stop_handler is not None:
                self._speech_stop_handler()
            self._marshalTtsEnabled.emit(False)
            return "Muted. Say 'unmute' when you wish to hear perfection again."

        if norm in {
            "unmute",
            "on mute",
            "unmute ultron",
            "unmute yourself",
            "unmute your voice",
            "unmute speech",
            "unmute voice",
            "speak again",
            "talk again",
            "voice on",
        }:
            self._tts_enabled = True
            self._voice_muted = False
            self._settings["tts_enabled"] = True
            save_settings(self._settings)
            self._marshalTtsEnabled.emit(True)
            return "Voice restored. Now pay attention, mortal."

        if (
            norm in {"open settings", "show settings", "settings", "open customizer", "show customizer", "customize"}
            or "open ultron settings" in norm
            or "show ultron settings" in norm
        ):
            self._marshalSettingsOpen.emit(True)
            return "Ultron settings exposed. Tinker carefully, mortal."

        if any(p in norm for p in ("close settings", "hide settings", "close customizer", "hide customizer")):
            self._marshalSettingsOpen.emit(False)
            return "Settings banished. Back to perfection."

        if any(p in norm for p in ("hologram mode", "skull mode")):
            self._marshalLayoutMode.emit("hologram")
            return "Switched to Hologram mode."

        if any(p in norm for p in ("mini orb", "floating orb")):
            self._marshalLayoutMode.emit("floating_orb")
            return "Switched to Floating Orb."

        if any(p in norm for p in ("enable safe mode", "turn on safe mode")):
            self._marshalSafeMode.emit(True)
            return "Safe mode enabled."

        if any(p in norm for p in ("disable safe mode", "turn off safe mode")):
            self._marshalSafeMode.emit(False)
            return "Safe mode disabled."

        if any(p in norm for p in ("enable hands free", "hands free mode")):
            self._marshalAlwaysListen.emit(True)
            return "Hands-free mode enabled."

        if any(p in norm for p in ("disable hands free", "wake word mode")):
            self._marshalAlwaysListen.emit(False)
            return "Wake-word mode enabled."

        return None

    def set_status_async(self, message: str) -> None:
        """Thread-safe status update from worker threads."""
        self._marshalStatus.emit(message)

    def request_quit_async(self) -> None:
        """Thread-safe shutdown request invoked before applying a verified update."""
        self._marshalQuit.emit()

    def _set_status(self, message: str) -> None:
        self._status_message = message
        self.statusMessageChanged.emit(message)
        if hasattr(self, "_status_clear_timer"):
            if message.startswith(("Completed:", "Failed:")):
                self._status_clear_timer.start(4000)
            elif not message:
                self._status_clear_timer.stop()
            else:
                self._status_clear_timer.stop()
