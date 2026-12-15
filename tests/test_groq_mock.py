"""Mocked end-to-end tests for GroqClient 2-stage pipeline, fallbacks, and history."""

from __future__ import annotations

import json

import httpx
import pytest

from src.groq_client import GroqAPIError, GroqClient
from src.history import (
    append_history,
    clear_failed_audio_backup,
    get_model_cooldown,
    get_usage_summary,
    read_recent_history,
    save_failed_audio_backup,
)


def test_end_to_end_dictate_success() -> None:
    seen_paths: list[str] = []
    seen_chat_body: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if request.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(
                200,
                json={"text": "um meet at 2 actually 3 pm at hyperh"},
            )
        if request.url.path.endswith("/chat/completions"):
            seen_chat_body.update(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "Meet at 3 PM at hyperh."}}],
                    "usage": {"prompt_tokens": 110, "completion_tokens": 9},
                },
            )
        return httpx.Response(404)

    http = httpx.Client(
        base_url="https://api.groq.com/openai/v1",
        transport=httpx.MockTransport(handler),
    )
    with GroqClient("test-key", client=http) as gc:
        res = gc.dictate(
            b"fLaCmockbytes",
            exe_name="OUTLOOK.EXE",
            window_title="Compose",
            custom_dictionary=["HyperH"],
        )

    assert len(seen_paths) == 2
    assert seen_chat_body["model"] == "openai/gpt-oss-20b"
    assert seen_chat_body["temperature"] == 0.0
    assert res.app_mode == "email"
    assert res.formatted_text == "Meet at 3 PM at HyperH."
    assert res.prompt_tokens == 110
    assert res.completion_tokens == 9
    assert res.used_formatter_fallback is False
    assert res.trailing_key is None


def test_end_to_end_dictate_with_voice_commands() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "Sounds good, new line, thanks, press enter."})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Sounds good, new line, thanks, press enter."}}],
                "usage": {"prompt_tokens": 90, "completion_tokens": 10},
            },
        )

    http = httpx.Client(
        base_url="https://api.groq.com/openai/v1",
        transport=httpx.MockTransport(handler),
    )
    with GroqClient("test-key", client=http) as gc:
        res = gc.dictate(b"fLaCmockbytes", voice_commands_enabled=True)

    assert res.formatted_text == "Sounds good,\nThanks"
    assert res.trailing_key == "enter"


def test_rewrite_selection_mocked() -> None:
    seen_user_prompt = ""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_user_prompt
        if request.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "make this more formal"})
        body = json.loads(request.content.decode("utf-8"))
        seen_user_prompt = body["messages"][1]["content"]
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Please let me know when you are available."}}],
                "usage": {"prompt_tokens": 130, "completion_tokens": 10},
            },
        )

    http = httpx.Client(
        base_url="https://api.groq.com/openai/v1",
        transport=httpx.MockTransport(handler),
    )
    with GroqClient("test-key", client=http) as gc:
        res = gc.rewrite_selection(
            b"fLaCmockbytes",
            "hey lmk when u free",
            exe_name="OUTLOOK.EXE",
        )

    assert "make this more formal" in seen_user_prompt
    assert "hey lmk when u free" in seen_user_prompt
    assert res.app_mode == "email"
    assert res.formatted_text == "Please let me know when you are available."


def test_draft_with_trailing_hyper_reminder_strips_from_llm_input() -> None:
    seen_user_content = ""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_user_content
        if request.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(
                200,
                json={"text": "Hey Hyper, write a birthday wish. Hey Hyper, remind me in 30 seconds."},
            )
        body = json.loads(request.content.decode("utf-8"))
        seen_user_content = body["messages"][1]["content"]
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Happy birthday, wishing you the best!"}}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 8},
            },
        )

    http = httpx.Client(
        base_url="https://api.groq.com/openai/v1",
        transport=httpx.MockTransport(handler),
    )
    with GroqClient("test-key", client=http) as gc:
        res = gc.dictate(b"fLaCmockbytes")

    assert "remind me" not in seen_user_content.lower()
    assert res.formatted_text == "Happy birthday, wishing you the best!"
    assert res.reminder is not None
    assert res.reminder.delay_seconds == 30
    assert res.reminder.reminder_message == "Happy birthday, wishing you the best!"


