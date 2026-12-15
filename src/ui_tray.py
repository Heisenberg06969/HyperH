"""System tray icon and dark-themed Tkinter Settings / History dialogs."""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import tkinter as tk
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from tkinter import ttk
from typing import Any

import pystray
from PIL import Image, ImageDraw, ImageTk

from src import __version__
from src.audio import list_input_devices
from src.config import (
    CONFIG_DIR,
    CONFIG_PATH,
    HOTKEY_VK_MAP,
    REWRITE_HOTKEY_PRESETS,
    VALID_MODES,
    HyperHConfig,
    parse_hotkey_spec,
    save_config,
)
from src.history import (
    clear_history,
    get_model_cooldown,
    get_model_rate_statuses,
    get_usage_summary,
    read_recent_history,
)
from src.offline_engine import (
    OFFLINE_LLM_MODELS,
    OFFLINE_STT_MODELS,
    OfflineEngineError,
    delete_llm_model,
    delete_stt_model,
    download_llm_model,
    download_stt_model,
    is_llm_model_downloaded,
    is_stt_model_downloaded,
    parse_hf_gguf_ref,
    parse_hf_stt_ref,
)
from src.timers import ActiveTimer
from src.ui_pill import FloatingPill
from src.win32_paste import set_clipboard_text

_BG = "#09080D"
_SURFACE = "#111017"
_SURFACE_HOVER = "#1A1822"
_BORDER = "#272433"
_TEXT = "#F8FAFC"
_MUTED = "#9CA3AF"
_CYAN = "#FE6807"
_GREEN = "#FE6807"
_GREEN_HOVER = "#E05800"
_GREEN_TEXT = "#09080D"


def _apply_dark_titlebar(win: tk.Toplevel) -> None:
    """Enable Windows 11 dark titlebar on a Tkinter Toplevel."""
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        value = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 20, ctypes.byref(value), ctypes.sizeof(value)
        )
    except (AttributeError, OSError, tk.TclError):
        pass  # dark titlebar unsupported on this OS/window


def _configure_dark_style(root: tk.Tk) -> None:
    """Configure a clean dark ttk theme matching the HyperH capsule pill."""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure("Dark.TFrame", background=_BG)
    style.configure("Card.TFrame", background=_SURFACE)
    style.configure(
        "Title.TLabel",
        background=_BG,
        foreground=_TEXT,
        font=("Segoe UI", 13, "bold"),
    )
    style.configure(
        "Sub.TLabel",
        background=_BG,
        foreground=_MUTED,
        font=("Segoe UI", 9),
    )
    style.configure(
        "Badge.TLabel",
        background=_SURFACE_HOVER,
        foreground=_CYAN,
        font=("Segoe UI", 8, "bold"),
        padding=(6, 2),
    )
    style.configure(
        "Field.TLabel",
        background=_SURFACE,
        foreground=_MUTED,
        font=("Segoe UI", 9),
    )
    style.configure(
        "Section.TLabel",
        background=_BG,
        foreground=_CYAN,
        font=("Segoe UI", 8, "bold"),
    )
    style.configure(
        "Dark.TEntry",
        fieldbackground=_BG,
        foreground=_TEXT,
        insertcolor=_CYAN,
        bordercolor=_BORDER,
        lightcolor=_BORDER,
        darkcolor=_BORDER,
        padding=(8, 5),
    )
    style.map(
        "Dark.TEntry",
        bordercolor=[("focus", _CYAN)],
        lightcolor=[("focus", _CYAN)],
    )
    style.configure(
        "Dark.TCombobox",
        fieldbackground=_BG,
        background=_SURFACE_HOVER,
        foreground=_TEXT,
        arrowcolor=_MUTED,
        bordercolor=_BORDER,
        lightcolor=_BORDER,
        darkcolor=_BORDER,
        padding=(8, 5),
    )
    style.map(
        "Dark.TCombobox",
        fieldbackground=[("readonly", _BG)],
        foreground=[("readonly", _TEXT)],
        selectbackground=[("readonly", _SURFACE_HOVER)],
        selectforeground=[("readonly", _TEXT)],
        bordercolor=[("focus", _CYAN)],
    )
    style.configure(
        "Dark.TCheckbutton",
        background=_SURFACE,
        foreground=_TEXT,
        font=("Segoe UI", 9),
        indicatorcolor=_BG,
        indicatormargin=4,
    )
    style.map(
        "Dark.TCheckbutton",
        background=[("active", _SURFACE)],
        indicatorcolor=[("selected", _GREEN), ("!selected", _BG)],
    )
    style.configure(
        "Primary.TButton",
        background=_GREEN,
        foreground=_GREEN_TEXT,
        borderwidth=0,
        font=("Segoe UI", 9, "bold"),
        padding=(14, 7),
    )
    style.map(
        "Primary.TButton",
        background=[("active", _GREEN_HOVER)],
    )
    style.configure(
        "Secondary.TButton",
        background=_SURFACE_HOVER,
        foreground=_TEXT,
        borderwidth=0,
        font=("Segoe UI", 9),
        padding=(12, 7),
    )
    style.map(
        "Secondary.TButton",
        background=[("active", _BORDER)],
    )
    style.configure(
        "Mini.TButton",
        background=_SURFACE_HOVER,
        foreground=_MUTED,
        borderwidth=0,
        font=("Segoe UI", 8),
        padding=(8, 4),
        width=10,
        anchor="center",
    )
    style.map(
        "Mini.TButton",
        background=[("active", _BORDER)],
        foreground=[("active", _TEXT)],
    )
    style.configure(
        "Ready.TButton",
        background="#132A1C",
        foreground="#22C55E",
        borderwidth=0,
        font=("Segoe UI", 8, "bold"),
        padding=(8, 4),
        width=10,
        anchor="center",
    )
    style.map(
        "Ready.TButton",
        background=[("active", "#183624")],
    )
    style.configure(
        "Danger.TButton",
        background="#2A1416",
        foreground="#F87171",
        borderwidth=0,
        font=("Segoe UI", 8, "bold"),
        padding=(8, 4),
        width=10,
        anchor="center",
    )
    style.map(
        "Danger.TButton",
        background=[("active", "#3D1B1E")],
    )
    style.configure("Dark.TNotebook", background=_BG, borderwidth=0, tabmargins=(0, 0, 0, 0))
    style.configure(
        "Dark.TNotebook.Tab",
        background=_SURFACE,
        foreground=_MUTED,
        borderwidth=0,
        padding=(12, 6),
        font=("Segoe UI", 9, "bold"),
    )
    style.map(
        "Dark.TNotebook.Tab",
        background=[("selected", _SURFACE_HOVER)],
        foreground=[("selected", _CYAN)],
    )
    style.configure(
        "Dark.Vertical.TScrollbar",
        background=_SURFACE_HOVER,
        troughcolor=_BG,
        bordercolor=_BG,
        arrowcolor=_MUTED,
    )


def _bind_progress_bar(canvas: tk.Canvas, fraction: float, color: str, height: int = 5) -> None:
    """Render a responsive progress fill that tracks `canvas` width."""
    rect = canvas.create_rectangle(0, 0, 0, height, fill=color, outline="")
    frac = max(0.0, min(1.0, fraction))
    canvas.bind(
        "<Configure>",
        lambda e: canvas.coords(rect, 0, 0, int(e.width * frac), height),
    )


def _bind_placeholder(entry: ttk.Entry, var: tk.StringVar, placeholder: str) -> Callable[[], str]:
    """Attach muted placeholder behavior to a ttk.Entry and return a clean getter."""
    style = ttk.Style(entry.winfo_toplevel())
    style.configure(
        "Placeholder.TEntry",
        fieldbackground=_BG,
        foreground="#6B7280",
        insertcolor=_CYAN,
        bordercolor=_BORDER,
        lightcolor=_BORDER,
        darkcolor=_BORDER,
        padding=(8, 5),
    )

    def _show_ph() -> None:
        if not var.get().strip():
            var.set(placeholder)
            entry.configure(style="Placeholder.TEntry")

    def _on_focus_in(_e: tk.Event[tk.Misc]) -> None:
        if var.get() == placeholder:
            var.set("")
            entry.configure(style="Dark.TEntry")

    def _on_focus_out(_e: tk.Event[tk.Misc]) -> None:
        _show_ph()

    entry.bind("<FocusIn>", _on_focus_in, add="+")
    entry.bind("<FocusOut>", _on_focus_out, add="+")
    _show_ph()
    return lambda: "" if var.get() == placeholder else var.get().strip()


def _create_tray_image(size: int = 64) -> Image.Image:
    """Render the HyperH rounded-square H + orange pulse logo via 4x supersampling."""
    s = 4
    w = size * s
    img = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = max(1, int(w * 0.05))
    rad = int(w * 0.22)
    # Crisp #09080D card with #FE6807 border (avoid soft outer halo at small taskbar sizes)
    if size >= 128:
        draw.rounded_rectangle(
            (pad - s, pad - s, w - pad + s, w - pad + s),
            radius=rad + s,
            fill=(254, 104, 7, 45),
        )
    draw.rounded_rectangle(
        (pad, pad, w - pad, w - pad),
        radius=rad,
        fill=(9, 8, 13, 255),
        outline=(254, 104, 7, 255),
        width=max(2, int(w * 0.055)),
    )

    # Four crisp white blocks forming the 'H' pillars
    white = (248, 250, 252, 255)
    lx0, lx1 = int(w * 0.26), int(w * 0.41)
    rx0, rx1 = int(w * 0.59), int(w * 0.74)
    top_y0, top_y1 = int(w * 0.23), int(w * 0.44)
    bot_y0, bot_y1 = int(w * 0.56), int(w * 0.77)

    for box in (
        (lx0, top_y0, lx1, top_y1),
        (lx0, bot_y0, lx1, bot_y1),
        (rx0, top_y0, rx1, top_y1),
        (rx0, bot_y0, rx1, bot_y1),
    ):
        draw.rectangle(box, fill=white)

    # Orange pulse waveform cutting across the center
    cy = w * 0.50
    pulse_pts = [
        (w * 0.25, cy),
        (w * 0.40, cy),
        (w * 0.46, w * 0.36),
        (w * 0.54, w * 0.64),
        (w * 0.60, cy),
        (w * 0.75, cy),
    ]
    draw.line(
        pulse_pts,
        fill=(254, 104, 7, 255),
        width=max(3, int(w * 0.068)),
        joint="curve",
    )

    return img.resize((size, size), Image.Resampling.LANCZOS)


