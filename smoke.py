#!/usr/bin/env python3
"""Opt-in live smoke test for Qwen4-35B-A3B on the RTX 3060 recipe.

Starts ./rtx-3060/serve.sh with MTP on, waits until it prints "serving " and
answers GET /health with 200, runs ./probe.py once, stops the whole server
process tree, and checks that it exited. Run it yourself on the real model and
GPU; the unit tests use stubs and no GPU.

Usage:
    python3 smoke.py
    python3 smoke.py --preset PRESET --runs 1 --json
    python3 smoke.py --official --model qwen4/UD-IQ4_XS

Options:
    --preset NAME    {presets} (default {default})
    --port N         server port on 127.0.0.1 (default 8080)
    --runs N         timed probe runs after one warmup (default 1)
    --uncensored     serve the uncensored model (default; kept for compatibility)
    --official       serve the official model
    --fast-prefill   use serve.sh --fast-prefill (fast-prefill preset: {fast_presets})
    --model PATH     pass PATH to serve.sh --model
    --timeout SECS   seconds to wait for the server to be ready (default 1800)
    --probe-timeout SECS  seconds before probe.py times out (default 3600)
    --json           print one JSON result object to stdout
    -h, --help       show this help
"""
from dataclasses import dataclass
import http.client
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import presets
import proctree

ROOT = Path(__file__).resolve().parent
SERVE = ROOT / "rtx-3060" / "serve.sh"
PROBE = ROOT / "probe.py"
BASH = shutil.which("bash") or "bash"
PRESET_DATA, PRESETS, DEFAULT_PRESET = presets.cli_setup("smoke.py")
DEFAULT_PORT = 8080
DEFAULT_RUNS = 1
DEFAULT_TIMEOUT = 1800


class SmokeError(RuntimeError):
    """A clear failure from starting the server, probing it or stopping it."""


@dataclass
class Options:
    preset: str = DEFAULT_PRESET
    port: int = DEFAULT_PORT
    runs: int = DEFAULT_RUNS
    uncensored: bool = True
    fast_prefill: bool = False
    model: object = None
    timeout: int = DEFAULT_TIMEOUT
    probe_timeout: int = 3600
    json_output: bool = False
    help_requested: bool = False


def usage_error(message):
    sys.exit(f"smoke.py: {message} (see --help)")


def parse_number(flag, value, minimum, maximum=None):
    try:
        number = int(value)
    except ValueError:
        usage_error(f"{flag} takes a whole number, not {value!r}")
    if number < minimum or (maximum is not None and number > maximum):
        if maximum is None:
            usage_error(f"{flag} must be at least {minimum}, not {number}")
        usage_error(f"{flag} must be {minimum} to {maximum}, not {number}")
    return number


def parse_args(argv):
    opts = Options()
    args = list(argv)
    while args:
        a = args.pop(0)
        if a == "--preset":
            if not args:
                usage_error("--preset needs a name")
            value = args.pop(0)
            if value not in PRESETS:
                usage_error(f"--preset must be one of {', '.join(PRESETS)}, not {value!r}")
            opts.preset = value
        elif a in ("--port", "--runs", "--timeout", "--probe-timeout", "--model"):
            if not args:
                usage_error(f"{a} needs a value")
            value = args.pop(0)
            if a == "--port":
                opts.port = parse_number(a, value, 1, 65535)
            elif a == "--runs":
                opts.runs = parse_number(a, value, 1)
            elif a == "--timeout":
                opts.timeout = parse_number(a, value, 1)
            elif a == "--probe-timeout":
                try:
                    number = int(value)
                except ValueError:
                    usage_error(f"--probe-timeout takes a whole number, not {value!r}")
                if number < 1:
                    usage_error("--probe-timeout must be at least 1")
                if number > 86400:
                    usage_error("--probe-timeout must be at most 86400")
                opts.probe_timeout = number
            else:
                opts.model = value
        elif a == "--uncensored":
            opts.uncensored = True
        elif a == "--official":
            opts.uncensored = False
        elif a == "--fast-prefill":
            opts.fast_prefill = True
        elif a == "--json":
            opts.json_output = True
        elif a in ("-h", "--help"):
            opts.help_requested = True
        elif a.startswith("-"):
            usage_error(f"unknown argument {a}")
        else:
            usage_error(f"unexpected argument {a}")
    if opts.fast_prefill and not presets.supports_fast_prefill(opts.preset, PRESET_DATA):
        usage_error(presets.fast_prefill_message(PRESET_DATA))
    return opts


def serve_command(opts):
    cmd = [BASH, str(SERVE), opts.preset]
    if opts.uncensored:
        cmd.append("--uncensored")
    else:
        cmd.append("--official")
    if opts.fast_prefill:
        cmd.append("--fast-prefill")
    if opts.model is not None:
        cmd += ["--model", str(opts.model)]
    cmd += ["--port", str(opts.port)]
    return cmd


def probe_command(opts):
    return [sys.executable, str(PROBE), f"http://127.0.0.1:{opts.port}",
            "--runs", str(opts.runs), "--json"]


