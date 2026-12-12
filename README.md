# Ultron

Ultron is a fast, local-first Windows desktop AI voice assistant with a cybernetic PySide6/QML HUD.

## Highlights

- Hands-free wake-word listening or direct microphone mode
- Local, zero-API desktop commands for time, date, system stats, apps, volume, media, screenshots, and clipboard
- Google Gemini cloud reasoning for general questions and advanced automation
- Voice barge-in and immediate stop controls
- CPU-only faster-whisper speech recognition and Kokoro/Piper/SAPI text-to-speech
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

When muted, Ultron continues listening but does not perform commands or send requests until unmuted.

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

## Privacy

Ultron stores API keys and persistent user data under `%APPDATA%\Ultron`. Local desktop commands avoid Gemini API calls. Cloud questions and tool requests are sent to Google Gemini only when a configured API key is available.

## License

Add your preferred license here before public distribution.
