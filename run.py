"""HyperH entrypoint — orchestrates Win32 hotkeys, audio/VAD, Groq pipeline, pill & tray."""

from __future__ import annotations

import argparse
import ctypes
import logging
import sys
import threading
import tkinter as tk
from logging.handlers import RotatingFileHandler
from pathlib import Path

from src import __version__
from src.audio import AudioRecorder, list_input_devices
from src.config import CONFIG_DIR, CONFIG_PATH, HyperHConfig, load_config, save_config
from src.formatter import build_whisper_prompt
from src.groq_client import GroqAPIError, GroqClient, TranscriptionResult
from src.history import (
    FAILED_CLIP_PATH,
    append_history,
    clear_failed_audio_backup,
    get_model_rate_statuses,
    get_usage_summary,
    save_failed_audio_backup,
)
from src.offline_engine import (
    OfflineEngine,
    OfflineEngineError,
    is_stt_model_downloaded,
)
from src.timers import TimerManager
from src.ui_pill import FloatingPill
from src.ui_tray import TrayController
from src.win32_hooks import HotkeyListener, get_foreground_context
from src.win32_paste import paste_text_safely, read_selected_text, set_clipboard_text

LOG_PATH = CONFIG_DIR / "hyperh.log"
logger = logging.getLogger("hyperh")


def _setup_logging() -> None:
    if logger.handlers:
        return
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        LOG_PATH, maxBytes=512 * 1024, backupCount=2, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    )
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)


