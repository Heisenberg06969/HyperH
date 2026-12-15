# FORMATTING & INTELLIGENCE SPEC — HyperH

> How HyperH transforms raw Whisper transcripts into crisp, context-aware text—handling numbers, letters, proper nouns, self-corrections, and active-app tone.

---

## 1. Two-Stage Transcription + Formatting Strategy

Whisper `whisper-large-v3-turbo` is fast and accurate at recognizing words, **but** raw STT output often struggles with:
- Spoken numbers vs digits (*"twenty five hundred rupees"* vs *"two options"*)
- Spelled-out letters & file extensions (*"dot py"*, *"C S S"*, *"U R L"*)
- Domain proper nouns & local names (*"Niloy"*, *"Kolkata"*, *"GamaRoots"*, *"PySide6"*)
- Spoken self-corrections (*"meet at 2, actually make it 3:30 PM"*)

HyperH solves this with **two coordinated stages**:

### Stage 1: Whisper Prompt Seeding
When calling `POST /openai/v1/audio/transcriptions`:
- Model: `whisper-large-v3-turbo`
- `response_format`: `json`
- `prompt`: Dynamically built from the user's **Custom Dictionary** + **Active App Context** (up to ~200 tokens), e.g.:
  > `"Vocabulary: HyperH, Groq, Whisper, Niloy, Kolkata, ₹, TypeScript, FastAPI, GitHub."`
  This biases Whisper's decoder toward exact spelling *before* Stage 2 even runs.

### Stage 2: Fast LLM Formatter (`llama-3.1-8b-instant` default, `llama-3.3-70b-versatile` optional)
Temperature `0.0`, strict system prompt, returning **only** the formatted text with zero conversational wrapper.

---

## 2. Deterministic Formatting Rules

### A. Numbers vs. Words (Smart ITN)
- **Use Digits (`0-9`) for**:
  - Quantities >= 10, measurements, counts, scores, versions (`"version two point one"` → `version 2.1`, `"fifteen minutes"` → `15 minutes`)
  - Currency (`"five hundred rupees"` → `₹500`, `"twenty five dollars"` → `$25`, `"two thousand"` → `2,000`)
  - Dates & Times (`"march fifth"` → `March 5`, `"four thirty pm"` → `4:30 PM`)
  - Percentages & Ratios (`"ninety five percent"` → `95%`)
  - Phone numbers, OTPs, IDs, street numbers
- **Keep Words for**:
  - Small narrative/idiomatic numbers (`"one of a kind"`, `"a couple of days"`, `"second thought"`, `"wait a second"`)
  - Single-digit conversational counts (`"two friends"`, `"three steps"`) unless paired with units/currency/time (`"2 PM"`, `"3 kg"`, `"5 minutes"`).

### B. Spelled-Out Letters, Acronyms & Code Tokens
- Spelled letters → uppercase acronym (`"A P I"` → `API`, `"U I"` → `UI`, `"S Q L"` → `SQL`)
- Spoken punctuation / developer syntax (especially in Code Mode):
  - `"dot py"` / `"dot js"` / `"dot md"` → `.py` / `.js` / `.md`
  - `"slash"` / `"underscore"` / `"dash"` → `/` / `_` / `-` (when dictating identifiers or paths)
  - `"open paren"` / `"new line"` / `"new paragraph"` → `(`, `\n`, `\n\n`

### C. Proper Nouns & Capitalization
- Automatically capitalize:
  - People's names, cities, countries, days, months
  - Software, brands, libraries (`Python`, `Groq`, `Windows`, `WhatsApp`, `GitHub`, `VS Code`)
  - Exact casing from the user's **Custom Dictionary** (`"gama roots"` → `GamaRoots`, `"zen web studio"` → `Zen Web Studio`).

### D. Backtracking & Filler Removal
- Strip filler disfluencies (`"um"`, `"uh"`, `"like, you know"` when clearly hesitation).
- Resolve self-corrections cleanly:
  - *"Let's meet on Tuesday, actually make it Thursday at 4"* → `Let's meet on Thursday at 4.`
  - *"Set timeout to 5, sorry 10 seconds"* → `Set timeout to 10 seconds.`

---

## 3. App-Aware Formatting Modes

HyperH inspects the foreground `.exe` and window title via Win32 `GetForegroundWindow` and auto-selects a profile (user can override anytime):

| Mode | Triggered Apps (Examples) | Behavior |
|---|---|---|
| **Code / Prompt** | `Code.exe`, `Antigravity IDE.exe`, `WindowsTerminal.exe`, `Cursor.exe` | Preserves technical terms, file extensions (`.py`, `.ts`), camelCase/snake_case hints, structured bullet lists for AI prompts |
| **Chat / Casual** | `WhatsApp.exe`, `Discord.exe`, `Telegram.exe`, `Slack.exe` | Concise, natural tone; skips overly stiff periods on 1-line messages |
| **Email / Formal** | `OUTLOOK.EXE`, `mail.google.com` in browser title | Proper greeting/sign-off paragraphing, crisp grammar, formal punctuation |
| **Clean Default** | Any other app (Notepad, Notion, Docs, browser) | Balanced clean prose, smart numbers, proper nouns, bullet lists when enumerating |

---

## 4. Selection Rewrite Mode (Future / v0.2)

If the user has text **highlighted** when they hold a secondary hotkey (e.g., `Ctrl + Alt + H`):
1. HyperH copies the selected text silently.
2. User speaks an instruction: *"Make this more concise"*, *"Fix grammar"*, *"Turn this into a polite WhatsApp reply"*, or *"Translate to Bengali"*.
3. Stage 2 transforms the selected text using the spoken instruction and pastes the replacement in-place.
