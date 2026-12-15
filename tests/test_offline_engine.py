"""Unit tests for offline engine catalog, lite formatting, and mocked Whisper STT."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from src import offline_engine
from src.audio import encode_flac
from src.offline_engine import (
    OFFLINE_LLM_MODELS,
    OFFLINE_STT_MODELS,
    OfflineEngine,
    OfflineEngineError,
    format_offline_lite,
    is_llm_model_downloaded,
    is_stt_model_downloaded,
    parse_hf_gguf_ref,
    parse_hf_stt_ref,
)


def test_offline_catalog_and_lite_formatter() -> None:
    assert "base.en" in OFFLINE_STT_MODELS
    assert "small.en" in OFFLINE_STT_MODELS
    assert "large-v3-turbo" in OFFLINE_STT_MODELS
    assert "gemma-3-1b-q4" in OFFLINE_LLM_MODELS
    assert "gemma-3-4b-q4" in OFFLINE_LLM_MODELS
    assert "llama-3.2-3b-q4" in OFFLINE_LLM_MODELS
    assert is_llm_model_downloaded("none") is True

    assert (
        parse_hf_stt_ref("https://huggingface.co/Systran/faster-whisper-medium/tree/main")
        == "Systran/faster-whisper-medium"
    )
    assert parse_hf_gguf_ref(
        "https://huggingface.co/bartowski/google_gemma-3-4b-it-GGUF/blob/main/google_gemma-3-4b-it-Q4_K_M.gguf"
    ) == ("bartowski/google_gemma-3-4b-it-GGUF", "google_gemma-3-4b-it-Q4_K_M.gguf")

    out = format_offline_lite(
        "  hello   hyperh from kolkata  ",
        custom_dictionary=["HyperH", "Kolkata"],
    )
    assert out == "Hello HyperH from Kolkata"


def test_offline_engine_missing_model_raises(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(offline_engine, "STT_MODELS_DIR", tmp_path / "stt")
    assert is_stt_model_downloaded("base.en") is False

    eng = OfflineEngine()
    flac = encode_flac(np.zeros(4800, dtype=np.int16))
    try:
        eng.dictate(flac, stt_model="base.en")
        assert False, "Expected OfflineEngineError when model is not downloaded"
    except OfflineEngineError as exc:
        assert "not downloaded" in str(exc).lower()


def test_offline_engine_dictate_with_mocked_whisper(monkeypatch) -> None:
    class _FakeWhisper:
        def transcribe(self, _audio, **_kwargs):
            return [SimpleNamespace(text="hello hyperh, new line, press enter")], None

    eng = OfflineEngine()
    monkeypatch.setattr(eng, "_get_stt", lambda _mid: _FakeWhisper())

    flac = encode_flac(np.zeros(4800, dtype=np.int16))
    res = eng.dictate(
        flac,
        exe_name="Notepad.exe",
        custom_dictionary=["HyperH"],
        stt_model="base.en",
        llm_model="none",
    )
    assert res.app_mode == "offline:default"
    assert res.formatted_text == "Hello HyperH,"
    assert res.trailing_key == "enter"


def test_custom_hf_safety_net_blocks_image_and_oversized_models(monkeypatch) -> None:
    import huggingface_hub

    class _FakeApi:
        def model_info(self, repo_id: str, **_kwargs):
            if "flux" in repo_id.lower():
                return SimpleNamespace(
                    pipeline_tag="text-to-image",
                    siblings=[SimpleNamespace(rfilename="flux1-dev.safetensors", size=1024)],
                )
            if "70b" in repo_id.lower():
                return SimpleNamespace(
                    pipeline_tag="text-generation",
                    siblings=[SimpleNamespace(rfilename="huge-70b.gguf", size=42 * 1024**3)],
                )
            return SimpleNamespace(
                pipeline_tag="automatic-speech-recognition",
                siblings=[SimpleNamespace(rfilename="config.json", size=500)],
            )

    monkeypatch.setattr(huggingface_hub, "HfApi", _FakeApi)

    # Image model blocked for STT
    try:
        offline_engine.validate_custom_stt_repo("black-forest-labs/FLUX.1-dev")
        assert False
    except OfflineEngineError as exc:
        assert "text-to-image" in str(exc)

    # Missing model.bin blocked for STT
    try:
        offline_engine.validate_custom_stt_repo("openai/whisper-small")
        assert False
    except OfflineEngineError as exc:
        assert "model.bin" in str(exc)

    # Image GGUF blocked
    try:
        offline_engine.validate_custom_gguf_file("city96/FLUX.1-dev-gguf", "flux1-dev-Q4_0.gguf")
        assert False
    except OfflineEngineError as exc:
        assert "image" in str(exc).lower()

    # 70B / >10GB GGUF blocked
    try:
        offline_engine.validate_custom_gguf_file("bartowski/Llama-3.3-70B-GGUF", "huge-70b.gguf")
        assert False
    except OfflineEngineError as exc:
        assert "10 gb" in str(exc).lower()


def test_delete_stt_and_llm_models(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(offline_engine, "STT_MODELS_DIR", tmp_path / "stt")
    monkeypatch.setattr(offline_engine, "LLM_MODELS_DIR", tmp_path / "llm")

    stt_dir = tmp_path / "stt" / "base.en"
    stt_dir.mkdir(parents=True)
    (stt_dir / "model.bin").write_bytes(b"123")
    assert is_stt_model_downloaded("base.en") is True
    offline_engine.delete_stt_model("base.en")
    assert is_stt_model_downloaded("base.en") is False

    llm_file = tmp_path / "llm" / "qwen2.5-1.5b-instruct-q4_k_m.gguf"
    llm_file.parent.mkdir(parents=True)
    llm_file.write_bytes(b"456")
    assert is_llm_model_downloaded("qwen2.5-1.5b-q4") is True
    offline_engine.delete_llm_model("qwen2.5-1.5b-q4")
    assert is_llm_model_downloaded("qwen2.5-1.5b-q4") is False


def test_progress_tqdm_methods() -> None:
    events: list[int] = []
    cls = offline_engine._make_tqdm_class(lambda pct, _done, _total: events.append(pct))
    assert cls is not None
    with cls(total=100) as bar:
        bar.refresh()
        bar.set_description("dl")
        bar.set_postfix(a=1)
        bar.set_postfix_str("1MB/s")
        bar.display()
        bar.clear()
        bar.update(50)
        bar.reset(total=200)
        bar.update(100)
    assert events == [50, 50]


def test_offline_engine_preload_and_is_loaded(monkeypatch) -> None:
    eng = offline_engine.OfflineEngine()
    assert eng.is_loaded(stt_model="small.en", llm_model="none") is False

    monkeypatch.setattr(eng, "_get_stt", lambda mid: ("stt", mid))
    monkeypatch.setattr(eng, "_get_llm", lambda mid: ("llm", mid))
    monkeypatch.setattr(offline_engine, "llm_model_path", lambda mid: Path(__file__))

    def _fake_preload():
        eng._stt_model = ("stt", "small.en")
        eng._stt_id = "small.en"
        eng._llm_model = ("llm", "gemma-3-1b-q4")
        eng._llm_id = "gemma-3-1b-q4"

    statuses: list[str] = []
    stt_ok, llm_ok = eng.preload(stt_model="small.en", llm_model="none", on_status=statuses.append)
    assert (stt_ok, llm_ok) == (True, False)
    assert statuses == ["Loading STT (small.en)..."]

    _fake_preload()
    assert eng.is_loaded(stt_model="small.en", llm_model="gemma-3-1b-q4") is True
    assert eng.is_loaded(stt_model="small.en", llm_model="other") is False
    eng.unload()
    assert eng.is_loaded(stt_model="small.en", llm_model="gemma-3-1b-q4") is False


def test_hybrid_engine_mode_and_stt_override(monkeypatch) -> None:
    from src.config import VALID_ENGINE_MODES
    from src.groq_client import FormattingResult, GroqClient, TranscriptionResult

    assert "hybrid" in VALID_ENGINE_MODES
    assert "qwen2.5-3b-q4" in offline_engine.OFFLINE_LLM_MODELS
    assert "llama-3.1-8b-q4" in offline_engine.OFFLINE_LLM_MODELS

    client = GroqClient(api_key="test-key")
    try:
        monkeypatch.setattr(
            client,
            "transcribe",
            lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Cloud STT must be skipped")),
        )
        monkeypatch.setattr(
            client,
            "format_transcript",
            lambda text, **_kw: FormattingResult(
                text="Meet at 4 p.m.", latency_ms=120, prompt_tokens=10, completion_tokens=5
            ),
        )
        res = client.dictate(
            b"unused",
            stt_override=TranscriptionResult(
                text="meet at 3 p.m. sorry actually 4 p.m.", latency_ms=250
            ),
        )
        assert res.stt_latency_ms == 250
        assert res.llm_latency_ms == 120
        assert res.formatted_text == "Meet at 4 p.m."
    finally:
        client.close()


def test_offline_dictate_used_fallback_flag_and_ai_commands(monkeypatch) -> None:
    eng = offline_engine.OfflineEngine()
    monkeypatch.setattr(eng, "transcribe_flac", lambda *_a, **_kw: ("Hey Hyper, say hi.", 120))
    monkeypatch.setattr(eng, "_run_local_llm", lambda *_a, **_kw: ("Hello there!", 90))

    res = eng.dictate(
        b"unused",
        llm_model="gemma-3-1b-q4",
        ai_commands_enabled=True,
    )
    assert res.formatted_text == "Hello there!"
    assert res.used_formatter_fallback is False

    # When local LLM returns None, fallback flag is True
    monkeypatch.setattr(eng, "_run_local_llm", lambda *_a, **_kw: (None, 0))
    res_fb = eng.dictate(b"unused", llm_model="gemma-3-1b-q4", ai_commands_enabled=False)
    assert res_fb.used_formatter_fallback is True
