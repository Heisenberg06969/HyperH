"""Non-focus-stealing Win32 60 FPS per-pixel alpha floating capsule pill."""

from __future__ import annotations

import ctypes
import math
import os
import queue
import tkinter as tk
from collections.abc import Callable
from ctypes import wintypes
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
SW_SHOWNOACTIVATE = 4
HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
DIB_RGB_COLORS = 0

_COMPACT_W = 152
_ERROR_W = 304
_PILL_H = 52
_SCALE = 2  # 2x supersampling for buttery anti-aliased edges
_FPS_MS = 16  # ~60 FPS

_BG = (9, 8, 13, 248)
_DARK_ICON = (9, 8, 13, 255)
_TEXT_COLOR = (248, 250, 252, 255)

_THEMES: dict[str, tuple[tuple[int, int, int, int], tuple[int, int, int, int], tuple[int, int, int, int]]] = {
    # state: (accent_rgba, border_rgba, glow_rgba)
    "orange": ((254, 104, 7, 255), (254, 104, 7, 135), (254, 104, 7, 38)),
    "locked": ((255, 146, 72, 255), (255, 146, 72, 140), (255, 146, 72, 40)),
    "rewrite": ((242, 240, 236, 255), (242, 240, 236, 125), (242, 240, 236, 30)),
    "amber": ((253, 186, 116, 255), (254, 104, 7, 110), (254, 104, 7, 30)),
    "green": ((34, 197, 94, 255), (34, 197, 94, 120), (34, 197, 94, 34)),
    "red": ((239, 68, 68, 255), (239, 68, 68, 135), (239, 68, 68, 36)),
}
_THEME_BG: dict[str, tuple[int, int, int, int]] = {
    "rewrite": (26, 26, 30, 248),  # Charcoal black for monochrome rewrite mode
}

_BAR_BASE_HEIGHTS = (9.0, 18.0, 26.0, 15.0, 22.0, 11.0, 17.0)
_RING_TRACK = (39, 36, 51, 210)


def _parse_hex_rgba(value: str, fallback: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """Parse '#RRGGBB' hex strings into opaque RGBA tuples, falling back safely."""
    cleaned = (value or "").strip().lstrip("#")
    if len(cleaned) != 6:
        return fallback
    try:
        r = int(cleaned[0:2], 16)
        g = int(cleaned[2:4], 16)
        b = int(cleaned[4:6], 16)
    except ValueError:
        return fallback
    return (r, g, b, 255)


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_byte),
        ("BlendFlags", ctypes.c_byte),
        ("SourceConstantAlpha", ctypes.c_byte),
        ("AlphaFormat", ctypes.c_byte),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD),
    ]


MONITOR_DEFAULTTONEAREST = 2

user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.MonitorFromPoint.argtypes = [_POINT, wintypes.DWORD]
user32.MonitorFromPoint.restype = wintypes.HMONITOR
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
user32.GetMonitorInfoW.restype = wintypes.BOOL

user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND,
    wintypes.HDC,
    ctypes.POINTER(_POINT),
    ctypes.POINTER(_SIZE),
    wintypes.HDC,
    ctypes.POINTER(_POINT),
    wintypes.COLORREF,
    ctypes.POINTER(_BLENDFUNCTION),
    wintypes.DWORD,
]
user32.UpdateLayeredWindow.restype = wintypes.BOOL
user32.SetWindowPos.argtypes = [
    wintypes.HWND,
    wintypes.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.UINT,
]
user32.SetWindowPos.restype = wintypes.BOOL

gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL
gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC,
    ctypes.POINTER(_BITMAPINFOHEADER),
    wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p),
    wintypes.HANDLE,
    wintypes.DWORD,
]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL


def _load_ui_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    windir = os.environ.get("WINDIR", r"C:\Windows")
    for path in (
        os.path.join(windir, "Fonts", "seguisb.ttf"),
        os.path.join(windir, "Fonts", "segoeui.ttf"),
        "arial.ttf",
    ):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _rgba_to_premultiplied_bgra(img: Image.Image) -> bytes:
    """Convert RGBA PIL image to premultiplied BGRA bytes for Win32 ULW_ALPHA."""
    arr = np.asarray(img, dtype=np.uint16)
    alpha = arr[:, :, 3:4]
    rgb_pre = (arr[:, :, :3] * alpha + 127) // 255
    bgra = np.empty((arr.shape[0], arr.shape[1], 4), dtype=np.uint8)
    bgra[:, :, 0] = rgb_pre[:, :, 2]
    bgra[:, :, 1] = rgb_pre[:, :, 1]
    bgra[:, :, 2] = rgb_pre[:, :, 0]
    bgra[:, :, 3] = arr[:, :, 3]
    return bgra.tobytes()


