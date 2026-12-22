# Ultron — Desktop AI Voice Assistant & Autonomous Self-Developing System

**Latest Release:** `v1.4.0` · **Repository:** https://github.com/mohammadfawazgoat/Ultron · **Releases:** https://github.com/mohammadfawazgoat/Ultron/releases

Ultron is a lightweight, local-first Windows desktop AI assistant built with a PySide6/QML cybernetic HUD (`ShaderEffect` hologram orb), CPU-only speech recognition and synthesis, Google Gemini cloud tool orchestration, a five-phase autonomous intelligence & self-engineering architecture in isolated Git worktrees, and signed automatic updates via GitHub Releases.

---

## Key Capabilities & Features

- **Unified Autonomous Intelligence (`core/autonomy.py`, Phases 1–5):**
  - Evaluates incoming requests across live capabilities, `ArchitectureKnowledgeStore`, development history (`DevelopmentLedgerStore`), and active task runs (`TaskRunStore`) across 10 execution modes (`direct_execution`, `multi_tool_execution`, `research_before_execution`, `reuse_learned_knowledge`, `repair_existing_capability`, `modify_existing_source`, `create_new_capability`, `multi_file_engineering`, `integrate_and_activate`, `controlled_restart_resumption`).
  - Breaks multi-step goals into ordered, checkpointed subtasks (`TaskRunStore`), detects unrecovered tool failures or narrated-only responses, applies bounded recovery (`missing_dependency`, `broken_implementation`, `missing_capability`, `provider_failure`, `invalid_arguments`), and preserves per-turn `TurnExecutionLedger` state across interruptions and provider fallbacks without repeating completed mutating operations.
- **Autonomous Research & Persistent Technical Knowledge (`core/research.py`, `tools/tech_learning.py`):**
  - `detect_knowledge_gaps`, `lookup_pypi_package`, `research_technology`, `web_research`, and `fetch_webpage(url)` verify official documentation, PyPI packages, and primary web sources (with SSRF protections, HTTP `202`/429 anti-bot backoff, and Wikipedia/StackExchange fallbacks).
  - Reuses fresh verified technical knowledge (`save_learned_knowledge` / `save_implementation_spec`) stored in `%APPDATA%\Ultron\data\ultron.db` across restarts before issuing redundant web searches.
