"""100% local/offline STT (faster-whisper) & optional GGUF formatting engine."""

from __future__ import annotations

import gc
import io
import logging
import shutil
import threading
import time

_log = logging.getLogger("hyperh")
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self

import numpy as np
import soundfile as sf

from src.config import CONFIG_DIR
from src.formatter import (
    apply_dictionary_casing,
    apply_phrase_replacements,
    apply_smart_lists,
    apply_snippets,
    apply_voice_commands,
    build_ai_fill_system_prompt,
    build_formatter_system_prompt,
    build_rewrite_system_prompt,
    build_whisper_prompt,
    clean_llm_output,
    detect_ai_mode,
    detect_app_mode,
    fast_local_format,
    is_whisper_prompt_hallucination,
    parse_mode_switch_command,
    prepare_ai_input,
    should_bypass_llm,
    wrap_rewrite_input,
    wrap_transcript_input,
)
from src.groq_client import DictationResult
from src.timers import ParsedReminder, parse_reminder_command

MODELS_DIR = CONFIG_DIR / "models"
STT_MODELS_DIR = MODELS_DIR / "stt"
LLM_MODELS_DIR = MODELS_DIR / "llm"
MAX_CUSTOM_MODEL_BYTES = 10 * 1024 * 1024 * 1024  # 10 GB safety cap (blocks 70B/100B+ models)

_BLOCKED_IMAGE_PIPELINES = {
    "text-to-image",
    "image-to-image",
    "unconditional-image-generation",
    "image-classification",
    "image-segmentation",
    "object-detection",
    "text-to-video",
    "image-to-video",
}
_IMAGE_NAME_HINTS = ("flux", "stable-diffusion", "sdxl", "sd3", "wan2.", "controlnet", "lora")


@dataclass(frozen=True)
class OfflineModelSpec:
    id: str
    label: str
    disk_mb: int
    ram_hint: str
    note: str
    hf_repo: str = ""
    filename: str = ""


OFFLINE_STT_MODELS: dict[str, OfflineModelSpec] = {
    "base.en": OfflineModelSpec(
        id="base.en",
        label="base.en (Fast CPU)",
        disk_mb=145,
        ram_hint="~400 MB RAM",
        note="Fastest on any CPU; best for clean English.",
    ),
    "small.en": OfflineModelSpec(
        id="small.en",
        label="small.en (Balanced)",
        disk_mb=480,
        ram_hint="~1.0 GB RAM",
        note="Strong everyday accuracy on CPU.",
    ),
    "large-v3-turbo": OfflineModelSpec(
        id="large-v3-turbo",
        label="large-v3-turbo (Best)",
        disk_mb=1600,
        ram_hint="~3.0 GB VRAM",
        note="Near-cloud accuracy; NVIDIA GPU recommended.",
    ),
}

