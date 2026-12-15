"""Unit tests for natural-language voice timers & TimerManager."""

from __future__ import annotations

import threading
from datetime import datetime, timezone

from src.timers import TimerManager, parse_reminder_command


def test_parse_seconds_minutes_and_compound_hours() -> None:
    now = datetime(2026, 12, 15, 3, 0, 0, tzinfo=timezone.utc)

    # Without 'Hyper' wake word, normal prose is NOT hijacked as a timer
    assert parse_reminder_command("Remind me in 30 seconds.", now=now) is None

    r1 = parse_reminder_command("Hyper, remind me this in 30 seconds.", now=now)
    assert r1 is not None
    assert r1.delay_seconds == 30
    assert r1.label == "30s"
    assert r1.remaining_text == ""

    r2 = parse_reminder_command("Hey Hyper, remind me in 120 seconds to check the oven.", now=now)
    assert r2 is not None
    assert r2.delay_seconds == 120
    assert r2.label == "2m"
    assert r2.reminder_message == "Check the oven"

    r3 = parse_reminder_command("Hey Hyper, remind me in 5 minutes from now.", now=now)
    assert r3 is not None
    assert r3.delay_seconds == 300
    assert r3.label == "5m"

    r4 = parse_reminder_command("Hyper, remind me in 5 hours and 30 minutes to call Alex.", now=now)
    assert r4 is not None
    assert r4.delay_seconds == 5 * 3600 + 30 * 60
    assert r4.label == "5h 30m"
    assert r4.reminder_message == "Call Alex"


def test_parse_clock_time_and_24h_limit() -> None:
    now = datetime(2026, 12, 15, 3, 0, 0, tzinfo=timezone.utc)

    r_clock = parse_reminder_command("Hey Hyper, set a timer at 3:15 AM to send the file.", now=now)
    assert r_clock is not None
    assert r_clock.delay_seconds == 15 * 60
    assert r_clock.reminder_message == "Send the file"

    # >= 24 hours must be rejected
    assert parse_reminder_command("Hey Hyper, remind me in 25 hours.", now=now) is None
    assert parse_reminder_command("Hey Hyper, remind me in 24 hours.", now=now) is None


def test_parse_trailing_reminder_keeps_drafted_message() -> None:
    now = datetime(2026, 12, 15, 3, 0, 0, tzinfo=timezone.utc)
    res = parse_reminder_command(
        "Hey team, the build is ready to ship. Hey Hyper, remind me in 5 minutes from now.",
        now=now,
    )
    assert res is not None
    assert res.delay_seconds == 300
    assert res.remaining_text == "Hey team, the build is ready to ship."
    assert res.reminder_message == "Hey team, the build is ready to ship."

    # Already addressed to Hey Hyper at start -> trailing 'Remind me this in 10 seconds' works!
    res2 = parse_reminder_command(
        "Hey, Hyper, write a casual message to the editor. Remind me this in 10 seconds.",
        now=now,
    )
    assert res2 is not None
    assert res2.delay_seconds == 10
    assert res2.remaining_text == "Hey, Hyper, write a casual message to the editor."

    # 'Hyper, send a reminder that ... in 30 seconds'
    res3 = parse_reminder_command(
        "Hyper, send a reminder that I need to wish my friend happy birthday in 30 seconds.",
        now=now,
    )
    assert res3 is not None
    assert res3.delay_seconds == 30
    assert "happy birthday" in res3.reminder_message.lower()

    # Spoken number words ("five minutes", "twenty-five seconds", "half an hour")
    r_word = parse_reminder_command("Hey Hyper, remind me in five minutes to stretch.", now=now)
    assert r_word is not None
    assert r_word.delay_seconds == 300
    assert r_word.reminder_message == "Stretch"

    r_half = parse_reminder_command("Hyper, set a timer for half an hour.", now=now)
    assert r_half is not None
    assert r_half.delay_seconds == 1800


def test_timer_manager_fires_and_cancels(tmp_path) -> None:
    fired = threading.Event()
    received = []

    mgr = TimerManager(
        on_fire=lambda t: (received.append(t), fired.set()),
        path=tmp_path / "timers.json",
    )
    t1 = mgr.add_timer(delay_seconds=1, message="Send invoice", label="1s")
    t2 = mgr.add_timer(delay_seconds=60, message="Later", label="1m")
    assert len(mgr.list_timers()) == 2
    assert mgr.cancel_timer(t2.id) is True
    assert len(mgr.list_timers()) == 1

    assert fired.wait(timeout=3.0)
    assert len(received) == 1
    assert received[0].id == t1.id
    assert received[0].message == "Send invoice"
    mgr.stop_all()
