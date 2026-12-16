<div align="center">

<img src="assets/hyperh_logo.png" alt="HyperH Logo" width="88" />

```text
██╗  ██╗██╗   ██╗██████╗ ███████╗██████╗ ██╗  ██╗
██║  ██║╚██╗ ██╔╝██╔══██╗██╔════╝██╔══██╗██║  ██║
███████║ ╚████╔╝ ██████╔╝█████╗  ██████╔╝███████║
██╔══██║  ╚██╔╝  ██╔═══╝ ██╔══╝  ██╔══██╗██╔══██║
██║  ██║   ██║   ██║     ███████╗██║  ██║██║  ██║
╚═╝  ╚═╝   ╚═╝   ╚═╝     ╚══════╝╚═╝  ╚═╝╚═╝  ╚═╝
```

### **Windows heard you. HyperH understood you.**
*Weightless, open-source voice dictation for Windows. Hold one key anywhere, speak naturally, and release — clean text lands straight at your cursor.*

[![Release v1.0.0](https://img.shields.io/badge/Release-v1.0.0-FE6807?style=for-the-badge&logo=github)](https://github.com/Heisenberg06969/HyperH/releases/tag/v1.0.0)
[![CI](https://img.shields.io/github/actions/workflow/status/Heisenberg06969/HyperH/ci.yml?branch=main&style=for-the-badge&label=CI)](https://github.com/Heisenberg06969/HyperH/actions)
[![Platform](https://img.shields.io/badge/Windows-10%20%2F%2011-09080D?style=for-the-badge&logo=windows)](https://github.com/Heisenberg06969/HyperH/releases/tag/v1.0.0)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](requirements.txt)
[![License: MIT](https://img.shields.io/badge/License-MIT-22C55E?style=for-the-badge)](LICENSE)
[![Sponsor](https://img.shields.io/badge/Sponsor-Diet%20Coke-EA4AAA?style=for-the-badge&logo=githubsponsors)](https://github.com/sponsors/Heisenberg06969)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-0%25%20Fee%20Tip-FF5E5B?style=for-the-badge&logo=kofi&logoColor=white)](https://ko-fi.com/heisenberg06969)

</div>

---

## Download & Quick Start

### Option A — Standalone Windows App (Recommended)
1. Download **`HyperH-v1.0.0-win64.zip`** from [**GitHub Releases (v1.0.0)**](https://github.com/Heisenberg06969/HyperH/releases/tag/v1.0.0).
2. Extract the archive and run **`HyperH.exe`**.
3. Follow the 3-step **Setup Wizard** (choose **Cloud Free Tier** with a key from [console.groq.com/keys](https://console.groq.com/keys), **Hybrid**, or **100% Offline**).

### Option B — Run from Source
```powershell
git clone https://github.com/Heisenberg06969/HyperH.git
cd HyperH
pip install -r requirements.txt
# Optional for Hybrid or 100% Offline STT:
pip install faster-whisper huggingface_hub
python run.py
```

---

## Core Controls

| Action | Shortcut / Voice Command | What Happens |
| :--- | :--- | :--- |
| **Push-to-Talk** | Hold **`Right Alt`** | Records speech, cleans fillers/corrections, pastes at cursor |
| **Hands-Free Lock** | Double-tap **`Right Alt`** | Locks recording hands-free; tap again to stop & paste |
| **Rewrite Highlighted Text** | Highlight + **`Ctrl + Alt + H`** | Say *"make this shorter"* or *"more polite"* to rewrite in-place |
| **Ask AI Mid-Sentence** | *"ask Hyper ...?"* / *"Hey Hyper, ..."* | Inserts the direct answer right at your cursor |
| **Switch Formatting Mode** | Say *"change mode"* or *"Hyper, code mode"* | Cycles `Auto → Default → Chat → Email → Code` |
| **Smart Reminders** | *"Hyper, remind me in 5 minutes"* | Sets a local timer with app context & popup **Copy Message** |

---

## Why HyperH?

- **Weightless on Hardware**: Event-driven Win32 `WH_KEYBOARD_LL` hooks (`0.0%` idle CPU) with no Chromium or Electron runtime.
- **C/C++ & Rust Accelerated**: `PortAudio` capture, `NumPy` ring buffers, `WebRTC VAD` silence trimming, `libsndfile` FLAC encoding, and `orjson` serialization.
- **Smart Cleanup**: Fixes spoken backtracking (*"at 2, actually 3 PM"* → `3 PM`), removes hesitation fillers (*"um"*, *"uh"*), and formats lists, currency (`₹500`, `$25`), and percentages (`95%`).
- **Dual Quota Ring Pill**: Live half-circle indicators around the floating pill show your **LLM** (left) and **STT** (right) daily quota at a glance, with custom colors in Settings.
- **Cloud, Hybrid, or 100% Offline**: Automatic rate-limit model fallback on Groq free tier, Hybrid local STT + cloud LLM, or fully offline Whisper + custom Hugging Face models.
- **Clipboard Safe**: Snapshots and restores your previous clipboard contents after every paste.

---

## Architecture

See [ARCHITECTURE.md](ARCHITECTURE.md) for the thread/hook architecture, C/C++ pipeline, and module layout.

---

## Buy Me a Diet Coke ♥

Everyone says *"buy me a coffee."* Coffee is overrated. My code runs better on **Diet Coke**. Help me keep building free stuff!

- **Ko-fi (0% platform fee)**: [ko-fi.com/heisenberg06969](https://ko-fi.com/heisenberg06969)
- **GitHub Sponsors**: [github.com/sponsors/Heisenberg06969](https://github.com/sponsors/Heisenberg06969)
- **USDT (TRC20)**: `TPxdc8AbiRe5KrPxNexdtL1knp2NYWZy3d`
