# Ultron — Persistent Project Rules

## Identity & Data Storage
- **Project Name:** **Ultron**
- User data, API keys (`.env`), customized themes (`themes/`), logs (`logs/`), and SQLite persistent memory (`data/ultron.db`) **must live in the OS user app-data directory** (`%APPDATA%\Ultron` on Windows, `~/.local/share/Ultron` on Linux/macOS), never inside the read-only application installation directory.
- Resolve all runtime paths through `core/paths.py`.

## Zero-GPU Audio & Reasoning
- **Never install CUDA-heavy PyTorch wheels.** Keep GPU/VRAM usage near zero.
- Force **CPU / ONNX / `int8`** execution for all local audio models:
  - Wake-word detection (`openwakeword` via ONNX Runtime on CPU)
  - Voice Activity Detection (energy/Silero VAD on CPU)
  - Speech-to-Text (`faster-whisper` with `device="cpu"` and `compute_type="int8"`)
  - Text-to-Speech (`kokoro` / `piper-tts` / `pyttsx3` fallback on CPU)
- Offload all LLM reasoning, planning, and tool-calling to the cloud via the official **`google-genai`** Python SDK (`from google import genai`).

## Modular Tool-Plugin Architecture
- Every capability Ultron has must live in `tools/` as clean, standalone Python functions with **strict type hints** and **clear docstrings** (describing parameters and return values).
- Tools in `tools/` are dynamically discovered and auto-registered into `google-genai` tool declarations by `core/brain.py`.

## Safety Gate
- Any action that deletes or overwrites files, modifies system/registry settings, closes processes, or executes arbitrary shell/Python code **must pass through `core/safety.py`** for explicit user confirmation before running.
- Support both CLI confirmation (`--text` mode) and non-blocking QML modal / voice confirmation (GUI mode), as well as configurable `safeMode`.

## UI & Customization
- Build the desktop HUD in **PySide6 + QML** featuring a frameless, always-on-top, transparent GLSL `ShaderEffect` energy orb driven in real time by `AudioBridge` (`state` and `level`).
- Support a live-customizable JSON theme system (`themes/*.json`) with hot-swappable presets and real-time property updates in `SettingsDrawer.qml`.

## Frozen UI and Self-Development Safety
- The existing UI is final. Do not modify QML, shaders, theme colors/layout, icons, typography, animations, or interaction patterns.
- Self-generated backend code must be staged in a separate Git worktree. Never patch the live checkout directly.
- SafetyGate, source path resolution, self-development internals, coding providers, the dependency installer, the improvement scheduler, development history, code execution, file/app/system control modules, the entry point, dependency manifest, and rebuild script are protected from autonomous edits.
- Candidate code is statically parsed/compiled before promotion. Candidate tests execute with the current user's permissions and therefore require a separate explicit confirmation; a Git worktree is not an OS sandbox.
- Promotion, rollback, dependency installation, and rebuild each require a separate explicit user request and a non-bypassable SafetyGate confirmation. Never push code or releases to GitHub without the user's explicit request.
