"""Safe Win32 clipboard snapshot/restore and SendInput Ctrl+V injection."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import time

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
VK_CONTROL = 0x11
VK_SHIFT = 0x10
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_MENU = 0x12
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_C = 0x43
VK_V = 0x56
VK_RETURN = 0x0D
VK_TAB = 0x09
ULONG_PTR = ctypes.c_size_t

_NAMED_KEYS: dict[str, int] = {
    "enter": VK_RETURN,
    "tab": VK_TAB,
}


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
user32.GetClipboardSequenceNumber.argtypes = []
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT

kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalFree.restype = wintypes.HGLOBAL


def _open_clipboard_retry(retries: int = 6, delay_s: float = 0.01) -> bool:
    for _ in range(retries):
        if user32.OpenClipboard(None):
            return True
        time.sleep(delay_s)
    return False


def get_clipboard_text() -> str | None:
    """Read CF_UNICODETEXT from the Windows clipboard, or None if unavailable."""
    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    if not _open_clipboard_retry():
        return None
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text: str) -> bool:
    """Write UTF-16LE text to the Windows clipboard."""
    if not _open_clipboard_retry():
        return False
    try:
        user32.EmptyClipboard()
        encoded = (text + "\0").encode("utf-16-le")
        hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        if not hmem:
            return False
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            kernel32.GlobalFree(hmem)
            return False
        ctypes.memmove(ptr, encoded, len(encoded))
        kernel32.GlobalUnlock(hmem)
        if not user32.SetClipboardData(CF_UNICODETEXT, hmem):
            kernel32.GlobalFree(hmem)
            return False
        return True
    finally:
        user32.CloseClipboard()


def send_ctrl_v() -> int:
    """Inject Ctrl+V keystrokes via Win32 SendInput."""
    events = (INPUT * 4)(
        INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(wVk=VK_CONTROL))),
        INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(wVk=VK_V))),
        INPUT(
            type=INPUT_KEYBOARD,
            union=_INPUT_UNION(ki=KEYBDINPUT(wVk=VK_V, dwFlags=KEYEVENTF_KEYUP)),
        ),
        INPUT(
            type=INPUT_KEYBOARD,
            union=_INPUT_UNION(ki=KEYBDINPUT(wVk=VK_CONTROL, dwFlags=KEYEVENTF_KEYUP)),
        ),
    )
    return int(user32.SendInput(4, events, ctypes.sizeof(INPUT)))


def _release_modifiers_for_copy() -> None:
    """Release Alt/Shift keys briefly so Ctrl+C isn't turned into Ctrl+Alt+C."""
    vks = (VK_LMENU, VK_RMENU, VK_MENU, VK_LSHIFT, VK_RSHIFT, VK_SHIFT)
    releases = (INPUT * len(vks))(
        *[
            INPUT(
                type=INPUT_KEYBOARD,
                union=_INPUT_UNION(ki=KEYBDINPUT(wVk=vk, dwFlags=KEYEVENTF_KEYUP)),
            )
            for vk in vks
        ]
    )
    user32.SendInput(len(vks), releases, ctypes.sizeof(INPUT))
    time.sleep(0.02)


def read_selected_text() -> tuple[str, str | None]:
    """Copy currently highlighted text via Ctrl+C without losing previous clipboard.

    Uses GetClipboardSequenceNumber() so non-text clipboards (images/files) are never wiped.
    Returns (selected_text, previous_clipboard_text).
    """
    previous = get_clipboard_text()
    seq_before = int(user32.GetClipboardSequenceNumber())

    _release_modifiers_for_copy()
    events = (INPUT * 4)(
        INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(wVk=VK_CONTROL))),
        INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(wVk=VK_C))),
        INPUT(
            type=INPUT_KEYBOARD,
            union=_INPUT_UNION(ki=KEYBDINPUT(wVk=VK_C, dwFlags=KEYEVENTF_KEYUP)),
        ),
        INPUT(
            type=INPUT_KEYBOARD,
            union=_INPUT_UNION(ki=KEYBDINPUT(wVk=VK_CONTROL, dwFlags=KEYEVENTF_KEYUP)),
        ),
    )
    user32.SendInput(4, events, ctypes.sizeof(INPUT))

    selected = ""
    for _ in range(10):
        time.sleep(0.02)
        if int(user32.GetClipboardSequenceNumber()) != seq_before:
            selected = get_clipboard_text() or ""
            if selected:
                break

    if not selected and previous is not None and int(user32.GetClipboardSequenceNumber()) != seq_before:
        set_clipboard_text(previous)
    return selected, previous


def send_key(vk_code: int) -> int:
    """Inject a single virtual key press + release via Win32 SendInput."""
    events = (INPUT * 2)(
        INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(wVk=vk_code))),
        INPUT(
            type=INPUT_KEYBOARD,
            union=_INPUT_UNION(ki=KEYBDINPUT(wVk=vk_code, dwFlags=KEYEVENTF_KEYUP)),
        ),
    )
    return int(user32.SendInput(2, events, ctypes.sizeof(INPUT)))


def send_named_key(name: str | None) -> bool:
    """Send a named trailing action key ('enter' or 'tab') via SendInput."""
    if not name:
        return False
    vk = _NAMED_KEYS.get(name.lower())
    if vk is None:
        return False
    return send_key(vk) == 2


def paste_text_safely(
    text: str,
    *,
    restore_clipboard: bool = True,
    restore_delay_ms: int = 120,
    trailing_key: str | None = None,
) -> bool:
    """Snapshot clipboard -> set text -> SendInput Ctrl+V -> optional trailing key -> restore."""
    if not text:
        return send_named_key(trailing_key)

    previous_text = get_clipboard_text() if restore_clipboard else None
    if not set_clipboard_text(text):
        return False

    sent = send_ctrl_v()
    if trailing_key:
        time.sleep(0.035)
        send_named_key(trailing_key)
    if restore_clipboard and previous_text is not None:
        time.sleep(max(40, restore_delay_ms) / 1000.0)
        set_clipboard_text(previous_text)

    return sent == 4
