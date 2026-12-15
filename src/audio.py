"""C-accelerated audio capture, WebRTC/NumPy VAD trimming, and in-memory FLAC encoding."""

from __future__ import annotations

import io
import math
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np
import sounddevice as sd
import soundfile as sf

try:
    import webrtcvad  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - fallback when webrtcvad-wheels is absent
    webrtcvad = None


SAMPLE_RATE = 16000
CHANNELS = 1
FRAME_MS = 30
FRAME_SAMPLES = (SAMPLE_RATE * FRAME_MS) // 1000  # 480 samples @ 16 kHz


@dataclass(frozen=True)
class AudioClip:
    """Processed dictation audio ready for Groq STT upload."""

    flac_bytes: bytes
    duration_seconds: float
    speech_seconds: float
    raw_seconds: float
    vad_backend: str


def list_input_devices() -> list[dict[str, Any]]:
    """Return available audio input devices from PortAudio."""
    devices = sd.query_devices()
    result: list[dict[str, Any]] = []
    for idx, dev in enumerate(devices):
        if int(dev.get("max_input_channels", 0)) > 0:
            result.append(
                {
                    "index": idx,
                    "name": str(dev["name"]),
                    "default_samplerate": float(dev.get("default_samplerate", SAMPLE_RATE)),
                }
            )
    return result


def compute_rms(samples: np.ndarray) -> float:
    """Compute normalized RMS amplitude in [0.0, 1.0] for int16 audio."""
    if samples.size == 0:
        return 0.0
    arr = samples.astype(np.float32, copy=False) / 32768.0
    rms = float(np.sqrt(np.mean(arr * arr)))
    return min(1.0, max(0.0, rms))


def _speech_mask_webrtcvad(
    samples: np.ndarray,
    sample_rate: int,
    aggressiveness: int,
) -> list[bool]:
    vad = webrtcvad.Vad(max(0, min(3, aggressiveness)))
    frame_len = (sample_rate * FRAME_MS) // 1000
    mask: list[bool] = []
    for start in range(0, len(samples), frame_len):
        chunk = samples[start : start + frame_len]
        if len(chunk) < frame_len:
            chunk = np.pad(chunk, (0, frame_len - len(chunk)), mode="constant")
        mask.append(bool(vad.is_speech(chunk.tobytes(), sample_rate)))
    return mask


def _speech_mask_rms(
    samples: np.ndarray,
    sample_rate: int,
    rms_threshold: float,
) -> list[bool]:
    frame_len = (sample_rate * FRAME_MS) // 1000
    num_frames = math.ceil(len(samples) / frame_len)
    if num_frames == 0:
        return []
    padded_len = num_frames * frame_len
    if len(samples) < padded_len:
        padded = np.pad(samples, (0, padded_len - len(samples)), mode="constant")
    else:
        padded = samples
    frames = padded.reshape(num_frames, frame_len).astype(np.float32) / 32768.0
    rms_per_frame = np.sqrt(np.mean(frames * frames, axis=1))
    return [bool(val >= rms_threshold) for val in rms_per_frame]


def trim_silence(
    samples: np.ndarray,
    *,
    sample_rate: int = SAMPLE_RATE,
    aggressiveness: int = 2,
    pad_frames: int = 5,
    rms_threshold: float = 0.008,
) -> tuple[np.ndarray, int, str]:
    """Trim leading and trailing silence using WebRTC VAD or NumPy RMS fallback.

    Returns (trimmed_int16_samples, speech_frame_count, backend_name).
    """
    if samples.size == 0:
        return samples, 0, "none"

    pcm = np.asarray(samples, dtype=np.int16).reshape(-1)
    frame_len = (sample_rate * FRAME_MS) // 1000

    if webrtcvad is not None:
        mask = _speech_mask_webrtcvad(pcm, sample_rate, aggressiveness)
        backend = "webrtcvad"
    else:
        mask = _speech_mask_rms(pcm, sample_rate, rms_threshold)
        backend = "numpy_rms"

    speech_indices = [i for i, active in enumerate(mask) if active]
    if not speech_indices:
        return np.empty(0, dtype=np.int16), 0, backend

    first_idx = max(0, speech_indices[0] - pad_frames)
    last_idx = min(len(mask) - 1, speech_indices[-1] + pad_frames)

    start_sample = first_idx * frame_len
    end_sample = min(len(pcm), (last_idx + 1) * frame_len)
    return pcm[start_sample:end_sample], len(speech_indices), backend


def encode_flac(samples: np.ndarray, *, sample_rate: int = SAMPLE_RATE) -> bytes:
    """Encode 1-D int16 PCM samples into an in-memory FLAC byte buffer."""
    buf = io.BytesIO()
    pcm = np.asarray(samples, dtype=np.int16).reshape(-1)
    sf.write(buf, pcm, sample_rate, format="FLAC", subtype="PCM_16")
    return buf.getvalue()


