#!/usr/bin/env python3
"""Builds the speed table in README.md from cards/ and the preset table in rtx-3060/README.md from rtx-3060/serve.sh.

The parts between the speed-table and preset-table markers are generated, don't edit them by hand.

Usage:
    python3 table.py            # rewrite both tables
    python3 table.py --check    # check the cards and that both tables are up to date, change nothing
"""
import os
import pathlib
import re
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent
README = ROOT / "README.md"
START, END = "<!-- speed-table:start -->", "<!-- speed-table:end -->"
PSTART, PEND = "<!-- preset-table:start -->", "<!-- preset-table:end -->"
KEYS = ("card", "baseline", "mtp", "n-max", "acceptance", "by")
HEAD = ("| Card | Baseline tok/s | With MTP tok/s | Gain | n-max | Acceptance | Contributor |\n"
        "|---|---|---|---|---|---|---|")
PRESETS = ("32k", "256k", "512k", "1m")


def load(path):
    """One card file: `key: value` lines between two --- lines, then the footnote."""
    m = re.match(r"---\n(.*?)\n---\n(.*)\Z", path.read_text(encoding="utf-8").replace("\r\n", "\n"), re.S)
    if not m:
        raise ValueError("needs a --- block at the top, copy an existing card")
    row = {}
    for line in filter(str.strip, m[1].split("\n")):
        key, sep, value = line.partition(":")
        if not sep or key.strip() not in KEYS:
            raise ValueError(f"unknown line {line!r}, the keys are {', '.join(KEYS)}")
        row[key.strip()] = value.strip().strip('"')
    missing = [k for k in KEYS if not row.get(k)]
    if missing:
        raise ValueError(f"missing {', '.join(missing)}")
    for key in ("baseline", "mtp", "acceptance"):
        if not re.fullmatch(r"\d+\.\d+", row[key]):
            raise ValueError(f"{key} should be a plain number like 62.9, not {row[key]!r}")
    for key in ("baseline", "mtp"):
        if float(row[key]) <= 0:
            raise ValueError(f"{key} should be greater than 0, not {row[key]!r}")
    if not row["n-max"].isdigit():
        raise ValueError(f"n-max should be a whole number, not {row['n-max']!r}")
    if not 0 < float(row["acceptance"]) <= 1:
        raise ValueError(f"acceptance goes from 0 to 1, not {row['acceptance']}")
    if any("|" in v for v in row.values()):
        raise ValueError("no | in the values, it breaks the table")
    row["note"] = " ".join(m[2].split()).replace("](../", "](")  # links are written from cards/, the README sits one up
    if not row["note"]:
        raise ValueError("the footnote under the second --- is empty")
    return row


def table(rows):
    rows = sorted(rows, key=lambda r: (-float(r["mtp"]), r["card"]))
    out = [HEAD]
    for r in rows:
        base = float(r["baseline"])
        if base <= 0:
            raise ValueError(f"{r['card']}: baseline should be greater than 0, not {r['baseline']!r}")
        gain = float(r["mtp"]) / base
        out.append(f"| {r['card']} | {r['baseline']} | {r['mtp']} | {gain:.2f}x | {r['n-max']} | {r['acceptance']} | {r['by']} |")
    out.append("")
    out += [f"\\* {r['card']}: {r['note']}" for r in rows]
    return "\n".join(out)


def load_presets(path):
    """Read the four preset case lines from serve.sh and return their defaults."""
    if not path.is_file():
        sys.exit("rtx-3060/serve.sh not found")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        sys.exit(f"rtx-3060/serve.sh: can't read: {e}")
    found = {}
    for line in text.splitlines():
        m = re.match(r"\s*(32k|256k|512k|1m)\)\s*(.*)", line)
        if not m:
            continue
        name, rest = m.groups()
        fields = {}
        for key in ("CTX", "KV", "DEF_NMAX", "DEF_CACHE"):
            km = re.search(rf"\b{key}=(\S+)", rest)
            if not km:
                sys.exit(f"rtx-3060/serve.sh: the {name} preset has no {key}")
            fields[key] = km.group(1).strip("'\"")
        if name in found:
            sys.exit(f"rtx-3060/serve.sh: duplicate {name} preset")
        found[name] = fields
    presets = []
    for name in PRESETS:
        if name not in found:
            sys.exit(f"rtx-3060/serve.sh: can't find the {name} preset line")
        f = found[name]
        for key in ("CTX", "DEF_NMAX", "DEF_CACHE"):
            if not re.fullmatch(r"\d+", f[key]):
                sys.exit(f"rtx-3060/serve.sh: the {name} preset has a non-numeric {key}")
        presets.append({"name": name, "ctx": int(f["CTX"]), "kv": f["KV"],
                        "nmax": int(f["DEF_NMAX"]), "cache": int(f["DEF_CACHE"])})
    return presets


