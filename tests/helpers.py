"""Shared preset fixtures and card limits for the unit tests."""
import os
import shutil
import socket
from pathlib import Path

import presets

ROOT = Path(__file__).resolve().parent.parent
BASH = shutil.which("bash") or "bash"
VOCAB_SHA256 = "9dbc21f91b07a11a20d0475bbfea98f2c9362d6ea1c51e6e85154f10eb200634"
SHARED_PRESETS = presets.load_presets(ROOT / presets.PRESETS_REL)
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


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def write_stub(directory, name, text):
    path = Path(directory) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    os.chmod(path, 0o755)
    return path


def copy_rtx_tree(dst, source=None):
    dst = Path(dst)
    source = ROOT if source is None else Path(source)
    target = dst / "rtx-3060"
    target.mkdir(parents=True, exist_ok=True)
    src_root = source / "rtx-3060"
    for src in src_root.rglob("*"):
        rel = src.relative_to(src_root)
        out = target / rel
        if src.is_dir():
            out.mkdir(parents=True, exist_ok=True)
        else:
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out)
    return dst


def switches(p):
    if p["draft_ub"]:
        return f"QWEN4_DRAFT_UB={p['draft_ub']} source rtx-3060/env.sh deep"
    return "source rtx-3060/env.sh short"


def env_log_first_line(p):
    return "# " + switches(p)
