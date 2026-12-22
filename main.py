"""Ultron Desktop AI Voice Assistant entry point."""

from __future__ import annotations

import argparse
import logging
import queue
import re
import sys
import threading
import time

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from core.brain import UltronBrain, prefer_editable_source_checkout
from core.memory import MemoryStore
from core.paths import ensure_user_data_dirs, get_logs_dir, get_user_data_dir, load_settings, load_user_env
from core.phrases import is_stop_speech, normalize_text
from core.safety import get_safety_gate
from core.updater import record_startup_boot_result, start_background_update_check

logger = logging.getLogger("ultron.main")


def _setup_logging() -> None:
    ensure_user_data_dirs()
    log_file = get_logs_dir() / "ultron.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        handlers=[
            logging.FileHandler(log_file, encoding="utf-8"),
        ],
    )


def run_text_mode(once_query: str | None = None) -> int:
    """Run Ultron in interactive rich terminal CLI mode (--text)."""
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    prefer_editable_source_checkout()
    from core.intents import try_local_intent

    console = Console(force_terminal=False) if (sys.stdout is None or not sys.stdout.isatty()) else Console()
    memory = MemoryStore()
    brain = UltronBrain(memory=memory)
    gate = get_safety_gate()
    gate.set_mode("cli")
    settings = load_settings()
    gate.set_safe_mode(bool(settings.get("safe_mode", True)))

    console.print(
        Panel.fit(
            f"[bold red]ULTRON[/bold red] CLI Mode\n"
            f"Data Dir: [cyan]{get_user_data_dir()}[/cyan]\n"
            f"API Key : [{'green' if brain.is_configured else 'yellow'}]"
            f"{'Configured' if brain.is_configured else 'Not set (set GEMINI_API_KEY in .env)'}[/]\n"
            f"Tools   : [bold]{len(brain.tools)}[/bold] loaded  |  "
            f"Commands: [dim]/tools, /stats, /history, /clear, /quit[/dim]",
            border_style="red",
        )
    )

    def _handle_line(line: str) -> bool:
        cmd = line.strip()
        if not cmd:
            return True
        lowered = cmd.lower()
        if lowered in {"/quit", "/exit", "quit", "exit"}:
            return False
        if lowered == "/tools":
            table = Table(title="Registered Ultron Tools")
            table.add_column("Tool", style="cyan")
            table.add_column("Module", style="dim")
            table.add_column("Description")
            for item in brain.list_tools():
                table.add_row(item["name"], item["module"], item["summary"])
            console.print(table)
            return True
        if lowered == "/stats":
            from tools.system_ops import get_system_stats

            console.print(get_system_stats())
            return True
        if lowered == "/history":
            for msg in memory.get_recent_messages(limit=10):
                console.print(f"[bold]{msg['role']}[/bold]: {msg['content']}")
            return True
        if lowered == "/clear":
            brain.reset_chat()
            console.print("[yellow]Conversation history cleared.[/yellow]")
            return True

        reply = try_local_intent(cmd)
        if reply is not None:
            brain.record_turn(cmd, reply)
        else:
            reply = brain.ask(cmd)
        console.print(Panel(reply, title="Ultron", border_style="red"))
        return True

    try:
        if once_query is not None:
            _handle_line(once_query)
            return 0

        try:
            resumed = brain.process_pending_tasks()
            for item in resumed:
                if item.get("reply"):
                    console.print(Panel(str(item["reply"]), title="Ultron (Resumed Task)", border_style="green"))
            from core.task_runs import TaskRunStore

            ts = TaskRunStore(memory=memory)
            for run in ts.list_active(limit=3):
                if run.get("status") in {"interrupted", "paused", "awaiting_approval"}:
                    console.print(
                        f"[yellow]Resumable task available:[/yellow] {run['run_id']} ({run['status']}) — {run['goal'][:80]}"
                    )
        except Exception:
            logger.debug("Pending task resumption skipped cleanly.", exc_info=True)

        while True:
            try:
                user_input = console.input("[bold cyan]You>[/bold cyan] ")
            except (EOFError, KeyboardInterrupt):
                console.print("\n[dim]Shutting down Ultron CLI.[/dim]")
                break
            if not _handle_line(user_input):
                break
    finally:
        memory.close()
    return 0


