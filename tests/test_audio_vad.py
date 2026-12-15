"""Unit tests for audio VAD trimming, short-tap rejection, and FLAC encoding."""

from __future__ import annotations

import io

import numpy as np
import soundfile as sf

from src import audio


def _make_speech_like_signal(duration_s: float, sample_rate: int = 16000) -> np.ndarray:
    """Generate a voiced-like multi-harmonic signal that triggers both WebRTC VAD and RMS."""
    t = np.linspace(0.0, duration_s, int(sample_rate * duration_s), endpoint=False)
    sig = (
        0.45 * np.sin(2 * np.pi * 220 * t)
        + 0.30 * np.sin(2 * np.pi * 440 * t)
        + 0.15 * np.sin(2 * np.pi * 880 * t)
    )
    return (sig * 16000).astype(np.int16)


def test_short_accidental_tap_is_discarded() -> None:
    short = _make_speech_like_signal(0.15)  # 150 ms < 300 ms
    assert audio.process_recording(short, min_duration_ms=300) is None


def test_pure_silence_is_discarded() -> None:
    silence = np.zeros(16000, dtype=np.int16)  # 1.0 s of silence
    assert audio.process_recording(silence, min_duration_ms=300) is None


def test_silence_trimming_and_valid_flac_output(monkeypatch) -> None:
    # Test both WebRTC VAD (if installed) and deterministic NumPy RMS fallback
    lead = np.zeros(16000, dtype=np.int16)
    speech = _make_speech_like_signal(0.75)
    tail = np.zeros(16000, dtype=np.int16)
    combined = np.concatenate([lead, speech, tail])

    monkeypatch.setattr(audio, "webrtcvad", None)
    clip = audio.process_recording(combined, min_duration_ms=300)

    assert clip is not None
    assert clip.vad_backend == "numpy_rms"
    assert clip.flac_bytes[:4] == b"fLaC"
    assert clip.duration_seconds < clip.raw_seconds

    decoded, sr = sf.read(io.BytesIO(clip.flac_bytes), dtype="int16")
    assert sr == 16000
    assert len(decoded) > 0
    assert len(decoded) < len(combined)


def test_webrtcvad_backend_when_available() -> None:
    if audio.webrtcvad is None:
        return
    lead = np.zeros(16000, dtype=np.int16)
    speech = _make_speech_like_signal(0.75)
    tail = np.zeros(16000, dtype=np.int16)
    combined = np.concatenate([lead, speech, tail])

    clip = audio.process_recording(combined, min_duration_ms=300)
    assert clip is not None
    assert clip.vad_backend == "webrtcvad"
    assert clip.flac_bytes[:4] == b"fLaC"
