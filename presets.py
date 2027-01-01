#!/usr/bin/env python3
"""Load rtx-3060/presets.conf, the one shared source of preset names and defaults.

Usage:
    python3 presets.py --list             list the preset names, default first
    python3 presets.py --json             print all preset rows as one JSON list
    python3 presets.py --validate         check the preset table and print a summary
    python3 presets.py --name NAME --json print one preset row as JSON
    python3 presets.py --file PATH ...    read PATH instead of the shared file

The shared file is rtx-3060/presets.conf, or the path in QWEN4_PRESETS_FILE.
"""
from pathlib import Path
import json
import os
import re
import sys

ROOT = Path(__file__).resolve().parent
PRESETS_REL = Path("rtx-3060") / "presets.conf"
PRESETS_FILE = ROOT / PRESETS_REL
PRESETS_LABEL = PRESETS_REL.as_posix()
PRESETS_ENV = "QWEN4_PRESETS_FILE"
FIELDS = ("name", "ctx", "kv", "nmax", "batch", "cache", "draft_ub", "fast_cache", "fast_batch")
POSITIVE_FIELDS = ("ctx", "nmax")
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
KV_RE = re.compile(r"[A-Za-z0-9_.-]+\Z")
NUM_RE = re.compile(r"(0|[1-9][0-9]*)\Z")
MAX_NUM = 2147483647


class PresetError(ValueError):
    """A malformed preset table."""


def presets_path(path=None):
    """Return the preset file to use: path, then QWEN4_PRESETS_FILE, then the shared file."""
    if path is not None:
        return Path(path)
    override = os.environ.get(PRESETS_ENV, "")
    return Path(override) if override else PRESETS_FILE


def presets_label(path=None):
    """Return a short label for path in messages, or the repository label for the shared file."""
    raw = presets_path(path)
    try:
        resolved = raw.resolve()
        if resolved == PRESETS_FILE:
            return PRESETS_LABEL
        return resolved.relative_to(ROOT).as_posix()
    except (OSError, ValueError):
        return str(raw)


def load_presets(path=None):
    """Read rows from path (or the shared file) and return them as dicts in file order."""
    path = presets_path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as e:
        raise PresetError(f"can't read {path}: {e}") from e
    presets = []
    seen = set()
    for lineno, raw in enumerate(text.split("\n"), 1):
        line = raw.strip(" \t\r")
        if not line or line.startswith("#"):
            continue
        parts = re.split(r"[ \t\r]+", line)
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
            if not NUM_RE.fullmatch(value):
                raise PresetError(f"line {lineno}: {field} must be a whole number, not {value!r}")
            number = int(value)
            if number > MAX_NUM:
                raise PresetError(f"line {lineno}: {field} is too large, max {MAX_NUM}")
            if field in POSITIVE_FIELDS and number <= 0:
                raise PresetError(f"line {lineno}: {field} must be greater than 0, not {number}")
            row[field] = number
        if (row["fast_cache"] > 0) != (row["fast_batch"] > 0):
            raise PresetError(
                f"line {lineno}: fast_cache and fast_batch must both be 0 or greater than 0 for {name}")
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


def fast_prefill_message(data=None, label=None):
    supported = fast_prefill_names(data)
    label = presets_label() if label is None else label
    if not supported:
        return f"--fast-prefill isn't available: no preset in {label} has a fast-prefill cache"
    if len(supported) == 1:
        return f"--fast-prefill works only with the {supported[0]} preset in {label}"
    return f"--fast-prefill works only with these presets in {label}: {', '.join(supported)}"


def load_for_cli(program):
    try:
        return load_presets()
    except PresetError as e:
        raise SystemExit(f"{program}: {presets_label()}: {e}") from None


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


def _usage_error(message):
    raise SystemExit(f"presets.py: {message} (see --help)")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    mode = None
    path = None
    name = None
    while argv:
        a = argv.pop(0)
        if a in ("-h", "--help"):
            if argv or mode is not None or path is not None or name is not None:
                _usage_error("--help takes no other arguments")
            print(__doc__.strip())
            return
        if a in ("--list", "--json", "--validate"):
            if mode is not None:
                _usage_error("use one of --list, --json or --validate")
            mode = a[2:]
        elif a in ("--file", "--name"):
            if not argv or argv[0] in ("-h", "--help") or argv[0].startswith("--"):
                _usage_error(f"{a} needs a value")
            value = argv.pop(0)
            if not value.strip():
                _usage_error(f"{a} needs a value")
            if a == "--file":
                if path is not None:
                    _usage_error("--file given more than once")
                path = value
            else:
                if name is not None:
                    _usage_error("--name given more than once")
                name = value
        else:
            _usage_error(f"unknown argument {a}")
    if mode is None:
        _usage_error("use one of --list, --json or --validate")
    if name is not None and mode != "json":
        _usage_error("--name works only with --json")
    label = presets_label(path)
    try:
        data = load_presets(path)
    except PresetError as e:
        if str(e).startswith("can't read "):
            raise SystemExit(f"presets.py: {e}") from None
        raise SystemExit(f"presets.py: {label}: {e}") from None
    if mode == "list":
        print("\n".join(names(data)))
    elif mode == "validate":
        print(f"{label}: ok, {len(data)} preset{'' if len(data) == 1 else 's'}")
    elif name is not None:
        for p in data:
            if p["name"] == name:
                print(json.dumps(p))
                return
        raise SystemExit(f"presets.py: {label}: unknown preset {name}")
    else:
        print(json.dumps(data))


if __name__ == "__main__":
    main()
