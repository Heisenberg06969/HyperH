"""First-run onboarding & guided setup wizard for HyperH."""

from __future__ import annotations

import threading
import tkinter as tk
import webbrowser
from collections.abc import Callable
from dataclasses import replace
from tkinter import ttk

import httpx

from src import __version__
from src.audio import list_input_devices
from src.config import (
    HOTKEY_VK_MAP,
    REWRITE_HOTKEY_PRESETS,
    HyperHConfig,
    parse_hotkey_spec,
    save_config,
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
)
from src.ui_pill import FloatingPill

_BG = "#09080D"
_SURFACE = "#111017"
_SURFACE_HOVER = "#1A1822"
_BORDER = "#272433"
_TEXT = "#F8FAFC"
_MUTED = "#9CA3AF"
_ORANGE = "#FE6807"
_AMBER = "#FDBA74"
_GREEN = "#22C55E"
_RED = "#F87171"

_GROQ_KEYS_URL = "https://console.groq.com/keys"
_LANG_CHOICES = ("en", "auto", "es", "fr", "de", "pt", "hi", "bn", "ja", "ko", "zh")


def verify_groq_api_key(api_key: str, timeout: float = 8.0) -> tuple[bool, str]:
    """Verify a Groq API key against /openai/v1/models without consuming quota."""
    key = (api_key or "").strip()
    if not key:
        return False, "Paste a Groq API key first."
    if not key.startswith("gsk_"):
        return False, "Groq keys normally start with 'gsk_'."
    try:
        resp = httpx.get(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {key}"},
            timeout=timeout,
        )
        if resp.status_code == 200:
            return True, "API key verified ✓"
        if resp.status_code == 401:
            return False, "Invalid Groq API key (401)."
        return False, f"Groq returned HTTP {resp.status_code}."
    except (httpx.HTTPError, OSError, ValueError) as exc:
        return False, f"Network check failed: {str(exc)[:45]}"


