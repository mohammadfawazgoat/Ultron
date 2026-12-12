# Ultron

Ultron is a fast, local-first Windows desktop AI voice assistant with a cybernetic PySide6/QML HUD.

## Highlights

- Hands-free wake-word listening or direct microphone mode
- Local, zero-API desktop commands for time, date, system stats, apps, volume, media, screenshots, and clipboard
- Google Gemini cloud reasoning for general questions and advanced automation
- Live on-screen status pill plus instant spoken checks such as `is it working?` and `what are you doing?`
- Two-lane async worker keeps local commands responsive while cloud reasoning or self-development runs
- Resumable, persistent multi-step task plans with progress tracking
- Gemini and optional loopback-only Ollama coding providers
- Isolated Git-worktree self-development with candidate diff, test, promote, and rollback controls
- Auto-healing runtime that repairs broken tool modules and retries failed tasks with an adapted approach
- Task-scoped confirmations and session-wide `allow everything` execution authorization
- Dynamic capability catalog, bounded DuckDuckGo technical research, and static improvement scanning
- PDF-to-Word backend conversion tool
- Voice barge-in and immediate stop controls
- CPU-only faster-whisper speech recognition with a repetition guard, plus Kokoro/Piper/SAPI text-to-speech
- Muting mode: say `mute Ultron` to pause all task execution, then `unmute Ultron` to resume
- Safety confirmation for destructive or high-risk actions
- Live customizable themes and GPU-capped shader animation
- Windows installer with Start Menu, desktop shortcut, startup, and uninstall support

## Download

Download the latest Windows installer from the GitHub Releases page:

`Ultron-Setup.exe`

Run the installer and launch Ultron from the Start Menu or desktop shortcut.

## Windows Requirements

- Windows 10 or Windows 11
- Microphone for voice commands
- Google Gemini API key for cloud reasoning

## First Run

1. Launch Ultron.
2. Open **Settings**.
3. Enter a Gemini API key.
4. Choose a voice and wake word.
5. Say `Hey Ultron` or use the microphone button.

Your API key and local preferences are stored outside the installation directory in:

`%APPDATA%\Ultron`

## Example Commands

- `Hey Ultron, what time is it?`
- `Hey Ultron, open Telegram`
- `Hey Ultron, open VS Code`
- `Hey Ultron, show system stats`
- `Hey Ultron, set volume to 30`
- `Hey Ultron, take a screenshot`
- `Hey Ultron, mute`
- `Hey Ultron, unmute`
- `Hey Ultron, is it working?`
- `Hey Ultron, allow everything`
- `Remember that my preferred editor is VS Code`
- `What do you remember about my editor?`

When muted, Ultron continues listening but does not perform commands or send requests until unmuted. Personal facts are stored only when explicitly requested; forgetting a saved fact requires confirmation.

## Build from Source

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

Create the Windows installer:

```powershell
.\scripts\build_installer.ps1
```

The installer is written to:

`dist\Ultron-Setup.exe`

## Self-Development and Safety

When asked to develop a backend capability, Ultron can inspect its own source, prepare a candidate on a separate local Git branch/worktree, and run static checks without editing the running checkout. Newly promoted tools are discovered without restarting; core runtime changes require an explicit rebuild.

Promotion, rollback, candidate test execution, dependency installation, and rebuilding each require a separate confirmation. A single approved shell/Python/file-edit action can cover the same running task, and the explicit `allow everything` command grants execution consent for the current app session only; lifecycle operations remain independently gated. Candidate tests run with the current Windows user account; a Git worktree isolates files but is **not** an operating-system sandbox. Autonomous edits cannot target QML, themes, shaders, the SafetyGate, source path controls, self-development internals, coding providers, dependency installer, improvement scheduler, development history, code runner, app entry point, dependency manifest, or rebuild script. Ultron does not push code or releases to GitHub automatically.

## Privacy

Ultron stores API keys, personal memories, task plans, and persistent user data under `%APPDATA%\Ultron`. Local desktop commands avoid Gemini API calls. Cloud questions and tool requests are sent to Google Gemini only when a configured API key is available. If web research is used, only the search query is sent to DuckDuckGo; do not include private data, local file contents, or credentials.

## License

MIT Licence.
