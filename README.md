# Ultron — Desktop AI Voice Assistant & Self-Developing System

**Latest Release:** `v1.3.0` · **Repository:** https://github.com/mohammadfawazgoat/Ultron · **Releases:** https://github.com/mohammadfawazgoat/Ultron/releases

Ultron is a lightweight, local-first Windows desktop AI assistant built with a PySide6/QML cybernetic HUD (`ShaderEffect` hologram orb), CPU-only speech recognition and synthesis, Google Gemini cloud tool orchestration, iterative self-development in isolated Git worktrees, and signed automatic updates via GitHub Releases.

---

## Key Capabilities & Features

- **Hands-Free Voice Pipeline (Zero GPU):**
  - Adaptive Voice Activity Detection (VAD), wake-word gating (`openwakeword` ONNX on CPU / phonetic fallback), `faster-whisper` (`int8`, CPU) speech-to-text, post-TTS tail noise & duplicate launch suppression, and CPU TTS via `kokoro-onnx` (with `piper-tts` / Windows SAPI fallback).
  - Real-time barge-in and instant voice mute/unmute (`"Ultron mute"`, `"Ultron unmute"`, `"stop"`).
- **Instant Local Desktop Intents (Zero Cloud Latency):**
  - Time/date, CPU/RAM/GPU/disk/battery telemetry, system volume, brightness, screenshots, clipboard read/write, media keys, display resolution changes, and Windows Settings URIs.
- **Reliable Desktop & Window Automation:**
  - `launch_app_or_url` waits for GUI windows to appear, verifies foreground focus (including Z-order verification fallback), and suppresses duplicate launches triggered by rapid voice repeats.
  - `keyboard_action` verifies target window focus before sending keystrokes and opens clean `"Untitled"` tabs on Windows 11 Notepad when prior file tabs are restored automatically.
- **Verified Web Research & Official Source Fetching:**
  - `web_research` validates HTTP status codes, handles DuckDuckGo HTTP `202`/429 anti-bot challenges with exponential backoff, and falls back to Wikipedia and StackExchange search APIs.
  - `fetch_webpage(url)` provides SSRF-safe HTTP/HTTPS page fetching and HTML-to-text extraction so Ultron can verify exact release versions, dates, and documentation directly from primary websites (such as `python.org`).