def process_recording(
    samples: np.ndarray,
    *,
    sample_rate: int = SAMPLE_RATE,
    min_duration_ms: int = 300,
    aggressiveness: int = 2,
    rms_threshold: float = 0.008,
) -> AudioClip | None:
    """Validate duration, trim silence via VAD, and encode to FLAC.

    Returns None if the recording is shorter than min_duration_ms or has no speech.
    """
    pcm = np.asarray(samples, dtype=np.int16).reshape(-1)
    raw_seconds = len(pcm) / float(sample_rate)
    if raw_seconds * 1000.0 < min_duration_ms:
        return None

    trimmed, speech_frames, backend = trim_silence(
        pcm,
        sample_rate=sample_rate,
        aggressiveness=aggressiveness,
        rms_threshold=rms_threshold,
    )
    if speech_frames == 0 or trimmed.size == 0:
        return None

    speech_seconds = (speech_frames * FRAME_MS) / 1000.0
    if speech_seconds * 1000.0 < min_duration_ms:
        return None

    if compute_rms(trimmed) < 0.003:
        return None

    flac_bytes = encode_flac(trimmed, sample_rate=sample_rate)
    duration_seconds = len(trimmed) / float(sample_rate)
    return AudioClip(
        flac_bytes=flac_bytes,
        duration_seconds=duration_seconds,
        speech_seconds=speech_seconds,
        raw_seconds=raw_seconds,
        vad_backend=backend,
    )


class AudioRecorder:
    """Low-latency PortAudio 16 kHz mono recorder backed by a pre-allocated NumPy buffer."""

    def __init__(
        self,
        *,
        sample_rate: int = SAMPLE_RATE,
        device: int | str | None = None,
        max_seconds: int = 180,
        min_duration_ms: int = 300,
        vad_aggressiveness: int = 2,
        on_rms: Callable[[float], None] | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.device = device
        self.max_seconds = max_seconds
        self.max_samples = sample_rate * max_seconds
        self.min_duration_ms = min_duration_ms
        self.vad_aggressiveness = vad_aggressiveness
        self.on_rms = on_rms

        self._stream_rate = sample_rate
        self._buffer = np.zeros(self.max_samples, dtype=np.int16)
        self._write_pos = 0
        self._lock = threading.Lock()
        self._stream: sd.InputStream | None = None
        self._recording = False

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._recording

    def _audio_callback(
        self,
        indata: np.ndarray,
        frames: int,
        _time_info: Any,
        _status: Any,
    ) -> None:
        if not self._recording:
            return
        mono = indata[:, 0] if indata.ndim > 1 else indata
        remaining = len(self._buffer) - self._write_pos
        if remaining > 0:
            to_copy = min(frames, remaining)
            self._buffer[self._write_pos : self._write_pos + to_copy] = mono[:to_copy]
            self._write_pos += to_copy

        if self.on_rms is not None:
            self.on_rms(compute_rms(mono))

    def start(self) -> None:
        """Open and start the PortAudio input stream, falling back to device rate if 16k fails."""
        with self._lock:
            if self._recording:
                return
            self._write_pos = 0
            self._recording = True
            self._stream_rate = self.sample_rate
            if len(self._buffer) != self.max_samples:
                self._buffer = np.zeros(self.max_samples, dtype=np.int16)
            try:
                self._stream = sd.InputStream(
                    samplerate=self.sample_rate,
                    channels=CHANNELS,
                    dtype="int16",
                    blocksize=FRAME_SAMPLES,
                    device=self.device,
                    callback=self._audio_callback,
                )
                self._stream.start()
            except sd.PortAudioError:
                info = sd.query_devices(self.device, "input")
                fallback_rate = int(info.get("default_samplerate") or 48000)
                self._stream_rate = fallback_rate
                cap = fallback_rate * self.max_seconds
                if len(self._buffer) != cap:
                    self._buffer = np.zeros(cap, dtype=np.int16)
                blk = max(FRAME_SAMPLES, round(fallback_rate * (FRAME_MS / 1000.0)))
                self._stream = sd.InputStream(
                    samplerate=fallback_rate,
                    channels=CHANNELS,
                    dtype="int16",
                    blocksize=blk,
                    device=self.device,
                    callback=self._audio_callback,
                )
                self._stream.start()

    def stop(self) -> AudioClip | None:
        """Stop recording, drain stream before reading buffer, trim silence, and return AudioClip."""
        with self._lock:
            if not self._recording:
                return None
            self._recording = False
            stream = self._stream
            self._stream = None
            stream_rate = self._stream_rate

        if stream is not None:
            try:
                stream.stop()
            finally:
                stream.close()

        captured = self._buffer[: self._write_pos].copy()
        if stream_rate != self.sample_rate and len(captured) > 0:
            x_old = np.linspace(0.0, 1.0, len(captured), endpoint=False)
            new_len = max(1, round(len(captured) * (self.sample_rate / float(stream_rate))))
            x_new = np.linspace(0.0, 1.0, new_len, endpoint=False)
            captured = np.interp(x_new, x_old, captured.astype(np.float32)).astype(np.int16)

        return process_recording(
            captured,
            sample_rate=self.sample_rate,
            min_duration_ms=self.min_duration_ms,
            aggressiveness=self.vad_aggressiveness,
        )