def _status_color(status: str) -> str:
    if status == "Active":
        return _CYAN
    if status == "Ready":
        return "#22C55E"
    if status in ("Cooldown (429)",):
        return "#FDBA74"
    if status in ("Daily Limit", "Exhausted"):
        return "#F87171"
    if status == "Local (∞)":
        return "#38BDF8"
    return _MUTED


def _format_quota_line(role_label: str, row: dict[str, object]) -> tuple[str, float, str]:
    """Return (display_line, bar_fraction, status_color) for a model status dict."""
    mid = str(row["model_id"])
    status = str(row["status"])
    rst = f" · {row['reset']}" if row.get("reset") else ""
    if row.get("local"):
        return f"{role_label} ({mid}): {status}", 0.0, _status_color(status)
    lim = row.get("limit")
    rem = row.get("remaining")
    used = row.get("used")
    if lim is not None and rem is not None and used is not None:
        pct = min(1.0, max(0.0, int(used) / max(1, int(lim))))
        return (
            f"{role_label} ({mid}): {rem}/{lim} left ({status}{rst})",
            pct,
            _status_color(status),
        )
    return f"{role_label} ({mid}): {status}{rst}", 0.0, _status_color(status)


def _populate_limits_table(parent: tk.Frame, rows: list[dict[str, object]]) -> None:
    """Render a compact per-model rate limit status grid inside `parent`."""
    for child in parent.winfo_children():
        child.destroy()
    headers = ("ROLE", "MODEL", "STATUS", "QUOTA LEFT", "RESET")
    for c_idx, h in enumerate(headers):
        tk.Label(
            parent,
            text=h,
            bg=_BG,
            fg=_MUTED,
            font=("Segoe UI", 7, "bold"),
            anchor="w",
        ).grid(row=0, column=c_idx, sticky="w", padx=(6 if c_idx else 4, 8), pady=(4, 3))
    parent.columnconfigure(1, weight=1)

    for r_idx, row in enumerate(rows, start=1):
        role = str(row["role"])
        mid = str(row["model_id"]) + (" *" if row.get("active") else "")
        status = str(row["status"])
        if row.get("local"):
            quota_txt = "Unlimited"
        elif row.get("limit") is not None and row.get("remaining") is not None:
            quota_txt = f"{row['remaining']} / {row['limit']} left"
        else:
            quota_txt = "—"
        rst = str(row.get("reset") or "—")

        tk.Label(
            parent, text=role, bg=_BG, fg=_MUTED, font=("Segoe UI", 8, "bold"), anchor="w"
        ).grid(row=r_idx, column=0, sticky="w", padx=(4, 8), pady=2)
        tk.Label(
            parent,
            text=mid,
            bg=_BG,
            fg=_TEXT if row.get("active") else _MUTED,
            font=("Segoe UI", 8, "bold" if row.get("active") else "normal"),
            anchor="w",
        ).grid(row=r_idx, column=1, sticky="w", padx=(6, 8), pady=2)
        tk.Label(
            parent,
            text=status,
            bg=_BG,
            fg=_status_color(status),
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        ).grid(row=r_idx, column=2, sticky="w", padx=(6, 8), pady=2)
        tk.Label(
            parent, text=quota_txt, bg=_BG, fg=_TEXT, font=("Segoe UI", 8), anchor="w"
        ).grid(row=r_idx, column=3, sticky="w", padx=(6, 8), pady=2)
        tk.Label(
            parent, text=rst, bg=_BG, fg=_MUTED, font=("Segoe UI", 8), anchor="w"
        ).grid(row=r_idx, column=4, sticky="w", padx=(6, 4), pady=2)