def preset_table(presets):
    out = ["| preset | window | KV cache | MTP n-max | MoE cache on the card |",
           "|---|---|---|---|---|"]
    for p in presets:
        cmd = "./rtx-3060/serve.sh" if p["name"] == "32k" else f"./rtx-3060/serve.sh {p['name']}"
        label = f"`{cmd}`" + (" (32k)" if p["name"] == "32k" else "")
        out.append(f"| {label} | {p['ctx']:,} | {p['kv']} | {p['nmax']} | {p['cache']:,} MiB |")
    return "\n".join(out)


def read_readme():
    if not README.is_file():
        sys.exit("README.md not found")
    try:
        return README.read_text(encoding="utf-8")
    except OSError as e:
        sys.exit(f"table.py: can't read README.md: {e}")


def split_markers(text, start, end, label, kind):
    if text.count(start) != 1 or text.count(end) != 1:
        sys.exit(f"{label} needs one pair of {kind} markers")
    before, rest = text.split(start, 1)
    if end not in rest:
        sys.exit(f"{label} needs {kind}:start before {kind}:end")
    middle, after = rest.split(end, 1)
    return before, middle, after


def split_readme(readme):
    return split_markers(readme, START, END, "README.md", "speed-table")


def rtx_paths():
    base = ROOT / "rtx-3060"
    return base / "README.md", base / "serve.sh"


def read_rtx_readme(path):
    if not path.is_file():
        sys.exit("rtx-3060/README.md not found")
    try:
        return path.read_text(encoding="utf-8")
    except OSError as e:
        sys.exit(f"rtx-3060/README.md: can't read: {e}")


def write_atomic(path, text, error_label):
    tmp = None
    try:
        try:
            mode = os.stat(path).st_mode & 0o777
        except OSError:
            mode = None
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as fh:
            tmp = fh.name
            fh.write(text)
        if mode is not None:
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass
        os.replace(tmp, path)
        tmp = None
    except OSError as e:
        sys.exit(f"{error_label}: can't write: {e}")
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def write_readme(text):
    write_atomic(README, text, "table.py: can't write README.md")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv not in ([], ["--check"]):
        sys.exit(__doc__)
    rows, bad = [], 0
    for path in sorted((ROOT / "cards").glob("*.md")):
        try:
            rows.append(load(path))
        except (ValueError, OSError) as e:
            print(f"cards/{path.name}: {e}", file=sys.stderr)
            bad += 1
    if bad:
        sys.exit(1)
    if not rows:
        sys.exit("cards/: no card files found")
    readme = read_readme()
    before, middle, after = split_readme(readme)
    wanted = f"\n{table(rows)}\n"
    rtx_readme_path, serve_path = rtx_paths()
    presets = load_presets(serve_path)
    rtx_readme = read_rtx_readme(rtx_readme_path)
    pbefore, pmiddle, pafter = split_markers(rtx_readme, PSTART, PEND, "rtx-3060/README.md", "preset-table")
    wanted_presets = f"\n{preset_table(presets)}\n"
    if argv:
        if middle != wanted:
            sys.exit("README.md: speed table is out of date, run python3 table.py")
        if pmiddle != wanted_presets:
            sys.exit("rtx-3060/README.md: preset table is out of date, run python3 table.py")
        print(f"{len(rows)} card{'' if len(rows) == 1 else 's'}, all good")
        return
    write_readme(f"{before}{START}{wanted}{END}{after}")
    write_atomic(rtx_readme_path, f"{pbefore}{PSTART}{wanted_presets}{PEND}{pafter}", "rtx-3060/README.md")
    print(f"README.md: {len(rows)} card{'' if len(rows) == 1 else 's'}")


if __name__ == "__main__":
    main()
