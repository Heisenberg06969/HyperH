"""Configuration loader and saver for HyperH (~/.hyperh/config.json)."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

try:
    import orjson
except ImportError:  # pragma: no cover - fallback before dependencies are installed
    orjson = None  # type: ignore[assignment]


CONFIG_DIR = Path.home() / ".hyperh"
CONFIG_PATH = CONFIG_DIR / "config.json"

# Win32 Virtual-Key codes for supported single-key hotkeys
HOTKEY_VK_MAP: dict[str, int] = {
    "right_alt": 0xA5,     # VK_RMENU
    "left_alt": 0xA4,      # VK_LMENU
    "right_ctrl": 0xA3,    # VK_RCONTROL
    "f8": 0x77,            # VK_F8
    "f9": 0x78,            # VK_F9
    "f10": 0x79,           # VK_F10
    "f12": 0x7B,           # VK_F12
    "scroll_lock": 0x91,   # VK_SCROLL
    "pause": 0x13,         # VK_PAUSE
}

REWRITE_HOTKEY_PRESETS: tuple[str, ...] = (
    "ctrl+alt+h",
    "shift+right_alt",
    "f9",
    "f8",
    "f10",
)

VALID_MODES = ("auto", "code", "chat", "email", "custom", "default")
VALID_ENGINE_MODES = ("cloud", "hybrid", "offline")


@dataclass
class HyperHConfig:
    """User configuration for HyperH."""

    engine_mode: str = "cloud"
    groq_api_key: str = ""
    stt_model: str = "whisper-large-v3-turbo"
    llm_model: str = "openai/gpt-oss-20b"
    offline_stt_model: str = "base.en"
    offline_llm_model: str = "none"
    hotkey: str = "right_alt"
    hotkey_vk: int | None = None
    rewrite_hotkey: str = "ctrl+alt+h"
    double_tap_lock_ms: int = 350
    language: str = "en"
    custom_dictionary: list[str] = field(
        default_factory=lambda: ["HyperH", "Groq", "Kolkata"]
    )
    snippets: dict[str, str] = field(default_factory=dict)
    auto_app_mode: bool = True
    mode_override: str = "auto"
    audio_device: int | str | None = None
    min_duration_ms: int = 300
    vad_aggressiveness: int = 2
    restore_clipboard: bool = True
    clipboard_restore_delay_ms: int = 120
    voice_commands_enabled: bool = True
    ai_commands_enabled: bool = True
    smart_llm_bypass: bool = True
    custom_prompt: str = ""
    pill_llm_quota_color: str = "#38BDF8"
    pill_stt_quota_color: str = "#22C55E"
    setup_completed: bool = False

    def effective_api_key(self) -> str:
        """Return the configured Groq API key, falling back to GROQ_API_KEY env var or .env."""
        key = (self.groq_api_key or "").strip()
        if key:
            return key
        env_key = os.environ.get("GROQ_API_KEY", "").strip()
        if env_key:
            return env_key
        dotenv_candidates = [Path(__file__).resolve().parent.parent / ".env"]
        if getattr(sys, "frozen", False):
            dotenv_candidates.insert(0, Path(sys.executable).resolve().parent / ".env")
        for dotenv_path in dotenv_candidates:
            if not dotenv_path.exists():
                continue
            for line in dotenv_path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or "=" not in stripped:
                    continue
                k, v = stripped.split("=", 1)
                if k.strip() == "GROQ_API_KEY":
                    return v.strip().strip('"').strip("'")
        return ""

    def resolve_hotkey_vk(self) -> int:
        """Resolve the Win32 virtual-key code for the configured hotkey."""
        if self.hotkey_vk is not None:
            return int(self.hotkey_vk)
        normalized = (self.hotkey or "right_alt").strip().lower()
        if normalized not in HOTKEY_VK_MAP:
            raise ValueError(
                f"Unsupported hotkey {self.hotkey!r}. "
                f"Choose one of {sorted(HOTKEY_VK_MAP)} or set hotkey_vk."
            )
        return HOTKEY_VK_MAP[normalized]

    def resolve_rewrite_hotkey(self) -> tuple[int, frozenset[str]]:
        """Parse rewrite_hotkey (e.g. 'ctrl+alt+h' or 'f9') into (vk_code, modifiers)."""
        return parse_hotkey_spec(self.rewrite_hotkey or "ctrl+alt+h")


_EXTRA_HOTKEY_VKS: dict[str, int] = {
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73,
    "f5": 0x74, "f6": 0x75, "f7": 0x76, "f11": 0x7A,
    "space": 0x20, "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23,
}


def parse_hotkey_spec(spec: str) -> tuple[int, frozenset[str]]:
    """Parse a hotkey string like 'ctrl+alt+h' or 'f9' into (vk_code, modifier_set)."""
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if not parts:
        raise ValueError("Empty hotkey specification.")
    mods: set[str] = set()
    key_part = parts[-1]
    for mod in parts[:-1]:
        if mod in ("ctrl", "control"):
            mods.add("ctrl")
        elif mod == "alt":
            mods.add("alt")
        elif mod == "shift":
            mods.add("shift")
        else:
            raise ValueError(f"Unsupported modifier {mod!r} in {spec!r}.")
    if key_part in HOTKEY_VK_MAP:
        return HOTKEY_VK_MAP[key_part], frozenset(mods)
    if key_part in _EXTRA_HOTKEY_VKS:
        return _EXTRA_HOTKEY_VKS[key_part], frozenset(mods)
    if len(key_part) == 1 and key_part.isalnum():
        return ord(key_part.upper()), frozenset(mods)
    raise ValueError(f"Unsupported hotkey {spec!r}.")


def _dumps_json(data: dict[str, Any]) -> bytes:
    if orjson is not None:
        return orjson.dumps(data, option=orjson.OPT_INDENT_2) + b"\n"
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _loads_json(raw: bytes) -> dict[str, Any]:
    if orjson is not None:
        loaded = orjson.loads(raw)
    else:
        loaded = json.loads(raw.decode("utf-8"))
    if not isinstance(loaded, dict):
        raise TypeError("Config JSON root must be an object.")
    return loaded


def _sanitize_dict(raw: dict[str, Any]) -> dict[str, Any]:
    """Filter raw JSON keys to known HyperHConfig fields and normalize values."""
    known = {f.name for f in fields(HyperHConfig)}
    filtered = {k: v for k, v in raw.items() if k in known}

    if "custom_dictionary" in filtered:
        items = filtered["custom_dictionary"]
        if isinstance(items, list):
            filtered["custom_dictionary"] = [
                str(item).strip() for item in items if str(item).strip()
            ]
        else:
            filtered["custom_dictionary"] = HyperHConfig().custom_dictionary

    if "snippets" in filtered:
        raw_snip = filtered["snippets"]
        if isinstance(raw_snip, dict):
            filtered["snippets"] = {
                str(k).strip().lower(): str(v).strip()
                for k, v in raw_snip.items()
                if str(k).strip() and str(v).strip()
            }
        else:
            filtered["snippets"] = {}

    if "vad_aggressiveness" in filtered:
        filtered["vad_aggressiveness"] = max(0, min(3, int(filtered["vad_aggressiveness"])))

    if "min_duration_ms" in filtered:
        filtered["min_duration_ms"] = max(100, int(filtered["min_duration_ms"]))

    if "mode_override" in filtered:
        mode = str(filtered["mode_override"]).strip().lower()
        filtered["mode_override"] = mode if mode in VALID_MODES else "auto"

    if "engine_mode" in filtered:
        em = str(filtered["engine_mode"]).strip().lower()
        filtered["engine_mode"] = em if em in VALID_ENGINE_MODES else "cloud"

    if "custom_prompt" in filtered:
        filtered["custom_prompt"] = str(filtered["custom_prompt"] or "").strip()

    if "smart_llm_bypass" in filtered:
        filtered["smart_llm_bypass"] = bool(filtered["smart_llm_bypass"])

    if "hotkey_vk" in filtered and filtered["hotkey_vk"] is not None:
        try:
            vk = int(filtered["hotkey_vk"])
            filtered["hotkey_vk"] = vk if 1 <= vk <= 254 else None
        except (TypeError, ValueError):
            filtered["hotkey_vk"] = None

    if "hotkey" in filtered:
        hk = str(filtered["hotkey"] or "").strip().lower()
        if not hk or (hk not in HOTKEY_VK_MAP and filtered.get("hotkey_vk") is None):
            filtered["hotkey"] = "right_alt"
            filtered["hotkey_vk"] = None
        else:
            filtered["hotkey"] = hk

    if "rewrite_hotkey" in filtered:
        rw = str(filtered["rewrite_hotkey"] or "").strip().lower()
        try:
            parse_hotkey_spec(rw)
            filtered["rewrite_hotkey"] = rw
        except ValueError:
            filtered["rewrite_hotkey"] = "ctrl+alt+h"

    if "double_tap_lock_ms" in filtered:
        try:
            filtered["double_tap_lock_ms"] = max(100, min(1500, int(filtered["double_tap_lock_ms"])))
        except (TypeError, ValueError):
            filtered["double_tap_lock_ms"] = 350

    if "setup_completed" in filtered:
        filtered["setup_completed"] = bool(filtered["setup_completed"])
    elif str(filtered.get("groq_api_key", "")).strip():
        filtered["setup_completed"] = True

    return filtered


def load_config(
    path: Path | None = None,
    *,
    create_if_missing: bool = True,
) -> HyperHConfig:
    """Load HyperHConfig from disk, creating defaults if missing or corrupt."""
    target = path or CONFIG_PATH
    if not target.exists():
        cfg = HyperHConfig()
        if create_if_missing:
            save_config(cfg, target)
        return cfg

    try:
        raw = _loads_json(target.read_bytes())
        return HyperHConfig(**_sanitize_dict(raw))
    except (OSError, ValueError, TypeError, UnicodeDecodeError):
        try:
            target.replace(target.with_suffix(".json.bak"))
        except OSError:
            pass  # best-effort backup of corrupt config
        return HyperHConfig()


def save_config(config: HyperHConfig, path: Path | None = None) -> Path:
    """Persist HyperHConfig to disk atomically."""
    target = path or CONFIG_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_suffix(".tmp")
    tmp_path.write_bytes(_dumps_json(asdict(config)))
    tmp_path.replace(target)
    return target