def test_llm_daily_and_per_minute_auto_routing(tmp_path) -> None:
    rl_path = tmp_path / "rate_limits.json"
    tried_models: list[str] = []

    def daily_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "hello world"})
        body = json.loads(request.content.decode("utf-8"))
        m = body["model"]
        tried_models.append(m)
        if m == "openai/gpt-oss-20b":
            return httpx.Response(
                429,
                headers={"x-ratelimit-reset-requests": "6h0m", "x-ratelimit-remaining-requests": "0"},
                json={"error": {"message": "Daily limit hit"}},
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Hello world."}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 5},
            },
        )

    http = httpx.Client(
        base_url="https://api.groq.com/openai/v1",
        transport=httpx.MockTransport(daily_handler),
    )
    with GroqClient("test-key", client=http, rate_limit_path=rl_path) as gc:
        res = gc.dictate(b"fLaCmock", llm_model="openai/gpt-oss-20b")

    assert tried_models == ["openai/gpt-oss-20b", "openai/gpt-oss-120b"]
    assert res.formatted_text == "Hello world."
    assert res.switched_llm_model == "openai/gpt-oss-120b"
    cd = get_model_cooldown("openai/gpt-oss-20b", path=rl_path)
    assert cd is not None and cd["is_daily"] is True

    # Per-minute 429 should route temporarily without setting switched_llm_model
    rl_path_rpm = tmp_path / "rate_limits_rpm.json"

    def rpm_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "hello again"})
        body = json.loads(request.content.decode("utf-8"))
        if body["model"] == "openai/gpt-oss-20b":
            return httpx.Response(
                429,
                headers={"Retry-After": "30"},
                json={"error": {"message": "RPM limit hit"}},
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Hello again."}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 5},
            },
        )

    http_rpm = httpx.Client(
        base_url="https://api.groq.com/openai/v1",
        transport=httpx.MockTransport(rpm_handler),
    )
    with GroqClient("test-key", client=http_rpm, rate_limit_path=rl_path_rpm) as gc:
        res_rpm = gc.dictate(b"fLaCmock", llm_model="openai/gpt-oss-20b")

    assert res_rpm.formatted_text == "Hello again."
    assert res_rpm.switched_llm_model is None


def test_stt_auto_routing_on_429(tmp_path) -> None:
    rl_path = tmp_path / "rate_limits_stt.json"
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        if request.url.path.endswith("/audio/transcriptions"):
            calls += 1
            if calls == 1:
                return httpx.Response(
                    429,
                    headers={"Retry-After": "7200"},
                    json={"error": {"message": "STT daily limit hit"}},
                )
            return httpx.Response(200, json={"text": "routed cleanly"})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Routed cleanly."}}],
                "usage": {"prompt_tokens": 40, "completion_tokens": 4},
            },
        )

    http = httpx.Client(
        base_url="https://api.groq.com/openai/v1",
        transport=httpx.MockTransport(handler),
    )
    with GroqClient("test-key", client=http, rate_limit_path=rl_path) as gc:
        res = gc.dictate(b"fLaCmock", stt_model="whisper-large-v3")

    assert calls == 2
    assert res.switched_stt_model == "whisper-large-v3-turbo"
    assert res.formatted_text == "Routed cleanly."


def test_formatter_failure_falls_back_to_raw_with_dictionary_casing() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "hello hyperh"})
        return httpx.Response(500, json={"error": {"message": "Internal error"}})

    http = httpx.Client(
        base_url="https://api.groq.com/openai/v1",
        transport=httpx.MockTransport(handler),
    )
    with GroqClient("test-key", client=http) as gc:
        res = gc.dictate(b"fLaCmockbytes", custom_dictionary=["HyperH"])

    assert res.used_formatter_fallback is True
    assert res.formatted_text == "hello HyperH"


def test_stt_rate_limit_raises_groq_api_error() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"Retry-After": "12"},
            json={"error": {"message": "Rate limit exceeded"}},
        )

    http = httpx.Client(
        base_url="https://api.groq.com/openai/v1",
        transport=httpx.MockTransport(handler),
    )
    with GroqClient("test-key", client=http) as gc:
        with pytest.raises(GroqAPIError) as exc_info:
            gc.dictate(b"fLaCmockbytes")

    assert exc_info.value.is_rate_limit is True
    assert exc_info.value.retry_after == 12.0


