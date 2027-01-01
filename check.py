#!/usr/bin/env python3
"""Run local repository checks: compile, shell syntax, presets, tables and tests."""
import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FAST_SKIP = ("test_serve", "test_download", "test_paired", "test_smoke", "test_serverctl")


def test_modules():
    return sorted(p.stem for p in (ROOT / "tests").glob("test_*.py"))


def unittest_command(fast=False):
    if fast:
        names = [m for m in test_modules() if m not in FAST_SKIP]
        return [sys.executable, "-m", "unittest", *[f"tests.{m}" for m in names]]
    return [sys.executable, "-m", "unittest", "discover", "-s", "tests"]


def check_commands(fast=False):
    bash = shutil.which("bash") or "bash"
    scripts = [p.as_posix() for p in sorted((ROOT / "rtx-3060").glob("*.sh"))]
    py_files = [p.as_posix() for p in sorted(ROOT.glob("*.py"))]
    return [
        ("Python compile", [sys.executable, "-m", "py_compile", *py_files]),
        ("Bash syntax", [bash, "-n", *scripts]),
        ("Preset validation", [sys.executable, (ROOT / "presets.py").as_posix(), "--validate"]),
        ("Table check", [sys.executable, (ROOT / "table.py").as_posix(), "--check"]),
        ("Unit tests" + (" (fast)" if fast else ""), unittest_command(fast)),
    ]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fast", action="store_true",
                        help="skip slow test modules: " + ", ".join(FAST_SKIP))
    args = parser.parse_args(argv)
    for label, cmd in check_commands(args.fast):
        print(f"== {label}", flush=True)
        try:
            result = subprocess.run(cmd, cwd=str(ROOT))
        except OSError as e:
            print(f"check.py: can't run {label}: {e}", file=sys.stderr)
            return 1
        if result.returncode:
            print(f"check.py: {label} failed with exit code {result.returncode}", file=sys.stderr)
            return result.returncode
    if args.fast:
        print("check.py: fast mode skipped " + ", ".join(FAST_SKIP), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
