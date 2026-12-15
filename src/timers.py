"""Local zero-CPU voice timers & reminders (< 24h) with natural language parsing."""

from __future__ import annotations

import json
import re
import threading
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.config import CONFIG_DIR

try:
    import orjson
except ImportError:  # pragma: no cover
    orjson = None  # type: ignore[assignment]


TIMERS_PATH = CONFIG_DIR / "timers.json"
MAX_TIMER_SECONDS = 24 * 3600 - 1  # Strictly < 24 hours


@dataclass(frozen=True)
class ParsedReminder:
    """Result of extracting a voice timer/reminder from dictated text."""

    delay_seconds: int
    fire_at_iso: str
    reminder_message: str
    remaining_text: str
    label: str


@dataclass(frozen=True)
class ActiveTimer:
    """Persisted timer entry."""

    id: str
    fire_at_utc: str
    message: str
    label: str
    source_app: str = ""
    source_title: str = ""


_HYPER_ADDRESSED_RE = re.compile(
    r"^\s*(?:(?:um|uh|so)\s*[,\s]+)*(?:hey|ok|okay|hi|yo)[,\s-]+hyper\b",
    re.IGNORECASE,
)
_CUE_WITH_WAKE_RE = re.compile(
    r"(?:^|(?<=[.!?\n])\s*|[\s,;:-]+)"
    r"(?:hey|ask)?[\s,.:;-]*hyper\b[\s,.:;-]*"
    r"(?P<cue>remind\s+me(?:\s+(?:this|that))?|(?:set|add|send)\s+(?:a\s+)?(?:timer|reminder))"
    r"\b(?P<body>.+)$",
    re.IGNORECASE | re.DOTALL,
)
_CUE_NO_WAKE_RE = re.compile(
    r"(?:^|(?<=[.!?\n])\s*|[\s,;:-]+)"
    r"(?:and\s+)?"
    r"(?P<cue>remind\s+me(?:\s+(?:this|that))?|(?:set|add|send)\s+(?:a\s+)?(?:timer|reminder))"
    r"\b(?P<body>.+)$",
    re.IGNORECASE | re.DOTALL,
)

_WORD_ONES: dict[str, int] = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_WORD_TENS: dict[str, int] = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
}

_WORD_NUM = (
    r"(?:(?:twenty|thirty|forty|fifty|sixty)(?:[\s-]+(?:one|two|three|four|five|six|seven|eight|nine))?|"
    r"nineteen|eighteen|seventeen|sixteen|fifteen|fourteen|thirteen|twelve|eleven|"
    r"ten|nine|eight|seven|six|five|four|three|two|one|half\s+an|an|a)"
)

_DURATION_PART_RE = re.compile(
    rf"\b(?P<num>\d+(?:\.\d+)?|{_WORD_NUM}\s+)"
    r"\s*(?P<unit>hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b",
    re.IGNORECASE,
)
_CLOCK_TIME_RE = re.compile(
    r"\bat\s+(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<ampm>a\.?m\.?|p\.?m\.?)?\b",
    re.IGNORECASE,
)


def format_duration_label(total_seconds: int) -> str:
    """Format seconds into a compact label like '30s', '5m', or '5h 30m'."""
    hrs, rem = divmod(max(1, int(total_seconds)), 3600)
    mins, secs = divmod(rem, 60)
    parts: list[str] = []
    if hrs:
        parts.append(f"{hrs}h")
    if mins:
        parts.append(f"{mins}m")
    if secs and not hrs:
        parts.append(f"{secs}s")
    return " ".join(parts) or "1s"


def _parse_num_token(raw: str) -> float | None:
    tok = re.sub(r"[\s-]+", " ", raw.strip().lower())
    if tok.replace(".", "", 1).isdigit():
        return float(tok)
    if tok == "half an":
        return 0.5
    if tok in ("a", "an"):
        return 1.0
    if tok in _WORD_ONES:
        return float(_WORD_ONES[tok])
    if tok in _WORD_TENS:
        return float(_WORD_TENS[tok])
    parts = tok.split()
    if len(parts) == 2 and parts[0] in _WORD_TENS and parts[1] in _WORD_ONES:
        return float(_WORD_TENS[parts[0]] + _WORD_ONES[parts[1]])
    return None


