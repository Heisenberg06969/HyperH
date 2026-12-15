"""Tests for first-run onboarding configuration and SetupWizard helpers."""

from __future__ import annotations

import orjson
from src.config import HyperHConfig, load_config, save_config
from src.ui_setup import verify_groq_api_key


def test_setup_completed_defaults_and_legacy_inference(tmp_path) -> None:
    fresh_path = tmp_path / "fresh.json"
    cfg = load_config(fresh_path, create_if_missing=True)
    assert cfg.setup_completed is False

    # Existing config from before setup_completed existed with a key should not trigger first-run
    legacy_with_key = tmp_path / "legacy_key.json"
    legacy_with_key.write_bytes(orjson.dumps({"groq_api_key": "gsk_test123"}))
    assert load_config(legacy_with_key).setup_completed is True

    # Existing config without key or setup_completed still triggers first-run onboarding
    legacy_no_key = tmp_path / "legacy_empty.json"
    legacy_no_key.write_bytes(orjson.dumps({"hotkey": "pause"}))
    assert load_config(legacy_no_key).setup_completed is False

    # Saving explicit setup_completed persists properly
    cfg.setup_completed = True
    save_config(cfg, fresh_path)
    assert load_config(fresh_path).setup_completed is True

    # Invalid hotkey / rewrite_hotkey / corrupt JSON recovers safely without crashing startup
    bad_hk = tmp_path / "bad_hk.json"
    bad_hk.write_bytes(orjson.dumps({"hotkey": "bogus_key", "rewrite_hotkey": "ctrl+alt+", "hotkey_vk": 9999}))
    recovered = load_config(bad_hk)
    assert recovered.resolve_hotkey_vk() == 0xA5
    assert recovered.resolve_rewrite_hotkey() == (0x48, frozenset({"ctrl", "alt"}))

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_bytes(b"{not valid json")
    assert load_config(corrupt).hotkey == "right_alt"
    assert (tmp_path / "corrupt.json.bak").exists()


def test_verify_groq_api_key_validation(monkeypatch) -> None:
    ok, msg = verify_groq_api_key("")
    assert ok is False
    assert "first" in msg.lower()

    ok, msg = verify_groq_api_key("bad_prefix_123")
    assert ok is False
    assert "gsk_" in msg

    class _FakeResp:
        def __init__(self, status_code: int) -> None:
            self.status_code = status_code

    monkeypatch.setattr("src.ui_setup.httpx.get", lambda *_a, **_kw: _FakeResp(200))
    ok, msg = verify_groq_api_key("gsk_valid")
    assert ok is True
    assert "verified" in msg.lower()

    monkeypatch.setattr("src.ui_setup.httpx.get", lambda *_a, **_kw: _FakeResp(401))
    ok, msg = verify_groq_api_key("gsk_invalid")
    assert ok is False
    assert "401" in msg


def test_ui_windows_tk_build_and_no_horizontal_overflow() -> None:
    import os
    import sys
    import tkinter as tk
    from pathlib import Path

    # Ensure Tcl/Tk library path resolves cleanly even when invoked via pytest.exe launcher
    tcl_dir = Path(sys.base_prefix) / "tcl" / "tcl8.6"
    if tcl_dir.exists() and "TCL_LIBRARY" not in os.environ:
        os.environ["TCL_LIBRARY"] = str(tcl_dir)

    from src.timers import ActiveTimer
    from src.ui_pill import FloatingPill
    from src.ui_setup import SetupWizard
    from src.ui_tray import TrayController

    root = tk.Tk()
    root.withdraw()
    try:
        pill = FloatingPill(root)
        saved: list[HyperHConfig] = []
        ctrl = TrayController(
            root=root,
            pill=pill,
            get_config=lambda: HyperHConfig(),
            on_config_saved=saved.append,
            on_retry_failed=lambda: None,
            on_snooze_timer=lambda _t, _s: None,
            on_quit=lambda: None,
        )
        wiz = SetupWizard(
            root=root,
            pill=pill,
            get_config=lambda: HyperHConfig(),
            apply_chrome=ctrl._apply_window_chrome,
            on_complete=saved.append,
        )
        wiz.show()
        ctrl._open_settings()
        ctrl._open_history()
        root.update_idletasks()

        assert wiz._win is not None and wiz._win.winfo_exists()
        assert ctrl._settings_win is not None and ctrl._settings_win.winfo_exists()
        assert ctrl._history_win is not None and ctrl._history_win.winfo_exists()
        assert wiz._win.winfo_reqwidth() <= 630
        assert ctrl._settings_win.winfo_reqwidth() <= 600

        ctrl.show_reminder_popup(
            ActiveTimer(id="t1", fire_at_utc="2026-12-15T12:00:00+00:00", message="Test", label="5m")
        )
        wiz._win.destroy()
        ctrl._settings_win.destroy()
        ctrl._history_win.destroy()
    finally:
        root.destroy()