def _ensure_qt_alpha_surface() -> None:
    """Keep Windows DWM per-pixel window transparency intact across theme resets and drawer resizes."""
    from PySide6.QtGui import QSurfaceFormat
    from PySide6.QtQuick import QQuickWindow

    fmt = QSurfaceFormat.defaultFormat()
    if fmt.alphaBufferSize() < 8:
        fmt.setAlphaBufferSize(8)
        QSurfaceFormat.setDefaultFormat(fmt)
    QQuickWindow.setDefaultAlphaBuffer(True)


def run_ui_demo_mode(auto_close_ms: int | None = None) -> int:
    """Launch the QML Orb + SettingsDrawer with simulated RMS levels (--ui-demo)."""
    from PySide6.QtWidgets import QApplication
    from ui.app import launch_hud
    from ui.bridge import AudioBridge

    _ensure_qt_alpha_surface()
    _app = QApplication.instance() or QApplication([])
    bridge = AudioBridge()
    return launch_hud(bridge, demo_mode=True, auto_close_ms=auto_close_ms)


def run_desktop_mode(auto_close_ms: int | None = None, updated_from: str = "") -> int:
    """Launch the full Ultron desktop app (tray + QML orb + voice listener + TTS)."""
    prefer_editable_source_checkout()
    from PySide6.QtWidgets import QApplication
    from core.intents import try_local_intent
    from core.progress import register_progress_listener, set_progress
    from ui.app import launch_hud
    from ui.bridge import AudioBridge
    from tools.system_ops import _register_audio_device_reload_callback
    from voice.listener import VoiceListener, has_microphone
    from voice.speaker import VoiceSpeaker

    _ensure_qt_alpha_surface()
    _app = QApplication.instance() or QApplication([])
    settings = load_settings()
    memory = MemoryStore()
    brain = UltronBrain(memory=memory)
    bridge = AudioBridge()
    register_progress_listener(bridge.set_status_async)
    gate = get_safety_gate()
    gate.set_mode("gui")
    gate.set_gui_callback(bridge.trigger_confirmation_modal)

    speaker = VoiceSpeaker(
        voice=bridge.ttsVoice,
        on_level=bridge.set_level,
        on_state=bridge.set_state,
        output_device=str(settings.get("output_device", "")),
    )

    command_queue: queue.Queue[str | None] = queue.Queue(maxsize=8)
    cloud_queue: queue.Queue[str | None] = queue.Queue(maxsize=4)
    worker_stop = threading.Event()
    dedupe_lock = threading.Lock()
    last_voice_norm = ""
    last_voice_ts = 0.0

    def _process_command(text: str) -> None:
        cleaned = text.strip()
        if not cleaned:
            return

        # Voice mute is a hold state, not a normal local command. It ignores
        # every directive until an unmute phrase restores the voice path.
        ui_reply = bridge.try_ui_voice_command(cleaned)
        if ui_reply is not None:
            norm = normalize_text(cleaned)
            if norm in {
                "mute", "mute ultron", "mute yourself", "mute your voice",
                "mute speech", "mute voice", "be quiet", "shut up", "silence",
                "silence yourself", "go silent", "quiet mode",
            }:
                bridge.set_reply_text(ui_reply)
                bridge.set_state("idle")
                return
            if norm in {
                "unmute", "on mute", "unmute ultron", "unmute yourself",
                "unmute your voice", "unmute speech", "unmute voice",
                "speak again", "talk again", "voice on",
            }:
                bridge.set_reply_text(ui_reply)
                bridge.set_state("idle")
                if bridge.ttsEnabled:
                    speaker.speak_async(ui_reply)
                return

        if bridge.voiceMuted:
            logger.debug("Ignored command while voice muted: %r", cleaned)
            return

        # Bare "stop" interrupts TTS immediately and never reaches the cloud.
        if is_stop_speech(cleaned):
            speaker.stop()
            bridge.set_state("idle")
            return

        if gate.has_pending():
            lowered = cleaned.lower()
            words = set(lowered.split())
            if words & {"yes", "allow", "confirm", "approve", "proceed", "y", "ok"}:
                if "everything" in words or "all" in words or "always" in words:
                    gate.grant_session_execution("voice_allow_everything")
                bridge.resolveConfirmation("", True)
                return
            if words & {"no", "deny", "cancel", "abort", "n", "stop"}:
                bridge.resolveConfirmation("", False)
                return

        allow_norm = re.sub(r"^(?:hey\s+|ok\s+|okay\s+|hi\s+)?ultron\s+", "", normalize_text(cleaned)).strip()
        if allow_norm in {
            "allow everything", "aloha everything", "allow every thing",
            "allow all", "allow all actions", "allow all commands",
            "auto allow everything", "stop prompting",
        } or ("everything" in allow_norm and ("allow" in allow_norm or "aloha" in allow_norm)):
            def _confirm_session_grant() -> None:
                from core.safety import RiskLevel

                ok = gate.confirm(
                    "grant_session_execution",
                    "Allow shell commands, scripts, tests, and file edits without re-prompting until Ultron closes?",
                    risk_hint=RiskLevel.CONFIRM_REQUIRED,
                )
                if ok:
                    gate.grant_session_execution("voice_allow_everything")
                    msg = "Execution and file edits allowed for this session until you close me."
                else:
                    msg = "Session-wide approval declined."
                bridge.set_reply_text(msg)
                bridge.set_state("idle")
                if bridge.ttsEnabled:
                    speaker.speak_async(msg)

            threading.Thread(target=_confirm_session_grant, daemon=True).start()
            return

        try:
            command_queue.put_nowait(cleaned)
        except queue.Full:
            # Drop stale oldest item so the newest command never gets locked out.
            try:
                command_queue.get_nowait()
                command_queue.task_done()
            except queue.Empty:
                pass
            try:
                command_queue.put_nowait(cleaned)
            except queue.Full:
                bridge.set_reply_text("Still working on the previous request...")

    def _process_voice_command(text: str) -> None:
        nonlocal last_voice_norm, last_voice_ts
        # Deduplicate rapid repeat transcripts caused by mic tail/barge-in within 1.8s.
        norm_key = " ".join(text.lower().split())
        now_t = time.monotonic()
        with dedupe_lock:
            if norm_key == last_voice_norm and (now_t - last_voice_ts) < 1.8 and not is_stop_speech(text):
                logger.debug("Ignored rapid duplicate voice command: %r", text)
                return
            last_voice_norm = norm_key
            last_voice_ts = now_t

        # Let a new user command interrupt TTS. The listener filters transcripts
        # matching recent spoken chunks to avoid self-triggering on speaker echo.
        if speaker.is_speaking and not is_stop_speech(text):
            if listener.is_tts_echo(text):
                logger.debug("Ignored Ultron's own speech transcript: %r", text)
                return
            speaker.stop()
            bridge.set_state("thinking")
        _process_command(text)

    def _deliver_reply(reply: str, started_at: float) -> None:
        bridge.set_reply_text(reply)
        logger.info("Command response ready in %.2fs", time.perf_counter() - started_at)
        bridge.add_log(f"Ultron: {reply[:80]}")
        if bridge.ttsEnabled and reply:
            speaker.speak_async(reply)
        else:
            bridge.set_state("idle")

    def _is_retryable_failure_reply(reply_text: str) -> bool:
        low = (reply_text or "").strip().lower()
        if not low:
            return True
        if any(
            skip in low
            for skip in (
                "api key is not configured",
                "rate limit",
                "rate limited",
                "awaiting_approval",
                "awaiting approval",
                "safetygate",
                "declined",
            )
        ):
            return False
        return (
            low.startswith(("i couldn't reach", "i hit an error", "something went wrong"))
            or "no module named" in low
            or "failed validation" in low
            or "staging a backend feature" in low
            or "crashed upon birth" in low
            or "command failed" in low
        )

    def _cloud_worker() -> None:
        from core.brain import LAST_TOOL_LOAD_ERRORS
        from tools.self_engineer import auto_heal_runtime_error

        while not worker_stop.is_set():
            try:
                text = cloud_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if text is None:
                break
            try:
                started = time.perf_counter()
                set_progress(f"Thinking: {text[:42]}", active=True)
                bridge.set_state("thinking")

                with gate.task_scope():
                    reply = ""
                    prompt_for_attempt = text
                    max_attempts = 3
                    for attempt in range(1, max_attempts + 1):
                        if worker_stop.is_set() or (attempt > 1 and not cloud_queue.empty()):
                            break
                        try:
                            # Auto-heal any broken tool module before executing the request.
                            if LAST_TOOL_LOAD_ERRORS:
                                broken_mod, broken_err = next(iter(LAST_TOOL_LOAD_ERRORS.items()))
                                set_progress(f"Fixing {broken_mod} ({attempt}/{max_attempts})...", active=True)
                                heal = auto_heal_runtime_error(f"{broken_mod}: {broken_err}", user_command=text)
                                if heal.get("healed"):
                                    brain._refresh_tool_registry_if_changed(force=True)
                                    continue

                            reply = brain.ask(prompt_for_attempt)
                            if LAST_TOOL_LOAD_ERRORS:
                                broken_mod, broken_err = next(iter(LAST_TOOL_LOAD_ERRORS.items()))
                                set_progress(f"Fixing {broken_mod} ({attempt}/{max_attempts})...", active=True)
                                heal = auto_heal_runtime_error(f"{broken_mod}: {broken_err}", user_command=text)
                                if heal.get("healed"):
                                    brain._refresh_tool_registry_if_changed(force=True)
                                    continue

                            if attempt < max_attempts and _is_retryable_failure_reply(reply):
                                set_progress(f"Retrying & fixing ({attempt}/{max_attempts})...", active=True)
                                heal = auto_heal_runtime_error(reply, user_command=text)
                                if heal.get("healed"):
                                    brain._refresh_tool_registry_if_changed(force=True)
                                time.sleep(1.5)
                                prompt_for_attempt = (
                                    f"Attempt {attempt} did not finish the task ({reply[:200]}). "
                                    "Do NOT repeat the same failing step or duplicate an awaiting_approval candidate. "
                                    "Inspect active window/screen/clipboard or list_self_changes(), use an existing working tool or script, "
                                    f"and execute the original request cleanly: {text}"
                                )
                                continue
                            break
                        except Exception as err:
                            logger.warning("Attempt %d failed: %s", attempt, err)
                            if attempt < max_attempts:
                                set_progress(f"Auto-fixing error ({attempt}/{max_attempts})...", active=True)
                                heal = auto_heal_runtime_error(str(err), user_command=text)
                                if heal.get("healed"):
                                    brain._refresh_tool_registry_if_changed(force=True)
                                time.sleep(1.5)
                                prompt_for_attempt = (
                                    f"Previous attempt raised {err!r}. Diagnose the issue, fix or adapt your approach, "
                                    f"and complete: {text}"
                                )
                                continue
                            raise

                failed = reply.startswith(("I couldn't reach", "I hit an error", "I'm rate limited"))
                set_progress("Failed: Cloud error" if failed else "Completed: Ready.", active=False)
                _deliver_reply(reply, started)
            except Exception as exc:
                logger.exception("Cloud worker failed")
                set_progress(f"Failed: {exc}", active=False)
                bridge.set_reply_text(f"Something went wrong: {exc}")
                bridge.set_state("idle")
            finally:
                cloud_queue.task_done()

    def _command_worker() -> None:
        while not worker_stop.is_set():
            try:
                text = command_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if text is None:
                break

            try:
                command_started = time.perf_counter()
                bridge.set_transcript(text)
                reply = bridge.try_ui_voice_command(text)
                if reply is None:
                    reply = try_local_intent(text)
                if reply is not None:
                    brain.record_turn(text, reply)
                    _deliver_reply(reply, command_started)
                else:
                    try:
                        cloud_queue.put_nowait(text)
                    except queue.Full:
                        bridge.set_reply_text("Still working on a previous cloud/build task. Ask 'is it working' for status.")
            except Exception as exc:
                logger.exception("Command processing failed")
                bridge.set_reply_text(f"Something went wrong: {exc}")
                bridge.set_state("idle")
            finally:
                command_queue.task_done()

    worker = threading.Thread(target=_command_worker, name="UltronCommandWorker", daemon=True)
    worker.start()
    cloud_worker = threading.Thread(target=_cloud_worker, name="UltronCloudWorker", daemon=True)
    cloud_worker.start()

    listener = VoiceListener(
        on_command=_process_voice_command,
        on_level=bridge.set_level,
        on_state=bridge.set_state,
        on_wake=lambda: bridge.set_reply_text("Listening... speak your command."),
        has_pending_confirm=gate.has_pending,
        is_speaking=lambda: speaker.is_speaking,
        recent_speech=lambda: speaker.recent_speech_text,
        on_ready=lambda: bridge.set_reply_text(
            "Hands-free voice online. Speak naturally."
            if bridge.alwaysListen
            else f"Wake word online. Say '{bridge.wakeWord.replace('_', ' ')}' + a command—no mic click needed."
        ),
        wake_word=bridge.wakeWord,
        always_listen=bridge.alwaysListen,
        whisper_model=str(settings.get("whisper_model", "tiny.en")),
        input_device=str(settings.get("input_device", "")),
    )
    _register_audio_device_reload_callback(
        lambda mic, spk: (listener.set_input_device(mic), speaker.set_output_device(spk))
    )
    mic_ok = has_microphone()
    bridge.set_mic_available(mic_ok)
    bridge.set_command_handler(_process_command)
    bridge.set_api_key_handler(brain.refresh_client)
    bridge.set_model_handler(brain.set_model)
    bridge.set_voice_config_handler(
        lambda wake, voice: (listener.set_wake_word(wake), speaker.set_voice(voice))
    )
    bridge.set_listen_handler(listener.trigger_listen if mic_ok else None)
    bridge.set_always_listen_handler(listener.set_always_listen)
    bridge.set_speech_stop_handler(speaker.stop)

    if not brain.is_configured:
        bridge.set_reply_text(
            "Welcome to Ultron. Click ⚙ to enter your GEMINI_API_KEY, or type below."
        )
    elif not mic_ok:
        bridge.set_reply_text(
            "No microphone detected — text command bar active. Type below to talk to Ultron."
        )

    boot_notice = record_startup_boot_result(updated_from=updated_from)
    if boot_notice:
        logger.info("%s", boot_notice)
        bridge.add_log(boot_notice)
        bridge.set_status_async(boot_notice)

    def _on_ready() -> None:
        if mic_ok:
            listener.start()
        # Warm the CPU TTS model in the background after the HUD is visible.
        warm_timer = threading.Timer(2.0, speaker.warm_up)
        warm_timer.daemon = True
        warm_timer.start()
        if auto_close_ms is None:
            def _resume_on_boot() -> None:
                try:
                    for item in brain.process_pending_tasks():
                        if item.get("reply"):
                            bridge.set_reply_text(str(item["reply"]))
                            bridge.add_log(f"Resumed pending task: {str(item['reply'])[:80]}")
                    from core.task_runs import TaskRunStore

                    ts = TaskRunStore(memory=memory)
                    for run in ts.list_active(limit=3):
                        if run.get("status") in {"interrupted", "paused", "awaiting_approval"}:
                            bridge.add_log(
                                f"Resumable task: {run['run_id']} ({run['status']}) - {run['goal'][:60]}"
                            )
                except Exception:
                    logger.debug("Desktop pending task resumption failed safely.", exc_info=True)

            threading.Timer(1.5, _resume_on_boot).start()
            start_background_update_check(
                on_status=bridge.set_status_async,
                on_log=bridge.add_log,
                is_busy=lambda: (
                    not cloud_queue.empty()
                    or not command_queue.empty()
                    or gate.has_pending()
                    or speaker.is_speaking
                ),
                quit_callback=bridge.request_quit_async,
                delay_seconds=3.0,
            )

    def _on_cleanup() -> None:
        worker_stop.set()
        for q in (command_queue, cloud_queue):
            try:
                q.put_nowait(None)
            except queue.Full:
                pass
        listener.stop()
        speaker.stop()
        memory.close()

    return launch_hud(
        bridge,
        demo_mode=False,
        on_ready=_on_ready,
        on_cleanup=_on_cleanup,
        auto_close_ms=auto_close_ms,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Ultron Desktop AI Voice Assistant")
    parser.add_argument(
        "--text",
        action="store_true",
        help="Run in terminal CLI mode without audio or GUI",
    )
    parser.add_argument(
        "--ui-demo",
        action="store_true",
        help="Launch QML Orb & SettingsDrawer in animated demo mode",
    )
    parser.add_argument(
        "--self-check",
        action="store_true",
        help="Validate bundled tool imports without loading audio, UI, or the model",
    )
    parser.add_argument(
        "--once",
        type=str,
        default=None,
        help="Run a single query/slash-command in --text mode and exit",
    )
    parser.add_argument(
        "--demo-ms",
        type=int,
        default=None,
        help="Auto-close GUI after N milliseconds (useful for smoke tests)",
    )
    parser.add_argument(
        "--updated-from",
        type=str,
        default="",
        help="Internal flag passed by the auto-updater after restarting into a new version",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_user_env()
    _setup_logging()
    prefer_editable_source_checkout()
    args = parse_args(argv)

    if args.self_check:
        from core.brain import discover_tools

        return 0 if discover_tools("tools") else 1
    if args.text:
        return run_text_mode(once_query=args.once)
    if args.ui_demo:
        return run_ui_demo_mode(auto_close_ms=args.demo_ms)
    return run_desktop_mode(auto_close_ms=args.demo_ms, updated_from=args.updated_from)


if __name__ == "__main__":
    sys.exit(main())
