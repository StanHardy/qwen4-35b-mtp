#!/usr/bin/env python3
"""Load rtx-3060/presets.conf, the one shared source of preset names and defaults."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
PRESETS_REL = Path("rtx-3060") / "presets.conf"
PRESETS_FILE = ROOT / PRESETS_REL
PRESETS_LABEL = PRESETS_REL.as_posix()
FIELDS = ("name", "ctx", "kv", "nmax", "batch", "cache", "draft_ub", "fast_cache")
POSITIVE_FIELDS = ("ctx", "nmax")
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
KV_RE = re.compile(r"[A-Za-z0-9_.-]+\Z")
DIGITS_RE = re.compile(r"[0-9]+\Z")
FAST_PREFILL_BATCH = 4096


class PresetError(ValueError):
    """A malformed preset table."""


def load_presets(path=None):
    """Read rows from path (or the shared file) and return them as dicts in file order."""
    path = Path(path) if path is not None else PRESETS_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as e:
        raise PresetError(f"can't read {path}: {e}") from e
    presets = []
    seen = set()
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != len(FIELDS):
            raise PresetError(
                f"line {lineno}: expected {len(FIELDS)} columns ({' '.join(FIELDS)}), got {len(parts)}")
        name, *values = parts
        if not NAME_RE.fullmatch(name):
            raise PresetError(f"line {lineno}: bad preset name {name!r}")
        if name in seen:
            raise PresetError(f"line {lineno}: duplicate preset {name}")
        seen.add(name)
        row = {"name": name}
        for field, value in zip(FIELDS[1:], values):
            if field == "kv":
                if not KV_RE.fullmatch(value):
                    raise PresetError(f"line {lineno}: bad kv value {value!r} for {name}")
                row[field] = value
                continue
            if not DIGITS_RE.fullmatch(value):
                raise PresetError(f"line {lineno}: {field} must be a whole number, not {value!r}")
            number = int(value)
            if field in POSITIVE_FIELDS and number <= 0:
                raise PresetError(f"line {lineno}: {field} must be greater than 0, not {number}")
            row[field] = number
        presets.append(row)
    if not presets:
        raise PresetError("needs at least one preset row")
    return presets


def names(data=None):
    return [p["name"] for p in (load_presets() if data is None else data)]


def default(data=None):
    return (load_presets() if data is None else data)[0]


def get(name, data=None):
    for p in (load_presets() if data is None else data):
        if p["name"] == name:
            return p
    raise KeyError(name)


def fast_prefill_names(data=None):
    return [p["name"] for p in (load_presets() if data is None else data) if p["fast_cache"] > 0]


def supports_fast_prefill(name, data=None):
    return get(name, data)["fast_cache"] > 0


def fast_prefill_message(data=None):
    supported = fast_prefill_names(data)
    if not supported:
        return f"--fast-prefill isn't available: no preset in {PRESETS_LABEL} has a fast-prefill cache"
    if len(supported) == 1:
        return f"--fast-prefill works only with the {supported[0]} preset"
    return f"--fast-prefill works only with these presets: {', '.join(supported)}"


def load_for_cli(program):
    try:
        return load_presets()
    except PresetError as e:
        raise SystemExit(f"{program}: {PRESETS_LABEL}: {e}") from None


def cli_setup(program):
    """Load the shared rows and return (rows, names, default name) for a CLI."""
    data = load_for_cli(program)
    return data, tuple(names(data)), default(data)["name"]


def help_text(doc, data=None):
    data = load_presets() if data is None else data
    return (doc.strip()
            .replace("{presets}", ", ".join(names(data)))
            .replace("{default}", default(data)["name"])
            .replace("{fast_presets}", ", ".join(fast_prefill_names(data)) or "none"))
