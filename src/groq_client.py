"""Persistent HTTP/2 Groq API client for Stage 1 Whisper STT + Stage 2 Llama formatting."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self

import httpx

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
from src.history import (
    get_model_cooldown,
    is_daily_rate_limit,
    mark_model_rate_limited,
    save_rate_limits,
)
from src.timers import ParsedReminder, parse_reminder_command

try:
    import orjson
except ImportError:  # pragma: no cover
    orjson = None  # type: ignore[assignment]


GROQ_BASE_URL = "https://api.groq.com/openai/v1"
logger = logging.getLogger("hyperh")

LLM_FALLBACK_CHAIN: tuple[str, ...] = (
    "openai/gpt-oss-20b",
    "openai/gpt-oss-120b",
    "qwen/qwen3.8-27b",
)
STT_FALLBACK_CHAIN: tuple[str, ...] = (
    "whisper-large-v3",
    "whisper-large-v3-turbo",
)


class GroqAPIError(RuntimeError):
    """Raised when a Groq API call fails."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after

    @property
    def is_rate_limit(self) -> bool:
        return self.status_code == 429


@dataclass(frozen=True)
class TranscriptionResult:
    text: str
    latency_ms: int
    model_used: str = ""
    switched_sticky_model: str | None = None


@dataclass(frozen=True)
class FormattingResult:
    text: str
    latency_ms: int
    prompt_tokens: int
    completion_tokens: int
    used_fallback: bool = False
    model_used: str = ""
    switched_sticky_model: str | None = None


@dataclass(frozen=True)
class DictationResult:
    raw_text: str
    formatted_text: str
    app_mode: str
    stt_latency_ms: int
    llm_latency_ms: int
    prompt_tokens: int
    completion_tokens: int
    used_formatter_fallback: bool = False
    trailing_key: str | None = None
    reminder: ParsedReminder | None = None
    switched_stt_model: str | None = None
    switched_llm_model: str | None = None
    switched_app_mode: str | None = None


def _parse_json_response(response: httpx.Response) -> dict[str, Any]:
    if orjson is not None:
        return orjson.loads(response.content)
    return json.loads(response.text)


def _extract_error_message(response: httpx.Response) -> str:
    try:
        payload = _parse_json_response(response)
        err = payload.get("error", {})
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])
    except (ValueError, TypeError, KeyError):
        pass  # non-JSON error body; fall back to HTTP status code
    return f"HTTP {response.status_code}"