OFFLINE_LLM_MODELS: dict[str, OfflineModelSpec] = {
    "none": OfflineModelSpec(
        id="none",
        label="Lite Rules Only (0 MB)",
        disk_mb=0,
        ram_hint="0 MB extra",
        note="Instant local rules (Voice Commands, Timers, Dictionary) with zero LLM load.",
    ),
    "qwen2.5-1.5b-q4": OfflineModelSpec(
        id="qwen2.5-1.5b-q4",
        label="Qwen 2.5 1.5B (GGUF — 1.1 GB)",
        disk_mb=1120,
        ram_hint="~2.0 GB RAM",
        note="Fast local AI cleanup, backtracking & Selection Rewrite.",
        hf_repo="Qwen/Qwen2.5-1.5B-Instruct-GGUF",
        filename="qwen2.5-1.5b-instruct-q4_k_m.gguf",
    ),
    "gemma-3-1b-q4": OfflineModelSpec(
        id="gemma-3-1b-q4",
        label="Gemma 3 1B (GGUF — 0.8 GB)",
        disk_mb=810,
        ram_hint="~1.5 GB RAM",
        note="Ultra-light Google Gemma 3 model for quick CPU formatting.",
        hf_repo="bartowski/google_gemma-3-1b-it-GGUF",
        filename="google_gemma-3-1b-it-Q4_K_M.gguf",
    ),
    "gemma-3-4b-q4": OfflineModelSpec(
        id="gemma-3-4b-q4",
        label="Gemma 3 4B (GGUF — 2.5 GB)",
        disk_mb=2490,
        ram_hint="~3.8 GB RAM/VRAM",
        note="High-accuracy Gemma 3 model (GPU recommended).",
        hf_repo="bartowski/google_gemma-3-4b-it-GGUF",
        filename="google_gemma-3-4b-it-Q4_K_M.gguf",
    ),
    "llama-3.2-3b-q4": OfflineModelSpec(
        id="llama-3.2-3b-q4",
        label="Llama 3.2 3B (GGUF — 2.0 GB)",
        disk_mb=2020,
        ram_hint="~3.2 GB RAM/VRAM",
        note="Strong instruction following for formatting & Selection Rewrite.",
        hf_repo="bartowski/Llama-3.2-3B-Instruct-GGUF",
        filename="Llama-3.2-3B-Instruct-Q4_K_M.gguf",
    ),
    "qwen2.5-3b-q4": OfflineModelSpec(
        id="qwen2.5-3b-q4",
        label="Qwen 2.5 3B (GGUF — 2.1 GB)",
        disk_mb=2100,
        ram_hint="~3.4 GB RAM/VRAM",
        note="Balanced 3B local formatter with strong grammar & punctuation.",
        hf_repo="Qwen/Qwen2.5-3B-Instruct-GGUF",
        filename="qwen2.5-3b-instruct-q4_k_m.gguf",
    ),
    "llama-3.1-8b-q4": OfflineModelSpec(
        id="llama-3.1-8b-q4",
        label="Llama 3.1 8B (GGUF — 4.9 GB)",
        disk_mb=4920,
        ram_hint="~6.5 GB RAM/VRAM",
        note="Desktop-class 8B local formatter (GPU / 16GB+ RAM recommended).",
        hf_repo="bartowski/Meta-Llama-3.1-8B-Instruct-GGUF",
        filename="Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf",
    ),
}


class OfflineEngineError(RuntimeError):
    """Raised when an offline model or backend is missing or fails."""


def is_faster_whisper_installed() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


def is_llama_cpp_installed() -> bool:
    try:
        import llama_cpp  # noqa: F401
        return True
    except ImportError:
        return False


def parse_hf_stt_ref(raw: str) -> str:
    """Normalize a Hugging Face STT URL or repo/model name (e.g. 'Systran/faster-whisper-medium')."""
    text = (raw or "").strip().rstrip("/")
    if not text:
        raise OfflineEngineError("Enter a Hugging Face STT model repo or URL.")
    for prefix in ("https://huggingface.co/", "http://huggingface.co/"):
        if text.lower().startswith(prefix):
            text = text[len(prefix) :]
            break
    for suffix in ("/tree/main", "/tree/master"):
        if text.lower().endswith(suffix):
            text = text[: -len(suffix)]
    parts = [p for p in text.split("/") if p]
    if len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    return parts[0]


def parse_hf_gguf_ref(raw: str) -> tuple[str, str]:
    """Parse a Hugging Face GGUF URL or '<owner>/<repo>/<file>.gguf' into (repo_id, filename)."""
    text = (raw or "").strip()
    if not text:
        raise OfflineEngineError("Enter a Hugging Face .gguf link.")
    for prefix in ("https://huggingface.co/", "http://huggingface.co/"):
        if text.lower().startswith(prefix):
            text = text[len(prefix) :]
            break
    text = text.split("?", 1)[0].split("#", 1)[0].strip("/")

    if ":" in text and "/" in text.split(":", 1)[0]:
        repo_part, fname = text.split(":", 1)
        if not fname.lower().endswith(".gguf"):
            raise OfflineEngineError("Custom LLM file must end with .gguf")
        return repo_part.strip("/"), fname.strip("/")

    parts = [p for p in text.split("/") if p]
    # Handle /owner/repo/blob/main/.../file.gguf or /owner/repo/resolve/main/.../file.gguf
    if len(parts) >= 5 and parts[2] in ("blob", "resolve"):
        repo_id = f"{parts[0]}/{parts[1]}"
        filename = "/".join(parts[4:])
    elif len(parts) >= 3:
        repo_id = f"{parts[0]}/{parts[1]}"
        filename = "/".join(parts[2:])
    else:
        raise OfflineEngineError(
            "Use a Hugging Face .gguf URL (e.g. https://huggingface.co/owner/repo/blob/main/model.gguf)"
        )
    if not filename.lower().endswith(".gguf"):
        raise OfflineEngineError("Custom LLM link must point to a .gguf file.")
    return repo_id, filename


