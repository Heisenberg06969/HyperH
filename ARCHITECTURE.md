# ARCHITECTURE — HyperH (Ultra-Light Voice Dictation Engine)

> **Mission**: A weightless, open-source, C/C++-accelerated replacement for Windows `Win + H`—powered by Groq's free-tier LPU inference (`whisper-large-v3-turbo` + `llama`), using `< 40 MB` RAM and `0%` idle CPU.

---

## 1. Core Design Philosophy (Why Not Electron?)

Existing open-source tools (like Voxa) wrap a `150 MB+` Electron/Chromium runtime around spawned PowerShell subprocesses and `curl.exe` calls—introducing subprocess latency, clipboard clobbering, and unnecessary RAM footprint.

**HyperH** flips this:
1. **Python as Thin Orchestrator, C/C++ for All Heavy Work**: Every latency-sensitive layer (audio I/O, numerical ring buffers, VAD silence trimming, FLAC compression, JSON serialization, Win32 keyboard hooks, clipboard & input injection, UI rendering) delegates directly to compiled **C / C++ / Rust** extensions or native Windows DLLs.
2. **Zero Polling, Pure Event-Driven Idle**: Uses Windows `SetWindowsHookExW` (`WH_KEYBOARD_LL`) message pump so idle CPU usage stays at `~0.0%`.
3. **Zero Clipboard Clobbering**: Snapshots the user's clipboard before pasting dictated text and restores it cleanly afterward.
4. **Silence Trimming Before Upload**: Strips leading/trailing dead air in C/NumPy and encodes to FLAC (`libsndfile`) so uploads are ~60% smaller than raw WAV and free-tier Groq audio seconds last longer.

---

## 2. Tech Stack (C/C++ Backed Python Libraries)

| Layer | Library | Underlying Native Engine | Why |
|---|---|---|---|
| **Audio Capture** | `sounddevice` | **PortAudio (C)** | Direct WASAPI low-latency 16 kHz mono PCM stream into NumPy arrays |
| **DSP / Ring Buffer** | `numpy` | **C / BLAS** | Zero-copy audio framing, RMS energy calculation, fast silence trimming |
| **Voice Activity (VAD)** | `webrtcvad-wheels` *(or NumPy RMS fallback)* | **WebRTC C++ VAD** | Strips silent chunks before sending audio to Groq |
| **Audio Encoding** | `soundfile` | **libsndfile + libFLAC (C)** | Encodes 16 kHz mono PCM to in-memory FLAC (`BytesIO`), cutting payload ~60% |
| **HTTP / TLS** | `httpx` (HTTP/2) | **C/OpenSSL** | Persistent connection pooling to `api.groq.com` (eliminates repeated TLS handshakes) |
| **JSON Parsing** | `orjson` | **Rust / SIMD** | Sub-millisecond JSON serialization/deserialization |
| **Global Hotkeys** | `ctypes` -> `user32.dll` | **Win32 C API** | `WH_KEYBOARD_LL` hook for hold-to-talk & double-tap hands-free lock |
| **Active App Detection** | `ctypes` -> `user32.dll` / `psutil` | **Win32 C API** | Reads foreground `.exe` & window title to auto-select formatting tone |
| **Paste & Key Injection** | `ctypes` -> `user32.dll` | **Win32 `SendInput` (C)** | Saves clipboard -> sets Unicode text -> sends `Ctrl+V` -> restores clipboard |
| **Tray & Floating Pill** | `pystray` + native `tkinter` / `ctypes` layered window | **Win32 GDI / Tk (C)** | Borderless `WS_EX_NOACTIVATE | WS_EX_TOPMOST` pill that never steals cursor focus |

**Target Resource Budget**:
- Idle RAM: **25–40 MB**
- Idle CPU: **0.0%**
- End-to-end latency (key release → clean text pasted): **~350–650 ms**

---

## 3. End-to-End Execution Pipeline

