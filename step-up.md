# HyperH — Step-Up Roadmap & Feature Log

> Living tracker of everything discussed, implemented, and planned for **HyperH**.  
> *Last updated: 2026-12-15*

---

## 1. Already Implemented

### Core Architecture & Dependencies
- [x] Weightless C/C++/Rust-backed Python stack (no Electron, no PowerShell subprocesses): `sounddevice` (PortAudio), `numpy`, `webrtcvad-wheels` (+ NumPy RMS fallback), `soundfile` (`libsndfile`/`libFLAC`), `httpx[http2]`, `orjson`, `pystray`, `Pillow`, and Win32 `ctypes`.
- [x] Isolated `src/` package layout (`run.py`, `src/`, `tests/`, `assets/`, `config.example.json`).
- [x] API key resolution order: `~/.hyperh/config.json` → `GROQ_API_KEY` env var → `.env`.

### Audio Capture, VAD & Encoding
- [x] 16 kHz mono `int16` PortAudio stream writing into a pre-allocated NumPy buffer.
- [x] WebRTC C++ VAD + NumPy RMS silence trimming with `150 ms` onset/tail padding.
- [x] Accidental tap (`< 300 ms`), pure-silence, and low-RMS (`< 0.003`) noise rejection.
- [x] Direct in-memory FLAC encoding (`io.BytesIO`) via `libsndfile`.

### Two-Stage Groq Pipeline & Intelligence
- [x] Persistent HTTP/2 connection pooling to `https://api.groq.com/openai/v1/`.
- [x] **Stage 1 (STT)**: `whisper-large-v3-turbo` (Fast) and `whisper-large-v3` (Accurate), selectable from **Tray → Settings**.
- [x] **Stage 2 (LLM Formatter)**: `openai/gpt-oss-20b` (default), `qwen/qwen3.8-27b`, and `openai/gpt-oss-120b` at `temperature=0.0` with deterministic fallback.
- [x] Smart formatting rules: Smart ITN (numbers, currency, times, percentages), acronyms & file extensions, backtracking/self-corrections (*"3pm, actually 4pm"* → `4 PM`), question-mark inference on direct/embedded questions, prompt-injection resistance, and whole-word custom dictionary casing.
- [x] Whisper prompt-echo hallucination guard (prevents leaking dictionary words on unclear clips).
- [x] App-aware formatting profiles (`code`, `chat`, `email`, `default`) via Win32 foreground inspection.

### Win32 Hooks, Safe Paste & Resilience
- [x] Event-driven `WH_KEYBOARD_LL` global hotkey hook (hold-to-talk + double-tap hands-free lock).
- [x] Safe clipboard snapshot → UTF-16LE set → `SendInput` `Ctrl+V` → clipboard restore.
- [x] Rotating file logger (`~/.hyperh/hyperh.log`) + failed audio backup (`~/.hyperh/last_failed.flac`) with **Retry Last Failed Clip** in the tray menu.
- [x] Rate-limit auto-routing & cooldowns:
  - LLM chain (`openai/gpt-oss-20b` → `openai/gpt-oss-120b` → `qwen/qwen3.8-27b`) and STT pair (`whisper-large-v3` ↔ `whisper-large-v3-turbo`).
  - Temporary routing on per-minute `429` bursts; sticky switch + pill notice on daily `429` exhaustion + Settings guard blocking switching back until reset.

### UI, Branding & Quota Visibility
- [x] 60 FPS `2×`-supersampled Win32 `UpdateLayeredWindow` floating capsule pill (`WS_EX_NOACTIVATE | WS_EX_TOPMOST` — floats above every window without stealing focus).
- [x] Clear pill feedback states: Listening (orange), Locked (light orange), Thinking (amber), Done (green), and Error toasts (`"Didn't catch that. Try again"`, `"Invalid API key"`, `"Rate limited (429)"`).
- [x] Black (`#09080D`) + Orange (`#FE6807`) dark theme across Pill, Tray, Settings, and History.
- [x] Windows 11 dark titlebars, custom H-pulse logo (`assets/hyperh_logo.png`, `.ico`, `.svg`), and explicit `AppUserModelID` for sharp taskbar icon rendering.
- [x] Left-click tray icon to open Settings directly; right-click for full tray menu.
- [x] Dual Groq rate-limit tracking (Speech STT + Formatter LLM) from `x-ratelimit-*` response headers + `~/.hyperh/history.jsonl`, shown in Tray menu, Settings, and History & Usage.

### Verification
- [x] 15 unit & mocked integration tests in `tests/` (`test_audio_vad.py`, `test_formatter.py`, `test_groq_mock.py`) + `python run.py --check`.

---

## 2. Not Yet Implemented (Planned / Discussed)

### Consumer App Packaging & First-Run Onboarding
- [ ] Package as a standalone Windows app (`PyInstaller --onedir --noconsole` + `Inno Setup` installer `HyperH-Setup.exe`, no Admin UAC required, optional Start-with-Windows registry toggle, < 0.5s launch).
- [x] First-run Welcome / Setup screen (`src/ui_setup.py`, `--setup`, and Tray **Setup Wizard...**):
  - **Cloud Free Tier (Weightless)**: `< 40 MB` RAM, highest accuracy, step-by-step guide + link to `console.groq.com/keys` + direct API key paste box + live **Verify** check.
  - **Hybrid & 100% Offline Mode (Unlimited, Zero API)**: Choose & download local models on demand into `~/.hyperh/models/` with disk/RAM/GPU specs and a clear warning about higher machine load & speed/accuracy trade-offs.
  - Plain-English overview of default hotkeys (`Right Alt`, `Ctrl+Alt+H`), version, and supported languages (noting English offers highest accuracy).