class TrayController:
    """Manages the pystray icon and dark-themed Settings / History windows."""

    def __init__(
        self,
        *,
        root: tk.Tk,
        pill: FloatingPill,
        get_config: Callable[[], HyperHConfig],
        on_config_saved: Callable[[HyperHConfig], None],
        on_retry_failed: Callable[[], None],
        get_timers: Callable[[], list[ActiveTimer]] | None = None,
        on_cancel_timer: Callable[[str], bool] | None = None,
        on_unload_offline: Callable[[], None] | None = None,
        on_load_offline: Callable[[str, str, Callable[[str], None] | None], tuple[bool, bool]] | None = None,
        is_offline_loaded: Callable[[str, str], bool] | None = None,
        on_toggle_pause: Callable[[], bool] | None = None,
        is_paused: Callable[[], bool] | None = None,
        on_snooze_timer: Callable[[ActiveTimer, int], None] | None = None,
        on_quit: Callable[[], None],
    ) -> None:
        self.root = root
        self.pill = pill
        self.get_config = get_config
        self.on_config_saved = on_config_saved
        self.on_retry_failed = on_retry_failed
        self.get_timers = get_timers
        self.on_cancel_timer = on_cancel_timer
        self.on_unload_offline = on_unload_offline
        self.on_load_offline = on_load_offline
        self.is_offline_loaded = is_offline_loaded
        self.on_toggle_pause = on_toggle_pause
        self.is_paused = is_paused
        self.on_snooze_timer = on_snooze_timer
        self.on_quit = on_quit

        self._settings_win: tk.Toplevel | None = None
        self._history_win: tk.Toplevel | None = None
        self._wizard = None
        self._icon: pystray.Icon | None = None
        self._tk_icons: list[ImageTk.PhotoImage] = []
        _configure_dark_style(root)

    def _quota_menu_label(self, _item: pystray.MenuItem) -> str:
        em = self.get_config().engine_mode
        s = get_usage_summary()
        if em == "offline":
            return "Mode: 100% Offline (Unlimited)"
        if em == "hybrid":
            return f"Hybrid: Local Speech (∞)  |  Cleanup: {s['llm_remaining']}/{s['llm_limit']} left"
        return (
            f"Speech (STT): {s['daily_remaining']}/{s['daily_limit']} left  |  "
            f"Cleanup (LLM): {s['llm_remaining']}/{s['llm_limit']} left"
        )

    def _timers_menu_items(self) -> list[pystray.MenuItem]:
        timers = self.get_timers() if self.get_timers else []
        if not timers:
            return [pystray.MenuItem("No active timers", None, enabled=False)]
        def _make_cancel_cb(timer_id: str) -> Callable[[], None]:
            return lambda: self.on_cancel_timer(timer_id) if self.on_cancel_timer else None

        items: list[pystray.MenuItem] = []
        for t in timers:
            preview = (t.message[:28] + "...") if len(t.message) > 28 else t.message
            items.append(
                pystray.MenuItem(
                    f"Cancel ({t.label}): {preview}",
                    _make_cancel_cb(t.id),
                )
            )
        return items

    def start(self) -> None:
        menu = pystray.Menu(
            pystray.MenuItem(f"HyperH v{__version__}", None, enabled=False),
            pystray.MenuItem(self._quota_menu_label, None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Settings...",
                lambda: self.pill.run_on_ui(self._open_settings),
                default=True,
            ),
            pystray.MenuItem(
                "Setup Wizard...",
                lambda: self.pill.run_on_ui(self.open_setup_wizard),
            ),
            pystray.MenuItem("History && Usage...", lambda: self.pill.run_on_ui(self._open_history)),
            pystray.MenuItem(
                "Pause Hotkeys",
                lambda: self.on_toggle_pause() if self.on_toggle_pause else None,
                checked=lambda _item: bool(self.is_paused and self.is_paused()),
            ),
            pystray.MenuItem(
                "Active Timers",
                pystray.Menu(lambda: self._timers_menu_items()),
            ),
            pystray.MenuItem(
                "Retry Last Recording",
                lambda: threading.Thread(target=self.on_retry_failed, daemon=True).start(),
            ),
            pystray.MenuItem("Open Config File", self._open_config_file),
            pystray.MenuItem("Open Log File", self._open_log_file),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", self._handle_quit),
        )
        self._icon = pystray.Icon("HyperH", _create_tray_image(), "HyperH Voice Dictation", menu)
        threading.Thread(target=self._icon.run, name="HyperHTray", daemon=True).start()

    def stop(self) -> None:
        if self._icon is not None:
            self._icon.stop()
            self._icon = None

    def _apply_window_chrome(self, win: tk.Toplevel, title: str, width: int, height: int) -> None:
        win.title(title)
        win.configure(bg=_BG)
        sw = win.winfo_screenwidth()
        sh = win.winfo_screenheight()
        x = (sw - width) // 2
        y = (sh - height) // 2
        win.geometry(f"{width}x{height}+{x}+{y}")
        if not self._tk_icons:
            self._tk_icons = [
                ImageTk.PhotoImage(_create_tray_image(sz))
                for sz in (256, 64, 48, 32, 16)
            ]
        self.root.iconphoto(True, *self._tk_icons)
        _apply_dark_titlebar(win)
        # Explicitly set 48x48 ICON_BIG via Win32 LoadImageW so Windows 11 taskbar never stretches a 16/32px icon
        base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
        ico_path = base_dir / "assets" / "hyperh_logo.ico"
        if ico_path.exists():
            try:
                win.update_idletasks()
                hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
                h_big = ctypes.windll.user32.LoadImageW(
                    None, str(ico_path), 1, 64, 64, 0x00000010
                )
                if h_big:
                    ctypes.windll.user32.SendMessageW(hwnd, 0x0080, 1, h_big)  # WM_SETICON, ICON_BIG
                    win.bind(
                        "<Destroy>",
                        lambda e, h=h_big: ctypes.windll.user32.DestroyIcon(h)
                        if e.widget is win
                        else None,
                        add="+",
                    )
            except (AttributeError, OSError, tk.TclError):
                pass  # icon handle unavailable

    def _open_config_file(self) -> None:
        if not CONFIG_PATH.exists():
            save_config(self.get_config())
        os.startfile(str(CONFIG_PATH))

    def _open_log_file(self) -> None:
        log_path = CONFIG_DIR / "hyperh.log"
        if not log_path.exists():
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.touch()
        os.startfile(str(log_path))

    def _handle_quit(self) -> None:
        self.stop()
        self.pill.run_on_ui(self.on_quit)

    def open_setup_wizard(self) -> None:
        from src.ui_setup import SetupWizard

        if self._wizard is None:
            self._wizard = SetupWizard(
                root=self.root,
                pill=self.pill,
                get_config=self.get_config,
                apply_chrome=self._apply_window_chrome,
                on_complete=self.on_config_saved,
                on_unload_offline=self.on_unload_offline,
            )
        self._wizard.show()

    def _open_settings(self) -> None:
        if self._settings_win is not None and self._settings_win.winfo_exists():
            self._settings_win.lift()
            self._settings_win.focus_force()
            return

        cfg = self.get_config()
        win = tk.Toplevel(self.root)
        self._settings_win = win
        self._apply_window_chrome(win, "HyperH Settings", 600, 700)
        win.minsize(585, 580)

        # Style dropdown listbox colors globally for this Tk root
        self.root.option_add("*TCombobox*Listbox.background", _SURFACE)
        self.root.option_add("*TCombobox*Listbox.foreground", _TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", _SURFACE_HOVER)
        self.root.option_add("*TCombobox*Listbox.selectForeground", _CYAN)

        outer = ttk.Frame(win, style="Dark.TFrame", padding=(18, 14))
        outer.pack(fill="both", expand=True)

        # Header (fixed top)
        header = ttk.Frame(outer, style="Dark.TFrame")
        header.pack(fill="x", pady=(0, 10))
        ttk.Label(header, text="HyperH", style="Title.TLabel").pack(side="left")
        ttk.Label(header, text=f"v{__version__}", style="Badge.TLabel").pack(
            side="left", padx=(8, 0), pady=(2, 0)
        )
        ttk.Label(
            header,
            text="Weightless voice dictation",
            style="Sub.TLabel",
        ).pack(side="right", pady=(4, 0))

        # Fixed bottom footer (Load Model / Save & Apply / Cancel + validation error)
        status_var = tk.StringVar(value="")
        footer_wrap = ttk.Frame(outer, style="Dark.TFrame")
        footer_wrap.pack(side="bottom", fill="x", pady=(8, 0))
        status_lbl = tk.Label(
            footer_wrap,
            textvariable=status_var,
            bg=_BG,
            fg="#F87171",
            font=("Segoe UI", 8, "bold"),
            wraplength=500,
            justify="left",
            anchor="w",
        )
        status_lbl.pack(fill="x", pady=(0, 4))
        btn_row = ttk.Frame(footer_wrap, style="Dark.TFrame")
        btn_row.pack(fill="x")

        # Non-scrolling top container: Quota strip + 3 clean Tabs (no clipping or overload)
        body = ttk.Frame(outer, style="Dark.TFrame")
        body.pack(fill="both", expand=True)

        # Compact Dual-Quota strip inside Settings (Active models + collapsible per-model table)
        summary = get_usage_summary()
        model_rows = get_model_rate_statuses(
            cfg.stt_model,
            cfg.llm_model,
            engine_mode=cfg.engine_mode,
            offline_stt_model=cfg.offline_stt_model,
            offline_llm_model=cfg.offline_llm_model,
        )
        active_stt_row = next(
            (r for r in model_rows if r["role"] == "STT" and r.get("active")), model_rows[0]
        )
        active_llm_row = next(
            (r for r in model_rows if r["role"] == "LLM" and r.get("active")), model_rows[-1]
        )
        stt_line, stt_pct, stt_col = _format_quota_line("Speech", active_stt_row)
        llm_line, llm_pct, llm_col = _format_quota_line("Formatter", active_llm_row)

        # Preserve fallback from global summary when no per-model call yet
        if active_stt_row.get("limit") is None and not active_stt_row.get("local"):
            stt_limit = max(1, summary["daily_limit"])
            stt_used = max(0, stt_limit - summary["daily_remaining"])
            stt_pct = min(1.0, stt_used / stt_limit)
            stt_line = (
                f"Speech ({cfg.stt_model}): {stt_used}/{stt_limit} used · "
                f"{summary['daily_remaining']} left ({active_stt_row['status']})"
            )
        if active_llm_row.get("limit") is None and not active_llm_row.get("local"):
            llm_limit = max(1, summary["llm_limit"])
            llm_used = max(0, llm_limit - summary["llm_remaining"])
            llm_pct = min(1.0, llm_used / llm_limit)
            llm_line = (
                f"Formatter ({cfg.llm_model}): {llm_used}/{llm_limit} used · "
                f"{summary['llm_remaining']} left ({active_llm_row['status']})"
            )

        quota_strip = tk.Frame(
            body, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=12, pady=8
        )
        quota_strip.pack(fill="x", pady=(0, 10))
        q_top = ttk.Frame(quota_strip, style="Card.TFrame")
        q_top.pack(fill="x", pady=(0, 5))

        limits_panel = tk.Frame(
            quota_strip, bg=_BG, highlightbackground=_BORDER, highlightthickness=1, padx=6, pady=4
        )
        limits_open = {"shown": False}

        def _toggle_limits() -> None:
            if limits_open["shown"]:
                limits_panel.pack_forget()
                limits_btn.configure(text="Limits ▾")
                limits_open["shown"] = False
            else:
                _populate_limits_table(limits_panel, model_rows)
                limits_panel.pack(fill="x", pady=(8, 0))
                limits_btn.configure(text="Limits ▴")
                limits_open["shown"] = True

        # Pack right-side buttons BEFORE the expanding label so buttons never clip
        ttk.Button(
            q_top, text="History", style="Mini.TButton", command=self._open_history
        ).pack(side="right")
        limits_btn = ttk.Button(
            q_top, text="Limits ▾", style="Mini.TButton", command=_toggle_limits
        )
        limits_btn.pack(side="right", padx=(0, 6))
        tk.Label(
            q_top,
            text=stt_line,
            bg=_SURFACE,
            fg=_TEXT if stt_col in (_CYAN, "#22C55E") else stt_col,
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        ).pack(side="left", fill="x", expand=True)

        q_bar = tk.Canvas(quota_strip, height=5, bg=_BG, highlightthickness=0)
        q_bar.pack(fill="x", pady=(0, 7))
        _bind_progress_bar(q_bar, stt_pct, stt_col, height=5)

        tk.Label(
            quota_strip,
            text=llm_line,
            bg=_SURFACE,
            fg=_TEXT if llm_col in (_CYAN, "#22C55E") else llm_col,
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        ).pack(anchor="w", pady=(0, 4))
        l_bar = tk.Canvas(quota_strip, height=5, bg=_BG, highlightthickness=0)
        l_bar.pack(fill="x")
        _bind_progress_bar(l_bar, llm_pct, "#FF9248" if llm_col == _CYAN else llm_col, height=5)

        tabs = ttk.Notebook(body, style="Dark.TNotebook")
        tabs.pack(fill="both", expand=True)
        tab_general = ttk.Frame(tabs, style="Dark.TFrame", padding=(2, 10, 2, 2))
        tab_models = ttk.Frame(tabs, style="Dark.TFrame", padding=(2, 10, 2, 2))
        tab_dict = ttk.Frame(tabs, style="Dark.TFrame", padding=(2, 10, 2, 2))
        tabs.add(tab_general, text="  General  ")
        tabs.add(tab_models, text="  Models & Local  ")
        tabs.add(tab_dict, text="  Dictionary & Snippets  ")

        # ---------------- TAB 1: General (Connection, Hotkeys, Mic, Behavior) ----------------
        ttk.Label(tab_general, text="CONNECTION & HOTKEY", style="Section.TLabel").pack(
            anchor="w", pady=(0, 5)
        )
        card1 = tk.Frame(
            tab_general, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=12, pady=10
        )
        card1.pack(fill="x", pady=(0, 12))
        card1.columnconfigure(1, weight=1)

        ttk.Label(card1, text="Groq API Key", style="Field.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 12), pady=5
        )
        api_row = ttk.Frame(card1, style="Card.TFrame")
        api_row.grid(row=0, column=1, sticky="ew", pady=5)
        api_row.columnconfigure(0, weight=1)
        api_var = tk.StringVar(value=cfg.groq_api_key)
        api_entry = ttk.Entry(api_row, textvariable=api_var, show="*", style="Dark.TEntry")
        api_entry.grid(row=0, column=0, sticky="ew")

        showing = {"on": False}

        def _toggle_key() -> None:
            showing["on"] = not showing["on"]
            api_entry.configure(show="" if showing["on"] else "*")
            toggle_btn.configure(text="Hide" if showing["on"] else "Show")

        toggle_btn = ttk.Button(api_row, text="Show", style="Mini.TButton", command=_toggle_key)
        toggle_btn.grid(row=0, column=1, padx=(6, 0))

        def _verify_settings_key() -> None:
            from src.ui_setup import verify_groq_api_key

            verify_btn.configure(text="Checking...")
            key_val = api_var.get().strip()

            def _worker() -> None:
                ok, msg = verify_groq_api_key(key_val)

                def _ui() -> None:
                    if not win.winfo_exists():
                        return
                    verify_btn.configure(text="Verify")
                    status_lbl.configure(fg="#22C55E" if ok else "#F87171")
                    status_var.set(msg)

                self.pill.run_on_ui(_ui)

            threading.Thread(target=_worker, daemon=True).start()

        verify_btn = ttk.Button(
            api_row, text="Verify", style="Mini.TButton", command=_verify_settings_key
        )
        verify_btn.grid(row=0, column=2, padx=(6, 0))

        ttk.Label(card1, text="Hotkey", style="Field.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 12), pady=5
        )
        hk_row = ttk.Frame(card1, style="Card.TFrame")
        hk_row.grid(row=1, column=1, sticky="ew", pady=5)
        hk_row.columnconfigure(0, weight=1)
        hotkey_var = tk.StringVar(value=cfg.hotkey)
        captured_vk: dict[str, int | None] = {"vk": cfg.hotkey_vk}
        hk_cb = ttk.Combobox(
            hk_row,
            textvariable=hotkey_var,
            values=sorted(HOTKEY_VK_MAP.keys()),
            state="readonly",
            style="Dark.TCombobox",
        )
        hk_cb.grid(row=0, column=0, sticky="ew")
        hk_cb.bind("<<ComboboxSelected>>", lambda _e: captured_vk.__setitem__("vk", None))

        def _capture_hotkey() -> None:
            bind_btn.configure(text="Esc=Cancel")
            vk_rev = {vk: name for name, vk in HOTKEY_VK_MAP.items()}

            def _on_key(ev: tk.Event[tk.Misc]) -> str:
                win.unbind("<KeyPress>")
                bind_btn.configure(text="Press Key")
                if getattr(ev, "keysym", "") == "Escape":
                    return "break"
                vk = int(getattr(ev, "keycode", 0) or 0)
                if vk in vk_rev:
                    hotkey_var.set(vk_rev[vk])
                    captured_vk["vk"] = None
                elif vk > 0:
                    key_name = (getattr(ev, "keysym", "") or f"vk_{vk}").lower()
                    hotkey_var.set(key_name)
                    captured_vk["vk"] = vk
                return "break"

            win.bind("<KeyPress>", _on_key)

        bind_btn = ttk.Button(
            hk_row, text="Press Key", style="Mini.TButton", command=_capture_hotkey
        )
        bind_btn.grid(row=0, column=1, padx=(6, 0))

        ttk.Label(card1, text="Rewrite Hotkey", style="Field.TLabel").grid(
            row=2, column=0, sticky="w", padx=(0, 12), pady=5
        )
        rw_var = tk.StringVar(value=cfg.rewrite_hotkey)
        ttk.Combobox(
            card1,
            textvariable=rw_var,
            values=list(REWRITE_HOTKEY_PRESETS),
            style="Dark.TCombobox",
        ).grid(row=2, column=1, sticky="ew", pady=5)

        ttk.Label(card1, text="Microphone", style="Field.TLabel").grid(
            row=3, column=0, sticky="w", padx=(0, 12), pady=5
        )
        devices = list_input_devices()
        mic_labels = ["System Default"] + [f"{d['index']}: {d['name']}" for d in devices]
        current_mic = "System Default"
        if cfg.audio_device is not None:
            for d in devices:
                if d["index"] == cfg.audio_device or d["name"] == cfg.audio_device:
                    current_mic = f"{d['index']}: {d['name']}"
                    break
        mic_var = tk.StringVar(value=current_mic)
        ttk.Combobox(
            card1,
            textvariable=mic_var,
            values=mic_labels,
            state="readonly",
            style="Dark.TCombobox",
        ).grid(row=3, column=1, sticky="ew", pady=5)

        ttk.Label(card1, text="Language", style="Field.TLabel").grid(
            row=4, column=0, sticky="w", padx=(0, 12), pady=5
        )
        lang_var = tk.StringVar(value=cfg.language)
        ttk.Combobox(
            card1,
            textvariable=lang_var,
            values=["en", "auto", "es", "fr", "de", "pt", "hi", "bn", "ja", "ko", "zh"],
            style="Dark.TCombobox",
        ).grid(row=4, column=1, sticky="ew", pady=5)

        ttk.Label(tab_general, text="BEHAVIOR", style="Section.TLabel").pack(
            anchor="w", pady=(0, 5)
        )
        card_beh = tk.Frame(
            tab_general, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=12, pady=8
        )
        card_beh.pack(fill="x")
        restore_var = tk.BooleanVar(value=cfg.restore_clipboard)
        ttk.Checkbutton(
            card_beh,
            text="Restore previous clipboard after pasting",
            variable=restore_var,
            style="Dark.TCheckbutton",
        ).pack(anchor="w", pady=2)
        vc_var = tk.BooleanVar(value=cfg.voice_commands_enabled)
        ttk.Checkbutton(
            card_beh,
            text="Enable voice commands (new line, press enter, press tab)",
            variable=vc_var,
            style="Dark.TCheckbutton",
        ).pack(anchor="w", pady=2)
        ai_var = tk.BooleanVar(value=cfg.ai_commands_enabled)
        ttk.Checkbutton(
            card_beh,
            text="Enable AI commands (Hey Hyper / ask Hyper / improve prompt)",
            variable=ai_var,
            style="Dark.TCheckbutton",
        ).pack(anchor="w", pady=2)
        bypass_var = tk.BooleanVar(value=cfg.smart_llm_bypass)
        ttk.Checkbutton(
            card_beh,
            text="Skip AI formatter on short clean phrases (<7 words, saves quota)",
            variable=bypass_var,
            style="Dark.TCheckbutton",
        ).pack(anchor="w", pady=2)

        llm_ring_var = tk.StringVar(value=cfg.pill_llm_quota_color or "#38BDF8")
        stt_ring_var = tk.StringVar(value=cfg.pill_stt_quota_color or "#22C55E")
        ring_row = ttk.Frame(card_beh, style="Dark.TFrame")
        ring_row.pack(fill="x", pady=(8, 2))
        ttk.Label(ring_row, text="Pill Quota Ring Colors:", style="Muted.TLabel").pack(side="left", padx=(0, 10))

        def _ask_dark_color(title_txt: str, initial_hex: str) -> str | None:
            dlg = tk.Toplevel(win)
            dlg.title(f"HyperH — {title_txt}")
            dlg.configure(bg=_BG)
            dlg.resizable(False, False)
            dlg.transient(win)
            dlg.grab_set()
            _apply_dark_titlebar(dlg)

            result: list[str | None] = [None]
            cur = (initial_hex or "#38BDF8").strip().upper()
            if not (cur.startswith("#") and len(cur) == 7):
                cur = "#38BDF8"
            try:
                r0, g0, b0 = int(cur[1:3], 16), int(cur[3:5], 16), int(cur[5:7], 16)
            except ValueError:
                r0, g0, b0 = 56, 189, 248

            r_var, g_var, b_var = tk.IntVar(value=r0), tk.IntVar(value=g0), tk.IntVar(value=b0)
            hex_var = tk.StringVar(value=cur)

            wrap = tk.Frame(dlg, bg=_BG, padx=16, pady=14)
            wrap.pack(fill="both", expand=True)

            tk.Label(
                wrap, text=title_txt.upper(), bg=_BG, fg=_CYAN, font=("Segoe UI Semibold", 9)
            ).pack(anchor="w", pady=(0, 8))

            swatches = (
                "#38BDF8", "#22C55E", "#FE6807", "#FF9248", "#A855F7", "#F43F5E",
                "#FACC15", "#2DD4BF", "#60A5FA", "#EC4899", "#F8FAFC", "#94A3B8",
            )
            grid_f = tk.Frame(wrap, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=8, pady=8)
            grid_f.pack(fill="x", pady=(0, 10))

            preview = tk.Label(wrap, width=10, height=2, bg=cur, relief="solid", bd=1)

            def _sync_from_rgb(*_a: object) -> None:
                hx = f"#{r_var.get():02X}{g_var.get():02X}{b_var.get():02X}"
                hex_var.set(hx)
                preview.configure(bg=hx)

            def _set_hex(hx: str) -> None:
                c = hx.strip().lstrip("#")
                if len(c) == 6:
                    try:
                        r_var.set(int(c[0:2], 16))
                        g_var.set(int(c[2:4], 16))
                        b_var.set(int(c[4:6], 16))
                        _sync_from_rgb()
                    except ValueError:
                        pass

            for idx, sw in enumerate(swatches):
                btn_sw = tk.Label(
                    grid_f,
                    width=3,
                    height=1,
                    bg=sw,
                    highlightbackground=_BORDER,
                    highlightthickness=1,
                    cursor="hand2",
                )
                btn_sw.grid(row=idx // 6, column=idx % 6, padx=4, pady=4)
                btn_sw.bind("<Button-1>", lambda _e, s_hex=sw: _set_hex(s_hex))

            sliders_f = tk.Frame(wrap, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=10, pady=8)
            sliders_f.pack(fill="x", pady=(0, 10))
            for ch_name, ch_var in (("R", r_var), ("G", g_var), ("B", b_var)):
                row_s = tk.Frame(sliders_f, bg=_SURFACE)
                row_s.pack(fill="x", pady=2)
                tk.Label(row_s, text=ch_name, width=2, bg=_SURFACE, fg=_MUTED, font=("Consolas", 9, "bold")).pack(side="left")
                tk.Scale(
                    row_s,
                    from_=0,
                    to=255,
                    orient="horizontal",
                    variable=ch_var,
                    command=lambda _v: _sync_from_rgb(),
                    showvalue=False,
                    bg=_SURFACE,
                    fg=_TEXT,
                    troughcolor=_BG,
                    highlightthickness=0,
                    activebackground=_CYAN,
                    length=170,
                ).pack(side="left", padx=6)

            bot_f = tk.Frame(wrap, bg=_BG)
            bot_f.pack(fill="x", pady=(0, 10))
            preview.pack(in_=bot_f, side="left", padx=(0, 10))
            ent = ttk.Entry(bot_f, textvariable=hex_var, width=10, style="Dark.TEntry", font=("Consolas", 10))
            ent.pack(side="left", ipady=3)
            ent.bind("<Return>", lambda _e: _set_hex(hex_var.get()))
            ent.bind("<FocusOut>", lambda _e: _set_hex(hex_var.get()))

            actions_f = tk.Frame(wrap, bg=_BG)
            actions_f.pack(fill="x")

            def _ok() -> None:
                _set_hex(hex_var.get())
                result[0] = hex_var.get().strip().upper()
                dlg.destroy()

            ttk.Button(actions_f, text="Cancel", style="Dark.TButton", command=dlg.destroy).pack(side="right", padx=(6, 0))
            ttk.Button(actions_f, text="Apply Color", style="Accent.TButton", command=_ok).pack(side="right")

            dlg.update_idletasks()
            x = win.winfo_rootx() + max(20, (win.winfo_width() - dlg.winfo_width()) // 2)
            y = win.winfo_rooty() + max(20, (win.winfo_height() - dlg.winfo_height()) // 2)
            dlg.geometry(f"+{x}+{y}")
            win.wait_window(dlg)
            return result[0]

        def _make_color_picker(label_txt: str, var: tk.StringVar) -> None:
            ttk.Label(ring_row, text=label_txt, style="Muted.TLabel").pack(side="left", padx=(4, 5))
            swatch = tk.Label(
                ring_row,
                width=2,
                bg=var.get(),
                relief="solid",
                bd=1,
                cursor="hand2",
            )
            swatch.pack(side="left", padx=(0, 4))

            def _pick(_e: object = None) -> None:
                picked = _ask_dark_color(f"Choose {label_txt} Color", var.get())
                if picked:
                    var.set(picked)
                    try:
                        swatch.configure(bg=picked)
                    except tk.TclError:
                        pass

            swatch.bind("<Button-1>", _pick)
            ttk.Button(ring_row, text="Pick", style="Dark.TButton", command=_pick).pack(side="left", padx=(0, 10))

        _make_color_picker("Left (LLM)", llm_ring_var)
        _make_color_picker("Right (STT)", stt_ring_var)

        # ---------------- TAB 2: Models & Local ----------------
        ttk.Label(tab_models, text="SELECTED MODELS & STYLE", style="Section.TLabel").pack(
            anchor="w", pady=(0, 5)
        )
        card2 = tk.Frame(
            tab_models, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=12, pady=10
        )
        card2.pack(fill="x", pady=(0, 12))
        card2.columnconfigure(1, weight=1)

        ttk.Label(card2, text="Engine Mode", style="Field.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 12), pady=5
        )
        engine_labels = {
            "Cloud (Groq Free Tier)": "cloud",
            "Hybrid (Local STT + Cloud LLM)": "hybrid",
            "Offline (100% Local)": "offline",
        }
        engine_rev = {v: k for k, v in engine_labels.items()}
        engine_var = tk.StringVar(value=engine_rev.get(cfg.engine_mode, "Cloud (Groq Free Tier)"))
        engine_cb = ttk.Combobox(
            card2,
            textvariable=engine_var,
            values=list(engine_labels.keys()),
            state="readonly",
            style="Dark.TCombobox",
        )
        engine_cb.grid(row=0, column=1, sticky="ew", pady=5)

        ttk.Label(card2, text="App Mode", style="Field.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 12), pady=5
        )
        mode_var = tk.StringVar(value=cfg.mode_override)
        ttk.Combobox(
            card2,
            textvariable=mode_var,
            values=list(VALID_MODES),
            state="readonly",
            style="Dark.TCombobox",
        ).grid(row=1, column=1, sticky="ew", pady=5)

        ttk.Label(card2, text="Speech Model", style="Field.TLabel").grid(
            row=2, column=0, sticky="w", padx=(0, 12), pady=5
        )
        cloud_stt_options = {
            "whisper-large-v3-turbo (Fast)": "whisper-large-v3-turbo",
            "whisper-large-v3 (Accurate)": "whisper-large-v3",
        }
        cloud_stt_rev = {v: k for k, v in cloud_stt_options.items()}
        stt_var = tk.StringVar(value=cloud_stt_rev.get(cfg.stt_model, cfg.stt_model))
        stt_cb = ttk.Combobox(
            card2,
            textvariable=stt_var,
            values=list(cloud_stt_options.keys()),
            state="readonly",
            style="Dark.TCombobox",
        )
        stt_cb.grid(row=2, column=1, sticky="ew", pady=5)

        ttk.Label(card2, text="LLM Formatter", style="Field.TLabel").grid(
            row=3, column=0, sticky="w", padx=(0, 12), pady=5
        )
        cloud_llm_values = ["openai/gpt-oss-20b", "openai/gpt-oss-120b", "qwen/qwen3.8-27b"]
        llm_var = tk.StringVar(value=cfg.llm_model)
        llm_cb = ttk.Combobox(
            card2,
            textvariable=llm_var,
            values=cloud_llm_values,
            style="Dark.TCombobox",
        )
        llm_cb.grid(row=3, column=1, sticky="ew", pady=5)

        ttk.Label(card2, text="Custom Style Prompt", style="Field.TLabel").grid(
            row=4, column=0, sticky="w", padx=(0, 12), pady=5
        )
        custom_prompt_var = tk.StringVar(value=cfg.custom_prompt)
        custom_prompt_entry = ttk.Entry(
            card2, textvariable=custom_prompt_var, style="Dark.TEntry"
        )
        custom_prompt_entry.grid(row=4, column=1, sticky="ew", pady=5)
        get_custom_prompt = _bind_placeholder(
            custom_prompt_entry,
            custom_prompt_var,
            "Used when App Mode = custom (e.g. Write short executive bullets)",
        )

        # Offline Models & Downloader inside Tab 2
        ttk.Label(tab_models, text="OFFLINE MODELS (100% LOCAL)", style="Section.TLabel").pack(
            anchor="w", pady=(0, 5)
        )
        card_off = tk.Frame(
            tab_models, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=12, pady=10
        )
        card_off.pack(fill="x", pady=(0, 8))
        card_off.columnconfigure(1, weight=1)

        ttk.Label(card_off, text="Offline STT", style="Field.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 12), pady=5
        )
        off_stt_opts = {
            f"{spec.label} — {spec.disk_mb}MB": spec.id
            for spec in OFFLINE_STT_MODELS.values()
        }
        if cfg.offline_stt_model not in OFFLINE_STT_MODELS:
            off_stt_opts[f"Custom: {cfg.offline_stt_model}"] = cfg.offline_stt_model
        off_stt_rev = {v: k for k, v in off_stt_opts.items()}
        off_stt_var = tk.StringVar(value=off_stt_rev.get(cfg.offline_stt_model, next(iter(off_stt_opts.keys()))))
        off_stt_row = ttk.Frame(card_off, style="Card.TFrame")
        off_stt_row.grid(row=0, column=1, sticky="ew", pady=5)
        off_stt_row.columnconfigure(0, weight=1)
        off_stt_cb = ttk.Combobox(
            off_stt_row,
            textvariable=off_stt_var,
            values=list(off_stt_opts.keys()),
            state="readonly",
            style="Dark.TCombobox",
        )
        off_stt_cb.grid(row=0, column=0, sticky="ew")

        def _refresh_stt_btn(*_a: Any) -> None:
            if not win.winfo_exists():
                return
            mid = off_stt_opts.get(off_stt_var.get(), "base.en")
            if is_stt_model_downloaded(mid):
                off_stt_btn.configure(text="Uninstall", style="Danger.TButton")
            else:
                off_stt_btn.configure(text="Download", style="Mini.TButton")

        dl_pct_state = {"pct": 0}

        def _set_dl_progress(btn: ttk.Button, pct: int, done_mb: float, total_mb: float) -> None:
            def _ui() -> None:
                if not win.winfo_exists():
                    return
                dl_pct_state["pct"] = pct
                btn.configure(text=f"{pct}%")
                dl_status_var.set(f"Downloading: {pct}% ({done_mb:.0f} / {total_mb:.0f} MB)")
                dl_bar.coords(dl_fill, 0, 0, int(max(1, dl_bar.winfo_width()) * (pct / 100.0)), 5)
            self.pill.run_on_ui(_ui)

        def _clear_dl_progress() -> None:
            def _ui() -> None:
                if not win.winfo_exists():
                    return
                dl_pct_state["pct"] = 0
                dl_status_var.set("")
                dl_bar.coords(dl_fill, 0, 0, 0, 5)
            self.pill.run_on_ui(_ui)

        def _dl_stt() -> None:
            mid = off_stt_opts.get(off_stt_var.get(), "base.en")
            if is_stt_model_downloaded(mid):
                if self.on_unload_offline:
                    self.on_unload_offline()
                delete_stt_model(mid)
                _refresh_stt_btn()
                _sync_selected_models_for_engine()
                return
            off_stt_btn.configure(text="0%")
            def _worker() -> None:
                try:
                    download_stt_model(
                        mid,
                        on_progress=lambda p, d, t: _set_dl_progress(off_stt_btn, p, d, t),
                    )
                    _clear_dl_progress()
                    self.pill.run_on_ui(_refresh_stt_btn)
                    self.pill.run_on_ui(lambda: _sync_selected_models_for_engine() if win.winfo_exists() else None)
                except (OfflineEngineError, OSError, RuntimeError, ValueError) as exc:
                    _clear_dl_progress()
                    self.pill.run_on_ui(
                        lambda e=str(exc): (status_lbl.configure(fg="#F87171"), status_var.set(e[:72])) if win.winfo_exists() else None
                    )
                    self.pill.run_on_ui(_refresh_stt_btn)
            threading.Thread(target=_worker, daemon=True).start()

        off_stt_btn = ttk.Button(off_stt_row, text="Download", style="Mini.TButton", command=_dl_stt)
        off_stt_btn.grid(row=0, column=1, padx=(6, 0))
        off_stt_cb.bind("<<ComboboxSelected>>", _refresh_stt_btn)
        _refresh_stt_btn()

        ttk.Label(card_off, text="Custom HF STT", style="Field.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 12), pady=4
        )
        custom_stt_row = ttk.Frame(card_off, style="Card.TFrame")
        custom_stt_row.grid(row=1, column=1, sticky="ew", pady=4)
        custom_stt_row.columnconfigure(0, weight=1)
        custom_stt_var = tk.StringVar(value="")
        custom_stt_entry = ttk.Entry(custom_stt_row, textvariable=custom_stt_var, style="Dark.TEntry")
        custom_stt_entry.grid(row=0, column=0, sticky="ew")
        get_custom_stt = _bind_placeholder(
            custom_stt_entry,
            custom_stt_var,
            "Paste Hugging Face STT model link",
        )

        def _dl_custom_stt() -> None:
            raw_ref = get_custom_stt()
            try:
                norm = parse_hf_stt_ref(raw_ref)
            except (OfflineEngineError, ValueError) as exc:
                status_var.set(str(exc)[:68])
                return
            custom_stt_btn.configure(text="0%")
            def _worker() -> None:
                try:
                    download_stt_model(
                        norm,
                        on_progress=lambda p, d, t: _set_dl_progress(custom_stt_btn, p, d, t),
                    )
                    _clear_dl_progress()
                    def _done() -> None:
                        if not win.winfo_exists():
                            return
                        label = f"Custom: {norm}"
                        off_stt_opts[label] = norm
                        off_stt_cb.configure(values=list(off_stt_opts.keys()))
                        off_stt_var.set(label)
                        _refresh_stt_btn()
                        custom_stt_btn.configure(text="Ready", style="Ready.TButton")
                        _sync_selected_models_for_engine()
                    self.pill.run_on_ui(_done)
                except (OfflineEngineError, OSError, RuntimeError, ValueError) as exc:
                    _clear_dl_progress()
                    self.pill.run_on_ui(
                        lambda e=str(exc): (status_lbl.configure(fg="#F87171"), status_var.set(e[:72])) if win.winfo_exists() else None
                    )
                    self.pill.run_on_ui(lambda: custom_stt_btn.configure(text="Download") if win.winfo_exists() else None)
            threading.Thread(target=_worker, daemon=True).start()

        custom_stt_btn = ttk.Button(
            custom_stt_row, text="Download", style="Mini.TButton", command=_dl_custom_stt
        )
        custom_stt_btn.grid(row=0, column=1, padx=(6, 0))

        ttk.Label(card_off, text="Offline LLM", style="Field.TLabel").grid(
            row=2, column=0, sticky="w", padx=(0, 12), pady=5
        )
        off_llm_opts = {spec.label: spec.id for spec in OFFLINE_LLM_MODELS.values()}
        if cfg.offline_llm_model not in OFFLINE_LLM_MODELS:
            off_llm_opts[f"Custom: {cfg.offline_llm_model}"] = cfg.offline_llm_model
        off_llm_rev = {v: k for k, v in off_llm_opts.items()}
        off_llm_var = tk.StringVar(value=off_llm_rev.get(cfg.offline_llm_model, "Lite Rules Only (0 MB)"))
        off_llm_row = ttk.Frame(card_off, style="Card.TFrame")
        off_llm_row.grid(row=2, column=1, sticky="ew", pady=5)
        off_llm_row.columnconfigure(0, weight=1)
        off_llm_cb = ttk.Combobox(
            off_llm_row,
            textvariable=off_llm_var,
            values=list(off_llm_opts.keys()),
            state="readonly",
            style="Dark.TCombobox",
        )
        off_llm_cb.grid(row=0, column=0, sticky="ew")

        def _refresh_llm_btn(*_a: Any) -> None:
            if not win.winfo_exists():
                return
            mid = off_llm_opts.get(off_llm_var.get(), "none")
            if mid == "none":
                off_llm_btn.configure(text="Built-in", style="Ready.TButton")
            elif is_llm_model_downloaded(mid):
                off_llm_btn.configure(text="Uninstall", style="Danger.TButton")
            else:
                off_llm_btn.configure(text="Download", style="Mini.TButton")

        def _dl_llm() -> None:
            mid = off_llm_opts.get(off_llm_var.get(), "none")
            if mid == "none":
                return
            if is_llm_model_downloaded(mid):
                if self.on_unload_offline:
                    self.on_unload_offline()
                delete_llm_model(mid)
                _refresh_llm_btn()
                _sync_selected_models_for_engine()
                return
            off_llm_btn.configure(text="0%")
            def _worker() -> None:
                try:
                    download_llm_model(
                        mid,
                        on_progress=lambda p, d, t: _set_dl_progress(off_llm_btn, p, d, t),
                    )
                    _clear_dl_progress()
                    self.pill.run_on_ui(_refresh_llm_btn)
                    self.pill.run_on_ui(lambda: _sync_selected_models_for_engine() if win.winfo_exists() else None)
                except (OfflineEngineError, OSError, RuntimeError, ValueError) as exc:
                    _clear_dl_progress()
                    self.pill.run_on_ui(
                        lambda e=str(exc): (status_lbl.configure(fg="#F87171"), status_var.set(e[:72])) if win.winfo_exists() else None
                    )
                    self.pill.run_on_ui(_refresh_llm_btn)
            threading.Thread(target=_worker, daemon=True).start()

        off_llm_btn = ttk.Button(off_llm_row, text="Built-in", style="Mini.TButton", command=_dl_llm)
        off_llm_btn.grid(row=0, column=1, padx=(6, 0))
        off_llm_cb.bind("<<ComboboxSelected>>", _refresh_llm_btn)
        _refresh_llm_btn()

        ttk.Label(card_off, text="Custom HF GGUF", style="Field.TLabel").grid(
            row=3, column=0, sticky="w", padx=(0, 12), pady=4
        )
        custom_llm_row = ttk.Frame(card_off, style="Card.TFrame")
        custom_llm_row.grid(row=3, column=1, sticky="ew", pady=4)
        custom_llm_row.columnconfigure(0, weight=1)
        custom_llm_var = tk.StringVar(value="")
        custom_llm_entry = ttk.Entry(custom_llm_row, textvariable=custom_llm_var, style="Dark.TEntry")
        custom_llm_entry.grid(row=0, column=0, sticky="ew")
        get_custom_llm = _bind_placeholder(
            custom_llm_entry,
            custom_llm_var,
            "Paste Hugging Face .gguf LLM model link",
        )

        def _dl_custom_llm() -> None:
            raw_ref = get_custom_llm()
            try:
                repo_id, fname = parse_hf_gguf_ref(raw_ref)
            except (OfflineEngineError, ValueError) as exc:
                status_var.set(str(exc)[:68])
                return
            custom_llm_btn.configure(text="0%")
            def _worker() -> None:
                try:
                    download_llm_model(
                        f"{repo_id}/{fname}",
                        on_progress=lambda p, d, t: _set_dl_progress(custom_llm_btn, p, d, t),
                    )
                    _clear_dl_progress()
                    def _done() -> None:
                        if not win.winfo_exists():
                            return
                        full_id = f"{repo_id}/{fname}"
                        short = fname.split("/")[-1]
                        label = f"Custom: {short}"
                        off_llm_opts[label] = full_id
                        off_llm_cb.configure(values=list(off_llm_opts.keys()))
                        off_llm_var.set(label)
                        _refresh_llm_btn()
                        custom_llm_btn.configure(text="Ready", style="Ready.TButton")
                        _sync_selected_models_for_engine()
                    self.pill.run_on_ui(_done)
                except (OfflineEngineError, OSError, RuntimeError, ValueError) as exc:
                    _clear_dl_progress()
                    self.pill.run_on_ui(
                        lambda e=str(exc): (status_lbl.configure(fg="#F87171"), status_var.set(e[:72])) if win.winfo_exists() else None
                    )
                    self.pill.run_on_ui(lambda: custom_llm_btn.configure(text="Download") if win.winfo_exists() else None)
            threading.Thread(target=_worker, daemon=True).start()

        custom_llm_btn = ttk.Button(
            custom_llm_row, text="Download", style="Mini.TButton", command=_dl_custom_llm
        )
        custom_llm_btn.grid(row=0, column=1, padx=(6, 0))

        dl_status_var = tk.StringVar(value="")
        tk.Label(
            card_off,
            textvariable=dl_status_var,
            bg=_SURFACE,
            fg=_CYAN,
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        ).grid(row=4, column=0, columnspan=2, sticky="ew", pady=(6, 2))
        dl_bar = tk.Canvas(card_off, height=5, bg=_BG, highlightthickness=0)
        dl_bar.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        dl_fill = dl_bar.create_rectangle(0, 0, 0, 5, fill=_CYAN, outline="")
        dl_bar.bind(
            "<Configure>",
            lambda e: dl_bar.coords(dl_fill, 0, 0, int(e.width * (dl_pct_state["pct"] / 100.0)), 5),
        )

        tk.Label(
            card_off,
            text="Paste any Hugging Face CTranslate2 STT repo or .gguf URL above. Offline models add significant CPU/RAM load.",
            bg=_SURFACE,
            fg="#FDBA74",
            font=("Segoe UI", 8),
            wraplength=460,
            justify="left",
        ).grid(row=6, column=0, columnspan=2, sticky="w", pady=(2, 0))

        # ---------------- TAB 3: Dictionary, Snippets & Voice Cheat Sheet ----------------
        ttk.Label(
            tab_dict, text="CUSTOM DICTIONARY (COMMA-SEPARATED, OR WRONG => RIGHT)", style="Section.TLabel"
        ).pack(anchor="w", pady=(0, 5))
        dict_frame = tk.Frame(
            tab_dict, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=2, pady=2
        )
        dict_frame.pack(fill="x", pady=(0, 10))
        dict_text = tk.Text(
            dict_frame,
            height=4,
            wrap="word",
            bg=_SURFACE,
            fg=_TEXT,
            insertbackground=_CYAN,
            selectbackground=_SURFACE_HOVER,
            relief="flat",
            font=("Segoe UI", 9),
            padx=8,
            pady=6,
        )
        dict_text.insert("1.0", ", ".join(cfg.custom_dictionary))
        dict_text.pack(fill="x")

        ttk.Label(
            tab_dict, text="SNIPPETS (ONE PER LINE: TRIGGER => TEXT, USE \\n FOR NEW LINE)", style="Section.TLabel"
        ).pack(anchor="w", pady=(2, 5))
        snip_frame = tk.Frame(
            tab_dict, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=2, pady=2
        )
        snip_frame.pack(fill="x", pady=(0, 10))
        snip_text = tk.Text(
            snip_frame,
            height=4,
            wrap="word",
            bg=_SURFACE,
            fg=_TEXT,
            insertbackground=_CYAN,
            selectbackground=_SURFACE_HOVER,
            relief="flat",
            font=("Segoe UI", 9),
            padx=8,
            pady=6,
        )
        if cfg.snippets:
            snip_text.insert(
                "1.0",
                "\n".join(f"{k} => {v.replace(chr(10), r'\n')}" for k, v in cfg.snippets.items()),
            )
        snip_text.pack(fill="x")

        ttk.Label(tab_dict, text="VOICE CHEAT SHEET", style="Section.TLabel").pack(
            anchor="w", pady=(2, 5)
        )
        cheat_card = tk.Frame(
            tab_dict, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=12, pady=8
        )
        cheat_card.pack(fill="x")
        for title, hint in (
            ("Dictate / Hands-Free", f"Hold '{cfg.hotkey}' to speak, or double-tap to lock."),
            ("Highlight & Rewrite", f"Select text, hold '{cfg.rewrite_hotkey}', say edit instruction."),
            ("AI Ask-in-Flow", 'Say "Hey Hyper, ..." or inline "ask Hyper ... end".'),
            ("Voice Commands", '"new line", "new paragraph", "press enter", "press tab".'),
            ("Reminders (< 24h)", '"Hyper, remind me in 5 minutes" or "at 4:30 PM".'),
            ("Mode Switch", '"Hey Hyper, switch to code / email / chat / custom mode".'),
        ):
            r = ttk.Frame(cheat_card, style="Card.TFrame")
            r.pack(fill="x", pady=1)
            tk.Label(r, text=f"{title}:", bg=_SURFACE, fg=_CYAN, font=("Segoe UI", 8, "bold"), width=18, anchor="w").pack(side="left")
            tk.Label(r, text=hint, bg=_SURFACE, fg=_MUTED, font=("Segoe UI", 8), anchor="w").pack(side="left", fill="x", expand=True)

        def _refresh_load_btn(*_a: Any) -> None:
            if "load_btn" not in locals() and load_btn_ref[0] is None:
                return
            btn = load_btn_ref[0]
            if btn is None:
                return
            em = engine_labels.get(engine_var.get(), "cloud")
            if em not in ("offline", "hybrid"):
                btn.configure(text="Load Model", state="disabled")
                return
            chosen_off_stt = off_stt_opts.get(stt_var.get(), "")
            chosen_off_llm = (
                off_llm_opts.get(llm_var.get(), "none") if em == "offline" else "none"
            )
            if not chosen_off_stt or not is_stt_model_downloaded(chosen_off_stt):
                btn.configure(text="Load Model", state="disabled")
                return
            if self.is_offline_loaded and self.is_offline_loaded(chosen_off_stt, chosen_off_llm):
                btn.configure(text="Loaded ✓", state="normal")
            else:
                btn.configure(text="Load Model", state="normal")

        load_btn_ref: list[ttk.Button | None] = [None]

        def _sync_selected_models_for_engine(*_a: Any) -> None:
            """Update Speech Model & LLM Formatter dropdowns to match Cloud / Hybrid / Offline mode."""
            em = engine_labels.get(engine_var.get(), "cloud")
            if em in ("offline", "hybrid"):
                downloaded_stt = [
                    k for k, v in off_stt_opts.items() if is_stt_model_downloaded(v)
                ]
                if not downloaded_stt:
                    downloaded_stt = ["(Download an Offline STT model below)"]
                stt_cb.configure(values=downloaded_stt)
                stt_var.set(
                    off_stt_rev.get(cfg.offline_stt_model, downloaded_stt[0])
                    if off_stt_rev.get(cfg.offline_stt_model) in downloaded_stt
                    else downloaded_stt[0]
                )
            else:
                stt_cb.configure(values=list(cloud_stt_options.keys()))
                stt_var.set(cloud_stt_rev.get(cfg.stt_model, next(iter(cloud_stt_options.keys()))))

            if em == "offline":
                downloaded_llm = [
                    k for k, v in off_llm_opts.items() if is_llm_model_downloaded(v)
                ]
                llm_cb.configure(values=downloaded_llm, state="readonly")
                llm_var.set(
                    off_llm_rev.get(cfg.offline_llm_model, downloaded_llm[0])
                    if off_llm_rev.get(cfg.offline_llm_model) in downloaded_llm
                    else downloaded_llm[0]
                )
            else:
                llm_cb.configure(values=cloud_llm_values, state="normal")
                llm_var.set(cfg.llm_model)
            _refresh_load_btn()

        engine_cb.bind("<<ComboboxSelected>>", _sync_selected_models_for_engine)
        stt_cb.bind("<<ComboboxSelected>>", _refresh_load_btn, add="+")
        llm_cb.bind("<<ComboboxSelected>>", _refresh_load_btn, add="+")
        _sync_selected_models_for_engine()

        def _save() -> None:
            status_lbl.configure(fg="#F87171")
            hk_val = hotkey_var.get().strip() or "right_alt"
            rw_val = rw_var.get().strip() or "ctrl+alt+h"
            if hk_val.lower() == rw_val.lower():
                status_var.set("Hotkey and Rewrite Hotkey must be different keys.")
                return
            try:
                parse_hotkey_spec(rw_val)
            except ValueError as exc:
                status_var.set(str(exc))
                return
            chosen_engine = engine_labels.get(engine_var.get(), "cloud")
            if chosen_engine == "offline":
                chosen_off_stt = off_stt_opts.get(stt_var.get(), off_stt_opts.get(off_stt_var.get(), "base.en"))
                chosen_off_llm = off_llm_opts.get(llm_var.get(), off_llm_opts.get(off_llm_var.get(), "none"))
                chosen_stt = cfg.stt_model
                chosen_llm = cfg.llm_model
                if not is_stt_model_downloaded(chosen_off_stt):
                    status_var.set("Download an Offline STT model below first.")
                    return
            elif chosen_engine == "hybrid":
                chosen_off_stt = off_stt_opts.get(stt_var.get(), off_stt_opts.get(off_stt_var.get(), "base.en"))
                chosen_off_llm = off_llm_opts.get(off_llm_var.get(), cfg.offline_llm_model)
                chosen_stt = cfg.stt_model
                chosen_llm = llm_var.get().strip() or "openai/gpt-oss-20b"
                if not is_stt_model_downloaded(chosen_off_stt):
                    status_var.set("Download an Offline STT model below first.")
                    return
                cd = get_model_cooldown(chosen_llm)
                if cd and cd.get("is_daily"):
                    status_var.set(
                        f"{chosen_llm} hit today's limit (resets in {cd.get('reset_str', 'later')}). Choose another."
                    )
                    return
            else:
                chosen_off_stt = off_stt_opts.get(off_stt_var.get(), cfg.offline_stt_model)
                chosen_off_llm = off_llm_opts.get(off_llm_var.get(), cfg.offline_llm_model)
                chosen_stt = cloud_stt_options.get(stt_var.get(), cfg.stt_model)
                chosen_llm = llm_var.get().strip() or "openai/gpt-oss-20b"
                for chosen in (chosen_stt, chosen_llm):
                    cd = get_model_cooldown(chosen)
                    if cd and cd.get("is_daily"):
                        status_var.set(
                            f"{chosen} hit today's limit (resets in {cd.get('reset_str', 'later')}). Choose another."
                        )
                        return

            mic_choice = mic_var.get()
            selected_device: int | None = None
            if mic_choice != "System Default" and ":" in mic_choice:
                selected_device = int(mic_choice.split(":", 1)[0])

            raw_dict = dict_text.get("1.0", "end").strip()
            terms = [t.strip() for t in raw_dict.replace("\n", ",").split(",") if t.strip()]

            parsed_snippets: dict[str, str] = {}
            for line in snip_text.get("1.0", "end").splitlines():
                if "=>" in line:
                    trig, rep = line.split("=>", 1)
                    if trig.strip() and rep.strip():
                        parsed_snippets[trig.strip().lower()] = rep.strip().replace(r"\n", "\n")

            updated = HyperHConfig(
                engine_mode=chosen_engine,
                groq_api_key=api_var.get().strip(),
                stt_model=chosen_stt,
                llm_model=chosen_llm,
                offline_stt_model=chosen_off_stt,
                offline_llm_model=chosen_off_llm,
                hotkey=hotkey_var.get().strip() or "right_alt",
                hotkey_vk=captured_vk["vk"],
                rewrite_hotkey=rw_var.get().strip() or "ctrl+alt+h",
                double_tap_lock_ms=cfg.double_tap_lock_ms,
                language=lang_var.get().strip() or "en",
                custom_dictionary=terms,
                snippets=parsed_snippets,
                auto_app_mode=cfg.auto_app_mode,
                mode_override=mode_var.get().strip() or "auto",
                audio_device=selected_device,
                min_duration_ms=cfg.min_duration_ms,
                vad_aggressiveness=cfg.vad_aggressiveness,
                restore_clipboard=restore_var.get(),
                clipboard_restore_delay_ms=cfg.clipboard_restore_delay_ms,
                voice_commands_enabled=vc_var.get(),
                ai_commands_enabled=ai_var.get(),
                smart_llm_bypass=bypass_var.get(),
                custom_prompt=get_custom_prompt(),
                pill_llm_quota_color=llm_ring_var.get().strip() or "#38BDF8",
                pill_stt_quota_color=stt_ring_var.get().strip() or "#22C55E",
                setup_completed=True,
            )
            save_config(updated)
            self.on_config_saved(updated)
            win.destroy()

        def _load_selected_offline() -> None:
            if not self.on_load_offline:
                return
            em = engine_labels.get(engine_var.get(), "cloud")
            chosen_off_stt = off_stt_opts.get(stt_var.get(), "")
            chosen_off_llm = off_llm_opts.get(llm_var.get(), "none") if em == "offline" else "none"
            if not chosen_off_stt or not is_stt_model_downloaded(chosen_off_stt):
                status_var.set("Download an Offline STT model first.")
                return
            status_var.set("")
            load_btn.configure(text="Loading...", state="disabled")
            dl_status_var.set("Loading offline models into memory...")

            def _worker() -> None:
                try:
                    self.on_load_offline(  # type: ignore[misc]
                        chosen_off_stt,
                        chosen_off_llm,
                        lambda msg: self.pill.run_on_ui(
                            lambda m=msg: dl_status_var.set(m) if win.winfo_exists() else None
                        ),
                    )
                    self.pill.run_on_ui(
                        lambda: (
                            dl_status_var.set("Offline models loaded in memory ✓"),
                            _refresh_load_btn(),
                        )
                        if win.winfo_exists()
                        else None
                    )
                except (OfflineEngineError, OSError, RuntimeError, ValueError) as exc:
                    self.pill.run_on_ui(
                        lambda e=str(exc): (
                            status_lbl.configure(fg="#F87171"),
                            status_var.set(e[:72]),
                            dl_status_var.set(""),
                            _refresh_load_btn(),
                        )
                        if win.winfo_exists()
                        else None
                    )

            threading.Thread(target=_worker, daemon=True).start()

        load_btn = ttk.Button(
            btn_row,
            text="Load Model",
            style="Secondary.TButton",
            command=_load_selected_offline,
        )
        load_btn_ref[0] = load_btn
        load_btn.pack(side="left")
        _refresh_load_btn()

        ttk.Button(btn_row, text="Save & Apply", style="Primary.TButton", command=_save).pack(
            side="right"
        )
        ttk.Button(btn_row, text="Cancel", style="Secondary.TButton", command=win.destroy).pack(
            side="right", padx=(0, 8)
        )

    def _open_history(self) -> None:
        if self._history_win is not None and self._history_win.winfo_exists():
            self._history_win.lift()
            self._history_win.focus_force()
            return

        win = tk.Toplevel(self.root)
        self._history_win = win
        target_h = min(740, max(560, win.winfo_screenheight() - 90))
        self._apply_window_chrome(win, "HyperH History & Groq Usage", 700, target_h)
        win.minsize(640, 540)

        outer = ttk.Frame(win, style="Dark.TFrame", padding=(16, 14))
        outer.pack(fill="both", expand=True)

        cfg = self.get_config()
        summary = get_usage_summary()
        model_rows = get_model_rate_statuses(
            cfg.stt_model,
            cfg.llm_model,
            engine_mode=cfg.engine_mode,
            offline_stt_model=cfg.offline_stt_model,
            offline_llm_model=cfg.offline_llm_model,
        )
        stats_bar = tk.Frame(
            outer, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=12, pady=10
        )
        stats_bar.pack(fill="x", pady=(0, 10))
        for idx, (label, val) in enumerate(
            (
                ("Today", f"{summary['today_requests']} reqs"),
                ("Avg Speed", f"{summary['avg_wpm']} WPM"),
                ("Time Saved", f"{summary['time_saved_minutes']}m"),
                ("Words", str(summary["total_words"])),
                ("LLM Tokens", str(summary["total_tokens"])),
            )
        ):
            cell = ttk.Frame(stats_bar, style="Card.TFrame")
            cell.grid(row=0, column=idx, sticky="w", padx=(0, 20))
            ttk.Label(cell, text=label, style="Field.TLabel").pack(anchor="w")
            tk.Label(
                cell, text=val, bg=_SURFACE, fg=_CYAN, font=("Segoe UI", 10, "bold")
            ).pack(anchor="w")

        # Daily rate-limit progress bars (STT + LLM)
        stt_limit = max(1, summary["daily_limit"])
        stt_used = max(0, stt_limit - summary["daily_remaining"])
        stt_pct = min(1.0, stt_used / stt_limit)

        llm_limit = max(1, summary["llm_limit"])
        llm_used = max(0, llm_limit - summary["llm_remaining"])
        llm_pct = min(1.0, llm_used / llm_limit)

        quota_card = tk.Frame(
            outer, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=12, pady=8
        )
        quota_card.pack(fill="x", pady=(0, 12))
        stt_reset = f"  •  Resets in {summary['stt_reset']}" if summary["stt_reset"] else ""
        tk.Label(
            quota_card,
            text=f"Speech (STT): {stt_used} / {stt_limit} used ({summary['daily_remaining']} left){stt_reset}",
            bg=_SURFACE,
            fg=_MUTED,
            font=("Segoe UI", 8),
        ).pack(anchor="w", pady=(0, 4))
        bar_bg = tk.Canvas(quota_card, height=7, bg=_BG, highlightthickness=0)
        bar_bg.pack(fill="x", pady=(0, 6))
        _bind_progress_bar(bar_bg, stt_pct, _CYAN, height=7)

        llm_reset = f"  •  Resets in {summary['llm_reset']}" if summary["llm_reset"] else ""
        tk.Label(
            quota_card,
            text=f"Formatter (LLM): {llm_used} / {llm_limit} used ({summary['llm_remaining']} left){llm_reset}",
            bg=_SURFACE,
            fg=_MUTED,
            font=("Segoe UI", 8),
        ).pack(anchor="w", pady=(0, 4))
        llm_bg = tk.Canvas(quota_card, height=7, bg=_BG, highlightthickness=0)
        llm_bg.pack(fill="x")
        _bind_progress_bar(llm_bg, llm_pct, "#FF9248", height=7)

        ttk.Label(outer, text="MODEL RATE LIMITS (* = ACTIVE)", style="Section.TLabel").pack(
            anchor="w", pady=(0, 4)
        )
        limits_card = tk.Frame(
            outer, bg=_BG, highlightbackground=_BORDER, highlightthickness=1, padx=8, pady=6
        )
        limits_card.pack(fill="x", pady=(0, 10))
        _populate_limits_table(limits_card, model_rows)

        entries = read_recent_history(limit=30)

        # Pack footer BEFORE expanding text box so Copy Latest & Scratchpad never get clipped
        hist_footer = ttk.Frame(outer, style="Dark.TFrame")
        hist_footer.pack(side="bottom", fill="x", pady=(10, 0))
        copy_btn_ref: list[ttk.Button] = []

        def _copy_latest() -> None:
            if not entries:
                return
            set_clipboard_text(entries[0].formatted_text)
            if copy_btn_ref:
                copy_btn_ref[0].configure(text="Copied ✓")
                win.after(1500, lambda: copy_btn_ref[0].configure(text="Copy Latest") if win.winfo_exists() else None)

        copy_btn = ttk.Button(
            hist_footer, text="Copy Latest", style="Secondary.TButton", command=_copy_latest
        )
        copy_btn_ref.append(copy_btn)
        copy_btn.pack(side="left", anchor="s")

        clear_btn_ref: list[ttk.Button] = []

        def _clear_history() -> None:
            clear_history()
            entries.clear()
            box.configure(state="normal")
            box.delete("1.0", "end")
            box.insert("1.0", "History cleared.\n", "meta")
            box.configure(state="disabled")
            if clear_btn_ref:
                clear_btn_ref[0].configure(text="Cleared ✓")

        clear_btn = ttk.Button(
            hist_footer, text="Clear History", style="Secondary.TButton", command=_clear_history
        )
        clear_btn_ref.append(clear_btn)
        clear_btn.pack(side="left", anchor="s", padx=(8, 0))

        scratch_col = ttk.Frame(hist_footer, style="Dark.TFrame")
        scratch_col.pack(side="left", fill="x", expand=True, padx=(12, 0))
        ttk.Label(
            scratch_col, text="Test Scratchpad (click below & hold your hotkey to test):", style="Sub.TLabel"
        ).pack(anchor="w", pady=(0, 3))
        scratch_frame = tk.Frame(
            scratch_col, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=2, pady=2
        )
        scratch_frame.pack(fill="x")
        tk.Text(
            scratch_frame,
            height=2,
            wrap="word",
            bg=_SURFACE,
            fg=_TEXT,
            insertbackground=_CYAN,
            selectbackground=_SURFACE_HOVER,
            relief="flat",
            font=("Segoe UI", 9),
            padx=6,
            pady=4,
        ).pack(fill="x")

        box_wrap = tk.Frame(
            outer, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=2, pady=2
        )
        box_wrap.pack(fill="both", expand=True)
        box_scroll = ttk.Scrollbar(
            box_wrap, orient="vertical", style="Dark.Vertical.TScrollbar"
        )
        box_scroll.pack(side="right", fill="y")
        box = tk.Text(
            box_wrap,
            wrap="word",
            bg=_SURFACE,
            fg=_TEXT,
            selectbackground=_SURFACE_HOVER,
            relief="flat",
            font=("Segoe UI", 9),
            padx=10,
            pady=8,
            yscrollcommand=box_scroll.set,
        )
        box_scroll.configure(command=box.yview)
        box.tag_configure("meta", foreground=_CYAN, font=("Segoe UI", 8, "bold"))
        box.tag_configure("body", foreground=_TEXT, font=("Segoe UI", 9))
        box.pack(side="left", fill="both", expand=True)

        if not entries:
            box.insert(
                "1.0",
                "No dictations recorded yet.\nClick the Test Scratchpad below and hold your hotkey to try!",
                "meta",
            )
        else:
            for e in entries:
                try:
                    ts_local = (
                        datetime.fromisoformat(e.timestamp).astimezone().strftime("%b %d, %I:%M %p")
                    )
                except (ValueError, TypeError):
                    ts_local = e.timestamp
                box.insert(
                    "end",
                    f"[{ts_local}]  {e.app_mode} • {e.exe_name or 'unknown'} • "
                    f"{e.stt_latency_ms + e.llm_latency_ms}ms\n",
                    "meta",
                )
                box.insert("end", f"{e.formatted_text}\n\n", "body")
        box.configure(state="disabled")

    def show_reminder_popup(self, timer: ActiveTimer) -> None:
        """Show a dark #09080D + #FE6807 reminder popup with a Copy Message button."""
        try:
            import winsound
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except (ImportError, RuntimeError, OSError):
            pass  # audio alert optional

        if self._icon is not None:
            try:
                self._icon.notify(timer.message, "HyperH Reminder")
            except (OSError, RuntimeError, AttributeError):
                pass  # tray balloon optional

        def _open() -> None:
            win = tk.Toplevel(self.root)
            self._apply_window_chrome(win, "HyperH Reminder", 470, 320)
            # Position cleanly at bottom-right above taskbar without jumping to screen center
            try:
                sw = win.winfo_screenwidth()
                sh = win.winfo_screenheight()
                win.geometry(f"470x320+{max(0, sw - 495)}+{max(0, sh - 380)}")
            except tk.TclError:
                pass  # fallback to default geometry
            win.attributes("-topmost", True)
            win.minsize(380, 240)

            outer = ttk.Frame(win, style="Dark.TFrame", padding=(16, 14))
            outer.pack(fill="both", expand=True)

            hdr = ttk.Frame(outer, style="Dark.TFrame")
            hdr.pack(fill="x", pady=(0, 8))
            ttk.Label(hdr, text="Reminder", style="Title.TLabel").pack(side="left")
            ttk.Label(hdr, text=timer.label, style="Badge.TLabel").pack(
                side="left", padx=(8, 0), pady=(2, 0)
            )

            app_label = (timer.source_app or "").removesuffix(".exe").removesuffix(".EXE")
            if app_label or timer.source_title:
                title_short = (timer.source_title or "")[:36]
                if len(timer.source_title or "") > 36:
                    title_short += "..."
                ctx_text = f"App: {app_label}" if app_label else ""
                if title_short and title_short.lower() != app_label.lower():
                    ctx_text = f"{ctx_text} • {title_short}" if ctx_text else title_short
                tk.Label(
                    outer,
                    text=ctx_text,
                    bg=_BG,
                    fg=_CYAN,
                    font=("Segoe UI", 8, "bold"),
                    anchor="w",
                ).pack(fill="x", pady=(0, 8))

            # Pack footer buttons first so they are never pushed off-screen
            btn_row = ttk.Frame(outer, style="Dark.TFrame")
            btn_row.pack(side="bottom", fill="x", pady=(10, 0))

            def _copy_and_close() -> None:
                set_clipboard_text(timer.message)
                win.destroy()

            def _snooze_5m() -> None:
                if self.on_snooze_timer:
                    self.on_snooze_timer(timer, 300)
                win.destroy()

            ttk.Button(
                btn_row, text="Copy Message", style="Primary.TButton", command=_copy_and_close
            ).pack(side="right")
            if self.on_snooze_timer:
                ttk.Button(
                    btn_row, text="Snooze 5m", style="Secondary.TButton", command=_snooze_5m
                ).pack(side="right", padx=(0, 8))
            ttk.Button(
                btn_row, text="Dismiss", style="Secondary.TButton", command=win.destroy
            ).pack(side="right", padx=(0, 8))

            msg_box = tk.Frame(
                outer, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=2, pady=2
            )
            msg_box.pack(fill="both", expand=True)
            msg_text = tk.Text(
                msg_box,
                wrap="word",
                bg=_SURFACE,
                fg=_TEXT,
                selectbackground=_SURFACE_HOVER,
                relief="flat",
                font=("Segoe UI", 10),
                padx=10,
                pady=8,
            )
            msg_text.insert("1.0", timer.message)
            msg_text.configure(state="disabled")
            msg_text.pack(fill="both", expand=True)

        self.pill.run_on_ui(_open)