def test_per_model_rate_limit_statuses_and_merge(tmp_path) -> None:
    from src.history import (
        get_model_rate_statuses,
        load_rate_limits,
        mark_model_rate_limited,
        save_rate_limits,
    )

    rl_path = tmp_path / "rate_limits.json"
    save_rate_limits(
        {"models": {"whisper-large-v3": {"limit_requests": 100, "remaining_requests": 69, "reset_requests": "7h26m"}}},
        path=rl_path,
    )
    save_rate_limits(
        {"models": {"openai/gpt-oss-20b": {"limit_requests": 100, "remaining_requests": 45, "reset_requests": "13h12m"}}},
        path=rl_path,
    )
    loaded = load_rate_limits(rl_path)
    assert "whisper-large-v3" in loaded["models"]
    assert "openai/gpt-oss-20b" in loaded["models"]

    mark_model_rate_limited(
        "openai/gpt-oss-120b", retry_after=3600.0, reset_str="1h0m", is_daily=True, path=rl_path
    )

    rows = get_model_rate_statuses(
        "whisper-large-v3",
        "openai/gpt-oss-20b",
        engine_mode="cloud",
        path=rl_path,
    )
    by_id = {r["model_id"]: r for r in rows}
    assert by_id["whisper-large-v3"]["active"] is True
    assert by_id["whisper-large-v3"]["remaining"] == 69
    assert by_id["whisper-large-v3"]["status"] == "Active"
    assert by_id["openai/gpt-oss-20b"]["remaining"] == 45
    assert by_id["openai/gpt-oss-120b"]["status"] == "Daily Limit"

    hybrid_rows = get_model_rate_statuses(
        "whisper-large-v3",
        "openai/gpt-oss-20b",
        engine_mode="hybrid",
        offline_stt_model="small.en",
        path=rl_path,
    )
    assert hybrid_rows[0]["model_id"] == "small.en (Local)"
    assert hybrid_rows[0]["status"] == "Local (∞)"


def test_pill_dual_quota_ring_and_config_defaults() -> None:
    import queue

    from src.config import HyperHConfig
    from src.ui_pill import FloatingPill, _parse_hex_rgba

    cfg = HyperHConfig()
    assert cfg.pill_llm_quota_color == "#38BDF8"
    assert cfg.pill_stt_quota_color == "#22C55E"

    assert _parse_hex_rgba("#FF00AA", (0, 0, 0, 255)) == (255, 0, 170, 255)
    assert _parse_hex_rgba("bad", (1, 2, 3, 255)) == (1, 2, 3, 255)

    pill = FloatingPill.__new__(FloatingPill)
    pill._queue = queue.SimpleQueue()
    pill._base_cache = {}
    pill._stt_quota_ratio = 1.0
    pill._llm_quota_ratio = 1.0
    pill._stt_quota_color = "#22C55E"
    pill._llm_quota_color = "#38BDF8"

    pill.set_quota(0.75, 0.4, stt_color="#22C55E", llm_color="#38BDF8")
    _, arg = pill._queue.get_nowait()
    stt_r, llm_r, stt_col, llm_col = arg
    pill._stt_quota_ratio = stt_r
    pill._llm_quota_ratio = llm_r
    pill._stt_quota_color = stt_col
    pill._llm_quota_color = llm_col

    img = pill._get_base_capsule_2x(152, "orange")
    assert img.size == (304, 104)


def test_clear_history_removes_jsonl(tmp_path) -> None:
    from src.history import append_history, clear_history, read_recent_history

    hp = tmp_path / "history.jsonl"
    append_history(
        app_mode="default",
        exe_name="notepad.exe",
        raw_text="hello world",
        formatted_text="Hello world.",
        audio_seconds=1.2,
        stt_latency_ms=100,
        llm_latency_ms=80,
        prompt_tokens=10,
        completion_tokens=5,
        path=hp,
    )
    assert len(read_recent_history(path=hp)) == 1
    assert clear_history(path=hp) is True
    assert read_recent_history(path=hp) == []
    assert clear_history(path=hp) is False