def read_log(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def tail(text, lines=40):
    kept = "\n".join(text.splitlines()[-lines:])
    return kept or "(no output)"


def read_new_log(path, offset):
    """Read bytes added after offset; return (text, new_offset)."""
    try:
        with open(path, "rb") as fh:
            fh.seek(offset)
            data = fh.read()
            new_offset = fh.tell()
    except (OSError, ValueError):
        return "", offset
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    return text, new_offset


def tail_file(path, lines, max_bytes=65536):
    """Return up to the last lines of a file without reading the whole file."""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            start = max(0, size - max_bytes)
            fh.seek(start)
            data = fh.read()
            if start > 0:
                fh.seek(start - 1)
                previous = fh.read(1)
            else:
                previous = b"\n"
    except OSError:
        return ""
    if lines <= 0:
        return ""
    if start > 0 and previous != b"\n":
        newline = data.find(b"\n")
        data = data[newline + 1:] if newline != -1 else b""
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(text.splitlines()[-lines:])


def health_ok(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as r:
            return getattr(r, "status", None) == 200
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException):
        return False


def wait_for_ready(log_path, proc, port, timeout):
    deadline = time.monotonic() + timeout
    offset = 0
    serving = False
    while time.monotonic() < deadline:
        text, offset = read_new_log(log_path, offset)
        if text and any(line.startswith("serving ") for line in text.splitlines()):
            serving = True
        rc = proc.poll()
        if serving and health_ok(port):
            if proc.poll() is None:
                return
            rc = proc.poll()
        if rc is not None:
            raise SmokeError(f"serve.sh exited with code {rc} before it was ready\n"
                             f"--- serve.sh output ---\n{tail_file(log_path, 40) or '(no output)'}")
        time.sleep(0.05)
    raise SmokeError(f"serve.sh wasn't ready after {timeout:g} seconds\n"
                     f"--- serve.sh output ---\n{tail_file(log_path, 40) or '(no output)'}")


def stop_server(proc, known_pids=()):
    """Stop serve.sh and its whole process tree; wait until the log file is free."""
    return proctree.stop_popen(proc, 8, known_pids=known_pids)


def run_probe(opts):
    try:
        r = subprocess.run(probe_command(opts), cwd=str(ROOT), capture_output=True, text=True,
                           timeout=opts.probe_timeout)
    except subprocess.TimeoutExpired:
        raise SmokeError(f"probe.py timed out after {opts.probe_timeout} seconds")
    except OSError as e:
        raise SmokeError(f"can't run probe.py: {e}")
    if r.returncode != 0:
        detail = (r.stderr or r.stdout).strip()
        raise SmokeError(f"probe.py failed with code {r.returncode}: {detail or 'no output'}")
    try:
        data = json.loads(r.stdout)
    except ValueError as e:
        raise SmokeError(f"probe.py did not print one JSON object: {e}")
    median = data.get("median_tok_s") if isinstance(data, dict) else None
    if isinstance(median, bool) or not isinstance(median, (int, float)) \
            or not math.isfinite(median) or median <= 0:
        raise SmokeError("probe.py JSON has no positive numeric median_tok_s")
    return data


def run_smoke(opts):
    with tempfile.TemporaryDirectory() as td:
        log = Path(td) / "serve.log"
        cmd = serve_command(opts)
        with open(log, "wb") as fh:
            try:
                proc = proctree.start_popen(cmd, cwd=str(ROOT), stdout=fh,
                                            stderr=subprocess.STDOUT)
            except OSError as e:
                raise SmokeError(f"can't start serve.sh: {e}")
        known = proctree.snapshot_descendants(proc.pid)
        failure = None
        data = None
        try:
            wait_for_ready(log, proc, opts.port, opts.timeout)
            data = run_probe(opts)
        except SmokeError as e:
            excerpt = tail_file(log, 40)
            if excerpt.strip() and "--- serve.sh output ---" not in str(e):
                e = SmokeError(f"{e}\n--- serve.sh output ---\n{excerpt}")
            failure = e
        finally:
            stopped = stop_server(proc, known)
        if not stopped:
            message = f"serve.sh did not stop after kill (pid {proc.pid})"
            raise SmokeError(f"{failure}; {message}" if failure else message)
        if failure is not None:
            raise failure
        return {
            "ok": True,
            "url": f"http://127.0.0.1:{opts.port}",
            "preset": opts.preset,
            "runs": opts.runs,
            "uncensored": opts.uncensored,
            "fast_prefill": opts.fast_prefill,
            "probe": data,
        }


def format_text(result):
    probe = result["probe"]
    median = float(probe["median_tok_s"])
    runs = "run" if result["runs"] == 1 else "runs"
    lines = [
        f"smoke   ok: {result['url']}",
        f"preset  {result['preset']}, {result['runs']} {runs}, median {median:.1f} tok/s",
    ]
    if probe.get("build"):
        lines.append(f"build   {probe['build']}")
    if probe.get("gpu"):
        lines.append(f"gpu     {probe['gpu']}")
    return "\n".join(lines)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    opts = parse_args(argv)
    if opts.help_requested:
        print(presets.help_text(__doc__, PRESET_DATA))
        return
    try:
        result = run_smoke(opts)
    except SmokeError as e:
        sys.exit(f"smoke.py: {e}")
    except KeyboardInterrupt:
        sys.exit("\nsmoke.py: stopped")
    if opts.json_output:
        print(json.dumps(result))
    else:
        print(format_text(result))


if __name__ == "__main__":
    main()
