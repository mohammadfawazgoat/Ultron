"""System monitoring, audio/display controls, screenshots, media keys, and clipboard tools."""

from __future__ import annotations

import io
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import psutil
import pyautogui
import pyperclip
from PIL import ImageGrab

from core.paths import ensure_user_data_dirs, get_api_key, get_logs_dir, load_settings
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


def keyboard_action(text: str | None = None, hotkey: str | None = None) -> str:
    """Type text or press a key / hotkey combination on the active window.

    Args:
        text: Optional literal text string to type on the keyboard.
        hotkey: Optional key or combo like 'enter', 'escape', 'win+d', 'ctrl+c', 'alt+tab'.

    Returns:
        Confirmation message describing the keyboard action performed.
    """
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
        return f"Pressed {hotkey}."

    if text is not None:
        pyautogui.write(text, interval=0.01)
        return f"Typed {len(text)} characters."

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