class HyperHApp:
    """Main application coordinator."""

    def __init__(self, config: HyperHConfig) -> None:
        self.config = config
        self._lock = threading.Lock()
        self._pipeline_lock = threading.Lock()
        self._active_context: tuple[str, str] = ("", "")
        self._rewrite_selection: tuple[str, str | None] = ("", None)

        self.root = tk.Tk()
        self.root.withdraw()

        self.pill = FloatingPill(self.root)
        self.groq = GroqClient(config.effective_api_key())
        self.offline = OfflineEngine()
        self.recorder = self._build_recorder(config)
        rw_vk, rw_mods = config.resolve_rewrite_hotkey()
        self.hotkey = HotkeyListener(
            config.resolve_hotkey_vk(),
            on_start=self._on_record_start,
            on_stop=self._on_record_stop,
            rewrite_vk=rw_vk,
            rewrite_mods=rw_mods,
            on_rewrite_start=self._on_rewrite_start,
            on_rewrite_stop=self._on_rewrite_stop,
            double_tap_lock_ms=config.double_tap_lock_ms,
        )
        self.tray = TrayController(
            root=self.root,
            pill=self.pill,
            get_config=lambda: self.config,
            on_config_saved=self._apply_config,
            on_retry_failed=self._retry_failed_clip,
            get_timers=lambda: self.timers.list_timers(),
            on_cancel_timer=lambda tid: self.timers.cancel_timer(tid),
            on_unload_offline=lambda: self.offline.unload(),
            on_load_offline=lambda stt, llm, cb=None: self.offline.preload(
                stt_model=stt, llm_model=llm, on_status=cb
            ),
            is_offline_loaded=lambda stt, llm: self.offline.is_loaded(
                stt_model=stt, llm_model=llm
            ),
            on_toggle_pause=self._toggle_pause,
            is_paused=lambda: self.hotkey.is_paused(),
            on_snooze_timer=lambda timer, sec: self.timers.add_timer(
                delay_seconds=sec,
                message=timer.message,
                label=f"{sec // 60}m snooze",
                source_app=timer.source_app,
                source_title=timer.source_title,
            ),
            on_quit=self.shutdown,
        )
        self.timers = TimerManager(on_fire=self.tray.show_reminder_popup)
        self._refresh_pill_quota(config)

    def _toggle_pause(self) -> bool:
        paused = not self.hotkey.is_paused()
        self.hotkey.set_paused(paused)
        self.pill.show_notice("Hotkeys Paused" if paused else "Hotkeys Active")
        return paused

    def _build_recorder(self, cfg: HyperHConfig) -> AudioRecorder:
        return AudioRecorder(
            device=cfg.audio_device,
            min_duration_ms=cfg.min_duration_ms,
            vad_aggressiveness=cfg.vad_aggressiveness,
            on_rms=self.pill.update_rms,
        )

    def _apply_config(self, updated: HyperHConfig) -> None:
        with self._pipeline_lock, self._lock:
            self.config = updated
            old_groq = self.groq
            self.groq = GroqClient(updated.effective_api_key())
            old_groq.close()
            if updated.engine_mode == "cloud":
                self.offline.unload()
            if not self.recorder.is_recording:
                self.recorder = self._build_recorder(updated)
            self.hotkey.update_hotkey(updated.resolve_hotkey_vk())
            rw_vk, rw_mods = updated.resolve_rewrite_hotkey()
            self.hotkey.update_rewrite_hotkey(rw_vk, rw_mods)
            self.hotkey.double_tap_lock_ms = updated.double_tap_lock_ms
        self._refresh_pill_quota(updated)
        if updated.engine_mode in ("offline", "hybrid"):
            target_llm = updated.offline_llm_model if updated.engine_mode == "offline" else "none"
            if not self.offline.is_loaded(
                stt_model=updated.offline_stt_model,
                llm_model=target_llm,
            ):
                threading.Thread(
                    target=self._warmup_offline,
                    args=(updated.offline_stt_model, target_llm),
                    name="HyperHOfflineWarmup",
                    daemon=True,
                ).start()

    def _refresh_pill_quota(self, cfg: HyperHConfig | None = None) -> None:
        """Sync live STT (right half) and LLM (left half) remaining quota arcs onto the pill."""
        c = cfg or self.config
        try:
            summary = get_usage_summary()
            rows = get_model_rate_statuses(
                c.stt_model,
                c.llm_model,
                engine_mode=c.engine_mode,
                offline_stt_model=c.offline_stt_model,
                offline_llm_model=c.offline_llm_model,
            )
            stt_row = next((r for r in rows if r["role"] == "STT" and r.get("active")), rows[0])
            llm_row = next((r for r in rows if r["role"] == "LLM" and r.get("active")), rows[-1])

            def _ratio(row: dict[str, object], fallback_rem: int, fallback_lim: int) -> float:
                if row.get("local"):
                    return 1.0
                lim = row.get("limit")
                rem = row.get("remaining")
                if isinstance(lim, int) and lim > 0 and isinstance(rem, int):
                    return max(0.0, min(1.0, rem / lim))
                if fallback_lim > 0:
                    return max(0.0, min(1.0, fallback_rem / fallback_lim))
                return 1.0

            stt_r = _ratio(stt_row, int(summary.get("daily_remaining", 100)), max(1, int(summary.get("daily_limit", 100))))
            llm_r = _ratio(llm_row, int(summary.get("llm_remaining", 100)), max(1, int(summary.get("llm_limit", 100))))
            self.pill.set_quota(
                stt_r,
                llm_r,
                stt_color=c.pill_stt_quota_color,
                llm_color=c.pill_llm_quota_color,
            )
        except Exception:
            logger.debug("Failed to refresh pill quota ring", exc_info=True)

    def _local_stt_override(
        self, flac_bytes: bytes, exe_name: str, window_title: str, cfg: HyperHConfig
    ) -> TranscriptionResult:
        prompt = build_whisper_prompt(
            cfg.custom_dictionary, exe_name=exe_name, window_title=window_title
        )
        raw_text, stt_ms = self.offline.transcribe_flac(
            flac_bytes,
            model_id=cfg.offline_stt_model,
            language=cfg.language,
            prompt=prompt,
        )
        return TranscriptionResult(text=raw_text, latency_ms=stt_ms)

    def _warmup_offline(self, stt_model: str, llm_model: str) -> None:
        try:
            self.offline.preload(stt_model=stt_model, llm_model=llm_model)
            logger.info("Preloaded offline models: stt=%s llm=%s", stt_model, llm_model)
        except (OSError, RuntimeError, ValueError, ImportError) as exc:
            logger.warning("Offline preload skipped/failed: %s", exc)

    def _on_record_start(self, locked: bool) -> None:
        with self._lock:
            if self.recorder.is_recording:
                return
            self._active_context = get_foreground_context()
            try:
                self.recorder.start()
            except Exception:
                logger.exception("Failed to open audio input stream")
                self.hotkey.reset_state()
                self.pill.show_error("Mic open failed")
                return
            self.pill.show_listening(locked=locked)

    def _on_record_stop(self) -> None:
        with self._lock:
            if not self.recorder.is_recording:
                return
            clip = self.recorder.stop()
            exe_name, window_title = self._active_context

        if clip is None:
            self.pill.hide()
            return

        self._process_audio(clip.flac_bytes, clip.duration_seconds, exe_name, window_title)

    def _on_rewrite_start(self) -> None:
        with self._lock:
            if self.recorder.is_recording:
                return
            self._active_context = get_foreground_context()
            selected_text, prev_clip = read_selected_text()
            if not self.hotkey.is_active_hold():
                if prev_clip is not None:
                    set_clipboard_text(prev_clip)
                return
            self._rewrite_selection = (selected_text, prev_clip)
            try:
                self.recorder.start()
            except Exception:
                logger.exception("Failed to open audio input stream for rewrite")
                self.hotkey.reset_state()
                if prev_clip is not None:
                    set_clipboard_text(prev_clip)
                self.pill.show_error("Mic open failed")
                return
            self.pill.show_listening(locked=False, rewrite=True)

    def _on_rewrite_stop(self) -> None:
        with self._lock:
            if not self.recorder.is_recording:
                return
            clip = self.recorder.stop()
            exe_name, window_title = self._active_context
            selected_text, prev_clip = self._rewrite_selection
            self._rewrite_selection = ("", None)

        if clip is None:
            if prev_clip is not None:
                set_clipboard_text(prev_clip)
            self.pill.hide()
            return

        if not selected_text.strip():
            selected_text, retry_prev = read_selected_text()
            if prev_clip is None:
                prev_clip = retry_prev

        if not selected_text.strip():
            if prev_clip is not None:
                set_clipboard_text(prev_clip)
            self.pill.show_error("Highlight text first")
            return

        cfg = self.config
        is_offline = cfg.engine_mode == "offline"
        if not is_offline and not cfg.effective_api_key():
            if prev_clip is not None:
                set_clipboard_text(prev_clip)
            self.pill.show_error("Missing Groq API key")
            return

        self.pill.show_thinking()
        try:
          with self._pipeline_lock:
            if is_offline:
                result = self.offline.rewrite_selection(
                    clip.flac_bytes,
                    selected_text,
                    exe_name=exe_name,
                    window_title=window_title,
                    custom_dictionary=cfg.custom_dictionary,
                    stt_model=cfg.offline_stt_model,
                    llm_model=cfg.offline_llm_model,
                    language=cfg.language,
                    mode_override=cfg.mode_override,
                    auto_app_mode=cfg.auto_app_mode,
                )
            elif cfg.engine_mode == "hybrid":
                stt_ov = self._local_stt_override(clip.flac_bytes, exe_name, window_title, cfg)
                result = self.groq.rewrite_selection(
                    clip.flac_bytes,
                    selected_text,
                    exe_name=exe_name,
                    window_title=window_title,
                    custom_dictionary=cfg.custom_dictionary,
                    stt_model=cfg.stt_model,
                    llm_model=cfg.llm_model,
                    language=cfg.language,
                    mode_override=cfg.mode_override,
                    auto_app_mode=cfg.auto_app_mode,
                    stt_override=stt_ov,
                )
            else:
                try:
                    result = self.groq.rewrite_selection(
                        clip.flac_bytes,
                        selected_text,
                        exe_name=exe_name,
                        window_title=window_title,
                        custom_dictionary=cfg.custom_dictionary,
                        stt_model=cfg.stt_model,
                        llm_model=cfg.llm_model,
                        language=cfg.language,
                        mode_override=cfg.mode_override,
                        auto_app_mode=cfg.auto_app_mode,
                    )
                except GroqAPIError as exc:
                    if (exc.is_rate_limit or exc.status_code is None) and is_stt_model_downloaded(
                        cfg.offline_stt_model
                    ):
                        logger.warning("Cloud STT limit hit on rewrite — falling back to local STT")
                        stt_ov = self._local_stt_override(
                            clip.flac_bytes, exe_name, window_title, cfg
                        )
                        result = self.groq.rewrite_selection(
                            clip.flac_bytes,
                            selected_text,
                            exe_name=exe_name,
                            window_title=window_title,
                            custom_dictionary=cfg.custom_dictionary,
                            stt_model=cfg.stt_model,
                            llm_model=cfg.llm_model,
                            language=cfg.language,
                            mode_override=cfg.mode_override,
                            auto_app_mode=cfg.auto_app_mode,
                            stt_override=stt_ov,
                        )
                    else:
                        raise
        except OfflineEngineError as exc:
            logger.error("Offline rewrite error: %s", exc)
            if prev_clip is not None:
                set_clipboard_text(prev_clip)
            self.pill.show_error("Need local LLM for Rewrite" if "GGUF" in str(exc) else str(exc))
            return
        except GroqAPIError as exc:
            logger.error("Rewrite GroqAPIError: %s", exc)
            if prev_clip is not None:
                set_clipboard_text(prev_clip)
            self.pill.show_error("Rate limited (429)" if exc.is_rate_limit else "Rewrite failed")
            return
        except Exception:
            logger.exception("Unexpected error during selection rewrite")
            if prev_clip is not None:
                set_clipboard_text(prev_clip)
            self.pill.show_error("Rewrite failed")
            return

        if not result.formatted_text:
            if prev_clip is not None:
                set_clipboard_text(prev_clip)
            self.pill.show_error("Didn't catch that. Try again")
            return

        # Paste replacement in-place, then restore user's original clipboard from before Ctrl+C
        paste_text_safely(
            result.formatted_text,
            restore_clipboard=False,
        )
        if cfg.restore_clipboard and prev_clip is not None:
            import time as _time
            _time.sleep(max(40, cfg.clipboard_restore_delay_ms) / 1000.0)
            set_clipboard_text(prev_clip)

        append_history(
            app_mode=f"rewrite:{result.app_mode}",
            exe_name=exe_name,
            raw_text=result.raw_text,
            formatted_text=result.formatted_text,
            audio_seconds=clip.duration_seconds,
            stt_latency_ms=result.stt_latency_ms,
            llm_latency_ms=result.llm_latency_ms,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
        )
        self.pill.show_done()

    def _process_audio(
        self,
        flac_bytes: bytes,
        duration_seconds: float,
        exe_name: str,
        window_title: str,
    ) -> None:
        cfg = self.config
        is_offline = cfg.engine_mode == "offline"
        if not is_offline and not cfg.effective_api_key():
            save_failed_audio_backup(flac_bytes)
            self.pill.show_error("Missing Groq API key")
            return

        self.pill.show_thinking()
        stt_fallback_notice = False
        try:
          with self._pipeline_lock:
            if is_offline:
                result = self.offline.dictate(
                    flac_bytes,
                    exe_name=exe_name,
                    window_title=window_title,
                    custom_dictionary=cfg.custom_dictionary,
                    snippets=cfg.snippets,
                    stt_model=cfg.offline_stt_model,
                    llm_model=cfg.offline_llm_model,
                    language=cfg.language,
                    mode_override=cfg.mode_override,
                    auto_app_mode=cfg.auto_app_mode,
                    voice_commands_enabled=cfg.voice_commands_enabled,
                    ai_commands_enabled=cfg.ai_commands_enabled,
                    smart_llm_bypass=cfg.smart_llm_bypass,
                    custom_prompt=cfg.custom_prompt,
                )
            elif cfg.engine_mode == "hybrid":
                stt_ov = self._local_stt_override(flac_bytes, exe_name, window_title, cfg)
                result = self.groq.dictate(
                    flac_bytes,
                    exe_name=exe_name,
                    window_title=window_title,
                    custom_dictionary=cfg.custom_dictionary,
                    snippets=cfg.snippets,
                    stt_model=cfg.stt_model,
                    llm_model=cfg.llm_model,
                    language=cfg.language,
                    mode_override=cfg.mode_override,
                    auto_app_mode=cfg.auto_app_mode,
                    voice_commands_enabled=cfg.voice_commands_enabled,
                    ai_commands_enabled=cfg.ai_commands_enabled,
                    smart_llm_bypass=cfg.smart_llm_bypass,
                    custom_prompt=cfg.custom_prompt,
                    stt_override=stt_ov,
                )
            else:
                try:
                    result = self.groq.dictate(
                        flac_bytes,
                        exe_name=exe_name,
                        window_title=window_title,
                        custom_dictionary=cfg.custom_dictionary,
                        snippets=cfg.snippets,
                        stt_model=cfg.stt_model,
                        llm_model=cfg.llm_model,
                        language=cfg.language,
                        mode_override=cfg.mode_override,
                        auto_app_mode=cfg.auto_app_mode,
                        voice_commands_enabled=cfg.voice_commands_enabled,
                        ai_commands_enabled=cfg.ai_commands_enabled,
                        smart_llm_bypass=cfg.smart_llm_bypass,
                        custom_prompt=cfg.custom_prompt,
                    )
                except GroqAPIError as exc:
                    if (exc.is_rate_limit or exc.status_code is None) and is_stt_model_downloaded(
                        cfg.offline_stt_model
                    ):
                        logger.warning("Cloud STT unavailable (%s) — falling back to local STT", exc)
                        stt_ov = self._local_stt_override(flac_bytes, exe_name, window_title, cfg)
                        stt_fallback_notice = True
                        result = self.groq.dictate(
                            flac_bytes,
                            exe_name=exe_name,
                            window_title=window_title,
                            custom_dictionary=cfg.custom_dictionary,
                            snippets=cfg.snippets,
                            stt_model=cfg.stt_model,
                            llm_model=cfg.llm_model,
                            language=cfg.language,
                            mode_override=cfg.mode_override,
                            auto_app_mode=cfg.auto_app_mode,
                            voice_commands_enabled=cfg.voice_commands_enabled,
                            ai_commands_enabled=cfg.ai_commands_enabled,
                            smart_llm_bypass=cfg.smart_llm_bypass,
                            custom_prompt=cfg.custom_prompt,
                            stt_override=stt_ov,
                        )
                    else:
                        raise
        except OfflineEngineError as exc:
            logger.error("OfflineEngineError: %s", exc)
            save_failed_audio_backup(flac_bytes)
            self.pill.show_error("Offline model missing")
            return
        except GroqAPIError as exc:
            logger.error(
                "GroqAPIError (status=%s, retry_after=%s): %s",
                exc.status_code,
                exc.retry_after,
                exc,
            )
            save_failed_audio_backup(flac_bytes)
            if exc.is_rate_limit:
                msg = "Rate limited (429)"
            elif exc.status_code == 401:
                msg = "Invalid API key"
            else:
                msg = "Groq API error"
            self.pill.show_error(msg)
            return
        except Exception:
            logger.exception("Unexpected error during dictation pipeline")
            save_failed_audio_backup(flac_bytes)
            self.pill.show_error("Dictation failed")
            return

        clear_failed_audio_backup()
        if result.reminder is not None:
            self.timers.add_timer(
                delay_seconds=result.reminder.delay_seconds,
                message=result.reminder.reminder_message,
                label=result.reminder.label,
                source_app=exe_name,
                source_title=window_title,
            )

        if result.switched_app_mode:
            if result.switched_app_mode == "cycle":
                cycle_order = ["auto", "default", "chat", "email", "code"]
                if self.config.custom_mode_prompt.strip():
                    cycle_order.append("custom")
                cur = self.config.mode_override
                idx = cycle_order.index(cur) if cur in cycle_order else -1
                new_mode = cycle_order[(idx + 1) % len(cycle_order)]
            else:
                new_mode = result.switched_app_mode
            self.config.mode_override = new_mode
            save_config(self.config)
            self.pill.show_notice(f"Mode: {new_mode.capitalize()}")
            return

        if not result.formatted_text and not result.trailing_key:
            if result.reminder is not None:
                self.pill.show_notice(f"Reminder set for {result.reminder.label}")
            else:
                self.pill.show_error("Didn't catch that. Try again")
            return

        paste_text_safely(
            result.formatted_text,
            restore_clipboard=cfg.restore_clipboard,
            restore_delay_ms=cfg.clipboard_restore_delay_ms,
            trailing_key=result.trailing_key,
        )
        append_history(
            app_mode=result.app_mode,
            exe_name=exe_name,
            raw_text=result.raw_text,
            formatted_text=result.formatted_text,
            audio_seconds=duration_seconds,
            stt_latency_ms=result.stt_latency_ms,
            llm_latency_ms=result.llm_latency_ms,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
        )
        self._refresh_pill_quota(cfg)
        if result.reminder is not None:
            self.pill.show_notice(f"Reminder set for {result.reminder.label}")
        elif stt_fallback_notice:
            self.pill.show_notice("Cloud STT limit — Local STT")
        elif not self._notify_model_switch(result):
            self.pill.show_done()

    def _notify_model_switch(self, result: object) -> bool:
        """Persist sticky daily model switches and show a pill notice if switched."""
        switched_stt = getattr(result, "switched_stt_model", None)
        switched_llm = getattr(result, "switched_llm_model", None)
        used_fallback = getattr(result, "used_formatter_fallback", False)

        changed = False
        notice = ""
        if switched_stt:
            self.config.stt_model = switched_stt
            changed = True
            notice = f"Switched STT: {switched_stt.split('/')[-1]}"
        if switched_llm:
            self.config.llm_model = switched_llm
            changed = True
            notice = f"Switched LLM: {switched_llm.split('/')[-1]}"
        if changed:
            save_config(self.config)
            logger.warning("Auto-switched active model due to daily rate limit: %s", notice)
            self.pill.show_notice(notice)
            return True
        if used_fallback:
            self.pill.show_notice("LLM limit hit — raw STT")
            return True
        return False

    def _retry_failed_clip(self) -> None:
        if not FAILED_CLIP_PATH.exists():
            self.pill.show_error("No failed clip saved")
            return
        exe_name, window_title = get_foreground_context()
        flac_bytes = FAILED_CLIP_PATH.read_bytes()
        self._process_audio(flac_bytes, 0.0, exe_name, window_title)

    def run(self, *, open_setup: bool = False) -> None:
        self.timers.start()
        self.tray.start()
        self.hotkey.start()
        if self.config.engine_mode in ("offline", "hybrid"):
            target_llm = (
                self.config.offline_llm_model if self.config.engine_mode == "offline" else "none"
            )
            threading.Thread(
                target=self._warmup_offline,
                args=(self.config.offline_stt_model, target_llm),
                name="HyperHOfflineStartupWarmup",
                daemon=True,
            ).start()
        if open_setup or not self.config.setup_completed:
            self.root.after(150, self.tray.open_setup_wizard)
        try:
            self.root.mainloop()
        finally:
            self.shutdown()

    def shutdown(self) -> None:
        self.hotkey.stop()
        self.timers.stop_all()
        self.tray.stop()
        self.groq.close()
        self.offline.unload()
        try:
            self.root.quit()
        except tk.TclError:
            pass