def test_history_and_failed_clip_backup(tmp_path) -> None:
    hist_path = tmp_path / "history.jsonl"
    backup_path = tmp_path / "last_failed.flac"

    append_history(
        app_mode="code",
        exe_name="Code.exe",
        raw_text="raw",
        formatted_text="Formatted.",
        audio_seconds=1.5,
        stt_latency_ms=140,
        llm_latency_ms=120,
        prompt_tokens=90,
        completion_tokens=10,
        path=hist_path,
    )
    entries = read_recent_history(path=hist_path)
    assert len(entries) == 1
    assert entries[0].formatted_text == "Formatted."

    summary = get_usage_summary(path=hist_path, rate_limit_path=tmp_path / "missing_rl.json")
    assert summary["total_clips"] == 1
    assert summary["total_audio_seconds"] == 1.5
    assert summary["total_tokens"] == 100
    assert summary["total_words"] == 1
    assert summary["avg_wpm"] > 0
    assert summary["today_requests"] == 1
    assert summary["daily_remaining"] == 99

    save_failed_audio_backup(b"fLaCdata", path=backup_path)
    assert backup_path.exists()
    clear_failed_audio_backup(path=backup_path)
    assert not backup_path.exists()


def test_smart_llm_bypass_skips_chat_completions() -> None:
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if request.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "on my way to kolkata"})
        raise AssertionError("LLM chat/completions must be bypassed for short clean phrases")

    http = httpx.Client(
        base_url="https://api.groq.com/openai/v1",
        transport=httpx.MockTransport(handler),
    )
    with GroqClient("test-key", client=http) as gc:
        res = gc.dictate(
            b"fLaCmockbytes",
            custom_dictionary=["Kolkata"],
            smart_llm_bypass=True,
        )

    assert len(seen_paths) == 1
    assert res.llm_latency_ms == 0
    assert res.prompt_tokens == 0
    assert res.formatted_text == "On my way to Kolkata"


def test_rewrite_429_preserves_status_and_routes_fallback(tmp_path) -> None:
    models_seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "make shorter"})
        body = json.loads(request.content.decode("utf-8"))
        models_seen.append(body["model"])
        if len(models_seen) == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": "15", "x-ratelimit-reset-requests": "15s"},
                json={"error": {"message": "rate limited"}},
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Short."}}], "usage": {"prompt_tokens": 5, "completion_tokens": 2}},
        )

    http = httpx.Client(
        base_url="https://api.groq.com/openai/v1",
        transport=httpx.MockTransport(handler),
    )
    with GroqClient("test-key", client=http, rate_limit_path=tmp_path / "rl.json") as gc:
        res = gc.rewrite_selection(b"fLaC", "Long paragraph text.")
    assert models_seen == ["openai/gpt-oss-20b", "openai/gpt-oss-120b"]
    assert res.formatted_text == "Short."

    # Also verify 429 on all models preserves status_code=429
    def all_429(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "make shorter"})
        return httpx.Response(429, headers={"Retry-After": "12"}, json={"error": {"message": "limit"}})

    http2 = httpx.Client(base_url="https://api.groq.com/openai/v1", transport=httpx.MockTransport(all_429))
    with GroqClient("test-key", client=http2, rate_limit_path=tmp_path / "rl2.json") as gc2:
        with pytest.raises(GroqAPIError) as exc:
            gc2.rewrite_selection(b"fLaC", "text")
        assert exc.value.status_code == 429
        assert exc.value.is_rate_limit is True


def test_format_401_fails_fast_and_ai_output_skips_trailing_actions() -> None:
    calls: list[str] = []

    def handler_401(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(401, json={"error": {"message": "invalid api key"}})

    http_401 = httpx.Client(
        base_url="https://api.groq.com/openai/v1", transport=httpx.MockTransport(handler_401)
    )
    with GroqClient("bad-key", client=http_401) as gc:
        with pytest.raises(GroqAPIError) as exc:
            gc.format_transcript("hello world")
        assert exc.value.status_code == 401
    assert len(calls) == 1

    # AI-generated Hey Hyper reply ending in 'press enter' must NOT trigger VK_RETURN
    def handler_ai(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "Hey Hyper, give an example of finishing a form."})
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Type your name and press enter"}}], "usage": {}},
        )

    http_ai = httpx.Client(
        base_url="https://api.groq.com/openai/v1", transport=httpx.MockTransport(handler_ai)
    )
    with GroqClient("test-key", client=http_ai) as gc_ai:
        res = gc_ai.dictate(b"fLaC", voice_commands_enabled=True, ai_commands_enabled=True)
    assert res.trailing_key is None
    assert "press enter" in res.formatted_text.lower()