class GroqClient:
    """Persistent HTTP/2 client for Groq's Whisper + Llama endpoints."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = GROQ_BASE_URL,
        timeout: float = 15.0,
        client: httpx.Client | None = None,
        rate_limit_path: Path | None = None,
    ) -> None:
        self._api_key = api_key.strip()
        self._rate_limit_path = rate_limit_path
        self._owns_client = client is None
        self._client = client or httpx.Client(
            base_url=base_url,
            http2=True,
            timeout=timeout,
            headers={"Authorization": f"Bearer {self._api_key}"},
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}"}

    def _record_rate_headers(
        self, prefix: str, headers: httpx.Headers, model_id: str | None = None
    ) -> None:
        lim = headers.get("x-ratelimit-limit-requests")
        rem = headers.get("x-ratelimit-remaining-requests")
        rst = headers.get("x-ratelimit-reset-requests")
        if lim is not None or rem is not None:
            lim_i = int(lim) if lim and lim.isdigit() else None
            rem_i = int(rem) if rem and rem.isdigit() else None
            payload: dict[str, Any] = {
                f"{prefix}_limit_requests": lim_i,
                f"{prefix}_remaining_requests": rem_i,
                f"{prefix}_reset_requests": rst,
            }
            if model_id:
                payload["models"] = {
                    model_id: {
                        "kind": prefix,
                        "limit_requests": lim_i,
                        "remaining_requests": rem_i,
                        "reset_requests": rst,
                    }
                }
            save_rate_limits(
                payload,
                path=self._rate_limit_path,
            )

    def _candidate_models(self, primary: str, chain: tuple[str, ...]) -> list[str]:
        ordered = [primary] + [m for m in chain if m != primary]
        available = [
            m for m in ordered if get_model_cooldown(m, path=self._rate_limit_path) is None
        ]
        return available or ordered

    def _handle_429(self, model_id: str, headers: httpx.Headers) -> bool:
        """Record model cooldown and return True if it's a daily quota exhaustion."""
        retry_after_raw = headers.get("Retry-After")
        retry_after = float(retry_after_raw) if retry_after_raw else None
        reset_str = headers.get("x-ratelimit-reset-requests")
        rem_raw = headers.get("x-ratelimit-remaining-requests")
        remaining = int(rem_raw) if rem_raw and rem_raw.isdigit() else None
        daily = is_daily_rate_limit(
            retry_after=retry_after,
            reset_str=reset_str,
            remaining=remaining,
        )
        mark_model_rate_limited(
            model_id,
            retry_after=retry_after,
            reset_str=reset_str,
            is_daily=daily,
            path=self._rate_limit_path,
        )
        return daily

    def transcribe(
        self,
        flac_bytes: bytes,
        *,
        dictionary_prompt: str = "",
        language: str = "en",
        model: str = "whisper-large-v3-turbo",
    ) -> TranscriptionResult:
        """Stage 1: Transcribe in-memory FLAC audio via Groq Whisper with auto-routing."""
        if not self._api_key:
            raise GroqAPIError("Groq API key is missing. Set it in Settings or GROQ_API_KEY.")

        candidates = self._candidate_models(model, STT_FALLBACK_CHAIN)
        primary_daily_hit = False
        last_exc: GroqAPIError | None = None

        for idx, candidate in enumerate(candidates):
            data: dict[str, str] = {
                "model": candidate,
                "response_format": "json",
            }
            if language:
                data["language"] = language
            if dictionary_prompt:
                data["prompt"] = dictionary_prompt

            t0 = time.perf_counter()
            try:
                response = self._client.post(
                    "/audio/transcriptions",
                    headers=self._auth_headers(),
                    data=data,
                    files={"file": ("dictation.flac", flac_bytes, "audio/flac")},
                )
            except httpx.HTTPError as exc:
                last_exc = GroqAPIError(f"Network error during transcription: {exc}")
                continue

            latency_ms = int((time.perf_counter() - t0) * 1000)
            self._record_rate_headers("stt", response.headers, model_id=candidate)

            if response.status_code == 429:
                is_daily = self._handle_429(candidate, response.headers)
                if idx == 0 and is_daily:
                    primary_daily_hit = True
                retry_after = response.headers.get("Retry-After")
                logger.warning("STT model %s hit 429 (daily=%s); routing to fallback", candidate, is_daily)
                last_exc = GroqAPIError(
                    f"Groq STT failed ({_extract_error_message(response)})",
                    status_code=429,
                    retry_after=float(retry_after) if retry_after else None,
                )
                continue

            if response.status_code >= 400:
                retry_after = response.headers.get("Retry-After")
                err = GroqAPIError(
                    f"Groq STT failed ({_extract_error_message(response)})",
                    status_code=response.status_code,
                    retry_after=float(retry_after) if retry_after else None,
                )
                if response.status_code in (502, 503):
                    last_exc = err
                    continue
                raise err

            payload = _parse_json_response(response)
            text = str(payload.get("text", "")).strip()
            sticky = candidate if (primary_daily_hit and candidate != model) else None
            return TranscriptionResult(
                text=text,
                latency_ms=latency_ms,
                model_used=candidate,
                switched_sticky_model=sticky,
            )

        raise last_exc or GroqAPIError("All STT models failed.")

    def format_transcript(
        self,
        raw_text: str,
        *,
        mode: str = "default",
        custom_dictionary: list[str] | None = None,
        custom_prompt: str = "",
        model: str = "openai/gpt-oss-20b",
        ai_commands_enabled: bool = True,
    ) -> FormattingResult:
        """Stage 2: Format raw transcript with auto-routing across LLM fallback chain.

        Falls back to deterministic dictionary casing if all LLM models fail.
        """
        cleaned_raw = raw_text.strip()
        if not cleaned_raw:
            return FormattingResult(
                text="",
                latency_ms=0,
                prompt_tokens=0,
                completion_tokens=0,
                model_used=model,
            )

        ai_mode = detect_ai_mode(cleaned_raw) if ai_commands_enabled else None
        if ai_mode is not None:
            system_prompt = build_ai_fill_system_prompt(
                ai_mode,
                app_mode=mode,
                custom_dictionary=custom_dictionary,
            )
            user_content = prepare_ai_input(cleaned_raw, ai_mode)
            temperature = 0.2 if ai_mode in ("full_prompt", "prompt_improver") else 0.0
        else:
            system_prompt = build_formatter_system_prompt(
                mode=mode,
                custom_dictionary=custom_dictionary,
                custom_prompt=custom_prompt,
            )
            user_content = wrap_transcript_input(cleaned_raw)
            temperature = 0.0

        candidates = self._candidate_models(model, LLM_FALLBACK_CHAIN)
        primary_daily_hit = False
        t0 = time.perf_counter()

        for idx, candidate in enumerate(candidates):
            body = {
                "model": candidate,
                "temperature": temperature,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
            }
            raw_json = orjson.dumps(body) if orjson is not None else json.dumps(body).encode("utf-8")

            try:
                response = self._client.post(
                    "/chat/completions",
                    headers={
                        **self._auth_headers(),
                        "Content-Type": "application/json",
                    },
                    content=raw_json,
                )
                latency_ms = int((time.perf_counter() - t0) * 1000)
                self._record_rate_headers("llm", response.headers, model_id=candidate)

                if response.status_code == 429:
                    is_daily = self._handle_429(candidate, response.headers)
                    if idx == 0 and is_daily:
                        primary_daily_hit = True
                    logger.warning(
                        "LLM model %s hit 429 (daily=%s); routing to next fallback",
                        candidate,
                        is_daily,
                    )
                    continue

                if response.status_code >= 400 and response.status_code != 401:
                    logger.warning(
                        "LLM model %s returned %s (%s); trying next fallback",
                        candidate,
                        response.status_code,
                        _extract_error_message(response),
                    )
                    continue
            except (httpx.HTTPError, ValueError, TypeError) as exc:
                logger.warning("LLM model %s failed (%s); trying next fallback", candidate, exc)
                continue

            if response.status_code == 401:
                raise GroqAPIError(
                    _extract_error_message(response),
                    status_code=401,
                )

            payload = _parse_json_response(response)
            choices = payload.get("choices") or []
            content = ""
            if choices:
                content = str(choices[0].get("message", {}).get("content", ""))
            formatted = clean_llm_output(content, cleaned_raw)
            formatted = apply_dictionary_casing(formatted, custom_dictionary)

            usage = payload.get("usage") or {}
            sticky = candidate if (primary_daily_hit and candidate != model) else None
            return FormattingResult(
                text=formatted,
                latency_ms=latency_ms,
                prompt_tokens=int(usage.get("prompt_tokens", 0)),
                completion_tokens=int(usage.get("completion_tokens", 0)),
                used_fallback=False,
                model_used=candidate,
                switched_sticky_model=sticky,
            )

        latency_ms = int((time.perf_counter() - t0) * 1000)
        fallback = apply_dictionary_casing(cleaned_raw, custom_dictionary)
        return FormattingResult(
            text=fallback,
            latency_ms=latency_ms,
            prompt_tokens=0,
            completion_tokens=0,
            used_fallback=True,
            model_used="raw_fallback",
        )

    def dictate(
        self,
        flac_bytes: bytes,
        *,
        exe_name: str = "",
        window_title: str = "",
        custom_dictionary: list[str] | None = None,
        snippets: dict[str, str] | None = None,
        stt_model: str = "whisper-large-v3-turbo",
        llm_model: str = "openai/gpt-oss-20b",
        language: str = "en",
        mode_override: str = "auto",
        auto_app_mode: bool = True,
        voice_commands_enabled: bool = True,
        ai_commands_enabled: bool = True,
        smart_llm_bypass: bool = False,
        custom_prompt: str = "",
        stt_override: TranscriptionResult | None = None,
    ) -> DictationResult:
        """Run full 2-stage dictation pipeline (Whisper STT -> Llama Formatter)."""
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
        stt = (
            stt_override
            if stt_override is not None
            else self.transcribe(
                flac_bytes,
                dictionary_prompt=whisper_prompt,
                language=language,
                model=stt_model,
            )
        )
        if not stt.text or is_whisper_prompt_hallucination(stt.text, custom_dictionary):
            return DictationResult(
                raw_text="",
                formatted_text="",
                app_mode=app_mode,
                stt_latency_ms=stt.latency_ms,
                llm_latency_ms=0,
                prompt_tokens=0,
                completion_tokens=0,
                used_formatter_fallback=False,
            )

        # Normalize 'wrong => right' phrase aliases before intent/command routing
        normalized_raw = apply_phrase_replacements(stt.text, custom_dictionary)

        # Voice mode switch ("Hey Hyper, switch to code mode")
        mode_cmd = parse_mode_switch_command(normalized_raw)
        if mode_cmd is not None:
            return DictationResult(
                raw_text=stt.text,
                formatted_text="",
                app_mode=mode_cmd,
                stt_latency_ms=stt.latency_ms,
                llm_latency_ms=0,
                prompt_tokens=0,
                completion_tokens=0,
                switched_app_mode=mode_cmd,
            )

        # Extract voice timer/reminder before Stage 2 so the LLM never sees or echoes it
        stt_reminder = parse_reminder_command(normalized_raw)
        if stt_reminder is not None and not stt_reminder.remaining_text:
            return DictationResult(
                raw_text=stt.text,
                formatted_text="",
                app_mode=app_mode,
                stt_latency_ms=stt.latency_ms,
                llm_latency_ms=0,
                prompt_tokens=0,
                completion_tokens=0,
                reminder=stt_reminder,
            )

        text_for_llm = stt_reminder.remaining_text if stt_reminder is not None else normalized_raw
        ai_mode_active = ai_commands_enabled and detect_ai_mode(text_for_llm) is not None
        bypass_ai = (
            smart_llm_bypass
            and not ai_mode_active
            and should_bypass_llm(text_for_llm, mode=app_mode)
        )
        if bypass_ai:
            fmt = FormattingResult(
                text=fast_local_format(
                    text_for_llm, mode=app_mode, custom_dictionary=custom_dictionary
                ),
                latency_ms=0,
                prompt_tokens=0,
                completion_tokens=0,
                used_fallback=False,
            )
        else:
            fmt = self.format_transcript(
                text_for_llm,
                mode=app_mode,
                custom_dictionary=custom_dictionary,
                custom_prompt=custom_prompt,
                model=llm_model,
                ai_commands_enabled=ai_commands_enabled,
            )
        final_text = fmt.text
        trailing_key: str | None = None
        reminder: ParsedReminder | None = stt_reminder

        if not ai_mode_active:
            if reminder is None:
                trailing_reminder = parse_reminder_command(final_text)
                if trailing_reminder is not None:
                    reminder = trailing_reminder
                    final_text = trailing_reminder.remaining_text

            if voice_commands_enabled and final_text:
                vc = apply_voice_commands(final_text)
                final_text = vc.text
                trailing_key = vc.trailing_key

        if final_text:
            final_text = apply_smart_lists(final_text)
            final_text = apply_snippets(final_text, snippets)

        # If a message was drafted alongside the reminder, save the formatted message on the timer
        if reminder is not None and final_text:
            reminder = ParsedReminder(
                delay_seconds=reminder.delay_seconds,
                fire_at_iso=reminder.fire_at_iso,
                reminder_message=final_text,
                remaining_text=final_text,
                label=reminder.label,
            )

        return DictationResult(
            raw_text=stt.text,
            formatted_text=final_text,
            app_mode=app_mode,
            stt_latency_ms=stt.latency_ms,
            llm_latency_ms=fmt.latency_ms,
            prompt_tokens=fmt.prompt_tokens,
            completion_tokens=fmt.completion_tokens,
            used_formatter_fallback=fmt.used_fallback,
            trailing_key=trailing_key,
            reminder=reminder,
            switched_stt_model=stt.switched_sticky_model,
            switched_llm_model=fmt.switched_sticky_model,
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
        stt_model: str = "whisper-large-v3-turbo",
        llm_model: str = "openai/gpt-oss-20b",
        language: str = "en",
        mode_override: str = "auto",
        auto_app_mode: bool = True,
        stt_override: TranscriptionResult | None = None,
    ) -> DictationResult:
        """Transcribe spoken editing instruction and rewrite selected_text in-place."""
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
        stt = (
            stt_override
            if stt_override is not None
            else self.transcribe(
                flac_bytes,
                dictionary_prompt=whisper_prompt,
                language=language,
                model=stt_model,
            )
        )
        instruction = stt.text.strip()
        if not instruction or is_whisper_prompt_hallucination(instruction, custom_dictionary):
            return DictationResult(
                raw_text="",
                formatted_text="",
                app_mode=app_mode,
                stt_latency_ms=stt.latency_ms,
                llm_latency_ms=0,
                prompt_tokens=0,
                completion_tokens=0,
            )

        system_prompt = build_rewrite_system_prompt(
            app_mode=app_mode,
            custom_dictionary=custom_dictionary,
        )
        user_content = wrap_rewrite_input(instruction, selected_text, max_chars=16000)
        candidates = self._candidate_models(llm_model, LLM_FALLBACK_CHAIN)
        t0 = time.perf_counter()
        last_exc: GroqAPIError | None = None

        for candidate in candidates:
            body = {
                "model": candidate,
                "temperature": 0.2,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
            }
            raw_json = orjson.dumps(body) if orjson is not None else json.dumps(body).encode("utf-8")

            try:
                response = self._client.post(
                    "/chat/completions",
                    headers={
                        **self._auth_headers(),
                        "Content-Type": "application/json",
                    },
                    content=raw_json,
                )
            except httpx.HTTPError as exc:
                last_exc = GroqAPIError(f"Rewrite network error: {exc}")
                continue

            latency_ms = int((time.perf_counter() - t0) * 1000)
            self._record_rate_headers("llm", response.headers, model_id=candidate)

            if response.status_code == 429:
                is_daily = self._handle_429(candidate, response.headers)
                retry_after = response.headers.get("Retry-After")
                logger.warning("Rewrite LLM %s hit 429 (daily=%s); routing to fallback", candidate, is_daily)
                last_exc = GroqAPIError(
                    _extract_error_message(response),
                    status_code=429,
                    retry_after=float(retry_after) if retry_after else None,
                )
                continue

            if response.status_code == 401:
                raise GroqAPIError(_extract_error_message(response), status_code=401)

            if response.status_code >= 400:
                last_exc = GroqAPIError(
                    _extract_error_message(response),
                    status_code=response.status_code,
                )
                continue

            payload = _parse_json_response(response)
            choices = payload.get("choices") or []
            content = ""
            if choices:
                content = str(choices[0].get("message", {}).get("content", ""))
            rewritten = clean_llm_output(content, selected_text)
            rewritten = apply_dictionary_casing(rewritten, custom_dictionary)
            usage = payload.get("usage") or {}
            return DictationResult(
                raw_text=instruction,
                formatted_text=rewritten,
                app_mode=app_mode,
                stt_latency_ms=stt.latency_ms,
                llm_latency_ms=latency_ms,
                prompt_tokens=int(usage.get("prompt_tokens", 0)),
                completion_tokens=int(usage.get("completion_tokens", 0)),
            )

        raise last_exc or GroqAPIError("Rewrite failed across all LLM models.")