def stt_model_dir(model_id: str) -> Path:
    safe_name = model_id.replace("/", "__")
    return STT_MODELS_DIR / safe_name


def llm_model_path(model_id: str) -> Path | None:
    if model_id == "none":
        return None
    spec = OFFLINE_LLM_MODELS.get(model_id)
    if spec is not None and spec.filename:
        return LLM_MODELS_DIR / spec.filename
    # Custom GGUF stored by filename or repo/filename
    if model_id.lower().endswith(".gguf"):
        fname = Path(model_id).name
        direct = LLM_MODELS_DIR / fname
        if direct.exists():
            return direct
        # Match custom HF 'repo/subfolder/file.gguf' snapshots downloaded with local_dir
        if "/" in model_id:
            _repo, subpath = model_id.split("/", 1)
            nested_sub = LLM_MODELS_DIR / subpath
            if nested_sub.exists():
                return nested_sub
        nested = LLM_MODELS_DIR / model_id
        if nested.exists():
            return nested
        if LLM_MODELS_DIR.exists():
            for match in LLM_MODELS_DIR.rglob(fname):
                return match
        return direct
    return None


def is_stt_model_downloaded(model_id: str) -> bool:
    d = stt_model_dir(model_id)
    return (d / "model.bin").exists()


def is_llm_model_downloaded(model_id: str) -> bool:
    if model_id == "none":
        return True
    p = llm_model_path(model_id)
    return p is not None and p.exists()


def _check_disk_space(required_bytes: int) -> None:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    free_bytes = shutil.disk_usage(MODELS_DIR).free
    buffer_bytes = 512 * 1024 * 1024
    if required_bytes > 0 and free_bytes < required_bytes + buffer_bytes:
        req_gb = required_bytes / (1024**3)
        free_gb = free_bytes / (1024**3)
        raise OfflineEngineError(
            f"Not enough disk space ({free_gb:.1f} GB free, need {req_gb:.1f} GB)."
        )


def validate_custom_stt_repo(repo_id: str) -> int:
    """Verify a custom HF STT repo is CTranslate2 faster-whisper and within size/disk limits."""
    try:
        from huggingface_hub import HfApi  # type: ignore[import-not-found]
    except ImportError as exc:
        raise OfflineEngineError("huggingface_hub is required to validate models.") from exc

    try:
        info = HfApi().model_info(repo_id, files_metadata=True)
    except Exception as exc:
        raise OfflineEngineError(f"Could not inspect Hugging Face repo '{repo_id}': {exc}") from exc

    pipeline = (getattr(info, "pipeline_tag", None) or "").lower()
    if pipeline in _BLOCKED_IMAGE_PIPELINES or pipeline == "text-generation":
        raise OfflineEngineError(
            f"Blocked: '{repo_id}' is a '{pipeline}' model, not an audio STT model."
        )

    siblings = getattr(info, "siblings", None) or []
    filenames = {getattr(s, "rfilename", "") for s in siblings}
    if "model.bin" not in filenames:
        raise OfflineEngineError(
            f"Blocked: '{repo_id}' is not a CTranslate2 faster-whisper repo (missing model.bin)."
        )

    total_bytes = sum(int(getattr(s, "size", 0) or 0) for s in siblings)
    if total_bytes > MAX_CUSTOM_MODEL_BYTES:
        gb = total_bytes / (1024**3)
        raise OfflineEngineError(
            f"Blocked: '{repo_id}' is {gb:.1f} GB (exceeds 10 GB safety limit)."
        )
    _check_disk_space(total_bytes)
    return total_bytes