def _extract_duration_seconds(body: str) -> tuple[int | None, int]:
    """Return (total_seconds, end_index_in_body) for duration expressions."""
    matches = list(_DURATION_PART_RE.finditer(body))
    if not matches:
        return None, 0

    total = 0.0
    last_end = 0
    for m in matches:
        val = _parse_num_token(m.group("num"))
        if val is None:
            continue
        unit = m.group("unit").lower()[0]
        if unit == "h":
            total += val * 3600
        elif unit == "m":
            total += val * 60
        else:
            total += val
        last_end = m.end()

    if total <= 0:
        return None, 0

    tail_from_now = re.match(r"[\s,]*from\s+now\b", body[last_end:], re.IGNORECASE)
    if tail_from_now:
        last_end += tail_from_now.end()

    secs = round(total)
    if secs <= 0 or secs > MAX_TIMER_SECONDS:
        return None, 0
    return secs, last_end


def _extract_clock_delay(body: str, now: datetime) -> tuple[int | None, int]:
    m = _CLOCK_TIME_RE.search(body)
    if not m:
        return None, 0
    hour = int(m.group("hour"))
    minute = int(m.group("minute") or 0)
    ampm = (m.group("ampm") or "").replace(".", "").lower()

    if ampm == "pm" and hour < 12:
        hour += 12
    elif ampm == "am" and hour == 12:
        hour = 0
    elif not ampm and hour <= 12:
        # Infer next occurrence in 12h clock if AM/PM omitted
        candidate = now.replace(hour=hour % 24, minute=minute, second=0, microsecond=0)
        if candidate <= now:
            hour = (hour + 12) % 24

    if hour >= 24 or minute >= 60:
        return None, 0

    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)

    secs = int((target - now).total_seconds())
    if secs <= 0 or secs > MAX_TIMER_SECONDS:
        return None, 0
    return secs, m.end()


def _duration_start(body: str, consumed_end: int) -> int:
    """Best-effort start index of the matched duration/clock expression in body."""
    m = _DURATION_PART_RE.search(body[:consumed_end]) or _CLOCK_TIME_RE.search(body[:consumed_end])
    if not m:
        return 0
    prefix = body[: m.start()]
    in_at = re.search(r"\b(?:in|for|at)\s*$", prefix, re.IGNORECASE)
    return in_at.start() if in_at else m.start()


def parse_reminder_command(
    text: str,
    *,
    now: datetime | None = None,
) -> ParsedReminder | None:
    """Parse a natural-language timer/reminder from dictated or formatted text."""
    raw = (text or "").strip()
    if not raw:
        return None

    m = _CUE_WITH_WAKE_RE.search(raw)
    if not m and _HYPER_ADDRESSED_RE.match(raw):
        m = _CUE_NO_WAKE_RE.search(raw)
    if not m:
        return None

    current = now or datetime.now().astimezone()
    prefix = raw[: m.start()].strip(" ,;:-")
    body = m.group("body").strip()

    secs, consumed_end = _extract_duration_seconds(body)
    if secs is None:
        secs, consumed_end = _extract_clock_delay(body, current)
    if secs is None:
        return None

    # Extract optional task before or after duration ("that I need to ... in 30s" or "... to send it")
    before_time = body[: _duration_start(body, consumed_end)].strip(" ,.;:!?-")
    before_time = re.sub(r"^(?:that|to|about|for)\s+", "", before_time, flags=re.IGNORECASE).strip()
    after_time = body[consumed_end:].strip(" ,.;:!?-")
    after_time = re.sub(r"^(?:that|to|about|for)\s+", "", after_time, flags=re.IGNORECASE).strip()

    if prefix:
        reminder_msg = prefix
    elif after_time and not re.match(r"^(?:that\s+)?i\s+need\s+to\s+send", after_time, re.IGNORECASE):
        reminder_msg = after_time[0].upper() + after_time[1:]
    elif before_time and before_time.lower() not in ("in", "for", "at"):
        reminder_msg = before_time[0].upper() + before_time[1:]
    else:
        reminder_msg = f"Timer finished ({format_duration_label(secs)})"

    fire_dt = current + timedelta(seconds=secs)
    return ParsedReminder(
        delay_seconds=secs,
        fire_at_iso=fire_dt.astimezone(timezone.utc).isoformat(timespec="seconds"),
        reminder_message=reminder_msg,
        remaining_text=prefix,
        label=format_duration_label(secs),
    )


