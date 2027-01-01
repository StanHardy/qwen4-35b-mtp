"""Shared preset fixtures and card limits for the unit tests."""
from pathlib import Path

import presets

ROOT = Path(__file__).resolve().parent.parent
SHARED_PRESETS = presets.load_presets()
PRESET_NAMES = presets.names(SHARED_PRESETS)
DEFAULT_PRESET = presets.default(SHARED_PRESETS)
OTHER_PRESET = next((p for p in SHARED_PRESETS if p["name"] != DEFAULT_PRESET["name"]), DEFAULT_PRESET)
NON_DEFAULT_PRESET = OTHER_PRESET["name"]
FAST_PRESET = next((p for p in SHARED_PRESETS if p["fast_cache"] > 0), None)
SLOW_PRESET = next((p for p in SHARED_PRESETS if p["fast_cache"] <= 0), None)


def load_card_limits():
    values = {}
    path = ROOT / "rtx-3060" / "card.conf"
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if sep:
            values[key.strip()] = int(value.strip())
    return values


CARD_LIMITS = load_card_limits()


def switches(p):
    if p["draft_ub"]:
        return f"QWEN4_DRAFT_UB={p['draft_ub']} source rtx-3060/env.sh deep"
    return "source rtx-3060/env.sh short"


def env_log_first_line(p):
    return "# " + switches(p)
