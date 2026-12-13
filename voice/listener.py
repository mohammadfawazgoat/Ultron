"""CPU microphone capture, adaptive VAD, wake-word detection, and faster-whisper STT."""

from __future__ import annotations

import collections
import logging
from difflib import SequenceMatcher
import queue
import re
import threading
import time
from typing import Callable

import numpy as np
import sounddevice as sd

from core.paths import get_models_dir
from core.phrases import is_actionable_utterance, is_stop_speech, normalize_text

logger = logging.getLogger("ultron.voice.listener")

SAMPLE_RATE = 16000
FRAME_SAMPLES = 1280  # 80 ms frames (aligned with openwakeword 80ms chunks)

ULTRON_PHONETIC_ALIASES = (
    "hey ultron",
    "hi ultron",
    "ok ultron",
    "okay ultron",
    "ultron",
    "altron",
    "oltron",
    "eltron",
    "oldtron",
    "ultran",
    "ultro",
    "hey ultra",
    "hey altron",
    "hey oltron",
    "hey eltron",
)


def has_microphone() -> bool:
    """Return True if at least one audio input device is available."""
    try:
        devices = sd.query_devices()
        for dev in devices:
            if int(dev.get("max_input_channels", 0)) > 0:
                return True
    except Exception as exc:
        logger.warning("Audio input device check failed: %s", exc)
    return False


def compute_rms(frame: np.ndarray) -> float:
    """Compute normalized RMS amplitude (0.0 to 1.0) for an int16 or float32 frame."""
    if frame.size == 0:
        return 0.0
    arr = frame.astype(np.float32)
    if np.issubdtype(frame.dtype, np.integer):
        arr /= 32768.0
    rms = float(np.sqrt(np.mean(arr * arr)))
    return max(0.0, min(1.0, rms * 5.0))


def _raw_rms(frame: np.ndarray) -> float:
    if frame.size == 0:
        return 0.0
    arr = frame.astype(np.float32)
    if np.issubdtype(frame.dtype, np.integer):
        arr /= 32768.0
    return float(np.sqrt(np.mean(arr * arr)))


def _play_wake_chime() -> None:
    """Play a brief, lightweight two-tone chime when Ultron begins listening."""
    try:
        sr = 16000
        t1 = np.linspace(0, 0.06, int(sr * 0.06), endpoint=False)
        t2 = np.linspace(0, 0.08, int(sr * 0.08), endpoint=False)
        tone = np.concatenate(
            [
                np.sin(2 * np.pi * 587.33 * t1) * 0.12 * np.linspace(1.0, 0.3, t1.size),
                np.sin(2 * np.pi * 880.00 * t2) * 0.14 * np.linspace(1.0, 0.0, t2.size),
            ]
        ).astype(np.float32)
        sd.play(tone, sr, blocking=False)
    except Exception:
        pass


