# AUTONOMOUS BUILDER AGENT PROMPT — HyperH

> **Instructions for the Builder Agent**:
> You are tasked with building **HyperH**, an ultra-lightweight, C/C++-accelerated open-source voice dictation utility for Windows (a faster, smarter alternative to Windows `Win + H` and Electron-based tools).
> Read [ARCHITECTURE.md](file:///c:/Users/Niloy/Downloads/Personal/python/brain_dump/02_Active_Projects/HyperH/ARCHITECTURE.md) and [FORMATTING_SPEC.md](file:///c:/Users/Niloy/Downloads/Personal/python/brain_dump/02_Active_Projects/HyperH/FORMATTING_SPEC.md) thoroughly before writing any code.

---

## 1. Project Context & Constraints

- **Target Directory**: `02_Active_Projects/HyperH/`
- **Core Stack**: Python 3.11+ orchestrating native C/C++/Rust-backed libraries:
  - `sounddevice` (PortAudio C) + `numpy` (C) + `soundfile` (libsndfile/FLAC C)
  - `webrtcvad-wheels` (WebRTC C++ VAD, with clean NumPy RMS fallback if unavailable)
  - `httpx[http2]` + `orjson` (persistent HTTP/2 connection pooling to `api.groq.com`)
  - `ctypes` Win32 API (`user32.dll`, `kernel32.dll`) for `WH_KEYBOARD_LL` global hotkeys, `GetForegroundWindow`, clipboard snapshot/restore, and `SendInput` `Ctrl+V`
  - `pystray` + minimal `tkinter` / `ctypes` layered window (`WS_EX_NOACTIVATE | WS_EX_TOPMOST`) for the non-focus-stealing floating pill
- **Hard Constraints**:
  - **NO Electron, NO PySide6/PyQt Chromium bloat, NO PowerShell subprocesses.**
  - **Zero focus theft**: Showing/updating the floating recording pill must never steal focus from the user's active app.
  - **Clipboard preservation**: Always snapshot and restore the user's clipboard after pasting.
  - **Discard empty/accidental taps**: Clips `< 300 ms` or with zero detected speech frames must not hit the Groq API.

---

## 2. Implementation Milestones

### Milestone 1: Project Scaffolding & Config (`config.py`, `requirements.txt`, `config.example.json`)
- Pin C-backed dependencies in `requirements.txt`.
- Implement `~/.hyperh/config.json` loader/saver with defaults:
  - `groq_api_key`
  - `stt_model`: `"whisper-large-v3-turbo"`
  - `llm_model`: `"llama-3.1-8b-instant"`
  - `hotkey`: `"right_alt"` (or configurable `vk_code`, supporting hold-to-talk + double-tap hands-free toggle)
  - `language`: `"en"`
  - `custom_dictionary`: list of proper nouns / terms (`["HyperH", "Groq", "Kolkata"]`)
  - `auto_app_mode`: `true`

### Milestone 2: C-Accelerated Audio & VAD Pipeline (`hyperh/audio.py`)
- Open 16 kHz mono `int16` `sounddevice.InputStream` writing into a pre-allocated NumPy buffer.
- Expose live RMS amplitude callback for the floating pill waveform.
- On stop: trim leading/trailing silence using `webrtcvad` (or NumPy RMS fallback), check minimum speech duration (`>= 300 ms`), and encode directly to an in-memory FLAC `BytesIO` buffer via `soundfile`.

### Milestone 3: Groq HTTP/2 Client & Smart Formatter (`hyperh/groq_client.py`, `hyperh/formatter.py`)
- Persistent `httpx.Client(http2=True)` to `https://api.groq.com/openai/v1/`.
- **Stage 1**: `transcribe(flac_bytes, dictionary_prompt, language)` → `whisper-large-v3-turbo`.
- **Stage 2**: `format_transcript(raw_text, app_context, custom_dictionary)` → `llama-3.1-8b-instant` at `temperature=0.0`.
- Implement app-aware system prompts per `FORMATTING_SPEC.md` (`code`, `chat`, `email`, `default`), enforcing:
  - Spoken numbers → digits/currency/dates/times (`₹500`, `4:30 PM`, `95%`) while preserving idiomatic words (`"one of a kind"`).
  - Spelled-out acronyms & extensions (`API`, `.py`).
  - Proper noun capitalization & custom dictionary casing.
  - Spoken backtracking resolution (*"2, actually 3"* → `3`).
- Track audio seconds & token usage in `hyperh/history.py`.

### Milestone 4: Native Win32 Hooks, Safe Paste & Non-Activating Pill (`win32_hooks.py`, `win32_paste.py`, `ui_pill.py`, `ui_tray.py`, `run.py`)
- Implement `WH_KEYBOARD_LL` hook in `win32_hooks.py` (supports hold-to-talk and double-tap hands-free lock) + `get_foreground_context()` returning `(exe_name, window_title)`.
- Implement `paste_text_safely(text)` in `win32_paste.py`: snapshot clipboard → set UTF-16 text → `SendInput` `Ctrl+V` → sleep `120 ms` → restore clipboard.
- Implement `ui_pill.py` using `WS_EX_NOACTIVATE | WS_EX_TOPMOST` so it floats near bottom-center showing `Listening...` (with live RMS bar), `Thinking...`, `Done`, or error states without stealing focus.
- Implement `ui_tray.py` with `pystray` menu (`Settings`, `History`, `Open Config`, `Quit`) and a clean Tkinter Settings window (API key input, hotkey picker, mic selector, custom dictionary editor).

### Milestone 5: Verification & Tests (`tests/`)
- Write `tests/test_audio_vad.py` (silence trimming, accidental <300ms tap rejection, valid in-memory FLAC output).
- Write `tests/test_formatter.py` (mode selection by `.exe`/title, prompt construction, dictionary injection, fallback on LLM failure).
- Write `tests/test_groq_mock.py` (mocked end-to-end pipeline verifying `whisper-large-v3-turbo` + `llama` calls and error handling).
- Run `pytest` and verify all tests pass, plus verify `run.py --check` / tray startup without errors.

---

*Begin by inspecting `ARCHITECTURE.md` and `FORMATTING_SPEC.md`, then implement Milestones 1 through 5 cleanly.*