### Optional Offline Mode
- [x] Local STT via `faster-whisper` (CTranslate2 C++ in `src/offline_engine.py` with on-demand download + Settings UI):
  - `base.en` (~145 MB disk, ~400 MB RAM — fast on any CPU).
  - `small.en` (~480 MB disk, ~1 GB RAM — balanced CPU accuracy).
  - `large-v3-turbo` (~1.6 GB disk, ~3 GB VRAM — GPU recommended).
- [x] Local Formatting tiers:
  - **Lite Offline**: Local STT + HyperH deterministic rules (Voice Commands, Timers, Dictionary Casing) with zero LLM RAM overhead.
  - **Full Offline**: Optional `llama-cpp-python` (GGUF Q4_K_M presets: Gemma 3 1B, Qwen 2.5 1.5B, Qwen 2.5 3B, Llama 3.2 3B, Gemma 3 4B, Llama 3.1 8B, plus custom Hugging Face STT/GGUF URL downloader, Uninstall, and **Load Model** memory preloading).
- [x] **Hybrid Engine (`Local STT + Cloud LLM`)**: Runs `faster-whisper` locally (zero audio upload, unlimited STT) paired with Groq Cloud LLM formatting/AskHyper/Rewrite (~300 reqs/day), plus automatic Cloud-STT daily-limit fallback to local STT when downloaded.

### Voice Commands & Smart Lists
- [x] **Voice Commands (v1)**: `"new line"` / `"next line"`, `"new paragraph"` / `"next paragraph"`, `"press enter"` / `"hit enter"` (`VK_RETURN`), and `"press tab"` / `"hit tab"` (`VK_TAB`) — handled locally in `src/formatter.py` + `src/win32_paste.py` with a Settings toggle and false-positive guard.
- [x] **AI Ask-in-Flow (`ask Hyper` / `Hey Hyper`)**: Inline AI variable fill (`ask Hyper ... end` or `closing bracket`) and full prompt drafting (`Hey Hyper, ...`), seeded with current date & app mode, with a Settings toggle.
- [x] **Change Mode by Voice**: Spoken mode switching (*"Hey Hyper, switch to code mode"*, *"email mode"*, *"chat mode"*, *"auto mode"*) with pill notice confirmation.
- [x] **Smart Lists**: spoken enumerations (*"one eggs two milk three bread"*) → formatted numbered list (both Stage 2 LLM rule + deterministic local `apply_smart_lists`).

### Command / Selection Rewrite Mode (`v0.2`)
- [x] Highlight text + hold secondary hotkey (`Ctrl+Alt+H` default, configurable in Settings) + speak an instruction (*"make this more formal"*, *"fix grammar"*, *"translate to Bengali"*) to rewrite selected text in-place while preserving the clipboard.

### Snippets & Whisper Prompt Polish
- [x] **Snippets**: short spoken triggers (*"my booking link"*) expanding to saved full text blocks (`trigger => text` editor in Settings).
- [x] Removed the `"Vocabulary: "` prefix in `build_whisper_prompt()` to prevent Whisper from leaking `"Vocabulary"` on unclear audio.
- [x] **Voxa-Inspired High-ROI Polish**:
  - **Short-Utterance LLM Bypass**: skips the LLM on simple `< 7`-word phrases without triggers/questions/backtracking in `default`/`chat` modes (saves ~300–600 ms and Cloud LLM quota, configurable in Settings).
  - **`wrong => right` Custom Dictionary Pairs**: inline mishearing replacements (e.g., `hyper h => HyperH`, `n eight n => n8n`) alongside whole-word casing.
  - **Custom Style Mode + Prompt**: `App Mode = custom` paired with a user-defined formatting instruction in Settings.
  - **Press-Any-Key Hotkey Binder**: click **Press Key** in Settings to bind arbitrary Win32 keys, plus **Avg WPM**, **Time Saved**, **Copy Latest**, and a **Test Scratchpad** inside History & Usage.
  - **Per-Model Rate Limit Visibility**: Settings quota card + expandable `Limits ▾` table & History panel showing active models, status (`Active`/`Ready`/`Cooldown`/`Daily Limit`/`Local`), remaining quota, and reset timers.

### Web Landing Page, AI Video & Marketing
- [x] HyperH landing page featuring everyday plain-English copy, interactive demo preview, comparison table, and hero capsule pill animation in `#09080D` + `#FE6807` (`docs/index.html`, `docs/styles.css`, `docs/app.js`).
- [x] Promotional AI launch video storyboard & Google Flow (Veo 3.1) copy-paste prompt pack (`MARKETING_VIDEO.md`, `VIDEO_PROMPTS.md`).

### Voice Reminders & Timers (< 24 hours)
- [x] Local zero-CPU `threading.Timer` + `~/.hyperh/timers.json` persistence (`src/timers.py`, survives restarts, capped at `< 24h`).
- [x] Natural-language duration & clock-time parsing (`"30 seconds"`, `"120 seconds"`, `"5 minutes from now"`, `"5 hours and 30 minutes"`, `"at 4:30 PM"`) — works standalone or trailing on a drafted message.
- [x] Native Windows toast (`pystray.Icon.notify`) + dark `#09080D` / `#FE6807` **HyperH Reminder** popup with **Copy Message** button + Tray **Active Timers** cancel menu.

### Prompt Improver Mode (`"Hyper, improve this prompt"`)
- [ ] **Separate Prompt-Engineering Feature (`Hyper, improve this prompt`)**: Standalone mode/command (separate from normal dictation and Selection Rewrite) that takes a user's rough/plain-English prompt, understands its intent, and automatically rewrites it into a well-structured, high-signal prompt tailored for any target AI model or tool (text LLMs, coding assistants, image/video generators, etc.) so users get optimal results without needing prompt-engineering skills.