- **Self-Engineering, Repair, Promotion & Live Activation (`core/engineering.py`, `core/selfdev.py`, `core/capabilities.py`):**
  - Iterative Git-worktree coding agent (`tools/self_engineer.py` + `core/coding_providers.py`) equipped with `wt_list_files`, `wt_search_code`, `wt_read_file`, `wt_edit_file`, `wt_write_module`, `wt_inspect_diff`, `wt_install_package`, and `wt_validate_and_test`.
  - Runs static AST/safety checks and repository `unittest` suites inside isolated Git worktrees (`%APPDATA%\Ultron\selfdev\worktrees\`) with automatic error-repair loops and SafetyGate confirmation before promotion.
  - `promote_self_change` integrates validated candidate commits into an editable checkout, reloads modules (overriding stale frozen `_internal` caches when running alongside a Git repo), rebuilds `CapabilityRegistry` (98+ active tools), runs smoke & regression verification, automatically rolls back failed integrations, and invokes newly activated tools mid-turn without restarting (or persists pending tasks across controlled restarts).
- **Hands-Free Voice Pipeline (Zero GPU):**
  - Adaptive Voice Activity Detection (VAD), wake-word gating (`openwakeword` ONNX on CPU / phonetic fallback), `faster-whisper` (`int8`, CPU) speech-to-text, post-TTS tail noise & duplicate launch suppression, and CPU TTS via `kokoro-onnx` (with `piper-tts` / Windows SAPI fallback).
  - Real-time barge-in and instant voice mute/unmute (`"Ultron mute"`, `"Ultron unmute"`, `"stop"`).
- **Instant Local Intents & Verified Desktop Automation:**
  - Time/date, CPU/RAM/GPU/disk/battery telemetry, volume, brightness, screenshots, clipboard read/write, media keys, display resolution changes, Windows Settings URIs, PDF-to-Word conversion (`tools/pdf_to_word.py`), and verified focus-checked window/keyboard automation (`launch_app_or_url`, `keyboard_action`).
- **Signed Automatic Updates (`v1.3.0+`):**
  - Checks GitHub Releases in the background on startup without blocking the UI or interrupting active tasks, verifies Ed25519 signatures + SHA-256 checksums, tests staged binaries (`--self-check`), performs detached helper swaps with automatic rollback on startup failure, and preserves all `%APPDATA%\Ultron` user data.

---

## System Requirements

- **OS:** Windows 10 or Windows 11 (64-bit)
- **Hardware:** CPU only (all local wake-word, STT, and TTS run on CPU / ONNX `int8`; minimal GPU/VRAM usage)
- **Microphone:** Any Windows input device for voice commands (optional; CLI/text mode works without a microphone)
- **API Key:** Google Gemini API key (`GEMINI_API_KEY`) for cloud reasoning, web/screen analysis, and Gemini self-coding (local Ollama coding models on `127.0.0.1` are also supported)
- **Optional (for autonomous self-modification):** Git + an editable Ultron checkout with a Python 3.11+ `.venv` (referenced automatically or via `ULTRON_REPO_DIR`)

---

## Download & Installation

### Option 1 — Windows Installer (Recommended)
1. Download **`Ultron-Setup.exe`** from the latest release:
   https://github.com/mohammadfawazgoat/Ultron/releases/latest
2. Optionally verify its SHA-256 against **`SHA256SUMS.txt`**.
3. Run `Ultron-Setup.exe` (installs per-user by default with Start Menu, Desktop, optional Windows Startup, and Uninstaller entries).
4. Launch **Ultron** from the Start Menu or Desktop shortcut.

### Option 2 — Portable Windows Archive
1. Download **`Ultron-win64.zip`** from https://github.com/mohammadfawazgoat/Ultron/releases/latest.
2. Extract to a writable folder (e.g., `C:\Users\<you>\Apps\Ultron`).
3. Run `Ultron.exe`.

### Option 3 — Automatic Upgrade from `v1.3.0` (or Manual Bootstrap from Older Versions)
- **From `v1.3.0`+:** Simply launch Ultron. The built-in updater detects `v1.4.0`, verifies `ultron-update-manifest.json` + SHA-256, updates binaries automatically, and keeps all settings, API keys, memory, and themes intact.
- **From `v1.0.0` / `v1.2.0`:** Run `v1.4.0` **`Ultron-Setup.exe`** once over your existing installation, or run:
  ```powershell
  irm https://raw.githubusercontent.com/mohammadfawazgoat/Ultron/main/scripts/bootstrap_update.ps1 | iex
  ```

### Option 4 — Run or Build from Source
```powershell
git clone https://github.com/mohammadfawazgoat/Ultron.git
cd Ultron
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

To build the standalone PyInstaller bundle, portable ZIP, Inno Setup installer (`Ultron-Setup.exe`), signed manifest, and checksums:
```powershell
.\scripts\build_installer.ps1
```
Outputs are written to `dist\Ultron-Setup.exe`, `dist\Ultron-win64.zip`, `dist\ultron-update-manifest.json`, and `dist\SHA256SUMS.txt`.

---

## Launching Ultron

| Mode | Command | Purpose |
|---|---|---|
| **Desktop HUD + Voice** (default) | `Ultron.exe` or `python main.py` | Full cybernetic hologram HUD, system tray, voice pipeline, background auto-updater |
| **CLI Terminal Mode** | `Ultron.exe --text` or `python main.py --text` | Interactive Rich CLI (`--once "<query>"` supported; standalone windowed `Ultron.exe` logs replies to `ultron.db` and `logs/ultron.log`) |
| **UI Demo Mode** | `Ultron.exe --ui-demo` or `python main.py --ui-demo` | Preview QML hologram HUD animations (`--demo-ms 1500` for timed smoke checks) |
| **Self-Check** | `Ultron.exe --self-check` or `python main.py --self-check` | Validate bundled tool imports cleanly without launching UI/audio |

---

## Configuration & API Key Setup

All runtime user data lives outside the installation folder in **`%APPDATA%\Ultron`**:
- `%APPDATA%\Ultron\.env` — Stores `GEMINI_API_KEY` (can also be saved via Settings -> Gemini API Key using voice `"open settings"` or the system tray menu).
- `%APPDATA%\Ultron\data\settings.json` — Preferences (`auto_update`, `update_check_timeout`, `safe_mode`, `wake_word`, `always_listen`, `tts_voice`, `whisper_model`, `gemini_model`, `coding_provider`).
- `%APPDATA%\Ultron\data\ultron.db` — SQLite conversation history, personal facts, `ArchitectureKnowledgeStore`, `TaskRunStore`, `DevelopmentLedgerStore`, and `CapabilityRegistry`.
- `%APPDATA%\Ultron\data\update_state.json` — Update cooldowns, restart-loop protection, and rollback diagnostics.
- `%APPDATA%\Ultron\logs\` — `ultron.log`, `safety.log`, and `updater.log`.

---

## How Automatic Updates Work

1. **Non-Blocking Startup Check:** ~3 seconds after the desktop HUD loads, a background thread queries `https://api.github.com/repos/mohammadfawazgoat/Ultron/releases/latest` (ignoring drafts and prereleases and gracefully handling offline/rate-limited states).
2. **Cryptographic & Hash Verification:** Downloads `ultron-update-manifest.json`, verifies its **Ed25519 signature** against the public key embedded in [core/version.py](core/version.py), confirms tag/version parity, downloads the matching asset over HTTPS into `%APPDATA%\Ultron\updates\staging\<ver>\`, and verifies exact byte size + **SHA-256**.
3. **Pre-Swap Validation:** Zip entries are validated against path traversal and symlinks, extracted in staging, and smoke-tested via `Ultron.exe --self-check` before touching the live installation.
4. **Idle-Safe Atomic Swap & Automatic Rollback:** Waits until no voice command, SafetyGate modal, or speech playback is active, spawns a detached PowerShell helper, exits cleanly, backs up the old binaries, installs the new version, launches `Ultron.exe --updated-from=<old>`, monitors startup for crashes, and rolls back automatically if startup fails.

---

## Troubleshooting & Known Limitations

- **API Key / Quota Errors:** Say `"open settings"` (or open **Settings** from the system tray) and save a valid `GEMINI_API_KEY`. Free-tier Gemini API keys are subject to upstream RPM/RPD quotas (Ultron automatically falls back across configured Gemini models cleanly); local intents continue working offline.
- **Autonomous Self-Modification Scope:** Standalone packaged installations (`Ultron.exe` without a local Git checkout / `ULTRON_REPO_DIR`) run read-only for source self-edits (`blocked_read_only`) and require an editable Git clone + Python `.venv` for candidate branch creation and promotion. UI (`ui/`), themes (`themes/`), and safety controls (`core/safety.py`, `core/selfdev.py`, etc.) remain protected from autonomous edits.
- **Windowed CLI Output (`Ultron.exe --text`):** Because the Windows executable builds with `console=False`, `--text --once` executes commands and persists results to `ultron.db` and `%APPDATA%\Ultron\logs\ultron.log` cleanly; interactive terminal stdin/stdout sessions should be run via `python main.py --text` from source.
- **Voice Input Issues:** Say `"list my microphones"` or switch input/output devices in Settings or via `"select microphone ..."`.

---

## License

MIT License.
