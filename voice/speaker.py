"""CPU TTS synthesis (kokoro-onnx primary, piper-tts & pyttsx3 fallbacks) with live RMS streaming."""

from __future__ import annotations

import logging
import os
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import re
import sys
import tempfile
import threading
from pathlib import Path
from typing import Callable

import numpy as np
import sounddevice as sd
import soundfile as sf

from core.paths import get_models_dir

logger = logging.getLogger("ultron.voice.speaker")

STREAM_CHUNK_MS = 28
MAX_SPEECH_CHARS = 220
MAX_CHUNK_CHARS = 150

_CODE_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`]*)`")
_MARKDOWN_LINK_RE = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_MARKDOWN_CHARS_RE = re.compile(r"[*_#>~]+")
_BULLET_RE = re.compile(r"^\s*[-•]\s*", re.MULTILINE)


def prepare_speech_text(text: str, max_chars: int = MAX_SPEECH_CHARS) -> str:
    """Strip markdown and cap length so spoken replies never monologue forever."""
    cleaned = _CODE_BLOCK_RE.sub(" (code block omitted) ", text)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _MARKDOWN_LINK_RE.sub(r"\1", cleaned)
    cleaned = _MARKDOWN_CHARS_RE.sub("", cleaned)
    cleaned = _BULLET_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) <= max_chars:
        return cleaned

    cut = cleaned[:max_chars]
    boundary = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "), cut.rfind("; "))
    if boundary > max_chars // 2:
        cut = cut[: boundary + 1]
    return cut.rstrip(" ,;:-") + " ..."


