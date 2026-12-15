"""Local dictation history, Groq usage tracking, and failed-clip backup."""

from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.config import CONFIG_DIR

try:
    import orjson
except ImportError:  # pragma: no cover
    orjson = None  # type: ignore[assignment]


HISTORY_PATH = CONFIG_DIR / "history.jsonl"
FAILED_CLIP_PATH = CONFIG_DIR / "last_failed.flac"
RATE_LIMIT_PATH = CONFIG_DIR / "rate_limits.json"
DEFAULT_DAILY_STT_LIMIT = 100
_RATE_LIMIT_LOCK = threading.Lock()


@dataclass(frozen=True)
class HistoryEntry:
    """Single dictation record persisted to history.jsonl."""

    timestamp: str
    app_mode: str
    exe_name: str
    raw_text: str
    formatted_text: str
    audio_seconds: float
    stt_latency_ms: int
    llm_latency_ms: int
    prompt_tokens: int = 0
    completion_tokens: int = 0


def _dumps_line(data: dict[str, Any]) -> bytes:
    if orjson is not None:
        return orjson.dumps(data) + b"\n"
    return (json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8")


def _loads_line(line: bytes) -> dict[str, Any]:
    if orjson is not None:
        return orjson.loads(line)
    return json.loads(line.decode("utf-8"))


def append_history(
    *,
    app_mode: str,
    exe_name: str,
    raw_text: str,
    formatted_text: str,
    audio_seconds: float,
    stt_latency_ms: int,
    llm_latency_ms: int,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    path: Path | None = None,
) -> HistoryEntry:
    """Append a dictation record to history.jsonl."""
    target = path or HISTORY_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    entry = HistoryEntry(
        timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        app_mode=app_mode,
        exe_name=exe_name,
        raw_text=raw_text,
        formatted_text=formatted_text,
        audio_seconds=round(audio_seconds, 2),
        stt_latency_ms=stt_latency_ms,
        llm_latency_ms=llm_latency_ms,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    )
    with target.open("ab") as fh:
        fh.write(_dumps_line(asdict(entry)))
    return entry


def read_recent_history(limit: int = 50, path: Path | None = None) -> list[HistoryEntry]:
    """Return up to `limit` most recent dictation records (newest first)."""
    target = path or HISTORY_PATH
    if not target.exists():
        return []

    entries: list[HistoryEntry] = []
    for raw_line in target.read_bytes().splitlines():
        if not raw_line.strip():
            continue
        try:
            data = _loads_line(raw_line)
            entries.append(HistoryEntry(**data))
        except (OSError, ValueError, TypeError):
            continue  # skip malformed history line
    return list(reversed(entries[-limit:]))


def clear_history(path: Path | None = None) -> bool:
    """Delete local dictation history file and return True if removed."""
    target = path or HISTORY_PATH
    if not target.exists():
        return False
    target.unlink(missing_ok=True)
    return True


def get_usage_summary(
    path: Path | None = None,
    *,
    daily_limit: int = DEFAULT_DAILY_STT_LIMIT,
    rate_limit_path: Path | None = None,
) -> dict[str, Any]:
    """Aggregate all-time and today's usage + latest Groq rate-limit headers."""
    entries = read_recent_history(limit=10000, path=path)
    total_audio = sum(e.audio_seconds for e in entries)
    total_tokens = sum(e.prompt_tokens + e.completion_tokens for e in entries)
    total_words = sum(len((e.formatted_text or "").split()) for e in entries)
    total_proc_s = sum((e.stt_latency_ms + e.llm_latency_ms) / 1000.0 for e in entries)
    avg_wpm = round((total_words / (total_audio / 60.0)), 1) if total_audio > 0.5 else 0.0
    typing_minutes = total_words / 40.0
    dictate_minutes = (total_audio + total_proc_s) / 60.0
    time_saved_minutes = round(max(0.0, typing_minutes - dictate_minutes), 1)

    today_local = datetime.now().astimezone().date()
    today_entries = []
    for e in entries:
        try:
            dt = datetime.fromisoformat(e.timestamp).astimezone()
            if dt.date() == today_local:
                today_entries.append(e)
        except (ValueError, TypeError):
            continue  # ignore unparseable timestamp

    today_requests = len(today_entries)
    today_audio = sum(e.audio_seconds for e in today_entries)

    live_limits = load_rate_limits(rate_limit_path)
    updated_raw = str(live_limits.get("updated_at") or "")
    same_day_snapshot = True
    if updated_raw:
        try:
            same_day_snapshot = datetime.fromisoformat(updated_raw).astimezone().date() == today_local
        except (ValueError, TypeError):
            same_day_snapshot = True
    if not same_day_snapshot:
        live_limits = {}

    stt_limit = int(live_limits.get("stt_limit_requests") or daily_limit)
    stt_remaining = live_limits.get("stt_remaining_requests")
    if stt_remaining is None:
        stt_remaining = max(0, stt_limit - today_requests)

    llm_limit = int(live_limits.get("llm_limit_requests") or 1000)
    llm_remaining = live_limits.get("llm_remaining_requests")
    if llm_remaining is None:
        llm_remaining = max(0, llm_limit - today_requests)

    return {
        "total_clips": len(entries),
        "total_audio_seconds": round(total_audio, 2),
        "total_tokens": total_tokens,
        "total_words": total_words,
        "avg_wpm": avg_wpm,
        "time_saved_minutes": time_saved_minutes,
        "today_requests": today_requests,
        "today_audio_seconds": round(today_audio, 2),
        "daily_limit": stt_limit,
        "daily_remaining": max(0, int(stt_remaining)),
        "stt_reset": str(live_limits.get("stt_reset_requests") or ""),
        "llm_limit": llm_limit,
        "llm_remaining": max(0, int(llm_remaining)),
        "llm_reset": str(live_limits.get("llm_reset_requests") or ""),
    }


def save_rate_limits(data: dict[str, Any], path: Path | None = None) -> None:
    """Persist latest Groq x-ratelimit-* header snapshot atomically."""
    target = path or RATE_LIMIT_PATH
    with _RATE_LIMIT_LOCK:
        target.parent.mkdir(parents=True, exist_ok=True)
        existing = load_rate_limits(target)
        for k, v in data.items():
            if v is None:
                continue
            if k in ("models", "cooldowns") and isinstance(v, dict):
                prev_nested = existing.get(k)
                merged = dict(prev_nested) if isinstance(prev_nested, dict) else {}
                merged.update(v)
                existing[k] = merged
            else:
                existing[k] = v
        existing["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        payload = orjson.dumps(existing) if orjson is not None else json.dumps(existing).encode("utf-8")
        tmp_path = target.with_suffix(".tmp")
        tmp_path.write_bytes(payload)
        tmp_path.replace(target)


def load_rate_limits(path: Path | None = None) -> dict[str, Any]:
    """Load latest Groq rate-limit header snapshot, or empty dict."""
    target = path or RATE_LIMIT_PATH
    if not target.exists():
        return {}
    try:
        return _loads_line(target.read_bytes())
    except (OSError, ValueError, TypeError):
        return {}


_RESET_PART_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(h|m|s|ms)", re.IGNORECASE)


def parse_reset_seconds(reset_str: str | None) -> float:
    """Parse Groq reset duration strings like '1m30s', '12h5m', '45.2s' into seconds."""
    if not reset_str:
        return 0.0
    raw = reset_str.strip()
    if raw.replace(".", "", 1).isdigit():
        return float(raw)
    total = 0.0
    for val_s, unit in _RESET_PART_RE.findall(raw):
        val = float(val_s)
        u = unit.lower()
        if u == "h":
            total += val * 3600.0
        elif u == "m":
            total += val * 60.0
        elif u == "s":
            total += val
        elif u == "ms":
            total += val / 1000.0
    return total


def is_daily_rate_limit(
    *,
    retry_after: float | None = None,
    reset_str: str | None = None,
    remaining: int | None = None,
) -> bool:
    """Distinguish daily quota exhaustion (> 120s reset) from per-minute bursts."""
    if remaining is not None and remaining == 0 and parse_reset_seconds(reset_str) > 120.0:
        return True
    if (retry_after or 0.0) > 120.0:
        return True
    return parse_reset_seconds(reset_str) > 120.0


def mark_model_rate_limited(
    model_id: str,
    *,
    retry_after: float | None = None,
    reset_str: str | None = None,
    is_daily: bool = False,
    path: Path | None = None,
) -> None:
    """Record a temporary or daily cooldown for `model_id` in rate_limits.json."""
    wait_s = max(retry_after or 0.0, parse_reset_seconds(reset_str))
    if wait_s <= 0.0:
        wait_s = 3600.0 if is_daily else 60.0
    until = datetime.now(timezone.utc) + timedelta(seconds=wait_s)

    target = path or RATE_LIMIT_PATH
    existing = load_rate_limits(target)
    cooldowns = existing.get("cooldowns")
    if not isinstance(cooldowns, dict):
        cooldowns = {}
    cooldowns[model_id] = {
        "until_utc": until.isoformat(timespec="seconds"),
        "is_daily": is_daily,
        "reset_str": reset_str or f"{int(wait_s)}s",
    }
    save_rate_limits({"cooldowns": cooldowns}, path=target)


def get_model_cooldown(
    model_id: str,
    *,
    path: Path | None = None,
) -> dict[str, Any] | None:
    """Return active cooldown dict for `model_id`, or None if available."""
    data = load_rate_limits(path)
    cooldowns = data.get("cooldowns")
    if not isinstance(cooldowns, dict):
        return None
    entry = cooldowns.get(model_id)
    if not isinstance(entry, dict):
        return None
    try:
        until = datetime.fromisoformat(str(entry.get("until_utc", "")))
        if datetime.now(timezone.utc) >= until:
            return None
        return entry
    except (ValueError, TypeError):
        return None


def get_model_rate_statuses(
    active_stt: str,
    active_llm: str,
    *,
    engine_mode: str = "cloud",
    offline_stt_model: str = "base.en",
    offline_llm_model: str = "none",
    stt_models: tuple[str, ...] = ("whisper-large-v3", "whisper-large-v3-turbo"),
    llm_models: tuple[str, ...] = (
        "openai/gpt-oss-20b",
        "openai/gpt-oss-120b",
        "qwen/qwen3.8-27b",
    ),
    path: Path | None = None,
) -> list[dict[str, Any]]:
    """Build per-model rate-limit and cooldown statuses for Settings & History views."""
    data = load_rate_limits(path)
    per_model = data.get("models") if isinstance(data.get("models"), dict) else {}
    rows: list[dict[str, Any]] = []

    def _cloud_row(role: str, mid: str, is_active: bool) -> dict[str, Any]:
        snap = per_model.get(mid) if isinstance(per_model.get(mid), dict) else {}
        lim = snap.get("limit_requests")
        rem = snap.get("remaining_requests")
        rst = str(snap.get("reset_requests") or "")

        # Fall back to global bucket snapshot for the active model before per-model headers exist
        if lim is None and is_active:
            prefix = "stt" if role == "STT" else "llm"
            lim = data.get(f"{prefix}_limit_requests")
            rem = data.get(f"{prefix}_remaining_requests")
            rst = str(data.get(f"{prefix}_reset_requests") or "")

        cd = get_model_cooldown(mid, path=path)
        if cd:
            status = "Daily Limit" if cd.get("is_daily") else "Cooldown (429)"
            if cd.get("reset_str"):
                rst = str(cd["reset_str"])
            if cd.get("is_daily") and lim is not None:
                rem = 0
        elif rem is not None and int(rem) == 0:
            status = "Exhausted"
        elif is_active:
            status = "Active"
        elif lim is not None:
            status = "Ready"
        else:
            status = "Standby"

        used = (max(0, int(lim) - int(rem)) if (lim is not None and rem is not None) else None)
        return {
            "role": role,
            "model_id": mid,
            "active": is_active,
            "local": False,
            "status": status,
            "limit": int(lim) if lim is not None else None,
            "remaining": int(rem) if rem is not None else None,
            "used": used,
            "reset": rst,
        }

    if engine_mode in ("hybrid", "offline"):
        rows.append(
            {
                "role": "STT",
                "model_id": f"{offline_stt_model} (Local)",
                "active": True,
                "local": True,
                "status": "Local (∞)",
                "limit": None,
                "remaining": None,
                "used": None,
                "reset": "",
            }
        )
    else:
        seen_stt = [active_stt] + [m for m in stt_models if m != active_stt]
        for mid in seen_stt:
            rows.append(_cloud_row("STT", mid, mid == active_stt))

    if engine_mode == "offline":
        rows.append(
            {
                "role": "LLM",
                "model_id": (
                    "Lite Rules (Local)"
                    if offline_llm_model == "none"
                    else f"{offline_llm_model} (Local)"
                ),
                "active": True,
                "local": True,
                "status": "Local (∞)",
                "limit": None,
                "remaining": None,
                "used": None,
                "reset": "",
            }
        )
    else:
        seen_llm = [active_llm] + [m for m in llm_models if m != active_llm]
        for mid in seen_llm:
            rows.append(_cloud_row("LLM", mid, mid == active_llm))

    return rows


def save_failed_audio_backup(flac_bytes: bytes, path: Path | None = None) -> Path:
    """Persist the last failed FLAC clip so the user can retry without re-speaking."""
    target = path or FAILED_CLIP_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(flac_bytes)
    return target


def clear_failed_audio_backup(path: Path | None = None) -> None:
    """Remove any saved failed-clip backup once a dictation succeeds."""
    target = path or FAILED_CLIP_PATH
    if target.exists():
        target.unlink()