class SetupWizard:
    """Three-step dark-themed onboarding wizard for non-technical users."""

    def __init__(
        self,
        *,
        root: tk.Tk,
        pill: FloatingPill,
        get_config: Callable[[], HyperHConfig],
        apply_chrome: Callable[[tk.Toplevel, str, int, int], None],
        on_complete: Callable[[HyperHConfig], None],
        on_unload_offline: Callable[[], None] | None = None,
    ) -> None:
        self.root = root
        self.pill = pill
        self.get_config = get_config
        self.apply_chrome = apply_chrome
        self.on_complete = on_complete
        self.on_unload_offline = on_unload_offline
        self._win: tk.Toplevel | None = None

    def show(self) -> None:
        if self._win is not None and self._win.winfo_exists():
            self._win.lift()
            self._win.focus_force()
            return

        cfg = self.get_config()
        win = tk.Toplevel(self.root)
        self._win = win
        self.apply_chrome(win, "HyperH — Welcome & Setup", 630, 675)
        win.minsize(590, 630)

        self.root.option_add("*TCombobox*Listbox.background", _SURFACE)
        self.root.option_add("*TCombobox*Listbox.foreground", _TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", _SURFACE_HOVER)
        self.root.option_add("*TCombobox*Listbox.selectForeground", _ORANGE)

        outer = ttk.Frame(win, style="Dark.TFrame", padding=(20, 16))
        outer.pack(fill="both", expand=True)

        # Header + Step Indicator
        header = ttk.Frame(outer, style="Dark.TFrame")
        header.pack(fill="x", pady=(0, 8))
        ttk.Label(header, text="Welcome to HyperH", style="Title.TLabel").pack(side="left")
        ttk.Label(header, text=f"v{__version__}", style="Badge.TLabel").pack(
            side="left", padx=(8, 0), pady=(2, 0)
        )
        step_lbl_var = tk.StringVar(value="Step 1 of 3")
        tk.Label(
            header, textvariable=step_lbl_var, bg=_BG, fg=_MUTED, font=("Segoe UI", 9, "bold")
        ).pack(side="right", pady=(3, 0))

        # 3-segment progress bar
        seg_row = tk.Frame(outer, bg=_BG, height=4)
        seg_row.pack(fill="x", pady=(0, 12))
        seg_row.columnconfigure((0, 1, 2), weight=1)
        segs: list[tk.Frame] = []
        for idx in range(3):
            seg = tk.Frame(seg_row, bg=_BORDER, height=4)
            seg.grid(row=0, column=idx, sticky="ew", padx=(0 if idx == 0 else 4, 0))
            segs.append(seg)

        # Footer anchored at bottom
        footer_wrap = ttk.Frame(outer, style="Dark.TFrame")
        footer_wrap.pack(side="bottom", fill="x", pady=(10, 0))

        status_var = tk.StringVar(value="")
        status_lbl = tk.Label(
            footer_wrap,
            textvariable=status_var,
            bg=_BG,
            fg=_RED,
            font=("Segoe UI", 8, "bold"),
            wraplength=560,
            justify="left",
            anchor="w",
        )
        status_lbl.pack(fill="x", pady=(0, 6))

        btn_row = ttk.Frame(footer_wrap, style="Dark.TFrame")
        btn_row.pack(fill="x")

        # Main step container
        stage = ttk.Frame(outer, style="Dark.TFrame")
        stage.pack(fill="both", expand=True)

        # Shared wizard state
        hotkey_var = tk.StringVar(value=cfg.hotkey)
        rw_var = tk.StringVar(value=cfg.rewrite_hotkey)
        lang_var = tk.StringVar(value=cfg.language)
        engine_var = tk.StringVar(value=cfg.engine_mode)
        api_var = tk.StringVar(value=cfg.effective_api_key())
        key_verify_var = tk.StringVar(value="")

        off_stt_opts = {
            f"{spec.label} — {spec.disk_mb} MB ({spec.ram_hint})": spec.id
            for spec in OFFLINE_STT_MODELS.values()
        }
        off_stt_rev = {v: k for k, v in off_stt_opts.items()}
        off_stt_var = tk.StringVar(
            value=off_stt_rev.get(cfg.offline_stt_model, next(iter(off_stt_opts.keys())))
        )

        off_llm_opts = {
            (f"{spec.label} ({spec.ram_hint})" if spec.id != "none" else spec.label): spec.id
            for spec in OFFLINE_LLM_MODELS.values()
        }
        off_llm_rev = {v: k for k, v in off_llm_opts.items()}
        off_llm_var = tk.StringVar(
            value=off_llm_rev.get(cfg.offline_llm_model, next(iter(off_llm_opts.keys())))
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

        # ---------------- STEP 1: Overview & Hotkeys ----------------
        step1 = ttk.Frame(stage, style="Dark.TFrame")
        intro_card = tk.Frame(
            step1, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=14, pady=12
        )
        intro_card.pack(fill="x", pady=(0, 12))
        tk.Label(
            intro_card,
            text="Weightless voice dictation anywhere on Windows",
            bg=_SURFACE,
            fg=_TEXT,
            font=("Segoe UI", 10, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            intro_card,
            text=(
                "Hold your hotkey, speak naturally, and release. HyperH removes filler words, "
                "fixes punctuation, numbers, and casing, then pastes clean text right where you type."
            ),
            bg=_SURFACE,
            fg=_MUTED,
            font=("Segoe UI", 9),
            wraplength=550,
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(4, 10))

        caps = (
            ("AI Ask-in-Flow", 'Say "Hey Hyper, ..." or inline "ask Hyper ... end" to draft or answer.'),
            ("Highlight & Rewrite", "Select any text, hold the Rewrite key, and speak how to edit or translate it."),
            ("Voice Commands & Lists", 'Say "new line", "press enter", "press tab", or spoken numbered lists.'),
            ("Voice Reminders", 'Say "Hyper, remind me in 10 minutes" for a popup & Windows notification.'),
        )
        for title, desc in caps:
            row = ttk.Frame(intro_card, style="Card.TFrame")
            row.pack(fill="x", pady=2)
            tk.Label(
                row, text="●", bg=_SURFACE, fg=_ORANGE, font=("Segoe UI", 8)
            ).pack(side="left", padx=(0, 6))
            tk.Label(
                row, text=f"{title}:", bg=_SURFACE, fg=_TEXT, font=("Segoe UI", 8, "bold")
            ).pack(side="left", padx=(0, 5))
            tk.Label(
                row,
                text=desc,
                bg=_SURFACE,
                fg=_MUTED,
                font=("Segoe UI", 8),
                wraplength=435,
                justify="left",
                anchor="w",
            ).pack(side="left", fill="x", expand=True)

        ttk.Label(step1, text="HOTKEYS & LANGUAGE", style="Section.TLabel").pack(
            anchor="w", pady=(0, 5)
        )
        hk_card = tk.Frame(
            step1, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=14, pady=12
        )
        hk_card.pack(fill="x")
        hk_card.columnconfigure(1, weight=1)

        ttk.Label(hk_card, text="Hold-to-Talk Key", style="Field.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 12), pady=5
        )
        ttk.Combobox(
            hk_card,
            textvariable=hotkey_var,
            values=sorted(HOTKEY_VK_MAP.keys()),
            state="readonly",
            style="Dark.TCombobox",
        ).grid(row=0, column=1, sticky="ew", pady=5)
        tk.Label(
            hk_card,
            text="Hold to talk, release to paste. Double-tap quickly to lock hands-free.",
            bg=_SURFACE,
            fg=_MUTED,
            font=("Segoe UI", 8),
            wraplength=390,
            justify="left",
            anchor="w",
        ).grid(row=1, column=1, sticky="w", pady=(0, 6))

        ttk.Label(hk_card, text="Rewrite Hotkey", style="Field.TLabel").grid(
            row=2, column=0, sticky="w", padx=(0, 12), pady=5
        )
        ttk.Combobox(
            hk_card,
            textvariable=rw_var,
            values=list(REWRITE_HOTKEY_PRESETS),
            style="Dark.TCombobox",
        ).grid(row=2, column=1, sticky="ew", pady=5)

        ttk.Label(hk_card, text="Language", style="Field.TLabel").grid(
            row=3, column=0, sticky="w", padx=(0, 12), pady=5
        )
        ttk.Combobox(
            hk_card,
            textvariable=lang_var,
            values=list(_LANG_CHOICES),
            style="Dark.TCombobox",
        ).grid(row=3, column=1, sticky="ew", pady=5)
        tk.Label(
            hk_card,
            text="Multi-language capable; English (en) delivers the highest accuracy and formatting quality.",
            bg=_SURFACE,
            fg=_AMBER,
            font=("Segoe UI", 8),
            wraplength=390,
            justify="left",
            anchor="w",
        ).grid(row=4, column=1, sticky="w", pady=(2, 0))

        # ---------------- STEP 2: Engine Mode + API Key / Offline Models ----------------
        step2 = ttk.Frame(stage, style="Dark.TFrame")
        ttk.Label(step2, text="CHOOSE YOUR ENGINE MODE", style="Section.TLabel").pack(
            anchor="w", pady=(0, 5)
        )

        mode_specs = (
            (
                "cloud",
                "Cloud Free Tier (Weightless — Recommended)",
                "< 40 MB RAM, highest accuracy & formatting (200 speech + 300 AI rewrites/day free via Groq).",
            ),
            (
                "hybrid",
                "Hybrid Engine (Local Speech + Cloud Brain)",
                "Unlimited private transcription on your CPU + Groq Cloud AI formatting (~300 rewrites/day).",
            ),
            (
                "offline",
                "100% Offline Mode (Unlimited, Zero Internet / API)",
                "Everything runs locally on your PC. Requires model downloads below.",
            ),
        )
        mode_cards: dict[str, tuple[tk.Frame, tk.Label]] = {}

        def _select_engine(val: str) -> None:
            engine_var.set(val)
            status_var.set("")
            for m_id, (card, dot) in mode_cards.items():
                selected = m_id == val
                card.configure(highlightbackground=_ORANGE if selected else _BORDER)
                dot.configure(text="◉" if selected else "○", fg=_ORANGE if selected else _MUTED)
            _sync_step2_panels()

        for m_id, m_title, m_desc in mode_specs:
            card = tk.Frame(
                step2,
                bg=_SURFACE,
                highlightbackground=_BORDER,
                highlightthickness=1,
                padx=12,
                pady=8,
                cursor="hand2",
            )
            card.pack(fill="x", pady=(0, 6))
            top = ttk.Frame(card, style="Card.TFrame")
            top.pack(fill="x")
            dot = tk.Label(top, text="○", bg=_SURFACE, fg=_MUTED, font=("Segoe UI", 10, "bold"))
            dot.pack(side="left", padx=(0, 8))
            title_lbl = tk.Label(
                top, text=m_title, bg=_SURFACE, fg=_TEXT, font=("Segoe UI", 9, "bold")
            )
            title_lbl.pack(side="left")
            desc_lbl = tk.Label(
                card,
                text=m_desc,
                bg=_SURFACE,
                fg=_MUTED,
                font=("Segoe UI", 8),
                wraplength=540,
                justify="left",
                anchor="w",
            )
            desc_lbl.pack(fill="x", padx=(22, 0), pady=(2, 0))
            for w in (card, top, dot, title_lbl, desc_lbl):
                w.bind("<Button-1>", lambda _e, mid=m_id: _select_engine(mid))
            mode_cards[m_id] = (card, dot)

        # Panel A: Groq API Key guide + verification
        cloud_panel = tk.Frame(
            step2, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=12, pady=10
        )
        cloud_panel.columnconfigure(1, weight=1)
        tk.Label(
            cloud_panel,
            text="How to get your free Groq API Key (takes ~30 seconds, no credit card):",
            bg=_SURFACE,
            fg=_TEXT,
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))

        guide_row = ttk.Frame(cloud_panel, style="Card.TFrame")
        guide_row.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        tk.Label(
            guide_row,
            text="1. Sign in at Groq Console  →  2. Click 'Create API Key'  →  3. Paste it below",
            bg=_SURFACE,
            fg=_MUTED,
            font=("Segoe UI", 8),
        ).pack(side="left")
        ttk.Button(
            guide_row,
            text="Open Groq Console",
            style="Mini.TButton",
            command=lambda: webbrowser.open(_GROQ_KEYS_URL),
        ).pack(side="right")

        ttk.Label(cloud_panel, text="Groq API Key", style="Field.TLabel").grid(
            row=2, column=0, sticky="w", padx=(0, 10), pady=4
        )
        api_row = ttk.Frame(cloud_panel, style="Card.TFrame")
        api_row.grid(row=2, column=1, sticky="ew", pady=4)
        api_row.columnconfigure(0, weight=1)
        api_entry = ttk.Entry(api_row, textvariable=api_var, show="*", style="Dark.TEntry")
        api_entry.grid(row=0, column=0, sticky="ew")
        key_visible = {"show": False}

        def _toggle_key() -> None:
            key_visible["show"] = not key_visible["show"]
            api_entry.configure(show="" if key_visible["show"] else "*")
            show_btn.configure(text="Hide" if key_visible["show"] else "Show")

        show_btn = ttk.Button(api_row, text="Show", style="Mini.TButton", command=_toggle_key)
        show_btn.grid(row=0, column=1, padx=(6, 0))

        def _verify_key() -> None:
            verify_btn.configure(text="Checking...")
            key_verify_var.set("")
            key_val = api_var.get().strip()

            def _worker() -> None:
                ok, msg = verify_groq_api_key(key_val)

                def _ui() -> None:
                    verify_btn.configure(text="Verify")
                    key_verify_lbl.configure(fg=_GREEN if ok else _RED)
                    key_verify_var.set(msg)

                self.pill.run_on_ui(_ui)

            threading.Thread(target=_worker, daemon=True).start()

        verify_btn = ttk.Button(api_row, text="Verify", style="Mini.TButton", command=_verify_key)
        verify_btn.grid(row=0, column=2, padx=(6, 0))

        key_verify_lbl = tk.Label(
            cloud_panel,
            textvariable=key_verify_var,
            bg=_SURFACE,
            fg=_GREEN,
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        )
        key_verify_lbl.grid(row=3, column=1, sticky="w")

        # Panel B: Offline model downloads + trade-off warning
        off_panel = tk.Frame(
            step2, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=12, pady=10
        )
        off_panel.columnconfigure(1, weight=1)

        off_warn_lbl = tk.Label(
            off_panel,
            text=(
                "⚠ Performance & Accuracy Warning: Offline models add noticeable CPU/RAM load, "
                "and compact local formatters have lower accuracy than Cloud models."
            ),
            bg=_SURFACE,
            fg=_AMBER,
            font=("Segoe UI", 8),
            wraplength=540,
            justify="left",
            anchor="w",
        )
        off_warn_lbl.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))

        ttk.Label(off_panel, text="Local Speech", style="Field.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 10), pady=4
        )
        stt_row = ttk.Frame(off_panel, style="Card.TFrame")
        stt_row.grid(row=1, column=1, sticky="ew", pady=4)
        stt_row.columnconfigure(0, weight=1)
        stt_cb = ttk.Combobox(
            stt_row,
            textvariable=off_stt_var,
            values=list(off_stt_opts.keys()),
            state="readonly",
            style="Dark.TCombobox",
        )
        stt_cb.grid(row=0, column=0, sticky="ew")

        dl_status_var = tk.StringVar(value="")

        def _refresh_stt_btn(*_a: object) -> None:
            mid = off_stt_opts.get(off_stt_var.get(), "base.en")
            if is_stt_model_downloaded(mid):
                stt_dl_btn.configure(text="Uninstall", style="Danger.TButton")
            else:
                stt_dl_btn.configure(text="Download", style="Mini.TButton")

        def _dl_stt() -> None:
            mid = off_stt_opts.get(off_stt_var.get(), "base.en")
            if is_stt_model_downloaded(mid):
                if self.on_unload_offline:
                    self.on_unload_offline()
                delete_stt_model(mid)
                _refresh_stt_btn()
                return
            stt_dl_btn.configure(text="0%")

            def _worker() -> None:
                try:
                    download_stt_model(
                        mid,
                        on_progress=lambda p, d, t: self.pill.run_on_ui(
                            lambda pct=p, dm=d, tm=t: (
                                (
                                    stt_dl_btn.configure(text=f"{pct}%"),
                                    dl_status_var.set(
                                        f"Downloading {mid}: {pct}% ({dm:.0f} / {tm:.0f} MB)"
                                    ),
                                    _update_dl_bar(pct),
                                )
                                if win.winfo_exists()
                                else None
                            )
                        ),
                    )
                    self.pill.run_on_ui(
                        lambda: (
                            (
                                dl_status_var.set(f"{mid} ready ✓"),
                                _update_dl_bar(0),
                                _refresh_stt_btn(),
                            )
                            if win.winfo_exists()
                            else None
                        )
                    )
                except (OfflineEngineError, OSError, RuntimeError, ValueError) as exc:
                    self.pill.run_on_ui(
                        lambda e=str(exc): (
                            (
                                status_var.set(e[:70]),
                                dl_status_var.set(""),
                                _update_dl_bar(0),
                                _refresh_stt_btn(),
                            )
                            if win.winfo_exists()
                            else None
                        )
                    )

            threading.Thread(target=_worker, daemon=True).start()

        stt_dl_btn = ttk.Button(stt_row, text="Download", style="Mini.TButton", command=_dl_stt)
        stt_dl_btn.grid(row=0, column=1, padx=(6, 0))
        stt_cb.bind("<<ComboboxSelected>>", _refresh_stt_btn)
        _refresh_stt_btn()

        llm_lbl = ttk.Label(off_panel, text="Local Formatter", style="Field.TLabel")
        llm_row = ttk.Frame(off_panel, style="Card.TFrame")
        llm_row.columnconfigure(0, weight=1)
        llm_cb = ttk.Combobox(
            llm_row,
            textvariable=off_llm_var,
            values=list(off_llm_opts.keys()),
            state="readonly",
            style="Dark.TCombobox",
        )
        llm_cb.grid(row=0, column=0, sticky="ew")

        def _refresh_llm_btn(*_a: object) -> None:
            mid = off_llm_opts.get(off_llm_var.get(), "none")
            if mid == "none":
                llm_dl_btn.configure(text="Built-in", style="Ready.TButton")
            elif is_llm_model_downloaded(mid):
                llm_dl_btn.configure(text="Uninstall", style="Danger.TButton")
            else:
                llm_dl_btn.configure(text="Download", style="Mini.TButton")

        def _dl_llm() -> None:
            mid = off_llm_opts.get(off_llm_var.get(), "none")
            if mid == "none":
                return
            if is_llm_model_downloaded(mid):
                if self.on_unload_offline:
                    self.on_unload_offline()
                delete_llm_model(mid)
                _refresh_llm_btn()
                return
            llm_dl_btn.configure(text="0%")

            def _worker() -> None:
                try:
                    download_llm_model(
                        mid,
                        on_progress=lambda p, d, t: self.pill.run_on_ui(
                            lambda pct=p, dm=d, tm=t: (
                                (
                                    llm_dl_btn.configure(text=f"{pct}%"),
                                    dl_status_var.set(
                                        f"Downloading {mid}: {pct}% ({dm:.0f} / {tm:.0f} MB)"
                                    ),
                                    _update_dl_bar(pct),
                                )
                                if win.winfo_exists()
                                else None
                            )
                        ),
                    )
                    self.pill.run_on_ui(
                        lambda: (
                            (
                                dl_status_var.set(f"{mid} ready ✓"),
                                _update_dl_bar(0),
                                _refresh_llm_btn(),
                            )
                            if win.winfo_exists()
                            else None
                        )
                    )
                except (OfflineEngineError, OSError, RuntimeError, ValueError) as exc:
                    self.pill.run_on_ui(
                        lambda e=str(exc): (
                            (
                                status_var.set(e[:70]),
                                dl_status_var.set(""),
                                _update_dl_bar(0),
                                _refresh_llm_btn(),
                            )
                            if win.winfo_exists()
                            else None
                        )
                    )

            threading.Thread(target=_worker, daemon=True).start()

        llm_dl_btn = ttk.Button(llm_row, text="Built-in", style="Ready.TButton", command=_dl_llm)
        llm_dl_btn.grid(row=0, column=1, padx=(6, 0))
        llm_cb.bind("<<ComboboxSelected>>", _refresh_llm_btn)
        _refresh_llm_btn()

        dl_status_lbl = tk.Label(
            off_panel,
            textvariable=dl_status_var,
            bg=_SURFACE,
            fg=_ORANGE,
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        )
        dl_bar = tk.Canvas(off_panel, height=4, bg=_BG, highlightthickness=0)
        dl_fill = dl_bar.create_rectangle(0, 0, 0, 4, fill=_ORANGE, outline="")
        dl_pct_state = {"pct": 0}
        dl_bar.bind(
            "<Configure>",
            lambda e: dl_bar.coords(dl_fill, 0, 0, int(e.width * (dl_pct_state["pct"] / 100.0)), 4),
        )

        def _update_dl_bar(pct: int) -> None:
            dl_pct_state["pct"] = pct
            if win.winfo_exists():
                w = max(1, dl_bar.winfo_width())
                dl_bar.coords(dl_fill, 0, 0, int(w * (pct / 100.0)), 4)

        def _sync_step2_panels() -> None:
            em = engine_var.get()
            cloud_panel.pack_forget()
            off_panel.pack_forget()
            if em in ("cloud", "hybrid"):
                cloud_panel.pack(fill="x", pady=(4, 6))
            if em in ("hybrid", "offline"):
                if em == "offline":
                    llm_lbl.grid(row=2, column=0, sticky="w", padx=(0, 10), pady=4)
                    llm_row.grid(row=2, column=1, sticky="ew", pady=4)
                else:
                    llm_lbl.grid_forget()
                    llm_row.grid_forget()
                dl_status_lbl.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(4, 2))
                dl_bar.grid(row=4, column=0, columnspan=2, sticky="ew")
                off_panel.pack(fill="x", pady=(4, 0))

        _select_engine(cfg.engine_mode if cfg.engine_mode in ("cloud", "hybrid", "offline") else "cloud")

        # ---------------- STEP 3: Microphone & Ready Summary ----------------
        step3 = ttk.Frame(stage, style="Dark.TFrame")
        ttk.Label(step3, text="MICROPHONE & LEVEL CHECK", style="Section.TLabel").pack(
            anchor="w", pady=(0, 5)
        )
        mic_card = tk.Frame(
            step3, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=14, pady=12
        )
        mic_card.pack(fill="x", pady=(0, 12))
        mic_card.columnconfigure(1, weight=1)
        ttk.Label(mic_card, text="Input Device", style="Field.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 12), pady=4
        )
        mic_row = ttk.Frame(mic_card, style="Card.TFrame")
        mic_row.grid(row=0, column=1, sticky="ew", pady=4)
        mic_row.columnconfigure(0, weight=1)
        ttk.Combobox(
            mic_row,
            textvariable=mic_var,
            values=mic_labels,
            state="readonly",
            style="Dark.TCombobox",
        ).grid(row=0, column=0, sticky="ew")

        mic_testing = {"on": False, "stop_ev": threading.Event()}
        mic_meter = tk.Canvas(mic_card, height=6, bg=_BG, highlightthickness=0)
        mic_meter.grid(row=1, column=1, sticky="ew", pady=(4, 0))
        mic_fill = mic_meter.create_rectangle(0, 0, 0, 6, fill=_ORANGE, outline="")
        mic_hint_var = tk.StringVar(value="Click Test Mic and speak to confirm audio input.")
        tk.Label(
            mic_card,
            textvariable=mic_hint_var,
            bg=_SURFACE,
            fg=_MUTED,
            font=("Segoe UI", 8),
            anchor="w",
        ).grid(row=2, column=1, sticky="w", pady=(3, 0))

        def _stop_mic_test() -> None:
            mic_testing["on"] = False
            mic_testing["stop_ev"].set()
            if win.winfo_exists():
                mic_test_btn.configure(text="Test Mic")
                mic_meter.coords(mic_fill, 0, 0, 0, 6)

        def _toggle_mic_test() -> None:
            if mic_testing["on"]:
                _stop_mic_test()
                return
            import numpy as np
            import sounddevice as sd

            mic_choice = mic_var.get()
            dev_idx: int | None = None
            if mic_choice != "System Default" and ":" in mic_choice:
                dev_idx = int(mic_choice.split(":", 1)[0])
            mic_testing["on"] = True
            mic_testing["stop_ev"] = threading.Event()
            mic_test_btn.configure(text="Stop")
            mic_hint_var.set("Speak now (testing for 5 seconds)...")
            peak = {"seen": False}

            def _worker() -> None:
                try:
                    info = sd.query_devices(dev_idx, "input")
                    sr = int(info.get("default_samplerate") or 16000)

                    def _cb(indata, _frames, _t, _st) -> None:
                        if not mic_testing["on"] or mic_testing["stop_ev"].is_set():
                            return
                        rms = float(np.sqrt(np.mean(np.square(indata.astype(np.float32) / 32768.0))))
                        lvl = min(1.0, rms * 10.0)
                        if rms > 0.008:
                            peak["seen"] = True
                        self.pill.run_on_ui(
                            lambda v=lvl: (
                                mic_meter.coords(
                                    mic_fill, 0, 0, int(max(1, mic_meter.winfo_width()) * v), 6
                                )
                                if win.winfo_exists()
                                else None
                            )
                        )

                    with sd.InputStream(
                        samplerate=sr, channels=1, dtype="int16", device=dev_idx, callback=_cb
                    ):
                        mic_testing["stop_ev"].wait(5.0)
                    self.pill.run_on_ui(
                        lambda: (
                            (
                                mic_hint_var.set(
                                    "Microphone working ✓"
                                    if peak["seen"]
                                    else "No voice detected — check mic or mute switch."
                                ),
                                _stop_mic_test(),
                            )
                            if win.winfo_exists()
                            else None
                        )
                    )
                except (OSError, RuntimeError, ValueError) as exc:
                    self.pill.run_on_ui(
                        lambda e=str(exc): (
                            (mic_hint_var.set(f"Mic error: {e[:55]}"), _stop_mic_test())
                            if win.winfo_exists()
                            else None
                        )
                    )

            threading.Thread(target=_worker, daemon=True).start()

        mic_test_btn = ttk.Button(mic_row, text="Test Mic", style="Mini.TButton", command=_toggle_mic_test)
        mic_test_btn.grid(row=0, column=1, padx=(6, 0))
        win.bind("<Destroy>", lambda e: _stop_mic_test() if e.widget is win else None, add="+")

        ttk.Label(step3, text="YOUR SETUP SUMMARY", style="Section.TLabel").pack(
            anchor="w", pady=(0, 5)
        )
        sum_card = tk.Frame(
            step3, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=14, pady=12
        )
        sum_card.pack(fill="x", pady=(0, 12))
        sum_card.columnconfigure(1, weight=1)
        summary_vars: dict[str, tk.StringVar] = {}
        for r_idx, (k_lbl, k_id) in enumerate(
            (
                ("Engine Mode", "engine"),
                ("Speech / Brain", "models"),
                ("Hold-to-Talk", "hotkey"),
                ("Rewrite Key", "rewrite"),
                ("Language", "lang"),
                ("Microphone", "mic"),
            )
        ):
            ttk.Label(sum_card, text=k_lbl, style="Field.TLabel").grid(
                row=r_idx, column=0, sticky="w", padx=(0, 14), pady=4
            )
            sv = tk.StringVar(value="")
            summary_vars[k_id] = sv
            tk.Label(
                sum_card, textvariable=sv, bg=_SURFACE, fg=_TEXT, font=("Segoe UI", 9, "bold"), anchor="w"
            ).grid(row=r_idx, column=1, sticky="w", pady=4)

        tip_card = tk.Frame(
            step3, bg=_SURFACE, highlightbackground=_BORDER, highlightthickness=1, padx=14, pady=10
        )
        tip_card.pack(fill="x")
        tk.Label(
            tip_card,
            text=(
                "Where to find HyperH later: Click the orange 'H' icon in your Windows system tray "
                "anytime to open Settings, view History & Quota, add Snippets, or re-run this guide."
            ),
            bg=_SURFACE,
            fg=_MUTED,
            font=("Segoe UI", 8),
            wraplength=550,
            justify="left",
            anchor="w",
        ).pack(fill="x")

        def _refresh_summary() -> None:
            em = engine_var.get()
            off_stt_id = off_stt_opts.get(off_stt_var.get(), cfg.offline_stt_model)
            off_llm_id = off_llm_opts.get(off_llm_var.get(), cfg.offline_llm_model)
            llm_label = "Lite Rules Only (Built-in)" if off_llm_id == "none" else off_llm_id
            if em == "cloud":
                summary_vars["engine"].set("Cloud Free Tier (Weightless)")
                summary_vars["models"].set(f"{cfg.stt_model} + {cfg.llm_model}")
            elif em == "hybrid":
                summary_vars["engine"].set("Hybrid (Local Speech + Cloud Brain)")
                summary_vars["models"].set(f"Local {off_stt_id} + Cloud {cfg.llm_model}")
            else:
                summary_vars["engine"].set("100% Offline (Local)")
                summary_vars["models"].set(f"Local {off_stt_id} + {llm_label}")
            summary_vars["hotkey"].set(hotkey_var.get())
            summary_vars["rewrite"].set(rw_var.get())
            summary_vars["lang"].set(lang_var.get())
            summary_vars["mic"].set(mic_var.get())

        # ---------------- Navigation & Persistence ----------------
        current_step = {"idx": 0}
        steps = (step1, step2, step3)

        def _show_step(idx: int) -> None:
            current_step["idx"] = idx
            status_var.set("")
            if idx != 2:
                _stop_mic_test()
            for i, frame in enumerate(steps):
                if i == idx:
                    frame.pack(fill="both", expand=True)
                else:
                    frame.pack_forget()
                segs[i].configure(bg=_ORANGE if i <= idx else _BORDER)
            step_lbl_var.set(f"Step {idx + 1} of 3")
            back_btn.configure(state="disabled" if idx == 0 else "normal")
            next_btn.configure(text="Finish & Start HyperH" if idx == 2 else "Next →")
            if idx == 2:
                _refresh_summary()

        def _validate_step(idx: int) -> bool:
            if idx == 0:
                hk = hotkey_var.get().strip().lower()
                rw = rw_var.get().strip().lower()
                if hk == rw:
                    status_var.set("Hold-to-Talk Key and Rewrite Hotkey must be different keys.")
                    return False
                try:
                    parse_hotkey_spec(rw)
                except ValueError as exc:
                    status_var.set(str(exc))
                    return False
                return True
            if idx != 1:
                return True
            em = engine_var.get()
            if em in ("cloud", "hybrid") and not api_var.get().strip():
                status_var.set("Paste your Groq API key above, or pick 100% Offline Mode.")
                return False
            if em in ("hybrid", "offline"):
                chosen_off_stt = off_stt_opts.get(off_stt_var.get(), "base.en")
                if not is_stt_model_downloaded(chosen_off_stt):
                    status_var.set(f"Click Download next to '{chosen_off_stt}' first.")
                    return False
            if em == "offline":
                chosen_off_llm = off_llm_opts.get(off_llm_var.get(), "none")
                if chosen_off_llm != "none" and not is_llm_model_downloaded(chosen_off_llm):
                    status_var.set(f"Download '{chosen_off_llm}' first or pick Lite Rules Only.")
                    return False
            return True

        def _finish(skipped: bool = False) -> None:
            latest = self.get_config()
            if skipped:
                updated = replace(latest, setup_completed=True)
                save_config(updated)
                self.on_complete(updated)
                win.destroy()
                return

            mic_choice = mic_var.get()
            selected_device: int | None = None
            if mic_choice != "System Default" and ":" in mic_choice:
                selected_device = int(mic_choice.split(":", 1)[0])

            em = engine_var.get()
            updated = replace(
                latest,
                engine_mode=em if em in ("cloud", "hybrid", "offline") else "cloud",
                groq_api_key=api_var.get().strip(),
                offline_stt_model=off_stt_opts.get(off_stt_var.get(), latest.offline_stt_model),
                offline_llm_model=off_llm_opts.get(off_llm_var.get(), latest.offline_llm_model),
                hotkey=hotkey_var.get().strip() or "right_alt",
                hotkey_vk=None,
                rewrite_hotkey=rw_var.get().strip() or "ctrl+alt+h",
                language=lang_var.get().strip() or "en",
                audio_device=selected_device,
                setup_completed=True,
            )
            save_config(updated)
            self.on_complete(updated)
            self.pill.show_notice(f"HyperH Ready ({updated.hotkey})")
            win.destroy()

        def _on_back() -> None:
            if current_step["idx"] > 0:
                _show_step(current_step["idx"] - 1)

        def _on_next() -> None:
            idx = current_step["idx"]
            if not _validate_step(idx):
                return
            if idx < 2:
                _show_step(idx + 1)
            else:
                _finish(skipped=False)

        ttk.Button(
            btn_row,
            text="Skip Setup",
            style="Secondary.TButton",
            command=lambda: _finish(skipped=True),
        ).pack(side="left")

        next_btn = ttk.Button(
            btn_row, text="Next →", style="Primary.TButton", command=_on_next
        )
        next_btn.pack(side="right")

        back_btn = ttk.Button(
            btn_row, text="Back", style="Secondary.TButton", command=_on_back
        )
        back_btn.pack(side="right", padx=(0, 8))

        _show_step(0)
