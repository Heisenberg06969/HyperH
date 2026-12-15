"""Native Win32 WH_KEYBOARD_LL hotkey listener and foreground window inspector."""

from __future__ import annotations

import ctypes
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WH_KEYBOARD_LL = 13
LLKHF_INJECTED = 0x10
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_QUIT = 0x0012
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)

user32.SetWindowsHookExW.argtypes = [
    ctypes.c_int,
    HOOKPROC,
    wintypes.HINSTANCE,
    wintypes.DWORD,
]
user32.SetWindowsHookExW.restype = wintypes.HHOOK

user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, WPARAM, LPARAM]
user32.CallNextHookEx.restype = LRESULT

user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL

user32.GetMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
]
user32.GetMessageW.restype = wintypes.BOOL

user32.PostThreadMessageW.argtypes = [
    wintypes.DWORD,
    wintypes.UINT,
    WPARAM,
    LPARAM,
]
user32.PostThreadMessageW.restype = wintypes.BOOL

user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [
    wintypes.HWND,
    ctypes.POINTER(wintypes.DWORD),
]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD

kernel32.GetCurrentThreadId.restype = wintypes.DWORD
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL


def get_foreground_context() -> tuple[str, str]:
    """Return (exe_name, window_title) for the currently focused Windows app."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return "", ""

    length = user32.GetWindowTextLengthW(hwnd)
    title = ""
    if length > 0:
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value

    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    exe_name = ""
    if pid.value:
        hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if hproc:
            try:
                size = wintypes.DWORD(512)
                exe_buf = ctypes.create_unicode_buffer(size.value)
                if kernel32.QueryFullProcessImageNameW(hproc, 0, exe_buf, ctypes.byref(size)):
                    exe_name = Path(exe_buf.value).name
            finally:
                kernel32.CloseHandle(hproc)

    return exe_name, title


_MOD_VKS: dict[str, int] = {
    "ctrl": 0x11,   # VK_CONTROL
    "shift": 0x10,  # VK_SHIFT
    "alt": 0x12,    # VK_MENU
}


def _modifiers_held(mods: frozenset[str]) -> bool:
    for mod in mods:
        vk = _MOD_VKS.get(mod)
        if vk is not None and not (user32.GetAsyncKeyState(vk) & 0x8000):
            return False
    return True


class HotkeyListener:
    """Event-driven WH_KEYBOARD_LL listener supporting hold-to-talk, double-tap lock & rewrite."""

    def __init__(
        self,
        vk_code: int,
        *,
        on_start: Callable[[bool], None],
        on_stop: Callable[[], None],
        rewrite_vk: int | None = None,
        rewrite_mods: frozenset[str] = frozenset(),
        on_rewrite_start: Callable[[], None] | None = None,
        on_rewrite_stop: Callable[[], None] | None = None,
        double_tap_lock_ms: int = 350,
    ) -> None:
        self.vk_code = vk_code
        self.on_start = on_start
        self.on_stop = on_stop
        self.rewrite_vk = rewrite_vk
        self.rewrite_mods = rewrite_mods
        self.on_rewrite_start = on_rewrite_start
        self.on_rewrite_stop = on_rewrite_stop
        self.double_tap_lock_ms = double_tap_lock_ms

        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._hook: wintypes.HHOOK | None = None
        self._proc_ref: HOOKPROC | None = None
        self._ready = threading.Event()

        self._key_down = False
        self._rewrite_down = False
        self._recording = False
        self._locked = False
        self._active_mode = "dictate"
        self._press_ts = 0.0
        self._last_tap_ts = 0.0
        self._paused = False

    def set_paused(self, paused: bool) -> None:
        """Pause or resume global hotkey interception."""
        self._paused = paused
        if paused:
            self.reset_state()

    def is_paused(self) -> bool:
        return self._paused

    def reset_state(self) -> None:
        """Reset transient key/lock state after mic failure or pause."""
        self._key_down = False
        self._rewrite_down = False
        self._recording = False
        self._locked = False

    def is_active_hold(self) -> bool:
        """Return True while either the dictation or rewrite key is currently active."""
        return self._recording or self._rewrite_down or self._key_down

    def update_hotkey(self, vk_code: int) -> None:
        """Update the target virtual-key code at runtime."""
        self.vk_code = vk_code

    def update_rewrite_hotkey(
        self, rewrite_vk: int | None, rewrite_mods: frozenset[str] = frozenset()
    ) -> None:
        """Update the Selection Rewrite hotkey at runtime."""
        self.rewrite_vk = rewrite_vk
        self.rewrite_mods = rewrite_mods

    def _dispatch(self, fn: Callable[..., None], *args: object) -> None:
        threading.Thread(target=fn, args=args, daemon=True).start()

    def _handle_key_event(self, wparam: int, vk: int) -> bool:
        """Handle a non-injected key event; return True when the event should be suppressed."""
        if self._paused:
            return False
        now = time.monotonic()
        is_down = wparam in (WM_KEYDOWN, WM_SYSKEYDOWN)
        is_up = wparam in (WM_KEYUP, WM_SYSKEYUP)

        # Check Selection Rewrite hotkey first (supports combos like ctrl+alt+h or shift+right_alt)
        if self.rewrite_vk is not None and vk == self.rewrite_vk:
            if is_down and not self._rewrite_down and _modifiers_held(self.rewrite_mods):
                self._rewrite_down = True
                if not self._recording and self.on_rewrite_start is not None:
                    self._recording = True
                    self._active_mode = "rewrite"
                    self._dispatch(self.on_rewrite_start)
                return True
            if is_up and self._rewrite_down:
                self._rewrite_down = False
                if self._recording and self._active_mode == "rewrite":
                    self._recording = False
                    if self.on_rewrite_stop is not None:
                        self._dispatch(self.on_rewrite_stop)
                return True
            if self._rewrite_down and is_down:
                # Suppress OS key auto-repeat while user holds Rewrite hotkey
                return True

        if vk != self.vk_code:
            return False

        # Suppress menu-bar activation for non-Left-Alt push-to-talk keys (keeps Alt+Tab intact)
        suppress_main = vk != 0xA4

        if is_down:
            if self._key_down:
                return suppress_main
            self._key_down = True
            self._press_ts = now

            if self._locked and self._recording:
                self._locked = False
                self._recording = False
                self._dispatch(self.on_stop)
                return suppress_main

            if (now - self._last_tap_ts) * 1000.0 <= self.double_tap_lock_ms:
                self._locked = True
                if not self._recording:
                    self._recording = True
                    self._active_mode = "dictate"
                    self._dispatch(self.on_start, True)
                return suppress_main

            if not self._recording:
                self._recording = True
                self._active_mode = "dictate"
                self._dispatch(self.on_start, False)
            return suppress_main

        elif is_up:
            if not self._key_down:
                return False
            self._key_down = False
            held_ms = (now - self._press_ts) * 1000.0
            if held_ms <= self.double_tap_lock_ms:
                self._last_tap_ts = now

            if not self._locked and self._recording and self._active_mode == "dictate":
                self._recording = False
                self._dispatch(self.on_stop)
            return suppress_main

        return False

    def _run_loop(self) -> None:
        self._thread_id = kernel32.GetCurrentThreadId()

        def _low_level_proc(n_code: int, wparam: WPARAM, lparam: LPARAM) -> LRESULT:
            if n_code >= 0 and lparam:
                info = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if not (info.flags & LLKHF_INJECTED) and self._handle_key_event(
                    int(wparam), int(info.vkCode)
                ):
                    return 1
            return user32.CallNextHookEx(self._hook, n_code, wparam, lparam)

        self._proc_ref = HOOKPROC(_low_level_proc)
        self._hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc_ref, None, 0)
        self._ready.set()

        if not self._hook:
            return

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        user32.UnhookWindowsHookEx(self._hook)
        self._hook = None

    def start(self) -> None:
        """Start the background Win32 hook message pump."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._ready.clear()
        self._thread = threading.Thread(target=self._run_loop, name="HyperHHook", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)

    def stop(self) -> None:
        """Stop the Win32 hook message pump cleanly."""
        if self._thread_id is not None:
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
            self._thread_id = None
