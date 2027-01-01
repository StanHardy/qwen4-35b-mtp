#!/usr/bin/env python3
"""Builds the speed table in README.md from cards/ and the preset table in rtx-3060/README.md from rtx-3060/presets.conf.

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

import presets as preset_config

ROOT = pathlib.Path(__file__).resolve().parent
README = ROOT / "README.md"
START, END = "<!-- speed-table:start -->", "<!-- speed-table:end -->"
PSTART, PEND = "<!-- preset-table:start -->", "<!-- preset-table:end -->"
KEYS = ("card", "baseline", "mtp", "n-max", "acceptance", "by")
HEAD = ("| Card | Baseline tok/s | With MTP tok/s | Gain | n-max | Acceptance | Contributor |\n"
        "|---|---|---|---|---|---|---|")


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
        if not re.fullmatch(r"[0-9]+\.[0-9]+", row[key]):
            raise ValueError(f"{key} should be a plain number like 62.9, not {row[key]!r}")
    for key in ("baseline", "mtp"):
        if float(row[key]) <= 0:
            raise ValueError(f"{key} should be greater than 0, not {row[key]!r}")
    if not re.fullmatch(r"[1-9][0-9]*", row["n-max"]) or not 1 <= int(row["n-max"]) <= 64:
        raise ValueError(f"n-max should be a whole number from 1 to 64, not {row['n-max']!r}")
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


def presets_path():
    return ROOT / preset_config.PRESETS_REL


def load_presets(path=None):
    """Load preset rows from the shared rtx-3060/presets.conf."""
    label = preset_config.PRESETS_LABEL
    path = presets_path() if path is None else pathlib.Path(path)
    if not path.is_file():
        sys.exit(f"{label} not found")
    try:
        return preset_config.load_presets(path)
    except preset_config.PresetError as e:
        sys.exit(f"{label}: {e}")


def preset_table(presets):
    out = ["| preset | window | KV cache | MTP n-max | MoE cache on the card | Fast-prefill |",
           "|---|---|---|---|---|---|"]
    default_name = presets[0]["name"] if presets else None
    for p in presets:
        if p["name"] == default_name:
            label = f"`./rtx-3060/serve.sh` ({p['name']})"
        else:
            label = f"`./rtx-3060/serve.sh {p['name']}`"
        if p["fast_cache"] > 0:
            fast = f"{p['fast_cache']:,} MiB cache, batch {p['fast_batch']:,}"
        else:
            fast = "-"
        out.append(f"| {label} | {p['ctx']:,} | {p['kv']} | {p['nmax']} | {p['cache']:,} MiB | {fast} |")
    return "\n".join(out)


PROSE_WORDS = {
    "a", "an", "the", "this", "that", "these", "those", "default", "shared", "selected",
    "same", "rejects", "custom", "first", "next", "other", "another", "any", "each",
    "your", "chosen", "given", "matching", "fast", "slow", "numeric", "preset", "one",
    "two", "all", "both", "new", "old", "active", "current", "valid", "named", "its",
    "their", "with", "without", "file", "table",
}


def prose_errors(label, text, names):
    """Report preset names or --preset examples in README prose outside the generated table."""
    errors = []
    active = set(names)
    lower_active = {name.lower() for name in names}
    for name in names:
        patterns = (
            (rf"`{re.escape(name)}`", f"mentions preset `{name}`"),
            (rf"(?<![A-Za-z0-9_.-]){re.escape(name)}\s+preset\b", f"mentions preset name {name!r}"),
            (rf"--preset\s+{re.escape(name)}(?![A-Za-z0-9_-]|\.[A-Za-z0-9_-])", f"hardcodes --preset {name}"),
        )
        for pattern, message in patterns:
            if re.search(pattern, text):
                errors.append(f"{label}: prose {message} outside the generated preset table; "
                              "link to the table or use PRESET")
    stale = set(re.findall(r"`([0-9]+[km])`", text))
    stale.update(re.findall(r"(?<![A-Za-z0-9_.-])([0-9]+[km])\s+preset\b", text))
    stale.update(re.findall(r"--preset\s+([0-9]+[km])(?![A-Za-z0-9_-]|\.[A-Za-z0-9_-])", text))
    for token in re.findall(r"--preset\s+([A-Za-z0-9][A-Za-z0-9_.-]*)", text):
        if token in ("PRESET", "NAME") or token in active or token.lower() in lower_active:
            continue
        stale.add(token)
    for token in re.findall(r"(?<![A-Za-z0-9_.-])([A-Za-z0-9][A-Za-z0-9_.-]*)\s+preset\b", text):
        if token in ("PRESET", "NAME") or token in PROSE_WORDS:
            continue
        if token in active or token.lower() in lower_active:
            continue
        if token.endswith(("-window",)) or re.fullmatch(r"[0-9]+[KM]", token):
            continue
        stale.add(token)
    for name in sorted(stale - active):
        errors.append(f"{label}: prose mentions stale preset `{name}` outside the generated preset table; "
                      "link to the table or use PRESET")
    return errors


def read_readme():
    if not README.is_file():
        sys.exit("README.md not found")
    try:
        return README.read_text(encoding="utf-8")
    except UnicodeError as e:
        print(f"table.py: README.md: invalid UTF-8: {e}", file=sys.stderr)
        sys.exit(1)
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
    return ROOT / "rtx-3060" / "README.md", presets_path()


def read_rtx_readme(path):
    if not path.is_file():
        sys.exit("rtx-3060/README.md not found")
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeError as e:
        print(f"table.py: rtx-3060/README.md: invalid UTF-8: {e}", file=sys.stderr)
        sys.exit(1)
    except OSError as e:
        sys.exit(f"rtx-3060/README.md: can't read: {e}")


def read_contributing():
    path = ROOT / "CONTRIBUTING.md"
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeError as e:
        print(f"table.py: CONTRIBUTING.md: invalid UTF-8: {e}", file=sys.stderr)
        sys.exit(1)
    except OSError as e:
        sys.exit(f"table.py: can't read CONTRIBUTING.md: {e}")


def stage_file(path, text, error_label):
    """Write text to a temp file beside path and return the temp path, or exit cleanly."""
    tmp = None
    try:
        try:
            mode = os.stat(path).st_mode & 0o777
        except OSError:
            mode = None
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as fh:
            tmp = fh.name
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if mode is not None:
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass
        return tmp
    except OSError as e:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        sys.exit(f"{error_label}: {e}")


def discard_file(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def write_files(updates):
    """Stage every update to a temp file, then replace all targets.

    Each update is (path, new_text, old_text, error_label). Nothing is replaced
    until every temp file is written and chmodded; a failed later replace restores
    targets already replaced from their old text.
    """
    staged = []
    try:
        for path, text, old_text, error_label in updates:
            staged.append((stage_file(path, text, error_label), path, old_text, error_label))
    except BaseException:
        for tmp, _, _, _ in staged:
            discard_file(tmp)
        raise
    replaced = []
    for i, (tmp, path, old_text, error_label) in enumerate(staged):
        try:
            os.replace(tmp, path)
        except OSError as e:
            for rest, _, _, _ in staged[i:]:
                discard_file(rest)
            for _, old_path, old, old_label in reversed(replaced):
                backup = None
                try:
                    backup = stage_file(old_path, old, old_label)
                    os.replace(backup, old_path)
                    backup = None
                except (OSError, SystemExit):
                    print(f"table.py: rollback failed for {old_path}", file=sys.stderr)
                finally:
                    if backup is not None:
                        discard_file(backup)
            sys.exit(f"{error_label}: {e}")
        replaced.append((tmp, path, old_text, error_label))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv in (["-h"], ["--help"]):
        print(__doc__.strip())
        return
    if argv not in ([], ["--check"]):
        bad_arg = next((a for a in argv if a not in ("--check", "-h", "--help")), argv[-1])
        print(f"table.py: unknown argument {bad_arg} (see --help)", file=sys.stderr)
        sys.exit(2)
    rows, bad = [], 0
    for path in sorted((ROOT / "cards").glob("*.md")):
        try:
            rows.append(load(path))
        except UnicodeError as e:
            print(f"cards/{path.name}: invalid UTF-8: {e}", file=sys.stderr)
            bad += 1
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
    rtx_readme_path, preset_file = rtx_paths()
    preset_rows = load_presets(preset_file)
    rtx_readme = read_rtx_readme(rtx_readme_path)
    pbefore, pmiddle, pafter = split_markers(rtx_readme, PSTART, PEND, "rtx-3060/README.md", "preset-table")
    wanted_presets = f"\n{preset_table(preset_rows)}\n"
    if argv:
        if middle != wanted:
            sys.exit("README.md: speed table is out of date, run python3 table.py")
        if pmiddle != wanted_presets:
            sys.exit("rtx-3060/README.md: preset table is out of date, run python3 table.py")
        prose = prose_errors("README.md", before + after, [p["name"] for p in preset_rows])
        prose += prose_errors("rtx-3060/README.md", pbefore + pafter, [p["name"] for p in preset_rows])
        contributing = read_contributing()
        if contributing is not None:
            prose += prose_errors("CONTRIBUTING.md", contributing, [p["name"] for p in preset_rows])
        if prose:
            for problem in prose:
                print(problem, file=sys.stderr)
            sys.exit(1)
        print(f"{len(rows)} card{'' if len(rows) == 1 else 's'}, all good")
        return
    write_files([
        (README, f"{before}{START}{wanted}{END}{after}", readme, "table.py: can't write README.md"),
        (rtx_readme_path, f"{pbefore}{PSTART}{wanted_presets}{PEND}{pafter}", rtx_readme,
         "rtx-3060/README.md: can't write"),
    ])
    print(f"README.md: {len(rows)} card{'' if len(rows) == 1 else 's'}")


if __name__ == "__main__":
    main()