def validate_custom_gguf_file(repo_id: str, filename: str) -> int:
    """Verify a custom HF GGUF file is a text LLM (not image/100B+) within size/disk limits."""
    lower_combo = f"{repo_id}/{filename}".lower()
    if any(hint in lower_combo for hint in _IMAGE_NAME_HINTS):
        raise OfflineEngineError(
            f"Blocked: '{filename}' appears to be an image/video model, not a text LLM."
        )

    try:
        from huggingface_hub import HfApi  # type: ignore[import-not-found]
    except ImportError as exc:
        raise OfflineEngineError("huggingface_hub is required to validate models.") from exc

    try:
        info = HfApi().model_info(repo_id, files_metadata=True)
    except Exception as exc:
        raise OfflineEngineError(f"Could not inspect Hugging Face repo '{repo_id}': {exc}") from exc

    pipeline = (getattr(info, "pipeline_tag", None) or "").lower()
    if pipeline in _BLOCKED_IMAGE_PIPELINES:
        raise OfflineEngineError(
            f"Blocked: '{repo_id}' is a '{pipeline}' model, not a text LLM."
        )

    siblings = getattr(info, "siblings", None) or []
    match = next((s for s in siblings if getattr(s, "rfilename", "") == filename), None)
    if match is None:
        raise OfflineEngineError(f"File '{filename}' not found in '{repo_id}'.")

    file_bytes = int(getattr(match, "size", 0) or 0)
    if file_bytes <= 0:
        raise OfflineEngineError(
            f"Blocked: could not verify size of '{filename}' on Hugging Face."
        )
    if file_bytes > MAX_CUSTOM_MODEL_BYTES:
        gb = file_bytes / (1024**3)
        raise OfflineEngineError(
            f"Blocked: '{filename}' is {gb:.1f} GB (exceeds 10 GB safety limit)."
        )
    _check_disk_space(file_bytes)
    return file_bytes