```
[1] Win32 Low-Level Keyboard Hook (WH_KEYBOARD_LL)
      │  Hold key (e.g. Right Alt / F9 / Win+Alt) OR double-tap to lock
      ▼
[2] PortAudio C Stream (16 kHz, 16-bit mono) -> NumPy Ring Buffer
      │  Live RMS level -> Non-focus-stealing Floating Pill waveform
      ▼
[3] Key Release -> WebRTC C++ VAD Silence Trim -> In-Memory FLAC (libsndfile)
      │
      ├──► (Parallel Prep) Snapshot Foreground App (exe + title) & Clipboard
      │
      ▼
[4] Stage 1: Groq STT (`whisper-large-v3-turbo`)
      │  Seeded with user's custom glossary/proper-noun `prompt` hint
      │  Returns raw verbatim transcript (~150–250 ms)
      ▼
[5] Stage 2: Groq Formatter (`llama-3.1-8b-instant` / `llama-3.3-70b-versatile`)
      │  Applies:
      │   - Spoken numbers -> digits/currency/dates (ITN)
      │   - Spelled letters & acronyms ("A P I" -> "API")
      │   - Proper noun capitalization & custom dictionary
      │   - Backtracking ("at 2, actually 3 PM" -> "at 3 PM")
      │   - App-aware tone (Code IDE vs Email vs Chat)
      │  (~120–250 ms)
      ▼
[6] Win32 Clipboard Snapshot -> Paste (`Ctrl+V` via `SendInput`) -> Restore Clipboard
      │
      ▼
[7] Append to local SQLite/JSONL history + update free-tier Groq quota counter
```

---

## 4. Planned Directory & File Overview

```
02_Active_Projects/HyperH/
├── ARCHITECTURE.md          # System architecture, C/C++ stack & latency budget
├── FORMATTING_SPEC.md       # Rules for numbers, letters, caps, backtracking & modes
├── BUILDER_PROMPT.md        # Autonomous prompt for the builder agent
├── README.md                # Project overview, USP, setup & roadmap
├── requirements.txt         # Pinned C-backed Python dependencies
├── config.example.json      # Default settings schema (hotkey, Groq key, glossary, modes)
├── run.py                   # Entrypoint (starts tray, hook thread, pipeline)
├── hyperh/
│   ├── __init__.py
│   ├── config.py            # Config & custom dictionary loader/saver (~/.hyperh/config.json)
│   ├── audio.py             # PortAudio capture + NumPy ring buffer + WebRTC VAD + FLAC encoder
│   ├── groq_client.py       # Persistent HTTP/2 client for Whisper Turbo + Llama cleanup + quota tracker
│   ├── formatter.py         # System prompts, deterministic regex pre/post guards, app-aware modes
│   ├── win32_hooks.py       # ctypes WH_KEYBOARD_LL hotkey detector + foreground window inspector
│   ├── win32_paste.py       # Safe clipboard snapshot/restore + SendInput Ctrl+V + selection reader
│   ├── ui_pill.py           # Borderless topmost non-activating floating pill (recording/thinking/done)
│   ├── ui_tray.py           # System tray icon + lightweight Settings/History/Dictionary dialog
│   └── history.py           # Local dictation history & Groq free-tier usage tracking
└── tests/
    ├── test_audio_vad.py    # Unit tests for silence trimming & FLAC encoding
    ├── test_formatter.py    # Unit tests for numbers, acronyms, proper nouns & backtracking
    └── test_groq_mock.py    # End-to-end mocked pipeline latency & error-handling tests
```

---

## 5. Resilience & Edge Cases

1. **Zero Focus Theft**: The floating pill MUST use `WS_EX_NOACTIVATE` (`0x08000000`) + `WS_EX_TOPMOST` (`0x00000008`) so clicking or showing the pill never steals keyboard focus from VS Code, Chrome, WhatsApp, or Notepad.
2. **Short/Accidental Tap Guard**: Recordings shorter than `300 ms` or containing `0` speech frames from VAD are discarded locally without wasting a Groq API call.
3. **Clipboard Safety**: Always preserve non-text or text clipboard data (or restore text clipboard cleanly after `~120 ms` paste settle delay) so the user doesn't lose what they copied.
4. **Rate-Limit & Network Resilience**: Graceful retry or clear non-blocking pill toast on Groq `429` / timeout, with automatic audio backup of the last failed clip so the user can retry without re-speaking.
5. **Security**: Groq API key stored locally in `%USERPROFILE%\.hyperh\config.json`; never logged or transmitted anywhere except `https://api.groq.com`.