class VoiceListener:
    """Background CPU voice pipeline: sounddevice -> adaptive VAD + wake word -> faster-whisper (int8)."""

    def __init__(
        self,
        on_command: Callable[[str], None],
        on_level: Callable[[float], None] | None = None,
        on_state: Callable[[str], None] | None = None,
        on_wake: Callable[[], None] | None = None,
        has_pending_confirm: Callable[[], bool] | None = None,
        is_speaking: Callable[[], bool] | None = None,
        recent_speech: Callable[[], tuple[str, ...]] | None = None,
        on_ready: Callable[[], None] | None = None,
        wake_word: str = "hey_ultron",
        always_listen: bool = True,
        whisper_model: str = "tiny.en",
        vad_threshold: float = 0.009,
        input_device: str = "",
    ) -> None:
        self.on_command = on_command
        self.on_level = on_level
        self.on_state = on_state
        self.on_wake = on_wake
        self.has_pending_confirm = has_pending_confirm
        self.is_speaking = is_speaking
        self.recent_speech = recent_speech
        self.on_ready = on_ready
        self.wake_word = wake_word
        self.always_listen = always_listen
        self.whisper_model_name = whisper_model
        self.vad_threshold = vad_threshold
        self.input_device = input_device.strip()
        self._device_index = self._resolve_input_device(self.input_device)
        try:
            input_info = sd.query_devices(self._device_index if self._device_index is not None else None, kind="input")
            self._input_channels = min(2, max(1, int(input_info.get("max_input_channels", 1))))
        except Exception:
            self._input_channels = 1

        self._stop_event = threading.Event()
        self._restart_stream_event = threading.Event()
        self._paused_event = threading.Event()
        self._manual_listen_event = threading.Event()
        self._thread: threading.Thread | None = None
        # Keep only a short live buffer so slow STT never makes commands feel stale.
        self._audio_queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=64)
        self._last_dispatch_text = ""
        self._last_dispatch_norm = ""
        self._last_dispatch_at = 0.0
        self._last_speaking_ended_at = 0.0

        self._oww_model = None
        self._whisper = None
        self._use_oww = False

    def _resolve_input_device(self, device_name: str) -> int | None:
        cleaned = device_name.strip().lower()
        if not cleaned or cleaned in {"default", "system default"}:
            return None
        try:
            for idx, dev in enumerate(sd.query_devices()):
                if int(dev.get("max_input_channels", 0)) > 0 and cleaned in str(dev.get("name", "")).lower():
                    return idx
        except Exception:
            pass
        return None

    def set_input_device(self, device_name: str) -> None:
        """Select a new microphone by name and trigger live stream reopen."""
        self.input_device = device_name.strip()
        self._device_index = self._resolve_input_device(self.input_device)
        self._restart_stream_event.set()

    def set_wake_word(self, wake_word: str) -> None:
        """Update the active wake keyword."""
        self.wake_word = wake_word.strip() or "hey_ultron"

    def set_always_listen(self, enabled: bool) -> None:
        """Enable or disable wake-word-free direct listening."""
        self.always_listen = bool(enabled)

    def trigger_listen(self) -> None:
        """Immediately enter active command-capture listening mode (push-to-talk button)."""
        self._paused_event.clear()
        self._manual_listen_event.set()

    def pause(self) -> None:
        """Temporarily pause listening (e.g. while Ultron is speaking to avoid echo)."""
        self._paused_event.set()

    def resume(self) -> None:
        """Resume listening after speaking completes."""
        while not self._audio_queue.empty():
            try:
                self._audio_queue.get_nowait()
            except queue.Empty:
                break
        self._paused_event.clear()

    def start(self) -> bool:
        """Start background microphone listener thread. Returns False if no mic is available."""
        if not has_microphone():
            logger.warning("No microphone detected; voice listener disabled (text input active).")
            return False

        if self._thread is not None and self._thread.is_alive():
            return True

        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="UltronListener", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        """Stop microphone capture and wait briefly for thread shutdown."""
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _init_models(self) -> None:
        # 1. Try openwakeword ONNX models only if locally present (avoid failing every launch)
        try:
            from openwakeword.model import Model as OWWModel  # type: ignore

            model_dir = get_models_dir() / "openwakeword"
            onnx_files = list(model_dir.glob("*.onnx")) if model_dir.is_dir() else []
            if onnx_files:
                self._oww_model = OWWModel(
                    wakeword_models=[str(p) for p in onnx_files],
                    inference_framework="onnx",
                )
                self._use_oww = True
                logger.info("Loaded openwakeword ONNX models: %s", [p.name for p in onnx_files])
            else:
                self._use_oww = False
        except Exception as exc:
            logger.warning("openwakeword init skipped: %s", exc)
            self._use_oww = False

        # 2. Initialize faster-whisper strictly on CPU int8
        try:
            from faster_whisper import WhisperModel

            cache_dir = get_models_dir() / "whisper"
            cache_dir.mkdir(parents=True, exist_ok=True)
            local_only = any(cache_dir.glob("models--*"))
            try:
                self._whisper = WhisperModel(
                    self.whisper_model_name,
                    device="cpu",
                    compute_type="int8",
                    download_root=str(cache_dir),
                    local_files_only=local_only,
                    cpu_threads=4,
                )
            except Exception:
                self._whisper = WhisperModel(
                    self.whisper_model_name,
                    device="cpu",
                    compute_type="int8",
                    download_root=str(cache_dir),
                    cpu_threads=4,
                )
            logger.info("Loaded faster-whisper '%s' (CPU, int8).", self.whisper_model_name)
        except Exception as exc:
            logger.error("Failed to initialize faster-whisper on CPU: %s", exc)
            self._whisper = None

    def _emit_level(self, lvl: float) -> None:
        if self.is_speaking is not None and self.is_speaking():
            return
        if self.on_level is not None:
            self.on_level(lvl)

    def _emit_state(self, state: str) -> None:
        if self.is_speaking is not None and self.is_speaking():
            return
        if self.on_state is not None:
            self.on_state(state)

    def _dispatch(self, text: str) -> None:
        """Send a transcript to the command handler, dropping noise, echoes, and duplicates."""
        cleaned = text.strip()
        if not cleaned:
            return
        if not is_actionable_utterance(cleaned) and not is_stop_speech(cleaned):
            return

        now = time.monotonic()
        norm = normalize_text(cleaned)
        # Suppress short spurious Whisper ghost/tail phrases immediately after TTS finishes.
        if (
            self._last_speaking_ended_at
            and (now - self._last_speaking_ended_at) < 0.5
            and len(norm.split()) <= 3
            and not is_stop_speech(cleaned)
        ):
            logger.debug("Ignored short post-TTS tail noise: %r", cleaned)
            return

        if now - self._last_dispatch_at < 4.0 and self._last_dispatch_norm:
            if cleaned == self._last_dispatch_text or norm == self._last_dispatch_norm:
                return
            if SequenceMatcher(None, norm, self._last_dispatch_norm).ratio() >= 0.86:
                logger.debug("Ignored near-duplicate voice command %r (prev %r)", cleaned, self._last_dispatch_text)
                return

        self._last_dispatch_text = cleaned
        self._last_dispatch_norm = norm
        self._last_dispatch_at = now
        self.on_command(cleaned)

    def is_tts_echo(self, text: str) -> bool:
        """Detect transcript text that closely matches Ultron's recent TTS output."""
        if self.recent_speech is None:
            return False
        transcript = normalize_text(text)
        transcript_words = transcript.split()
        if len(transcript_words) < 3 or len(transcript) < 12:
            return False

        try:
            spoken_chunks = self.recent_speech()
        except Exception:
            return False

        for chunk in spoken_chunks:
            spoken = normalize_text(chunk)
            if transcript in spoken:
                return True
            spoken_words = spoken.split()
            for size in {max(2, len(transcript_words) - 1), len(transcript_words), len(transcript_words) + 1}:
                for start in range(max(0, len(spoken_words) - size + 1)):
                    candidate = " ".join(spoken_words[start : start + size])
                    if SequenceMatcher(None, transcript, candidate).ratio() >= 0.78:
                        return True
        return False

    def _transcribe(self, pcm_int16: np.ndarray) -> str:
        started_at = time.perf_counter()
        if self._whisper is None or pcm_int16.size == 0:
            return ""
        audio_f32 = pcm_int16.astype(np.float32) / 32768.0
        peak = float(np.max(np.abs(audio_f32)))
        if peak < 0.006:
            return ""
        # Normalize quiet speech gently without over-amplifying room hiss.
        if peak < 0.14:
            audio_f32 = np.clip(audio_f32 * min(4.5, 0.14 / peak), -1.0, 1.0)
        try:
            segments, _ = self._whisper.transcribe(
                audio_f32,
                language="en",
                beam_size=1,
                best_of=1,
                temperature=0.0,
                vad_filter=False,
                no_speech_threshold=0.72,
                condition_on_previous_text=False,
                initial_prompt=(
                    "Ultron. Open Bluetooth settings, Wi-Fi settings, Display, Sound, "
                    "Ultron mute, Unmute, Time and Language, Foreground, Minimize, Maximize, Chrome, "
                    "Antigravity, Current window, File Explorer, WhatsApp, Search bar, Search on YouTube, Volume."
                ),
            )
            text = " ".join(seg.text.strip() for seg in segments).strip()
            cleaned_lower = text.lower().strip(" .!?,")
            ghost_phrases = {"", "thanks for watching", "um", "uh", "hmm", "mm"}
            if cleaned_lower in ghost_phrases and peak < 0.035:
                return ""
            if not cleaned_lower:
                return ""
            rep_words = [w.strip(".,!?") for w in cleaned_lower.split() if w.strip(".,!?")]
            if len(rep_words) >= 6 and len(set(rep_words)) <= 2:
                logger.debug("Ignored Whisper repetition hallucination (%d words).", len(rep_words))
                return ""
            logger.info("STT decoded %d chars in %.2fs", len(text), time.perf_counter() - started_at)
            return text
        except Exception as exc:
            logger.warning("Whisper transcription error: %s", exc)
            return ""

    def _matches_wake_phrase(self, text: str) -> tuple[bool, str]:
        lowered = re.sub(r"[^\w\s]", " ", text.lower())
        lowered = re.sub(r"\s+", " ", lowered).strip()
        normalized_wake = self.wake_word.replace("_", " ").lower().strip()

        candidates = list(ULTRON_PHONETIC_ALIASES)
        if normalized_wake and normalized_wake not in candidates:
            candidates.insert(0, normalized_wake)

        for alias in sorted(set(candidates), key=len, reverse=True):
            match = re.search(rf"\b{re.escape(alias)}\b", lowered)
            if not match:
                continue
            # Only trigger at the start of an utterance (optionally after a
            # filler word). This prevents ambient sentences that merely mention
            # "Ultron" from spending an API request.
            prefix = lowered[: match.start()].strip()
            if prefix and prefix not in {"ok", "okay", "hey", "hi", "yo", "um", "uh"}:
                continue
            # Strip up to end of matched wake phrase in original text
            words_after = lowered[match.end() :].strip()
            if not words_after:
                return True, ""
            # Preserve original casing/punctuation where possible
            orig_match = re.search(re.escape(alias.split()[-1]), text, flags=re.IGNORECASE)
            if orig_match:
                remainder = text[orig_match.end() :].lstrip(" ,.:;!?-")
                return True, remainder or words_after
            return True, words_after
        return False, text

    def _audio_callback(
        self,
        indata: np.ndarray,
        frames: int,
        time_info: object,
        status: sd.CallbackFlags,
    ) -> None:
        if self._paused_event.is_set() or self._stop_event.is_set():
            return
        if indata.ndim == 2 and indata.shape[1] > 1:
            # Some stereo mic drivers put the clean mic signal on channel 2.
            # Pick the stronger input channel instead of blindly using channel 1.
            channel_levels = np.sqrt(np.mean(indata.astype(np.float32) ** 2, axis=0))
            frame = indata[:, int(np.argmax(channel_levels))].copy()
        else:
            frame = indata.reshape(-1).copy()
        try:
            self._audio_queue.put_nowait(frame)
        except queue.Full:
            # Discard the oldest buffered audio, not the live frame. This prevents
            # multi-second recognition lag if inference briefly falls behind.
            try:
                self._audio_queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._audio_queue.put_nowait(frame)
            except queue.Full:
                pass

    def _run_loop(self) -> None:
        self._init_models()
        capturing_command = False
        captured_during_speech = False
        speech_frames: list[np.ndarray] = []
        pre_roll: collections.deque[np.ndarray] = collections.deque(maxlen=4)
        silence_count = 0
        capture_idle_frames = 0
        ambient_samples: list[float] = []
        dynamic_threshold = self.vad_threshold
        was_speaking_prev = False

        max_capture_silence = 5   # ~0.40s pause ends active command
        max_passive_silence = 4   # ~0.32s pause ends passive phrase
        min_speech_frames = 3     # ~0.24s minimum speech

        while not self._stop_event.is_set():
            self._restart_stream_event.clear()
            try:
                self._device_index = self._resolve_input_device(self.input_device)
                input_info = sd.query_devices(self._device_index if self._device_index is not None else None, kind="input")
                self._input_channels = min(2, max(1, int(input_info.get("max_input_channels", 1))))
                logger.info(
                    "Using microphone '%s' (%d channel(s)); recognition runs at %d Hz.",
                    input_info.get("name", "default"),
                    self._input_channels,
                    SAMPLE_RATE,
                )
                with sd.InputStream(
                    device=self._device_index,
                    samplerate=SAMPLE_RATE,
                    channels=self._input_channels,
                    dtype="int16",
                    blocksize=FRAME_SAMPLES,
                    callback=self._audio_callback,
                ):
                    if self.on_ready is not None:
                        self.on_ready()
                    self._emit_state("idle")
                    while not self._stop_event.is_set() and not self._restart_stream_event.is_set():
                        if self._manual_listen_event.is_set():
                            self._manual_listen_event.clear()
                            capturing_command = True
                            captured_during_speech = bool(self.is_speaking and self.is_speaking())
                            speech_frames.clear()
                            silence_count = 0
                            capture_idle_frames = 0
                            self._emit_state("listening")
                            _play_wake_chime()
                            if self.on_wake is not None:
                                self.on_wake()

                        try:
                            frame = self._audio_queue.get(timeout=0.15)
                        except queue.Empty:
                            continue

                        if self._paused_event.is_set():
                            continue

                        raw = _raw_rms(frame)
                        # Calibrate only on quiet frames; never learn a user's opening
                        # word as the background noise floor and then clip it out.
                        if len(ambient_samples) < 8 and raw < self.vad_threshold:
                            ambient_samples.append(raw)
                            if len(ambient_samples) == 8:
                                noise_floor = float(np.median(ambient_samples))
                                dynamic_threshold = max(0.006, min(0.025, max(self.vad_threshold, noise_floor * 2.4)))
                                logger.info("Calibrated mic VAD threshold=%.4f (noise_floor=%.4f)", dynamic_threshold, noise_floor)

                        rms = compute_rms(frame)
                        speaking_now = bool(self.is_speaking and self.is_speaking())
                        if was_speaking_prev and not speaking_now:
                            self._last_speaking_ended_at = time.monotonic()
                        was_speaking_prev = speaking_now
                        # Require stronger voice energy to barge-in while Ultron is speaking so soft
                        # speaker feedback does not spam Whisper CPU every second.
                        eff_thresh = max(0.026, dynamic_threshold * 2.2) if speaking_now else dynamic_threshold
                        is_voiced = raw > eff_thresh

                        if capturing_command:
                            self._emit_level(rms)
                            if not speech_frames:
                                if is_voiced:
                                    speech_frames.extend(pre_roll)
                                    speech_frames.append(frame)
                                    silence_count = 0
                                else:
                                    pre_roll.append(frame)
                                    capture_idle_frames += 1
                                    # Cancel listening after ~7 seconds if user stays silent
                                    if capture_idle_frames >= 88:
                                        capturing_command = False
                                        capture_idle_frames = 0
                                        self._emit_level(0.0)
                                        self._emit_state("idle")
                                continue

                            speech_frames.append(frame)
                            if is_voiced:
                                silence_count = 0
                            else:
                                silence_count += 1

                            if silence_count >= max_capture_silence or len(speech_frames) >= 160:
                                pcm = np.concatenate(speech_frames)
                                was_barge_in = captured_during_speech
                                captured_during_speech = False
                                speech_frames.clear()
                                pre_roll.clear()
                                silence_count = 0
                                capture_idle_frames = 0
                                capturing_command = False
                                self._emit_level(0.0)
                                if len(pcm) >= FRAME_SAMPLES * min_speech_frames:
                                    transcript = self._transcribe(pcm)
                                    logger.info("Heard (active): %r", transcript)
                                    if transcript:
                                        if was_barge_in and not is_stop_speech(transcript) and self.is_tts_echo(transcript):
                                            logger.debug("Ignored TTS echo during barge-in capture.")
                                            self._emit_state("idle")
                                        else:
                                            self._dispatch(transcript)
                                    else:
                                        self._emit_state("idle")
                                else:
                                    self._emit_state("idle")
                            continue

                        # Passive stage
                        if self._use_oww and self._oww_model is not None:
                            preds = self._oww_model.predict(frame)
                            if any(score >= 0.5 for score in preds.values()):
                                self._oww_model.reset()
                                capturing_command = True
                                captured_during_speech = bool(self.is_speaking and self.is_speaking())
                                speech_frames.clear()
                                silence_count = 0
                                capture_idle_frames = 0
                                self._emit_state("listening")
                                _play_wake_chime()
                                if self.on_wake is not None:
                                    self.on_wake()
                                continue

                        # Energy-VAD utterance segmentation -> direct / confirmation / wake phrase
                        if not speech_frames:
                            if is_voiced:
                                captured_during_speech = bool(self.is_speaking and self.is_speaking())
                                speech_frames.extend(pre_roll)
                                speech_frames.append(frame)
                                silence_count = 0
                                if self.always_listen:
                                    self._emit_state("listening")
                                self._emit_level(rms * 0.65)
                            else:
                                pre_roll.append(frame)
                        else:
                            speech_frames.append(frame)
                            self._emit_level(rms * 0.65)
                            if is_voiced:
                                silence_count = 0
                            else:
                                silence_count += 1

                            if silence_count >= max_passive_silence or len(speech_frames) >= 140:
                                pcm = np.concatenate(speech_frames)
                                was_barge_in = captured_during_speech
                                captured_during_speech = False
                                speech_frames.clear()
                                pre_roll.clear()
                                silence_count = 0
                                self._emit_level(0.0)
                                if len(pcm) >= FRAME_SAMPLES * min_speech_frames:
                                    text = self._transcribe(pcm)
                                    if not text:
                                        if self.always_listen:
                                            self._emit_state("idle")
                                        continue

                                    pending_confirm = (
                                        self.has_pending_confirm()
                                        if self.has_pending_confirm is not None
                                        else False
                                    )
                                    speaking = (
                                        self.is_speaking()
                                        if self.is_speaking is not None
                                        else False
                                    )
                                    # Permit barge-in while Ultron speaks. Compare against
                                    # recent TTS chunks first so speaker echo is not treated
                                    # as a new user command.
                                    if speaking or was_barge_in:
                                        if is_stop_speech(text):
                                            logger.info("Heard (barge stop): %r", text)
                                            self._dispatch(text)
                                        elif self.is_tts_echo(text):
                                            logger.debug("Ignored transcript matching recent TTS.")
                                            self._emit_state("idle")
                                        else:
                                            logger.info("Heard (barge-in): %r", text)
                                            self._dispatch(text)
                                        continue

                                    if self.always_listen or pending_confirm:
                                        logger.info("Heard (direct): %r", text)
                                        self._dispatch(text)
                                        continue

                                    matched, cmd = self._matches_wake_phrase(text)
                                    logger.info("Heard (wake=%s): %r -> cmd=%r", matched, text, cmd)
                                    if matched:
                                        if cmd:
                                            self._dispatch(cmd)
                                        else:
                                            capturing_command = True
                                            capture_idle_frames = 0
                                            self._emit_state("listening")
                                            _play_wake_chime()
                                            if self.on_wake is not None:
                                                self.on_wake()
                                elif self.always_listen:
                                    self._emit_state("idle")
                if self._restart_stream_event.is_set() and not self._stop_event.is_set():
                    continue
                break
            except Exception as exc:
                if self._device_index is not None:
                    logger.warning("Mic device %r failed (%s); falling back to system default.", self.input_device, exc)
                    self.input_device = ""
                    self._device_index = None
                    continue
                logger.exception("VoiceListener audio stream failed: %s", exc)
                self._emit_level(0.0)
                self._emit_state("idle")
                break