def run_check() -> int:
    """Validate environment, config, audio devices, and Win32 APIs without starting UI."""
    example_cfg = Path(__file__).resolve().parent / "config.example.json"
    cfg_path = CONFIG_PATH if CONFIG_PATH.exists() else example_cfg
    cfg = load_config(cfg_path, create_if_missing=False)
    devices = list_input_devices()
    exe_name, _ = get_foreground_context()
    vk = cfg.resolve_hotkey_vk()
    print(
        f"HyperH v{__version__} check OK | "
        f"hotkey={cfg.hotkey} (0x{vk:X}) | "
        f"input_devices={len(devices)} | "
        f"foreground={exe_name or 'none'}"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HyperH — Weightless Voice Dictation")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify environment, audio devices, and Win32 hooks, then exit.",
    )
    parser.add_argument(
        "--setup",
        action="store_true",
        help="Open the first-run Welcome & Setup wizard on launch.",
    )
    args = parser.parse_args(argv)
    if args.check:
        return run_check()

    # Prevent duplicate background instances racing on WH_KEYBOARD_LL hooks
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\HyperH_SingleInstance_v1")
    if _mutex and ctypes.windll.kernel32.GetLastError() == 183:
        return 0

    # Set explicit AppUserModelID & Per-Monitor V2 DPI awareness
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("HyperH.VoiceDictation")
    except (AttributeError, OSError):
        pass  # non-Windows or legacy shell32
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass  # DPI awareness unavailable on older Windows

    _setup_logging()
    config = load_config()
    logger.info(
        "Starting HyperH v%s (hotkey=%s, stt=%s, llm=%s)",
        __version__,
        config.hotkey,
        config.stt_model,
        config.llm_model,
    )
    app = HyperHApp(config)
    app.run(open_setup=args.setup)
    return 0


if __name__ == "__main__":
    sys.exit(main())
