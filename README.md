# HyperH — Win + H, Reimagined

> **Weightless, open-source voice dictation for Windows.**  
> Hold one key anywhere, speak naturally, and release — clean text lands straight into your cursor.

---

## Quick Start (2 Minutes)

1. **Install dependencies** (Python 3.10+ on Windows):
   ```powershell
   pip install -r requirements.txt
   ```
   *(Optional, for Hybrid or 100% Offline mode: `pip install faster-whisper huggingface_hub`)*
2. **Launch HyperH**:
   ```powershell
   python run.py
   ```
   On first launch, the **Welcome & Setup Wizard** guides you through choosing **Cloud Free Tier** (paste a free key from [console.groq.com/keys](https://console.groq.com/keys)), **Hybrid**, or **100% Offline**, testing your microphone, and setting your hotkey.
3. **Start dictating anywhere**:
   - **Hold `Right Alt`** (double-tap to lock hands-free) → speak → release to paste.
   - **Highlight text + hold `Ctrl+Alt+H`** → say *"make this shorter"* or *"translate to Spanish"* to rewrite in-place.
   - Click the orange **H** icon in your Windows system tray anytime to open **Settings**, **History & Usage**, or the **Setup Wizard**.

---

## Why HyperH? (Our USP)

Built as a faster, smarter, near-zero-footprint alternative to Windows `Win + H` and heavy Electron dictation apps:

- **Weightless on Hardware**: `< 40 MB` RAM and `0.0%` idle CPU via event-driven Win32 `WH_KEYBOARD_LL` hooks—no Chromium/Electron runtime, no PowerShell subprocesses.
- **C/C++ Accelerated Pipeline**: Audio capture (`PortAudio`), ring buffers (`NumPy`), silence trimming (`WebRTC VAD`), FLAC compression (`libsndfile`), and JSON parsing (`orjson`) all run in native compiled code.
- **Smart Formatting**: Automatically resolves spoken numbers vs. words (`₹500`, `4:30 PM`, `95%`), spelled acronyms (`API`, `.py`), proper noun capitalization, and spoken backtracking (*"2, actually 3"*).
- **Clipboard Safe**: Snapshots and restores your clipboard on every paste.
- **App-Aware**: Detects whether your cursor is in VS Code, WhatsApp, or Gmail and adapts formatting automatically.
- **100% Free & Open Source**: Bring your own free Groq API key from [console.groq.com/keys](https://console.groq.com/keys).

---

## Documentation Suite (Ready for Builder Agent)

1. [ARCHITECTURE.md](file:///c:/Users/Niloy/Downloads/Personal/python/brain_dump/02_Active_Projects/HyperH/ARCHITECTURE.md) — C/C++ library stack, thread/hook design, audio/FLAC/Groq pipeline, file tree, and resource targets.
2. [FORMATTING_SPEC.md](file:///c:/Users/Niloy/Downloads/Personal/python/brain_dump/02_Active_Projects/HyperH/FORMATTING_SPEC.md) — Numbers vs. words (ITN), acronyms, proper noun capitalization, backtracking, and app-aware modes.
3. [BUILDER_PROMPT.md](file:///c:/Users/Niloy/Downloads/Personal/python/brain_dump/02_Active_Projects/HyperH/BUILDER_PROMPT.md) — Self-contained prompt to hand off directly to an autonomous builder agent.