def split_speech_chunks(text: str, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    """Split prepared text into sentence-sized chunks for low-latency playback."""
    sentences = re.split(r"(?<=[.!?;])\s+", text)
    chunks: list[str] = []
    buffer = ""
    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        if not buffer:
            buffer = sentence
        elif len(buffer) + 1 + len(sentence) <= max_chars:
            buffer = f"{buffer} {sentence}"
        else:
            chunks.append(buffer)
            buffer = sentence

        while len(buffer) > max_chars:
            split_at = buffer.rfind(", ", 0, max_chars)
            if split_at < max_chars // 3:
                split_at = buffer.rfind(" ", 0, max_chars)
            if split_at < max_chars // 3:
                split_at = max_chars
            chunks.append(buffer[:split_at].strip())
            buffer = buffer[split_at:].strip(" ,;:-")

    if buffer:
        chunks.append(buffer)
    return chunks


class VoiceSpeaker:
    """CPU-only speech synthesizer streaming chunks to sounddevice while reporting live RMS."""

    def __init__(
        self,
        voice: str = "bm_george",
        on_level: Callable[[float], None] | None = None,
        on_state: Callable[[str], None] | None = None,
        output_device: str = "",
    ) -> None:
        self.voice = voice
        self.on_level = on_level
        self.on_state = on_state
        self.output_device = output_device.strip()
        self._lock = threading.Lock()
        self._load_lock = threading.Lock()
        self._speech_text_lock = threading.Lock()
        self._recent_speech_text: deque[str] = deque(maxlen=4)
        self._stop_flag = threading.Event()
        self._speaking = threading.Event()
        self._gen_lock = threading.Lock()
        self._speech_gen = 0

        self._kokoro = None
        self._piper = None
        self._kokoro_model_path: Path | None = None
        self._kokoro_voices_path: Path | None = None
        self._piper_model_path: Path | None = None
        self._backend_name = "none"
        self._init_backend()

    def set_voice(self, voice: str) -> None:
        """Update preferred TTS voice identifier."""
        self.voice = voice.strip() or "af_heart"

    def set_output_device(self, device_name: str) -> None:
        """Update target audio output (speaker) device by name."""
        self.output_device = device_name.strip()

    def _resolve_output_device(self) -> int | None:
        cleaned = self.output_device.strip().lower()
        if not cleaned or cleaned in {"default", "system default"}:
            return None
        try:
            for idx, dev in enumerate(sd.query_devices()):
                if int(dev.get("max_output_channels", 0)) > 0 and cleaned in str(dev.get("name", "")).lower():
                    return idx
        except Exception:
            pass
        return None

    def stop(self) -> None:
        """Interrupt active speech playback immediately."""
        with self._gen_lock:
            self._speech_gen += 1
        self._stop_flag.set()
        # Abort the active sounddevice stream right away instead of waiting for
        # the current 40 ms audio chunk to finish.
        try:
            sd.stop()
        except Exception:
            pass

    def speak_async(self, text: str) -> None:
        """Interrupt any current speech and speak asynchronously so callers never block."""
        prepared = prepare_speech_text(text)
        if not prepared:
            return
        with self._gen_lock:
            self._speech_gen += 1
            gen = self._speech_gen
        self._stop_flag.set()
        try:
            sd.stop()
        except Exception:
            pass
        threading.Thread(
            target=self._speak_worker,
            args=(prepared, gen),
            name="UltronTTSSpeak",
            daemon=True,
        ).start()

    def _speak_worker(self, prepared: str, gen: int) -> None:
        with self._lock:
            if gen != self._speech_gen:
                return
            self._play_prepared(prepared, expected_gen=gen)

    def speak(self, text: str) -> None:
        """Synthesize and play speech synchronously while pushing live RMS levels."""
        prepared = prepare_speech_text(text)
        if not prepared:
            return
        with self._gen_lock:
            self._speech_gen += 1
            gen = self._speech_gen
        with self._lock:
            self._play_prepared(prepared, expected_gen=gen)

    def _play_prepared(self, prepared: str, expected_gen: int | None = None) -> None:
        """Internal chunked synthesis + RMS playback loop."""
        self._stop_flag.clear()
        self._speaking.set()
        with self._speech_text_lock:
            self._recent_speech_text.clear()
        if self.on_state is not None:
            self.on_state("speaking")
        try:
            chunks = split_speech_chunks(prepared)
            if not chunks:
                return
            chunks = split_speech_chunks(prepared)
            for chunk in chunks:
                if self._stop_flag.is_set() or (
                    expected_gen is not None and expected_gen != self._speech_gen
                ):
                    break
                with self._speech_text_lock:
                    self._recent_speech_text.append(chunk)
                result = self._synthesize_samples(chunk)
                if (
                    self._stop_flag.is_set()
                    or result is None
                    or (expected_gen is not None and expected_gen != self._speech_gen)
                ):
                    break
                samples, sample_rate = result
                self._stream_with_rms(samples, sample_rate)
        finally:
            self._speaking.clear()
            if self.on_level is not None:
                self.on_level(0.0)
            if self.on_state is not None:
                self.on_state("idle")

    @property
    def is_speaking(self) -> bool:
        """Return True while speech audio is being synthesized or played."""
        return self._speaking.is_set()

    @property
    def recent_speech_text(self) -> tuple[str, ...]:
        """Return current/recent TTS chunks so the listener can reject speaker echo."""
        with self._speech_text_lock:
            return tuple(self._recent_speech_text)

    def _init_backend(self) -> None:
        """Detect available TTS backends without loading large models.

        Model loading is deferred to the first utterance so app startup and the
        Qt event loop are not blocked for seconds.
        """
        models_root = get_models_dir()

        # 1. kokoro-onnx on CPU (prefer lightweight int8 ONNX model for low RAM & fast synthesis)
        kokoro_dir = models_root / "kokoro"
        kokoro_candidates = sorted(kokoro_dir.glob("kokoro-v1.0*.onnx")) if kokoro_dir.is_dir() else []
        kokoro_model = next(
            (path for path in kokoro_candidates if "int8" in path.name),
            kokoro_candidates[0] if kokoro_candidates else None,
        )
        kokoro_voices = kokoro_dir / "voices-v1.0.bin"
        if kokoro_model is not None and kokoro_voices.exists():
            self._kokoro_model_path = kokoro_model
            self._kokoro_voices_path = kokoro_voices
            self._backend_name = "kokoro-onnx"
            logger.info("kokoro-onnx CPU TTS available (model loads on first speech).")
            return

        # 2. piper-tts on CPU if a local voice .onnx exists
        piper_dir = models_root / "piper"
        piper_models = list(piper_dir.glob("*.onnx")) if piper_dir.is_dir() else []
        if piper_models:
            self._piper_model_path = piper_models[0]
            self._backend_name = "piper-tts"
            logger.info("piper-tts CPU backend available (%s).", piper_models[0].name)
            return

        # 3. Always-available OS CPU TTS fallback (SAPI5 on Windows / pyttsx3 cross-platform)
        if sys.platform == "win32":
            try:
                import pythoncom  # noqa: F401
                import win32com.client  # noqa: F401

                self._backend_name = "sapi5"
                logger.info("Using Windows SAPI5 CPU TTS fallback.")
                return
            except Exception as exc:
                logger.warning("SAPI5 fallback check failed: %s", exc)

        try:
            import pyttsx3  # noqa: F401

            self._backend_name = "pyttsx3"
            logger.info("Using pyttsx3 OS CPU TTS fallback.")
        except Exception as exc:
            logger.warning("No TTS backend available: %s", exc)
            self._backend_name = "none"

    def _load_kokoro(self) -> None:
        if self._kokoro is not None or self._kokoro_model_path is None:
            return
        with self._load_lock:
            if self._kokoro is not None or self._kokoro_model_path is None:
                return
            try:
                from kokoro_onnx import Kokoro

                self._kokoro = Kokoro(str(self._kokoro_model_path), str(self._kokoro_voices_path))
                logger.info("Loaded kokoro-onnx CPU TTS model.")
            except Exception as exc:
                logger.warning("kokoro-onnx init failed, falling back: %s", exc)
                self._kokoro_model_path = None

    def _load_piper(self) -> None:
        if self._piper is not None or self._piper_model_path is None:
            return
        with self._load_lock:
            if self._piper is not None or self._piper_model_path is None:
                return
            try:
                from piper.voice import PiperVoice  # type: ignore

                self._piper = PiperVoice.load(str(self._piper_model_path), use_cuda=False)
                logger.info("Loaded piper-tts CPU model.")
            except Exception as exc:
                logger.warning("piper-tts init failed, falling back: %s", exc)
                self._piper_model_path = None

    def _kokoro_lang(self) -> str:
        return "en-gb" if self.voice.startswith("b") else "en-us"

    def warm_up(self) -> None:
        """Load and pre-warm the Kokoro ONNX graph in the background so first speech is snappy."""
        def _warm() -> None:
            self._load_kokoro()
            if self._kokoro is not None:
                try:
                    self._kokoro.create("Ready.", voice=self.voice, speed=1.14, lang=self._kokoro_lang())
                except Exception:
                    pass

        threading.Thread(target=_warm, name="UltronTTSWarmup", daemon=True).start()

    @property
    def backend_name(self) -> str:
        """Return active TTS backend identifier."""
        return self._backend_name

    def _synthesize_samples(self, text: str) -> tuple[np.ndarray, int] | None:
        self._load_kokoro()
        if self._kokoro is not None and self.voice not in {"piper_default", "system_default"}:
            try:
                samples, sample_rate = self._kokoro.create(
                    text, voice=self.voice, speed=1.14, lang=self._kokoro_lang()
                )
                return np.asarray(samples, dtype=np.float32), int(sample_rate)
            except Exception as exc:
                logger.warning("kokoro-onnx synthesis error, falling back: %s", exc)

        self._load_piper()
        if self._piper is not None and self.voice != "system_default":
            try:
                chunks = [chunk.audio_float_array for chunk in self._piper.synthesize(text)]
                if chunks:
                    samples = np.concatenate(chunks).astype(np.float32)
                    return samples, int(self._piper.config.sample_rate)
            except Exception as exc:
                logger.warning("piper-tts synthesis error, falling back: %s", exc)

        return self._synthesize_pyttsx3(text)

    def _synthesize_pyttsx3(self, text: str) -> tuple[np.ndarray, int] | None:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            wav_path = Path(tmp.name)

        try:
            if sys.platform == "win32":
                import pythoncom
                import win32com.client

                pythoncom.CoInitialize()
                try:
                    voice = win32com.client.Dispatch("SAPI.SpVoice")
                    voice.Rate = 1
                    stream = win32com.client.Dispatch("SAPI.SpFileStream")
                    stream.Open(str(wav_path), 3)  # SSFMCreateForWrite = 3
                    voice.AudioOutputStream = stream
                    voice.Speak(text)
                    stream.Close()
                finally:
                    pythoncom.CoUninitialize()
            else:
                import pyttsx3

                engine = pyttsx3.init()
                engine.setProperty("rate", 185)
                engine.save_to_file(text, str(wav_path))
                engine.runAndWait()
                engine.stop()

            if not wav_path.exists() or wav_path.stat().st_size == 0:
                return None
            samples, sample_rate = sf.read(str(wav_path), dtype="float32")
            if samples.ndim > 1:
                samples = np.mean(samples, axis=1)
            return samples.astype(np.float32), int(sample_rate)
        except Exception as exc:
            logger.warning("OS TTS synthesis failed: %s", exc)
            return None
        finally:
            if wav_path.exists():
                try:
                    os.unlink(wav_path)
                except OSError:
                    pass

    def _stream_with_rms(self, samples: np.ndarray, sample_rate: int) -> None:
        if samples.size == 0:
            return
        chunk_size = max(256, int(sample_rate * STREAM_CHUNK_MS / 1000))
        try:
            dev_idx = self._resolve_output_device()
            with sd.OutputStream(device=dev_idx, samplerate=sample_rate, channels=1, dtype="float32") as stream:
                for start in range(0, samples.size, chunk_size):
                    if self._stop_flag.is_set():
                        break
                    chunk = samples[start : start + chunk_size]
                    rms = float(np.sqrt(np.mean(chunk * chunk)))
                    level = max(0.0, min(1.0, rms * 5.2))
                    if self.on_level is not None:
                        self.on_level(level)
                    stream.write(chunk.reshape(-1, 1))
        except Exception as exc:
            logger.warning("Audio output stream failed: %s", exc)
        finally:
            if self.on_level is not None:
                self.on_level(0.0)