- **Autonomous Self-Development & Immediate Capability Registration:**
  - Iterative worktree coding agent (`tools/self_engineer.py` + `core/coding_providers.py`) equipped with `wt_list_files`, `wt_search_code`, `wt_read_file`, `wt_edit_file`, `wt_write_module`, `wt_inspect_diff`, `wt_install_package`, and `wt_validate_and_test`.
  - Runs static AST/safety validation and repository tests inside an isolated Git worktree (`%APPDATA%\Ultron\selfdev\worktrees\`) with iterative error-repair loops before creating a recoverable Git checkpoint.
  - `promote_self_change` immediately synchronizes `CapabilityRegistry` in SQLite (`ultron.db`), reloads promoted modules (overriding stale frozen `_internal` caches when running alongside a source checkout), updates active tool declarations **mid-turn**, and allows Ultron to invoke new capabilities immediately without restarting.
- **Signed Automatic Updates (`v1.3.0+`):**
  - Checks GitHub Releases automatically in the background on startup without blocking the UI or interrupting active tasks.
  - Verifies release manifests using an embedded **Ed25519 public key** + **SHA-256** digest verification, tests staged binaries (`--self-check`) before replacing files, swaps binaries via a detached helper with automatic rollback on startup failure, and preserves all user data in `%APPDATA%\Ultron`.

---

## System Requirements

- **OS:** Windows 10 or Windows 11 (64-bit)
- **Hardware:** CPU only (all local wake-word, STT, and TTS run on CPU / ONNX `int8`; minimal GPU/VRAM load)
- **Microphone:** Any Windows input device for voice commands (optional; CLI/text mode works without a mic)
- **API Key:** Google Gemini API key (`GEMINI_API_KEY`) for cloud reasoning, web/screen analysis, and Gemini self-coding (local Ollama coding models on `127.0.0.1` are also supported)
- **For Self-Development from Source / Packaged+Checkout:** Git + Python 3.11+ `.venv` in the repository root

---

## Installation

### Option 1 — Windows Installer (Recommended for End Users)
1. Download **`Ultron-Setup.exe`** from the latest release:
   https://github.com/mohammadfawazgoat/Ultron/releases/latest
2. Run `Ultron-Setup.exe` (installs per-user by default with Start Menu, Desktop, optional Windows Startup, and Uninstaller entries).
3. Launch **Ultron** from the Start Menu or Desktop shortcut.

### Option 2 — Portable Windows Bundle
1. Download **`Ultron-win64.zip`** from the latest GitHub Release.
2. Extract to a writable folder (e.g., `C:\Users\<you>\Apps\Ultron`).
3. Run `Ultron.exe`.

### Option 3 — Upgrading from Older Versions (`v1.0.0` or `v1.2.0`)
Packaged `v1.0.0` and `v1.2.0` binaries did not yet include the built-in GitHub updater client (`core/updater.py`), so a **one-time upgrade** to `v1.3.0` is required to enable fully automatic updates going forward:
- **Simple:** Download and run `v1.3.0` **`Ultron-Setup.exe`** over your existing installation. Your settings, API key, memory DB, and themes in `%APPDATA%\Ultron` remain untouched.
- **Scripted One-Time Bootstrap:** Run:
  ```powershell
  irm https://raw.githubusercontent.com/mohammadfawazgoat/Ultron/main/scripts/bootstrap_update.ps1 | iex
  ```
From `v1.3.0` onward, Ultron checks, downloads, verifies, installs, and restarts automatically for every future stable release.

### Option 4 — Run or Build from Source
```powershell
git clone https://github.com/mohammadfawazgoat/Ultron.git
cd Ultron
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

To build the PyInstaller bundle, portable ZIP, Windows installer, and signed manifest:
```powershell
.\scripts\build_installer.ps1
```
Outputs are written to `dist\Ultron-Setup.exe`, `dist\Ultron-win64.zip`, `dist\ultron-update-manifest.json`, and `dist\SHA256SUMS.txt`.

---

## Launching Ultron

| Mode | Command | Purpose |
|---|---|---|
| **Desktop HUD + Voice** (default) | `Ultron.exe` or `python main.py` | Full cybernetic hologram HUD, system tray, voice pipeline, background auto-updater |
| **CLI Terminal Mode** | `Ultron.exe --text` or `python main.py --text` | Interactive Rich CLI (`--once "<query>"` supported) |
| **UI Demo Mode** | `Ultron.exe --ui-demo` or `python main.py --ui-demo` | Preview QML hologram HUD animation cycles (`--demo-ms 1500` for timed smoke checks) |
| **Self-Check** | `Ultron.exe --self-check` or `python main.py --self-check` | Verify backend tool discovery without launching GUI/audio |

---

## Configuration & API Key Setup

All runtime user data lives outside the installation folder in **`%APPDATA%\Ultron`**:
- `%APPDATA%\Ultron\.env` — Stores `GEMINI_API_KEY` (can also be entered inside Settings -> Gemini API Key via voice `"open settings"` or tray menu).
- `%APPDATA%\Ultron\data\settings.json` — Preferences (`auto_update`, `update_check_timeout`, `safe_mode`, `wake_word`, `always_listen`, `tts_voice`, `whisper_model`, `gemini_model`, `coding_provider`).
- `%APPDATA%\Ultron\data\ultron.db` — SQLite conversation history, personal facts, task plans, and `CapabilityRegistry`.
- `%APPDATA%\Ultron\data\update_state.json` — Update cooldowns, restart-loop protection, and rollback diagnostics.
- `%APPDATA%\Ultron\logs\` — `ultron.log`, `safety.log`, and `updater.log`.

---

## How Automatic Updates Work

1. **Non-Blocking Startup Check:** ~3 seconds after the desktop HUD loads, a background thread queries `https://api.github.com/repos/mohammadfawazgoat/Ultron/releases/latest` (ignoring drafts and prereleases and gracefully handling offline/rate-limited states).
2. **Cryptographic & Hash Verification:** Downloads `ultron-update-manifest.json`, verifies its **Ed25519 signature** against the public key embedded in [core/version.py](core/version.py), confirms tag/version parity, downloads the matching Windows asset (`Ultron-win64.zip` or `Ultron-Setup.exe`) over HTTPS into `%APPDATA%\Ultron\updates\staging\<ver>\`, and verifies exact byte size + **SHA-256**.
3. **Pre-Swap Validation:** Zip entries are validated against path traversal and symlinks, extracted in staging, and smoke-tested via `Ultron.exe --self-check` before touching the live installation.
4. **Idle-Safe Atomic Swap & Automatic Rollback:** Waits until no voice command, SafetyGate modal, or speech playback is active, then spawns a detached PowerShell helper (`apply_update_<ver>.ps1`), exits cleanly, backs up the old binaries, moves the new version in place, launches `Ultron.exe --updated-from=<old>`, monitors startup for crashes, and automatically restores the previous version if startup fails.
5. **User Data Isolation:** Because `%APPDATA%\Ultron` is strictly separated from the installation directory, settings, API keys, SQLite memory, and custom themes are never overwritten.

---

## Troubleshooting

- **API Key / Quota Errors:** Say `"open settings"` (or open **Settings** from the system tray) and save a valid `GEMINI_API_KEY`. Local desktop intents continue working even offline or during API cooldowns.
- **Voice Input Issues:** Say `"list my microphones"` or switch devices directly via Ultron settings / voice command (`"select microphone ..."`).
- **Checking Update Status:** Say `"check for updates"` or inspect `%APPDATA%\Ultron\logs\updater.log` and `%APPDATA%\Ultron\data\update_state.json`.
- **Self-Development Requires Clean Git Tree:** When running autonomous self-edits against a source checkout, commit or stash local changes first so Git worktree checkpoints remain cleanly recoverable.

---

## License

MIT License.