def _make_tqdm_class(on_progress: Callable[[int, float, float], None] | None):
    """Build a lightweight tqdm-compatible class that reports (pct, done_mb, total_mb)."""
    if on_progress is None:
        return None

    class _ProgressTqdm:
        _lock = threading.Lock()

        def __init__(self, iterable: Any = None, *args: Any, **kwargs: Any) -> None:
            self._iterable = iterable
            self.total = int(kwargs.get("total") or 0)
            self.n = int(kwargs.get("initial") or 0)
            self._last_pct = -1

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: object) -> None:
            self.close()

        def __iter__(self):
            if self._iterable is None:
                return iter(())
            for item in self._iterable:
                yield item
                self.update(1)

        def update(self, n: int = 1) -> None:
            self.n += int(n)
            if self.total > 0:
                pct = min(100, int((self.n * 100) / self.total))
                if pct != self._last_pct:
                    self._last_pct = pct
                    on_progress(pct, self.n / (1024 * 1024), self.total / (1024 * 1024))

        def reset(self, total: int | None = None) -> None:
            if total is not None:
                self.total = int(total)
            self.n = 0
            self._last_pct = -1

        def refresh(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def clear(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def display(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def set_description(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def set_postfix(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def set_postfix_str(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        @classmethod
        def write(cls, *_args: Any, **_kwargs: Any) -> None:
            pass

        def close(self) -> None:
            pass

        @classmethod
        def get_lock(cls) -> threading.Lock:
            return cls._lock

        @classmethod
        def set_lock(cls, lock: threading.Lock) -> None:
            cls._lock = lock

    return _ProgressTqdm


def download_stt_model(
    model_id: str,
    *,
    on_status: Callable[[str], None] | None = None,
    on_progress: Callable[[int, float, float], None] | None = None,
) -> Path:
    """Download a faster-whisper CTranslate2 model (preset or custom HF repo) into ~/.hyperh/models/stt/."""
    is_preset = model_id in OFFLINE_STT_MODELS
    normalized = model_id if is_preset else parse_hf_stt_ref(model_id)
    if not is_preset:
        validate_custom_stt_repo(normalized)

    try:
        from faster_whisper.utils import _MODELS  # type: ignore[import-not-found]
        from huggingface_hub import snapshot_download  # type: ignore[import-not-found]
    except ImportError as exc:
        raise OfflineEngineError(
            "faster-whisper and huggingface_hub are required. Run: pip install faster-whisper"
        ) from exc

    repo_id = _MODELS.get(normalized, normalized) if is_preset else normalized
    target = stt_model_dir(normalized)
    target.mkdir(parents=True, exist_ok=True)
    if on_status:
        on_status(f"Downloading {normalized}...")

    kwargs: dict[str, Any] = {
        "repo_id": repo_id,
        "local_dir": str(target),
        "allow_patterns": ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"],
    }
    tqdm_cls = _make_tqdm_class(on_progress)
    if tqdm_cls is not None:
        kwargs["tqdm_class"] = tqdm_cls
    snapshot_download(**kwargs)
    return target


def download_llm_model(
    model_id: str,
    *,
    on_status: Callable[[str], None] | None = None,
    on_progress: Callable[[int, float, float], None] | None = None,
) -> Path | None:
    """Download a local GGUF model (preset or custom HF link) into ~/.hyperh/models/llm/."""
    if model_id == "none":
        return None
    spec = OFFLINE_LLM_MODELS.get(model_id)
    if spec is not None and spec.hf_repo and spec.filename:
        repo_id, filename, label = spec.hf_repo, spec.filename, spec.label
    else:
        repo_id, filename = parse_hf_gguf_ref(model_id)
        validate_custom_gguf_file(repo_id, filename)
        label = Path(filename).name
    try:
        from huggingface_hub import hf_hub_download  # type: ignore[import-not-found]
    except ImportError as exc:
        raise OfflineEngineError(
            "huggingface_hub is not installed. Run: pip install huggingface_hub"
        ) from exc

    LLM_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    if on_status:
        on_status(f"Downloading {label}...")
    kwargs: dict[str, Any] = {
        "repo_id": repo_id,
        "filename": filename,
        "local_dir": str(LLM_MODELS_DIR),
    }
    tqdm_cls = _make_tqdm_class(on_progress)
    if tqdm_cls is not None:
        kwargs["tqdm_class"] = tqdm_cls
    downloaded = hf_hub_download(**kwargs)
    return Path(downloaded)


def delete_stt_model(model_id: str) -> None:
    d = stt_model_dir(model_id)
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)


def delete_llm_model(model_id: str) -> None:
    if model_id == "none":
        return
    p = llm_model_path(model_id)
    if p is not None and p.exists():
        p.unlink()


def format_offline_lite(
    raw_text: str,
    *,
    custom_dictionary: list[str] | None = None,
) -> str:
    """Zero-LLM local cleanup: trim whitespace, capitalize sentence start, apply dictionary."""
    text = " ".join((raw_text or "").strip().split())
    if not text:
        return ""
    if text[0].islower():
        text = text[0].upper() + text[1:]
    return apply_dictionary_casing(text, custom_dictionary)


class OfflineEngine:
    """Lazy-loaded local Whisper + optional GGUF formatter."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._stt_model: Any = None
        self._stt_id: str = ""
        self._llm_model: Any = None
        self._llm_id: str = ""

    def unload(self) -> None:
        """Release loaded models from RAM/VRAM when switching back to Cloud mode."""
        with self._infer_lock:
            with self._lock:
                self._stt_model = None
                self._stt_id = ""
                self._llm_model = None
                self._llm_id = ""
            gc.collect()

    def is_loaded(self, *, stt_model: str, llm_model: str = "none") -> bool:
        """Return True when the requested offline STT (and optional LLM) are loaded in memory."""
        with self._lock:
            stt_ok = self._stt_model is not None and self._stt_id == stt_model
            llm_ok = llm_model == "none" or (
                self._llm_model is not None and self._llm_id == llm_model
            )
            return stt_ok and llm_ok

    def preload(
        self,
        *,
        stt_model: str,
        llm_model: str = "none",
        on_status: Callable[[str], None] | None = None,
    ) -> tuple[bool, bool]:
        """Load selected offline STT and optional GGUF LLM into RAM/VRAM ahead of dictation."""
        if not stt_model or stt_model.startswith("("):
            raise OfflineEngineError("Select a downloaded Offline STT model first.")
        if on_status:
            on_status(f"Loading STT ({stt_model})...")
        self._get_stt(stt_model)

        llm_loaded = False
        if llm_model and llm_model != "none":
            path = llm_model_path(llm_model)
            if path is None or not path.exists():
                raise OfflineEngineError(f"Offline LLM '{llm_model}' is not downloaded.")
            try:
                import llama_cpp  # type: ignore[import-not-found]  # noqa: F401
            except ImportError as exc:
                raise OfflineEngineError(
                    "llama-cpp-python is not installed for local GGUF models."
                ) from exc
            if on_status:
                on_status(f"Loading LLM ({llm_model})...")
            self._get_llm(llm_model)
            llm_loaded = self._llm_model is not None and self._llm_id == llm_model
        return True, llm_loaded

    def _get_stt(self, model_id: str) -> Any:
        with self._lock:
            if self._stt_model is not None and self._stt_id == model_id:
                return self._stt_model
            if not is_stt_model_downloaded(model_id):
                raise OfflineEngineError(
                    f"Offline model '{model_id}' not downloaded. Download it in Settings."
                )
            try:
                from faster_whisper import (
                    WhisperModel,  # type: ignore[import-not-found]
                )
            except ImportError as exc:
                raise OfflineEngineError(
                    "faster-whisper is not installed. Run: pip install faster-whisper"
                ) from exc

            model_path = stt_model_dir(model_id)
            try:
                # Prefer CUDA float16 when available, fall back cleanly to CPU int8
                self._stt_model = WhisperModel(
                    str(model_path), device="auto", compute_type="default"
                )
            except (OSError, RuntimeError, ValueError):
                self._stt_model = WhisperModel(
                    str(model_path), device="cpu", compute_type="int8"
                )
            self._stt_id = model_id
            return self._stt_model

    def _get_llm(self, model_id: str) -> Any | None:
        if model_id == "none":
            return None
        with self._lock:
            if self._llm_model is not None and self._llm_id == model_id:
                return self._llm_model
            path = llm_model_path(model_id)
            if path is None or not path.exists():
                return None
            try:
                from llama_cpp import Llama  # type: ignore[import-not-found]
            except ImportError:
                _log.warning(
                    "llama-cpp-python is not installed; skipping offline LLM '%s' and using rules fallback",
                    model_id,
                )
                return None
            try:
                self._llm_model = Llama(
                    model_path=str(path),
                    n_ctx=2048,
                    n_gpu_layers=-1,
                    verbose=False,
                )
            except (OSError, RuntimeError, ValueError) as exc:
                _log.warning(
                    "GPU offload failed for local LLM '%s' (%s); retrying CPU-only",
                    model_id,
                    exc,
                )
                self._llm_model = Llama(
                    model_path=str(path),
                    n_ctx=2048,
                    n_gpu_layers=0,
                    verbose=False,
                )
            self._llm_id = model_id
            return self._llm_model

    def transcribe_flac(
        self,
        flac_bytes: bytes,
        *,
        model_id: str = "base.en",
        language: str = "en",
        prompt: str = "",
    ) -> tuple[str, int]:
        """Decode in-memory FLAC and run local faster-whisper transcription."""
        audio_f32, sr = sf.read(io.BytesIO(flac_bytes), dtype="float32")
        if audio_f32.ndim > 1:
            audio_f32 = audio_f32[:, 0]
        if sr != 16000 and len(audio_f32) > 0:
            # Linear resample safety if non-16k audio is ever passed
            x_old = np.linspace(0.0, 1.0, len(audio_f32), endpoint=False)
            new_len = int(len(audio_f32) * (16000.0 / sr))
            x_new = np.linspace(0.0, 1.0, new_len, endpoint=False)
            audio_f32 = np.interp(x_new, x_old, audio_f32).astype(np.float32)

        whisper = self._get_stt(model_id)
        t0 = time.perf_counter()
        lang_arg = language if (language and not model_id.endswith(".en")) else None
        with self._infer_lock:
            segments, _info = whisper.transcribe(
                audio_f32,
                language=lang_arg,
                initial_prompt=prompt or None,
                vad_filter=False,
            )
            text = " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()
        latency_ms = int((time.perf_counter() - t0) * 1000)
        return text, latency_ms

    def _run_local_llm(
        self,
        llm_id: str,
        system_prompt: str,
        user_content: str,
        *,
        temperature: float = 0.0,
    ) -> tuple[str | None, int]:
        llm = self._get_llm(llm_id)
        if llm is None:
            return None, 0
        t0 = time.perf_counter()
        try:
            with self._infer_lock:
                resp = llm.create_chat_completion(
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_content},
                    ],
                    temperature=temperature,
                    max_tokens=512,
                )
            latency_ms = int((time.perf_counter() - t0) * 1000)
            content = str(resp["choices"][0]["message"]["content"])
            return content, latency_ms
        except (OSError, RuntimeError, ValueError, KeyError, IndexError) as exc:
            _log.warning("Local LLM inference failed (%s); degrading cleanly", exc)
            return None, 0

    def dictate(
        self,
        flac_bytes: bytes,
        *,
        exe_name: str = "",
        window_title: str = "",
        custom_dictionary: list[str] | None = None,
        snippets: dict[str, str] | None = None,
        stt_model: str = "base.en",
        llm_model: str = "none",
        language: str = "en",
        mode_override: str = "auto",
        auto_app_mode: bool = True,
        voice_commands_enabled: bool = True,
        ai_commands_enabled: bool = True,
        smart_llm_bypass: bool = False,
        custom_prompt: str = "",
    ) -> DictationResult:
        """Run full offline dictation pipeline."""
        app_mode = detect_app_mode(
            exe_name,
            window_title,
            mode_override=mode_override,
            auto_app_mode=auto_app_mode,
        )
        whisper_prompt = build_whisper_prompt(
            custom_dictionary,
            exe_name=exe_name,
            window_title=window_title,
        )
        raw_text, stt_ms = self.transcribe_flac(
            flac_bytes,
            model_id=stt_model,
            language=language,
            prompt=whisper_prompt,
        )
        if not raw_text or is_whisper_prompt_hallucination(raw_text, custom_dictionary):
            return DictationResult(
                raw_text="",
                formatted_text="",
                app_mode=app_mode,
                stt_latency_ms=stt_ms,
                llm_latency_ms=0,
                prompt_tokens=0,
                completion_tokens=0,
            )

        normalized_raw = apply_phrase_replacements(raw_text, custom_dictionary)
        mode_cmd = parse_mode_switch_command(normalized_raw)
        if mode_cmd is not None:
            return DictationResult(
                raw_text=raw_text,
                formatted_text="",
                app_mode=mode_cmd,
                stt_latency_ms=stt_ms,
                llm_latency_ms=0,
                prompt_tokens=0,
                completion_tokens=0,
                switched_app_mode=mode_cmd,
            )

        stt_reminder = parse_reminder_command(normalized_raw)
        if stt_reminder is not None and not stt_reminder.remaining_text:
            return DictationResult(
                raw_text=raw_text,
                formatted_text="",
                app_mode=app_mode,
                stt_latency_ms=stt_ms,
                llm_latency_ms=0,
                prompt_tokens=0,
                completion_tokens=0,
                reminder=stt_reminder,
            )

        text_for_fmt = stt_reminder.remaining_text if stt_reminder is not None else normalized_raw
        llm_ms = 0
        used_fallback = False
        ai_mode = detect_ai_mode(text_for_fmt) if ai_commands_enabled else None

        if ai_mode is None and smart_llm_bypass and should_bypass_llm(text_for_fmt, mode=app_mode):
            final_text = fast_local_format(
                text_for_fmt, mode=app_mode, custom_dictionary=custom_dictionary
            )
        else:
            if ai_mode is not None:
                sys_prompt = build_ai_fill_system_prompt(
                    ai_mode,
                    app_mode=app_mode,
                    custom_dictionary=custom_dictionary,
                )
                user_content = prepare_ai_input(text_for_fmt, ai_mode)
                temp = 0.2 if ai_mode in ("full_prompt", "prompt_improver") else 0.0
            else:
                sys_prompt = build_formatter_system_prompt(
                    mode=app_mode,
                    custom_dictionary=custom_dictionary,
                    custom_prompt=custom_prompt,
                )
                user_content = wrap_transcript_input(text_for_fmt)
                temp = 0.0

            llm_out, llm_ms = self._run_local_llm(
                llm_model,
                sys_prompt,
                user_content,
                temperature=temp,
            )
            if llm_out is not None:
                final_text = apply_dictionary_casing(
                    clean_llm_output(llm_out, text_for_fmt),
                    custom_dictionary,
                )
            else:
                final_text = format_offline_lite(text_for_fmt, custom_dictionary=custom_dictionary)
                used_fallback = llm_model != "none"

        trailing_key: str | None = None
        reminder: ParsedReminder | None = stt_reminder
        if ai_mode is None:
            if reminder is None:
                trailing_rem = parse_reminder_command(final_text)
                if trailing_rem is not None:
                    reminder = trailing_rem
                    final_text = trailing_rem.remaining_text

            if voice_commands_enabled and final_text:
                vc = apply_voice_commands(final_text)
                final_text = vc.text
                trailing_key = vc.trailing_key

        if final_text:
            final_text = apply_smart_lists(final_text)
            final_text = apply_snippets(final_text, snippets)

        if reminder is not None and final_text:
            reminder = ParsedReminder(
                delay_seconds=reminder.delay_seconds,
                fire_at_iso=reminder.fire_at_iso,
                reminder_message=final_text,
                remaining_text=final_text,
                label=reminder.label,
            )

        return DictationResult(
            raw_text=raw_text,
            formatted_text=final_text,
            app_mode=f"offline:{app_mode}",
            stt_latency_ms=stt_ms,
            llm_latency_ms=llm_ms,
            prompt_tokens=0,
            completion_tokens=0,
            used_formatter_fallback=used_fallback,
            trailing_key=trailing_key,
            reminder=reminder,
        )

    def rewrite_selection(
        self,
        flac_bytes: bytes,
        selected_text: str,
        *,
        exe_name: str = "",
        window_title: str = "",
        custom_dictionary: list[str] | None = None,
        snippets: dict[str, str] | None = None,
        stt_model: str = "base.en",
        llm_model: str = "none",
        language: str = "en",
        mode_override: str = "auto",
        auto_app_mode: bool = True,
    ) -> DictationResult:
        """Offline Selection Rewrite (requires local GGUF LLM)."""
        app_mode = detect_app_mode(
            exe_name,
            window_title,
            mode_override=mode_override,
            auto_app_mode=auto_app_mode,
        )
        instruction, stt_ms = self.transcribe_flac(
            flac_bytes,
            model_id=stt_model,
            language=language,
        )
        if not instruction:
            return DictationResult(
                raw_text="",
                formatted_text="",
                app_mode=app_mode,
                stt_latency_ms=stt_ms,
                llm_latency_ms=0,
                prompt_tokens=0,
                completion_tokens=0,
            )
        if llm_model == "none" or llm_model_path(llm_model) is None:
            raise OfflineEngineError(
                "Selection Rewrite offline requires downloading a local GGUF LLM in Settings."
            )
        if len(selected_text) > 4500:
            raise OfflineEngineError(
                "Selected text too long for local model (max ~4500 chars)."
            )
        llm_out, llm_ms = self._run_local_llm(
            llm_model,
            build_rewrite_system_prompt(app_mode=app_mode, custom_dictionary=custom_dictionary),
            wrap_rewrite_input(instruction, selected_text, max_chars=4500),
            temperature=0.2,
        )
        if llm_out is None:
            raise OfflineEngineError("Local LLM failed on this selection (try shorter text).")
        rewritten = apply_dictionary_casing(
            clean_llm_output(llm_out, selected_text),
            custom_dictionary,
        )
        return DictationResult(
            raw_text=instruction,
            formatted_text=rewritten,
            app_mode=f"offline:rewrite:{app_mode}",
            stt_latency_ms=stt_ms,
            llm_latency_ms=llm_ms,
            prompt_tokens=0,
            completion_tokens=0,
        )
