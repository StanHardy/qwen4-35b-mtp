#!/usr/bin/env python3
"""Builds the speed table in README.md from the cards in cards/.

The README part between the speed-table markers is generated, don't edit it by hand.

Usage:
    python3 table.py            # rewrite the table in README.md
    python3 table.py --check    # check the cards and that README.md's table is up to date, change nothing
"""
import os
import pathlib
import re
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent
README = ROOT / "README.md"
START, END = "<!-- speed-table:start -->", "<!-- speed-table:end -->"
KEYS = ("card", "baseline", "mtp", "n-max", "acceptance", "by")
HEAD = ("| Card | Baseline tok/s | With MTP tok/s | n-max | Acceptance | Contributor |\n"
        "|---|---|---|---|---|---|")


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
        out.append(f"| {r['card']} | {r['baseline']} | {r['mtp']} | {r['n-max']} | {r['acceptance']} | {r['by']} |")
    out.append("")
    out += [f"\\* {r['card']}: {r['note']}" for r in rows]
    return "\n".join(out)


def read_readme():
    if not README.is_file():
        sys.exit("README.md not found")
    try:
        return README.read_text(encoding="utf-8")
    except OSError as e:
        sys.exit(f"table.py: can't read README.md: {e}")


def split_readme(readme):
    if readme.count(START) != 1 or readme.count(END) != 1:
        sys.exit("README.md needs one pair of speed-table markers")
    before, rest = readme.split(START, 1)
    if END not in rest:
        sys.exit("README.md needs speed-table:start before speed-table:end")
    middle, after = rest.split(END, 1)
    return before, middle, after


def write_readme(text):
    tmp = None
    try:
        try:
            mode = os.stat(README).st_mode & 0o777
        except OSError:
            mode = None
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=ROOT, delete=False) as fh:
            tmp = fh.name
            fh.write(text)
        if mode is not None:
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass
        os.replace(tmp, README)
        tmp = None
    except OSError as e:
        sys.exit(f"table.py: can't write README.md: {e}")
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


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
    if argv:
        if middle != wanted:
            sys.exit("README.md: speed table is out of date, run python3 table.py")
        print(f"{len(rows)} card{'' if len(rows) == 1 else 's'}, all good")
        return
    write_readme(f"{before}{START}{wanted}{END}{after}")
    print(f"README.md: {len(rows)} card{'' if len(rows) == 1 else 's'}")


if __name__ == "__main__":
    main()