def _dumps_json(data: Any) -> bytes:
    if orjson is not None:
        return orjson.dumps(data, option=orjson.OPT_INDENT_2)
    return json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")


def _loads_json(raw: bytes) -> Any:
    if orjson is not None:
        return orjson.loads(raw)
    return json.loads(raw.decode("utf-8"))


class TimerManager:
    """Manages local OS-wait threading.Timer reminders persisted to timers.json."""

    def __init__(
        self,
        *,
        on_fire: Callable[[ActiveTimer], None],
        path: Path | None = None,
    ) -> None:
        self.on_fire = on_fire
        self.path = path or TIMERS_PATH
        self._lock = threading.Lock()
        self._timers: dict[str, tuple[ActiveTimer, threading.Timer]] = {}

    def start(self) -> None:
        """Reload any unexpired timers from disk."""
        if not self.path.exists():
            return
        try:
            items = _loads_json(self.path.read_bytes())
        except (OSError, ValueError, TypeError):
            return
        if not isinstance(items, list):
            return

        now_utc = datetime.now(timezone.utc)
        for raw_item in items:
            try:
                entry = ActiveTimer(**raw_item)
                fire_dt = datetime.fromisoformat(entry.fire_at_utc)
                delay = (fire_dt - now_utc).total_seconds()
                if delay > 1.0:
                    self._schedule_locked(entry, delay)
            except (ValueError, TypeError):
                continue  # ignore malformed saved timer entry
        self._persist()

    def _schedule_locked(self, entry: ActiveTimer, delay_s: float) -> None:
        t = threading.Timer(delay_s, self._handle_fire, args=(entry.id,))
        t.daemon = True
        self._timers[entry.id] = (entry, t)
        t.start()

    def _handle_fire(self, timer_id: str) -> None:
        with self._lock:
            pair = self._timers.pop(timer_id, None)
            self._persist_locked()
        if pair is not None:
            entry, _ = pair
            self.on_fire(entry)

    def add_timer(
        self,
        *,
        delay_seconds: int,
        message: str,
        label: str,
        source_app: str = "",
        source_title: str = "",
    ) -> ActiveTimer:
        """Schedule and persist a new local timer."""
        fire_dt = datetime.now(timezone.utc) + timedelta(seconds=delay_seconds)
        entry = ActiveTimer(
            id=uuid.uuid4().hex[:8],
            fire_at_utc=fire_dt.isoformat(timespec="seconds"),
            message=message,
            label=label,
            source_app=source_app,
            source_title=source_title,
        )
        with self._lock:
            self._schedule_locked(entry, float(delay_seconds))
            self._persist_locked()
        return entry

    def cancel_timer(self, timer_id: str) -> bool:
        with self._lock:
            pair = self._timers.pop(timer_id, None)
            if pair is None:
                return False
            _, t = pair
            t.cancel()
            self._persist_locked()
            return True

    def list_timers(self) -> list[ActiveTimer]:
        with self._lock:
            return [entry for entry, _ in self._timers.values()]

    def stop_all(self) -> None:
        with self._lock:
            for _, t in self._timers.values():
                t.cancel()
            self._timers.clear()

    def _persist(self) -> None:
        with self._lock:
            self._persist_locked()

    def _persist_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = [asdict(entry) for entry, _ in self._timers.values()]
        self.path.write_bytes(_dumps_json(data))