class FloatingPill:
    """60 FPS anti-aliased Win32 layered capsule pill with zero focus theft."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self._queue: queue.SimpleQueue[tuple[str, Any]] = queue.SimpleQueue()
        self._hide_after_id: str | None = None
        self._anim_after_id: str | None = None
        self._hwnd: int | None = None

        self._state = "hidden"
        self._accept_rms = False
        self._locked = False
        self._theme_key = "orange"
        self._phase = 0.0
        self._rms_target = 0.0
        self._rms_smooth = 0.0
        self._stt_quota_ratio = 1.0
        self._llm_quota_ratio = 1.0
        self._stt_quota_color = "#22C55E"
        self._llm_quota_color = "#38BDF8"

        self._font_2x = _load_ui_font(12 * _SCALE)
        self._base_cache: dict[tuple[Any, ...], Image.Image] = {}

        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.geometry(f"{_COMPACT_W}x{_PILL_H}+0+0")
        self.win.update_idletasks()
        self._init_layered_hwnd()

        self.root.after(_FPS_MS, self._poll_queue)

    def _init_layered_hwnd(self) -> None:
        hwnd = int(self.win.winfo_id())
        parent = user32.GetParent(hwnd)
        target = parent if parent else hwnd
        self._hwnd = target
        ex_style = user32.GetWindowLongW(target, GWL_EXSTYLE)
        user32.SetWindowLongW(
            target,
            GWL_EXSTYLE,
            ex_style | WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TOOLWINDOW,
        )
        user32.SetWindowPos(
            target,
            HWND_TOPMOST,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )

    def _get_base_capsule_2x(self, width: int, theme_key: str) -> Image.Image:
        """Build or fetch cached 2x-supersampled capsule shell, emblem, and dual quota arcs."""
        stt_r = max(0.0, min(1.0, self._stt_quota_ratio))
        llm_r = max(0.0, min(1.0, self._llm_quota_ratio))
        stt_step = round(stt_r * 36)  # ~5-degree precision
        llm_step = round(llm_r * 36)
        stt_col = self._stt_quota_color.strip().upper()
        llm_col = self._llm_quota_color.strip().upper()
        key = (width, theme_key, stt_step, llm_step, stt_col, llm_col)
        cached = self._base_cache.get(key)
        if cached is not None:
            return cached

        s = _SCALE
        w2, h2 = width * s, _PILL_H * s
        accent, border, glow = _THEMES[theme_key]

        img = Image.new("RGBA", (w2, h2), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        pad = 3 * s
        # Subtle outer ambient ring
        draw.rounded_rectangle(
            (pad - 2 * s, pad - 2 * s, w2 - pad + 2 * s, h2 - pad + 2 * s),
            radius=(h2 - 2 * pad + 4 * s) // 2,
            fill=glow,
        )
        # Main dark capsule with crisp 1px border
        draw.rounded_rectangle(
            (pad, pad, w2 - pad, h2 - pad),
            radius=(h2 - 2 * pad) // 2,
            fill=_THEME_BG.get(theme_key, _BG),
            outline=border,
            width=1 * s,
        )

        # Dual half-circle quota ring around the left emblem (Left = LLM, Right = STT)
        ring_box = (6.5 * s, 6.5 * s, 45.5 * s, 45.5 * s)
        ring_w = max(2, int(2.0 * s))
        draw.arc(ring_box, start=98, end=262, fill=_RING_TRACK, width=ring_w)
        draw.arc(ring_box, start=278, end=82, fill=_RING_TRACK, width=ring_w)

        llm_rgba = _parse_hex_rgba(llm_col, (56, 189, 248, 255))
        stt_rgba = _parse_hex_rgba(stt_col, (34, 197, 94, 255))
        if llm_r > 0.01:
            draw.arc(
                ring_box,
                start=98,
                end=98 + (164.0 * llm_r),
                fill=llm_rgba,
                width=ring_w,
            )
        if stt_r > 0.01:
            draw.arc(
                ring_box,
                start=(82 - (164.0 * stt_r)) % 360,
                end=82,
                fill=stt_rgba,
                width=ring_w,
            )

        # Left circular emblem (centered inside the dual quota arc)
        em_x0, em_y0 = 10 * s, 10 * s
        em_x1, em_y1 = 42 * s, 42 * s
        draw.ellipse((em_x0, em_y0, em_x1, em_y1), fill=accent)

        # Mini waveform silhouette inside emblem (dot + 4 rounded bars)
        draw.ellipse((15 * s, 24 * s, 18 * s, 27 * s), fill=_DARK_ICON)
        for bx, top, bot in (
            (20.5, 21.0, 30.0),
            (25.0, 16.0, 35.0),
            (29.5, 20.0, 31.0),
            (34.0, 23.0, 28.0),
        ):
            draw.rounded_rectangle(
                (bx * s - s, top * s, bx * s + s, bot * s),
                radius=s,
                fill=_DARK_ICON,
            )

        if theme_key == "locked":
            # Crisp centered padlock badge on the top-right edge of the circular emblem
            draw.ellipse((34 * s, 7 * s, 46 * s, 19 * s), fill=_BG, outline=accent, width=s)
            draw.arc((38.2 * s, 9.6 * s, 41.8 * s, 13.4 * s), start=180, end=360, fill=accent, width=max(2, int(1.2 * s)))
            draw.line([(38.2 * s, 11.5 * s), (38.2 * s, 12.8 * s)], fill=accent, width=max(2, int(1.2 * s)))
            draw.line([(41.8 * s, 11.5 * s), (41.8 * s, 12.8 * s)], fill=accent, width=max(2, int(1.2 * s)))
            draw.rounded_rectangle((37.4 * s, 12.5 * s, 42.6 * s, 16.5 * s), radius=s, fill=accent)
            draw.ellipse((39.3 * s, 13.8 * s, 40.7 * s, 15.2 * s), fill=_BG)

        if len(self._base_cache) >= 48:
            self._base_cache.clear()
        self._base_cache[key] = img
        return img

    def _fit_pill_text(self, text: str, max_px_2x: int) -> str:
        """Trim text cleanly with an ellipsis based on rendered pixel width."""
        cleaned = " ".join((text or "").split())
        if not cleaned:
            return ""
        probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
        if probe.textlength(cleaned, font=self._font_2x) <= max_px_2x:
            return cleaned
        trimmed = cleaned
        while len(trimmed) > 3 and probe.textlength(trimmed + "…", font=self._font_2x) > max_px_2x:
            trimmed = trimmed[:-1]
        return trimmed.rstrip() + "…"

    def _render_frame(
        self,
        *,
        width: int,
        theme_key: str,
        bar_heights: list[float] | None = None,
        status_text: str = "",
        checkmark: bool = False,
    ) -> Image.Image:
        """Render a crisp 1x RGBA frame from the 2x supersampled canvas."""
        s = _SCALE
        accent, _, _ = _THEMES[theme_key]
        canvas_2x = self._get_base_capsule_2x(width, theme_key).copy()
        draw = ImageDraw.Draw(canvas_2x)

        if checkmark:
            cx, cy = 96 * s, (_PILL_H * s) // 2
            draw.line(
                [(cx - 11 * s, cy + 1 * s), (cx - 3 * s, cy + 9 * s), (cx + 12 * s, cy - 8 * s)],
                fill=accent,
                width=4 * s,
                joint="curve",
            )
        elif bar_heights is not None:
            cy2 = (_PILL_H * s) / 2.0
            start_x = 59 * s
            bar_w = 5 * s
            for i, bh in enumerate(bar_heights):
                x0 = start_x + i * (11 * s)
                h2 = max(bar_w, bh * s)
                draw.rounded_rectangle(
                    (x0, cy2 - h2 / 2.0, x0 + bar_w, cy2 + h2 / 2.0),
                    radius=bar_w // 2,
                    fill=accent,
                )

        if status_text:
            text_x = (56 if bar_heights is None else 142) * s
            max_px = (width * s) - text_x - (14 * s)
            fitted = self._fit_pill_text(status_text, max_px)
            cy2 = (_PILL_H * s) / 2.0
            draw.text(
                (text_x, cy2),
                fitted,
                font=self._font_2x,
                fill=_TEXT_COLOR,
                anchor="lm",
            )

        return canvas_2x.resize((width, _PILL_H), Image.Resampling.LANCZOS)

    def _work_area_for_cursor(self) -> tuple[int, int, int, int]:
        """Return (left, top, right, bottom) of the active monitor's work area."""
        pt = _POINT()
        if user32.GetCursorPos(ctypes.byref(pt)):
            hmon = user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
            if hmon:
                mi = _MONITORINFO(cbSize=ctypes.sizeof(_MONITORINFO))
                if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                    r = mi.rcWork
                    return int(r.left), int(r.top), int(r.right), int(r.bottom)
        return 0, 0, self.win.winfo_screenwidth(), self.win.winfo_screenheight()

    def _present_image(self, img: Image.Image) -> None:
        if not self._hwnd:
            return
        w, h = img.size
        left, _top, right, bottom = self._work_area_for_cursor()
        dst_x = left + max(0, (right - left - w) // 2)
        dst_y = bottom - h - 22

        bgra = _rgba_to_premultiplied_bgra(img)
        bmi = _BITMAPINFOHEADER(
            biSize=ctypes.sizeof(_BITMAPINFOHEADER),
            biWidth=w,
            biHeight=-h,  # top-down DIB
            biPlanes=1,
            biBitCount=32,
            biCompression=0,
        )

        mem_dc = gdi32.CreateCompatibleDC(None)
        bits_ptr = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(
            mem_dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits_ptr), None, 0
        )
        if not hbmp or not bits_ptr:
            if mem_dc:
                gdi32.DeleteDC(mem_dc)
            return

        old_bmp = gdi32.SelectObject(mem_dc, hbmp)
        try:
            ctypes.memmove(bits_ptr.value, bgra, len(bgra))
            pt_dst = _POINT(dst_x, dst_y)
            pt_src = _POINT(0, 0)
            sz = _SIZE(w, h)
            blend = _BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
            user32.UpdateLayeredWindow(
                self._hwnd,
                None,
                ctypes.byref(pt_dst),
                ctypes.byref(sz),
                mem_dc,
                ctypes.byref(pt_src),
                0,
                ctypes.byref(blend),
                ULW_ALPHA,
            )
            user32.SetWindowPos(
                self._hwnd,
                HWND_TOPMOST,
                dst_x,
                dst_y,
                w,
                h,
                SWP_NOACTIVATE | SWP_SHOWWINDOW,
            )
        finally:
            gdi32.SelectObject(mem_dc, old_bmp)
            gdi32.DeleteObject(hbmp)
            gdi32.DeleteDC(mem_dc)

    def _cancel_hide_timer(self) -> None:
        if self._hide_after_id is not None:
            self.root.after_cancel(self._hide_after_id)
            self._hide_after_id = None

    def _cancel_anim_timer(self) -> None:
        if self._anim_after_id is not None:
            self.root.after_cancel(self._anim_after_id)
            self._anim_after_id = None

    def _schedule_hide(self, delay_ms: int) -> None:
        self._cancel_hide_timer()
        self._hide_after_id = self.root.after(delay_ms, self._hide_now)

    def _hide_now(self) -> None:
        self._hide_after_id = None
        self._cancel_anim_timer()
        self._accept_rms = False
        self._state = "hidden"
        self.win.withdraw()

    def _start_anim_loop(self) -> None:
        if self._anim_after_id is None:
            self._tick_animation()

    def _tick_animation(self) -> None:
        self._anim_after_id = None
        if self._state not in ("listening", "thinking"):
            return

        heights: list[float] = []
        if self._state == "listening":
            self._phase += 0.13
            alpha = 0.32 if self._rms_target > self._rms_smooth else 0.12
            self._rms_smooth += alpha * (self._rms_target - self._rms_smooth)
            energy = min(1.0, self._rms_smooth * 7.5)

            for i, base_h in enumerate(_BAR_BASE_HEIGHTS):
                wave = 0.5 + 0.5 * math.sin(self._phase - i * 0.65)
                h = max(4.5, base_h * (0.28 + 0.72 * wave) * (0.48 + 0.85 * energy))
                heights.append(min(28.0, h))

        elif self._state == "thinking":
            self._phase += 0.16
            for i, base_h in enumerate(_BAR_BASE_HEIGHTS):
                pulse = 0.30 + 0.70 * (0.5 + 0.5 * math.sin(self._phase - i * 0.75))
                heights.append(max(4.5, min(24.0, base_h * 0.82 * pulse)))

        frame = self._render_frame(
            width=_COMPACT_W,
            theme_key=self._theme_key,
            bar_heights=heights,
        )
        self._present_image(frame)
        self._anim_after_id = self.root.after(_FPS_MS, self._tick_animation)

    def _poll_queue(self) -> None:
        self._drain_queue()
        delay = _FPS_MS if self._state in ("listening", "thinking") else 25
        try:
            self.root.after(delay, self._poll_queue)
        except tk.TclError:
            pass

    def _drain_queue(self) -> None:
        while not self._queue.empty():
            cmd, arg = self._queue.get_nowait()
            if cmd == "listening":
                locked, rewrite = arg
                self._locked = bool(locked)
                self._cancel_hide_timer()
                self._state = "listening"
                self._accept_rms = True
                if rewrite:
                    self._theme_key = "rewrite"
                elif self._locked:
                    self._theme_key = "locked"
                else:
                    self._theme_key = "orange"
                self._rms_target = 0.0
                self._rms_smooth = 0.0
                self._start_anim_loop()
            elif cmd == "rms" and self._state == "listening":
                self._rms_target = float(arg)
            elif cmd == "thinking":
                self._cancel_hide_timer()
                self._accept_rms = False
                self._state = "thinking"
                self._theme_key = "amber"
                self._start_anim_loop()
            elif cmd == "done":
                self._cancel_anim_timer()
                self._accept_rms = False
                self._state = "done"
                frame = self._render_frame(
                    width=_COMPACT_W,
                    theme_key="green",
                    checkmark=True,
                )
                self._present_image(frame)
                self._schedule_hide(550)
            elif cmd == "notice":
                self._cancel_anim_timer()
                self._accept_rms = False
                self._state = "notice"
                frame = self._render_frame(
                    width=_ERROR_W,
                    theme_key="orange",
                    bar_heights=None,
                    status_text=str(arg),
                )
                self._present_image(frame)
                self._schedule_hide(2000)
            elif cmd == "error":
                self._cancel_anim_timer()
                self._accept_rms = False
                self._state = "error"
                frame = self._render_frame(
                    width=_ERROR_W,
                    theme_key="red",
                    bar_heights=None,
                    status_text=str(arg),
                )
                self._present_image(frame)
                self._schedule_hide(2200)
            elif cmd == "quota":
                stt_r, llm_r, stt_col, llm_col = arg
                self._stt_quota_ratio = max(0.0, min(1.0, float(stt_r)))
                self._llm_quota_ratio = max(0.0, min(1.0, float(llm_r)))
                if stt_col:
                    self._stt_quota_color = str(stt_col)
                if llm_col:
                    self._llm_quota_color = str(llm_col)
            elif cmd == "hide":
                self._cancel_hide_timer()
                self._hide_now()
            elif cmd == "call":
                fn: Callable[[], None] = arg
                fn()

    def _post(self, cmd: str, arg: Any = None) -> None:
        self._queue.put((cmd, arg))

    def show_listening(self, *, locked: bool = False, rewrite: bool = False) -> None:
        self._post("listening", (locked, rewrite))

    def update_rms(self, rms: float) -> None:
        if self._accept_rms:
            self._queue.put(("rms", rms))

    def show_thinking(self) -> None:
        self._post("thinking")

    def show_done(self) -> None:
        self._post("done")

    def show_error(self, message: str) -> None:
        self._post("error", message)

    def show_notice(self, message: str) -> None:
        self._post("notice", message)

    def set_quota(
        self,
        stt_ratio: float,
        llm_ratio: float,
        *,
        stt_color: str | None = None,
        llm_color: str | None = None,
    ) -> None:
        """Update remaining STT (right arc) and LLM (left arc) quota ratios and colors."""
        self._post("quota", (stt_ratio, llm_ratio, stt_color, llm_color))

    def hide(self) -> None:
        self._post("hide")

    def run_on_ui(self, fn: Callable[[], None]) -> None:
        """Schedule a callable on the Tk main thread."""
        self._post("call", fn)
