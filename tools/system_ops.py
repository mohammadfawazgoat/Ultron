"""System monitoring, audio/display controls, desktop screen vision (`inspect_screen`), screenshots, media keys, and clipboard tools."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import io
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import psutil
import pyautogui
import pyperclip
from PIL import ImageGrab

pyautogui.FAILSAFE = False

from core.paths import ensure_user_data_dirs, get_api_key, get_logs_dir, load_settings, save_settings
from core.safety import RiskLevel, get_safety_gate


def get_system_stats() -> dict[str, Any]:
    """Return live CPU, RAM, disk, and battery statistics for the host PC.

    Returns:
        Dictionary containing cpu_percent, ram_percent, ram_used_gb,
        ram_total_gb, disk_percent, disk_free_gb, and battery info.
    """
    vm = psutil.virtual_memory()
    root_drive = "C:\\" if sys.platform == "win32" else "/"
    disk = psutil.disk_usage(root_drive)
    battery = psutil.sensors_battery()

    return {
        "cpu_percent": round(psutil.cpu_percent(interval=0.2), 1),
        "cpu_cores_logical": psutil.cpu_count(logical=True),
        "ram_percent": round(vm.percent, 1),
        "ram_used_gb": round(vm.used / (1024**3), 2),
        "ram_total_gb": round(vm.total / (1024**3), 2),
        "disk_percent": round(disk.percent, 1),
        "disk_free_gb": round(disk.free / (1024**3), 2),
        "battery_percent": round(battery.percent, 1) if battery else None,
        "battery_plugged": bool(battery.power_plugged) if battery else None,
    }


def get_gpu_stats() -> dict[str, Any]:
    """Return GPU adapter name(s), VRAM, and current 3D engine utilization percentage.

    Returns:
        Dictionary containing gpu_adapters list and gpu_utilization_percent.
    """
    if sys.platform != "win32":
        return {"gpu_adapters": [], "gpu_utilization_percent": None, "note": "Windows only"}

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    ps_exe = shutil.which("powershell") or "powershell"

    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        try:
            proc = subprocess.run(
                [
                    nvidia_smi,
                    "--query-gpu=name,utilization.gpu,memory.used,memory.total",
                    "--format=csv,noheader,nounits",
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=4,
                creationflags=flags,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return {"nvidia_gpus": proc.stdout.strip().splitlines()}
        except Exception:
            pass

    cmd = (
        "$adapters = @(Get-CimInstance Win32_VideoController | Select-Object Name, "
        "@{N='vram_mb';E={[math]::Round($_.AdapterRAM/1MB,0)}}); "
        "$util = ((Get-Counter '\\GPU Engine(*engtype_3D)\\Utilization Percentage' "
        "-ErrorAction SilentlyContinue).CounterSamples | Measure-Object CookedValue -Sum).Sum; "
        "@{gpu_adapters=$adapters; gpu_utilization_percent=[math]::Round([double]$util,1)} | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            [ps_exe, "-NoProfile", "-Command", cmd],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=flags,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            import json

            return json.loads(proc.stdout.strip())
    except Exception as exc:
        return {"error": f"Could not query GPU counters: {exc}"}

    return {"gpu_adapters": [], "gpu_utilization_percent": None}


def control_volume(action: str, level: int | None = None) -> str:
    """Control system audio volume.

    Args:
        action: One of 'up', 'down', 'mute', or 'set'.
        level: Target volume percentage (0-100) when action is 'set'.

    Returns:
        Confirmation message describing the volume action performed.
    """
    act = action.strip().lower()
    if act == "mute":
        pyautogui.press("volumemute")
        return "Toggled system mute."
    if act == "up":
        steps = max(1, min(20, (level or 10) // 2))
        for _ in range(steps):
            pyautogui.press("volumeup")
        return f"Increased system volume ({steps * 2}% approx)."
    if act == "down":
        steps = max(1, min(20, (level or 10) // 2))
        for _ in range(steps):
            pyautogui.press("volumedown")
        return f"Decreased system volume ({steps * 2}% approx)."
    if act == "set":
        if level is None:
            return "Please provide a target level (0-100) for action='set'."
        clamped = max(0, min(100, int(level)))
        for _ in range(50):
            pyautogui.press("volumedown")
        for _ in range(clamped // 2):
            pyautogui.press("volumeup")
        return f"Set system volume to approximately {clamped}%."
    return f"Unsupported volume action '{action}'. Use 'up', 'down', 'mute', or 'set'."


def control_brightness(level: int) -> str:
    """Set the primary monitor brightness on Windows (0 to 100).

    Args:
        level: Desired screen brightness percentage between 0 and 100.

    Returns:
        Status message indicating success or why brightness could not be adjusted.
    """
    clamped = max(0, min(100, int(level)))
    if sys.platform != "win32":
        return "Brightness control is currently implemented for Windows WMI displays only."

    cmd = (
        f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods)"
        f".WmiSetBrightness(1, {clamped})"
    )
    ps_exe = shutil.which("powershell") or "powershell"
    proc = subprocess.run(
        [ps_exe, "-NoProfile", "-Command", cmd],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        return f"Could not change brightness (external monitors may not support WMI): {err}"
    return f"Display brightness set to {clamped}%."


def take_screenshot(save_path: str | None = None) -> str:
    """Capture a full-screen screenshot and save it as a PNG file.

    Args:
        save_path: Optional destination file path. Defaults to Ultron's app-data logs/screenshots folder.

    Returns:
        Absolute file path where the screenshot was saved, or a cancellation/error message.
    """
    ensure_user_data_dirs()
    if save_path:
        dest = Path(save_path).expanduser().resolve()
        if dest.exists():
            gate = get_safety_gate()
            if not gate.confirm(
                "overwrite_file",
                f"Overwrite existing screenshot file '{dest}'?",
                details=str(dest),
                risk_hint=RiskLevel.CONFIRM_REQUIRED,
            ):
                return f"Screenshot cancelled: user declined overwriting {dest}."
    else:
        shots_dir = get_logs_dir() / "screenshots"
        shots_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = shots_dir / f"ultron_shot_{stamp}.png"

    dest.parent.mkdir(parents=True, exist_ok=True)
    image = ImageGrab.grab()
    image.save(str(dest), format="PNG")
    return f"Screenshot saved to {dest}"


def media_control(action: str) -> str:
    """Control media playback (play/pause, next, previous, stop).

    Args:
        action: One of 'play_pause', 'next', 'previous', or 'stop'.

    Returns:
        Confirmation message describing the media key triggered.
    """
    mapping = {
        "play_pause": "playpause",
        "play": "playpause",
        "pause": "playpause",
        "next": "nexttrack",
        "previous": "prevtrack",
        "prev": "prevtrack",
        "stop": "stop",
    }
    key = mapping.get(action.strip().lower())
    if not key:
        return f"Unknown media action '{action}'. Use play_pause, next, previous, or stop."
    pyautogui.press(key)
    return f"Triggered media action: {action}."


def read_clipboard() -> str:
    """Read and return the current text contents of the system clipboard.

    Returns:
        Current clipboard text, or an empty notice if no text is present.
    """
    text = pyperclip.paste()
    return text if text else "(Clipboard is empty)"


def write_clipboard(text: str) -> str:
    """Copy the given text string into the system clipboard.

    Args:
        text: Text string to place onto the clipboard.

    Returns:
        Confirmation message with character count copied.
    """
    pyperclip.copy(text)
    return f"Copied {len(text)} characters to clipboard."


def keyboard_action(
    text: str | None = None,
    hotkey: str | None = None,
    target_window: str | None = None,
    new_document: bool = False,
) -> str:
    """Type text or press a key / hotkey combination after verifying target window focus.

    Args:
        text: Optional literal text string to type on the keyboard.
        hotkey: Optional key or combo like 'enter', 'escape', 'win+d', 'ctrl+c', 'alt+tab'.
        target_window: Optional window title or app name (e.g. 'notepad') to focus and verify before typing.
        new_document: When True (or when targeting a freshly opened Notepad with restored tabs), opens a fresh tab first.

    Returns:
        Confirmation message describing the verified window and keyboard action performed.
    """
    from tools.app_control import (
        _last_launched_app_at,
        _last_launched_app_query,
        ensure_window_ready_for_input,
    )
    import time as _time

    focused_title = ""
    if text is not None or (target_window and target_window.strip()):
        explicit_target = (target_window or "").strip()
        recent_notepad = (
            (_last_launched_app_query or "").lower() == "notepad"
            and (_time.monotonic() - _last_launched_app_at) < 12.0
        )
        launch_missing = bool(explicit_target and any(k in explicit_target.lower() for k in ("notepad", "wordpad")))
        ok_focus, _hwnd, focused_title = ensure_window_ready_for_input(
            explicit_target,
            new_document=new_document or (explicit_target.lower() == "notepad") or (not explicit_target and recent_notepad),
            launch_if_missing=launch_missing,
            timeout=3.5,
        )
        if explicit_target and not ok_focus:
            return f"Could not verify foreground keyboard focus on target window '{explicit_target}'."
        if text is not None and sys.platform == "win32" and not ok_focus:
            return "Could not verify an active non-Ultron target window for keyboard input."

    if hotkey:
        combo = [part.strip().lower() for part in hotkey.split("+") if part.strip()]
        if not combo:
            return "No hotkey specified."
        if set(combo) >= {"alt", "f4"}:
            gate = get_safety_gate()
            if not gate.confirm(
                "close_app_or_process",
                "Press Alt+F4 to close the active window?",
                details=hotkey,
                risk_hint=RiskLevel.CONFIRM_REQUIRED,
            ):
                return "Cancelled Alt+F4."
        if len(combo) == 1:
            pyautogui.press(combo[0])
        else:
            pyautogui.hotkey(*combo)
        return f"Pressed {hotkey}" + (f" on '{focused_title}'." if focused_title else ".")

    if text is not None:
        # Use clipboard paste for multiline or non-ASCII text so Unicode/newlines enter reliably.
        if "\n" in text or any(ord(ch) > 127 for ch in text):
            prev_clip: str | None = None
            try:
                prev_clip = pyperclip.paste()
            except Exception:
                prev_clip = None
            pyperclip.copy(text)
            pyautogui.hotkey("ctrl", "v")
            if prev_clip is not None:
                import time

                time.sleep(0.08)
                try:
                    pyperclip.copy(prev_clip)
                except Exception:
                    pass
        else:
            pyautogui.write(text, interval=0.01)
        return f"Typed {len(text)} characters" + (f" into '{focused_title}'." if focused_title else ".")

    return "Provide either text or hotkey."


def mouse_action(
    action: str,
    x: int | None = None,
    y: int | None = None,
    scroll_amount: int = 400,
) -> str:
    """Perform mouse clicks or scrolling at the current or specified screen position.

    Args:
        action: One of 'click', 'double_click', 'right_click', 'scroll_up', or 'scroll_down'.
        x: Optional X screen coordinate.
        y: Optional Y screen coordinate.
        scroll_amount: Scroll magnitude for scroll_up / scroll_down (default 400).

    Returns:
        Confirmation message describing the mouse action performed.
    """
    act = action.strip().lower()
    if x is not None and y is not None:
        pyautogui.moveTo(int(x), int(y))

    if act == "click":
        pyautogui.click()
        return "Clicked."
    if act == "double_click":
        pyautogui.doubleClick()
        return "Double-clicked."
    if act == "right_click":
        pyautogui.rightClick()
        return "Right-clicked."
    if act == "scroll_up":
        pyautogui.scroll(abs(int(scroll_amount)))
        return "Scrolled up."
    if act == "scroll_down":
        pyautogui.scroll(-abs(int(scroll_amount)))
        return "Scrolled down."
    return f"Unsupported mouse action '{action}'."


def inspect_screen(
    question: str = "Describe what is visible on the user's screen right now: open apps, active browser tabs, visible text, or errors.",
) -> str:
    """Look at the user's live desktop screen using vision AI and answer a question about what is visible.

    Args:
        question: Specific question about what is currently displayed on screen.

    Returns:
        Concise description of what Ultron sees on the user's screen.
    """
    api_key = get_api_key()
    if not api_key:
        return "Screen vision requires a configured GEMINI_API_KEY."

    try:
        from google import genai
        from google.genai import types

        shot = ImageGrab.grab().convert("RGB")
        shot.thumbnail((640, 640))
        buf = io.BytesIO()
        shot.save(buf, format="JPEG", quality=60, optimize=True)
        model_name = str(load_settings().get("gemini_model", "gemini-3.5-flash-lite")).strip() or "gemini-3.5-flash-lite"

        client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=11000),
        )
        prompt = (
            f"{question}\n"
            "Answer in 1 short sentence like MCU Ultron based strictly on this screenshot."
        )
        response = client.models.generate_content(
            model=model_name,
            contents=[
                types.Part.from_bytes(data=buf.getvalue(), mime_type="image/jpeg"),
                prompt,
            ],
            config=types.GenerateContentConfig(
                temperature=0.3,
                max_output_tokens=110,
                thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
            ),
        )
        return (getattr(response, "text", None) or "").strip() or "Screen captured, nothing notable found."
    except Exception as exc:
        return f"Screen vision failed: {exc}"


_AUDIO_DEVICE_RELOAD_CALLBACK: Callable[[str, str], None] | None = None


def _register_audio_device_reload_callback(cb: Callable[[str, str], None] | None) -> None:
    global _AUDIO_DEVICE_RELOAD_CALLBACK
    _AUDIO_DEVICE_RELOAD_CALLBACK = cb


if sys.platform == "win32":
    class _DEVMODEW(ctypes.Structure):
        _fields_ = [
            ("dmDeviceName", wintypes.WCHAR * 32),
            ("dmSpecVersion", wintypes.WORD),
            ("dmDriverVersion", wintypes.WORD),
            ("dmSize", wintypes.WORD),
            ("dmDriverExtra", wintypes.WORD),
            ("dmFields", wintypes.DWORD),
            ("dmPositionX", wintypes.LONG),
            ("dmPositionY", wintypes.LONG),
            ("dmDisplayOrientation", wintypes.DWORD),
            ("dmDisplayFixedOutput", wintypes.DWORD),
            ("dmColor", ctypes.c_short),
            ("dmDuplex", ctypes.c_short),
            ("dmYResolution", ctypes.c_short),
            ("dmTTOption", ctypes.c_short),
            ("dmCollate", ctypes.c_short),
            ("dmFormName", wintypes.WCHAR * 32),
            ("dmLogPixels", wintypes.WORD),
            ("dmBitsPerPel", wintypes.DWORD),
            ("dmPelsWidth", wintypes.DWORD),
            ("dmPelsHeight", wintypes.DWORD),
            ("dmDisplayFlags", wintypes.DWORD),
            ("dmDisplayFrequency", wintypes.DWORD),
            ("dmICMMethod", wintypes.DWORD),
            ("dmICMIntent", wintypes.DWORD),
            ("dmMediaType", wintypes.DWORD),
            ("dmDitherType", wintypes.DWORD),
            ("dmReserved1", wintypes.DWORD),
            ("dmReserved2", wintypes.DWORD),
            ("dmPanningWidth", wintypes.DWORD),
            ("dmPanningHeight", wintypes.DWORD),
        ]


def list_display_resolutions() -> dict[str, Any]:
    """List the current screen resolution and supported Windows display modes.

    Returns:
        Dictionary with current mode (`width`, `height`, `refresh_hz`) and available modes.
    """
    if sys.platform != "win32":
        return {"error": "Display resolution control is supported on Windows only."}

    user32 = ctypes.windll.user32
    ENUM_CURRENT_SETTINGS = -1
    cur = _DEVMODEW()
    cur.dmSize = ctypes.sizeof(_DEVMODEW)
    current: dict[str, int] = {}
    if user32.EnumDisplaySettingsW(None, ENUM_CURRENT_SETTINGS, ctypes.byref(cur)):
        current = {
            "width": int(cur.dmPelsWidth),
            "height": int(cur.dmPelsHeight),
            "refresh_hz": int(cur.dmDisplayFrequency),
        }

    modes: list[dict[str, int]] = []
    seen: set[tuple[int, int]] = set()
    idx = 0
    while True:
        dm = _DEVMODEW()
        dm.dmSize = ctypes.sizeof(_DEVMODEW)
        if not user32.EnumDisplaySettingsW(None, idx, ctypes.byref(dm)):
            break
        pair = (int(dm.dmPelsWidth), int(dm.dmPelsHeight))
        if pair not in seen and pair[0] >= 800 and pair[1] >= 600:
            seen.add(pair)
            modes.append({"width": pair[0], "height": pair[1], "refresh_hz": int(dm.dmDisplayFrequency)})
        idx += 1
        if idx > 1024:
            break
    modes.sort(key=lambda m: (m["width"], m["height"]), reverse=True)
    return {"current": current, "available_resolutions": modes[:25]}


def set_display_resolution(width: int, height: int, refresh_rate: int = 0) -> str:
    """Change the primary Windows display resolution immediately using Win32 ChangeDisplaySettingsW.

    Args:
        width: Target horizontal resolution in pixels (e.g., 1280 for 720p, 1920 for 1080p).
        height: Target vertical resolution in pixels (e.g., 720 for 720p, 1080 for 1080p).
        refresh_rate: Optional refresh rate in Hz (0 keeps current or matches highest supported).

    Returns:
        Confirmation message describing the new active display resolution.
    """
    if sys.platform != "win32":
        return "Display resolution control is supported on Windows only."

    target_w = int(width)
    target_h = int(height)
    target_hz = int(refresh_rate or 0)
    user32 = ctypes.windll.user32

    matched: _DEVMODEW | None = None
    best_hz = -1
    idx = 0
    while idx <= 1024:
        dm = _DEVMODEW()
        dm.dmSize = ctypes.sizeof(_DEVMODEW)
        if not user32.EnumDisplaySettingsW(None, idx, ctypes.byref(dm)):
            break
        if int(dm.dmPelsWidth) == target_w and int(dm.dmPelsHeight) == target_h:
            hz = int(dm.dmDisplayFrequency)
            if target_hz > 0 and hz == target_hz:
                matched = dm
                break
            if hz > best_hz:
                best_hz = hz
                matched = dm
        idx += 1

    if matched is None:
        return f"Display mode {target_w}x{target_h} is not reported as supported by this monitor/GPU."

    gate = get_safety_gate()
    if not gate.confirm(
        "modify_system_setting",
        f"Change Windows display resolution to {target_w}x{target_h}@{int(matched.dmDisplayFrequency)}Hz",
        details="Applies ChangeDisplaySettingsW(CDS_UPDATEREGISTRY).",
        risk_hint=RiskLevel.CONFIRM_REQUIRED,
    ):
        return "Display resolution change declined."

    DM_PELSWIDTH = 0x80000
    DM_PELSHEIGHT = 0x100000
    DM_DISPLAYFREQUENCY = 0x400000
    CDS_UPDATEREGISTRY = 0x01
    CDS_TEST = 0x02
    DISP_CHANGE_SUCCESSFUL = 0

    matched.dmFields |= DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY
    test_rc = user32.ChangeDisplaySettingsW(ctypes.byref(matched), CDS_TEST)
    if test_rc != DISP_CHANGE_SUCCESSFUL:
        return f"Windows rejected display test for {target_w}x{target_h} (code {test_rc})."

    apply_rc = user32.ChangeDisplaySettingsW(ctypes.byref(matched), CDS_UPDATEREGISTRY)
    if apply_rc != DISP_CHANGE_SUCCESSFUL:
        return f"Failed to apply display resolution {target_w}x{target_h} (code {apply_rc})."
    return f"Display resolution changed to {target_w}x{target_h} at {int(matched.dmDisplayFrequency)} Hz."


def _run_powershell(script: str, timeout: int = 12) -> tuple[int, str, str]:
    ps_exe = shutil.which("powershell") or "powershell"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    proc = subprocess.run(
        [ps_exe, "-NoProfile", "-Command", script],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        creationflags=flags,
    )
    return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()


def set_windows_setting(setting: str, value: str) -> str:
    """Change common Windows OS settings directly (dark/light mode, Bluetooth, Wi-Fi, resolution, power plan, taskbar autohide, volume, brightness).

    Args:
        setting: Setting name such as 'dark_mode', 'theme', 'bluetooth', 'wifi', 'resolution', 'power_plan', 'taskbar_autohide', 'volume', 'brightness', or 'mute'.
        value: Desired value such as 'on', 'off', 'dark', 'light', '720p', '1280x720', '1080p', 'balanced', 'high performance', 'power saver', or percentage '0'-'100'.

    Returns:
        Result describing the Windows setting change applied.
    """
    key = setting.strip().lower().replace("-", "_").replace(" ", "_")
    val = value.strip().lower()

    if key in {"volume"}:
        if val in {"up", "down", "mute"}:
            return control_volume(val)
        nums = re.findall(r"\d+", val)
        return control_volume("set", int(nums[0])) if nums else control_volume(val)

    if key in {"mute"}:
        return control_volume("mute")

    if key in {"brightness"}:
        nums = re.findall(r"\d+", val)
        if nums:
            return control_brightness(int(nums[0]))
        return "Specify a brightness percentage from 0 to 100."

    if key in {"resolution", "display_resolution", "screen_resolution"}:
        presets = {
            "720p": (1280, 720),
            "hd": (1280, 720),
            "1080p": (1920, 1080),
            "fhd": (1920, 1080),
            "1440p": (2560, 1440),
            "2k": (2560, 1440),
            "4k": (3840, 2160),
        }
        if val in presets:
            w, h = presets[val]
            return set_display_resolution(w, h)
        m = re.search(r"(\d{3,4})\s*[x*×by\s]+\s*(\d{3,4})", val)
        if m:
            return set_display_resolution(int(m.group(1)), int(m.group(2)))
        return "Provide resolution like '1280x720', '720p', or '1920x1080'."

    if sys.platform != "win32":
        return "Windows settings control is available on Windows only."

    gate = get_safety_gate()
    if not gate.confirm(
        "modify_system_setting",
        f"Modify Windows setting '{key}' to '{value}'",
        details=f"Setting: {key}, Value: {value}",
        risk_hint=RiskLevel.CONFIRM_REQUIRED,
    ):
        return f"Cancelled modifying '{key}'."

    if key in {"dark_mode", "theme", "app_theme", "light_mode"}:
        dark = val in {"dark", "on", "true", "enable", "enabled", "1"}
        if key == "light_mode" and val in {"on", "true", "enable", "enabled", "1"}:
            dark = False
        reg_val = 0 if dark else 1
        ps = (
            "$p = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize'; "
            f"Set-ItemProperty -Path $p -Name AppsUseLightTheme -Value {reg_val} -Type DWord; "
            f"Set-ItemProperty -Path $p -Name SystemUsesLightTheme -Value {reg_val} -Type DWord"
        )
        rc, _, err = _run_powershell(ps)
        if rc != 0:
            return f"Failed to update Windows theme: {err}"
        return f"Windows theme set to {'Dark' if dark else 'Light'} mode."

    if key in {"bluetooth", "wifi", "wi_fi"}:
        target_kind = "Bluetooth" if "blue" in key else "WiFi"
        enable = val in {"on", "true", "enable", "enabled", "1"}
        state_name = "On" if enable else "Off"
        ps = (
            "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
            "$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { "
            "$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and "
            "$_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]; "
            "function Await($op, $t) { $m = $asTask.MakeGenericMethod($t); "
            "$task = $m.Invoke($null, @($op)); $task.Wait(); return $task.Result }; "
            "$null = [Windows.Devices.Radios.Radio, Windows.System.Devices, ContentType=WindowsRuntime]; "
            "$radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]]); "
            f"$r = $radios | Where-Object {{ $_.Kind -eq '{target_kind}' }} | Select-Object -First 1; "
            "if (-not $r) { Write-Output 'NOT_FOUND'; exit 2 }; "
            f"$res = Await ($r.SetStateAsync([Windows.Devices.Radios.RadioState]::{state_name})) ([Windows.Devices.Radios.RadioAccessStatus]); "
            "Write-Output $res.ToString()"
        )
        rc, out, err = _run_powershell(ps, timeout=15)
        if rc == 0 and "Allowed" in out:
            return f"Turned {target_kind} {state_name.lower()}."
        return f"Could not toggle {target_kind} cleanly ({out or err})."

    if key in {"power_plan", "power_mode", "power"}:
        rc, out, err = _run_powershell("powercfg /list")
        if rc != 0:
            return f"Could not read power plans: {err}"
        for line in out.splitlines():
            if val in line.lower():
                gm = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F-]{27})", line)
                if gm:
                    s_rc, _, s_err = _run_powershell(f"powercfg /setactive {gm.group(1)}")
                    if s_rc == 0:
                        return f"Switched Windows power plan matching '{value}'."
                    return f"Failed to switch power plan: {s_err}"
        return f"No Windows power plan matched '{value}'."

    if key in {"taskbar_autohide", "autohide_taskbar"}:
        hide = val in {"on", "true", "enable", "enabled", "hide", "1"}
        byte_val = 3 if hide else 2
        ps = (
            "$p = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\StuckRects3'; "
            "$v = (Get-ItemProperty -Path $p -Name Settings).Settings; "
            f"$v[8] = {byte_val}; "
            "Set-ItemProperty -Path $p -Name Settings -Value $v; "
            "Stop-Process -Name explorer -Force -ErrorAction SilentlyContinue"
        )
        rc, _, err = _run_powershell(ps)
        if rc != 0:
            return f"Failed to update taskbar auto-hide: {err}"
        return f"Taskbar auto-hide {'enabled' if hide else 'disabled'}."

    return f"Unsupported Windows setting '{setting}'. Supported: resolution, dark_mode, light_mode, bluetooth, wifi, power_plan, taskbar_autohide, volume, brightness, mute."


def _audio_device_openable(sd_mod: Any, idx: int, is_input: bool) -> bool:
    try:
        if is_input and hasattr(sd_mod, "check_input_settings"):
            sd_mod.check_input_settings(device=idx, samplerate=16000, channels=1)
        elif (not is_input) and hasattr(sd_mod, "check_output_settings"):
            sd_mod.check_output_settings(device=idx, channels=1)
        return True
    except Exception:
        return False


def list_audio_devices() -> dict[str, Any]:
    """List available microphone input and speaker output devices plus active Ultron selections.

    Returns:
        Dictionary of input_devices, output_devices, selected_input, and selected_output.
    """
    import sounddevice as sd

    settings = load_settings()
    inputs: list[str] = []
    outputs: list[str] = []
    try:
        for idx, dev in enumerate(sd.query_devices()):
            name = str(dev.get("name", "")).strip()
            if not name:
                continue
            dev_idx = int(dev.get("index", idx))
            if int(dev.get("max_input_channels", 0)) > 0 and name not in inputs:
                if _audio_device_openable(sd, dev_idx, True):
                    inputs.append(name)
            if int(dev.get("max_output_channels", 0)) > 0 and name not in outputs:
                if _audio_device_openable(sd, dev_idx, False):
                    outputs.append(name)
    except Exception as exc:
        return {"error": f"Failed to query audio devices: {exc}"}

    return {
        "input_devices": inputs,
        "output_devices": outputs,
        "selected_input": str(settings.get("input_device", "")) or "System Default",
        "selected_output": str(settings.get("output_device", "")) or "System Default",
    }


def select_audio_device(device_type: str, device_name: str) -> str:
    """Select and persist Ultron's microphone (input) or speaker (output) device.

    Args:
        device_type: Either 'input'/'microphone' or 'output'/'speaker'.
        device_name: Exact or partial device name, or 'default' to use the OS default device.

    Returns:
        Confirmation message naming the selected audio device.
    """
    import sounddevice as sd

    kind_raw = device_type.strip().lower()
    is_input = kind_raw in {"input", "mic", "microphone"}
    is_output = kind_raw in {"output", "speaker", "speakers", "audio"}
    if not (is_input or is_output):
        return "Specify device_type as 'microphone' or 'speaker'."

    target = device_name.strip()
    resolved = ""
    if target.lower() not in {"", "default", "system default"}:
        devices = sd.query_devices()
        matches: list[str] = []
        for idx, dev in enumerate(devices):
            ch = int(dev.get("max_input_channels" if is_input else "max_output_channels", 0))
            name = str(dev.get("name", "")).strip()
            dev_idx = int(dev.get("index", idx))
            if ch > 0 and target.lower() in name.lower() and _audio_device_openable(sd, dev_idx, is_input):
                matches.append(name)
        if not matches:
            return f"No working {'microphone' if is_input else 'speaker'} found matching '{device_name}'."
        resolved = matches[0]

    settings = load_settings()
    if is_input:
        settings["input_device"] = resolved
    else:
        settings["output_device"] = resolved
    save_settings(settings)

    if _AUDIO_DEVICE_RELOAD_CALLBACK is not None:
        try:
            _AUDIO_DEVICE_RELOAD_CALLBACK(
                str(settings.get("input_device", "")),
                str(settings.get("output_device", "")),
            )
        except Exception:
            pass

    label = resolved or "System Default"
    return f"Ultron {'microphone' if is_input else 'speaker'} set to '{label}'."
