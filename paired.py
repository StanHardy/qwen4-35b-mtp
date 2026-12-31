#!/usr/bin/env python3
"""Paired A/B speed test for Qwen4-35B-A3B on the RTX 3060 recipe.

Starts ./rtx-3060/serve.sh twice with the same configuration: baseline (--no-mtp) and MTP on.
Each arm waits for "serving", runs ./probe.py --json against it, then stops the server.
The output is the paired difference, which is the number the card contract asks for.

Usage:
    python3 paired.py
    python3 paired.py --preset 256k --port 8090 --runs 5
    python3 paired.py --uncensored --fast-prefill --json --json-out paired.json
    python3 paired.py --model qwen4/UD-IQ4_XS --json

Options:
    --preset NAME     32k (default), 256k, 512k or 1m
    --port N          server port on 127.0.0.1 (default 8080)
    --runs N          timed probe runs per arm after one warmup (default 3)
    --uncensored      serve the uncensored model in both arms
    --fast-prefill    use serve.sh --fast-prefill in both arms (32k preset only)
    --model PATH      pass PATH to serve.sh --model in both arms
    --timeout SECS    seconds to wait for "serving" after each start (default 1800)
    --json            print one JSON result object to stdout
    --json-out FILE   also write the JSON result to FILE
    -h, --help        show this help
"""
from dataclasses import dataclass
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SERVE = ROOT / "rtx-3060" / "serve.sh"
PROBE = ROOT / "probe.py"
BASH = shutil.which("bash") or "bash"
PRESETS = ("32k", "256k", "512k", "1m")
DEFAULT_PORT = 8080
DEFAULT_RUNS = 3
DEFAULT_TIMEOUT = 1800


class PairedError(RuntimeError):
    """A clear failure from starting a server, running probe.py or reading its result."""


@dataclass
class Options:
    preset: str = "32k"
    port: int = DEFAULT_PORT
    runs: int = DEFAULT_RUNS
    uncensored: bool = False
    fast_prefill: bool = False
    model: object = None
    timeout: int = DEFAULT_TIMEOUT
    json_output: bool = False
    json_out: object = None
    help_requested: bool = False


def usage_error(message):
    sys.exit(f"paired.py: {message} (see --help)")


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
        elif a in ("--port", "--runs", "--timeout", "--model", "--json-out"):
            if not args:
                usage_error(f"{a} needs a value")
            value = args.pop(0)
            if a == "--port":
                opts.port = parse_number(a, value, 1, 65535)
            elif a == "--runs":
                opts.runs = parse_number(a, value, 1)
            elif a == "--timeout":
                opts.timeout = parse_number(a, value, 1)
            elif a == "--model":
                opts.model = value
            else:
                opts.json_out = value
        elif a == "--uncensored":
            opts.uncensored = True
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
    if opts.fast_prefill and opts.preset != "32k":
        usage_error("--fast-prefill works only with the 32k preset")
    return opts


def serve_command(opts, mtp):
    """The serve.sh command for one arm: baseline has --no-mtp, MTP arm does not."""
    cmd = [BASH, str(SERVE), opts.preset]
    if not mtp:
        cmd.append("--no-mtp")
    if opts.uncensored:
        cmd.append("--uncensored")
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


def tail(text, lines=30):
    kept = text.splitlines()[-lines:]
    return "\n".join(kept)


def wait_for_serving(log_path, proc, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        text = read_log(log_path)
        if any(line.startswith("serving ") for line in text.splitlines()):
            return
        rc = proc.poll()
        if rc is not None:
            raise PairedError(f"serve.sh exited with code {rc} before it was ready\n"
                              f"--- serve.sh output ---\n{tail(text)}")
        time.sleep(0.05)
    raise PairedError(f"serve.sh wasn't ready after {timeout:g} seconds\n"
                      f"--- serve.sh output ---\n{tail(read_log(log_path))}")


def stop_server(proc):
    """Stop serve.sh and its children; a hard kill is the fallback on Windows."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            proc.send_signal(signal.CTRL_BREAK_EVENT)
        except (OSError, ValueError):
            pass
        try:
            proc.wait(timeout=8)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except OSError:
            pass
        try:
            proc.wait(timeout=8)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            pass
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()


def run_probe(opts):
    cmd = probe_command(opts)
    try:
        r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True)
    except OSError as e:
        raise PairedError(f"can't run probe.py: {e}")
    if r.returncode != 0:
        detail = (r.stderr or r.stdout).strip()
        raise PairedError(f"probe.py failed with code {r.returncode}: {detail or 'no output'}")
    try:
        data = json.loads(r.stdout)
    except ValueError as e:
        raise PairedError(f"probe.py did not print one JSON object: {e}")
    if not isinstance(data, dict) or not isinstance(data.get("median_tok_s"), (int, float)):
        raise PairedError("probe.py JSON has no numeric median_tok_s")
    return data


def run_arm(opts, mtp):
    """Start serve.sh, wait for it, run probe.py, and always stop the server."""
    with tempfile.TemporaryDirectory() as td:
        log = Path(td) / "serve.log"
        cmd = serve_command(opts, mtp)
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        with open(log, "wb") as fh:
            try:
                proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=fh,
                                        stderr=subprocess.STDOUT, **kwargs)
            except OSError as e:
                raise PairedError(f"can't start serve.sh: {e}")
        try:
            wait_for_serving(log, proc, opts.timeout)
            data = run_probe(opts)
            return data
        except PairedError as e:
            text = read_log(log)
            if text.strip() and "--- serve.sh output ---" not in str(e):
                raise PairedError(f"{e}\n--- serve.sh output ---\n{tail(text)}")
            raise
        finally:
            stop_server(proc)


def summarize(opts, baseline, mtp):
    base_speed = float(baseline["median_tok_s"])
    mtp_speed = float(mtp["median_tok_s"])
    return {
        "preset": opts.preset,
        "port": opts.port,
        "runs": opts.runs,
        "uncensored": opts.uncensored,
        "fast_prefill": opts.fast_prefill,
        "baseline": baseline,
        "mtp": mtp,
        "delta_tok_s": round(mtp_speed - base_speed, 2),
        "gain": round(mtp_speed / base_speed, 3) if base_speed > 0 else None,
    }


def format_text(result):
    baseline = result["baseline"]
    mtp = result["mtp"]
    base_speed = float(baseline["median_tok_s"])
    mtp_speed = float(mtp["median_tok_s"])
    acc = mtp.get("acceptance")
    acc_text = f", {acc:.0%} drafts accepted" if isinstance(acc, (int, float)) else ""
    gain = result.get("gain")
    gain_text = f"{gain:.2f}x" if isinstance(gain, (int, float)) else "n/a"
    extras = ""
    if result.get("uncensored"):
        extras += ", uncensored"
    if result.get("fast_prefill"):
        extras += ", fast-prefill"
    lines = [
        f"paired  preset {result['preset']}, {result['runs']} runs per arm{extras}",
        f"baseline {base_speed:.1f} tok/s (MTP off)",
        f"mtp      {mtp_speed:.1f} tok/s{acc_text}",
        f"gain     {gain_text} ({result['delta_tok_s']:+.1f} tok/s)",
    ]
    return "\n".join(lines)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    opts = parse_args(argv)
    if opts.help_requested:
        print(__doc__.strip())
        return
    try:
        baseline = run_arm(opts, mtp=False)
        mtp = run_arm(opts, mtp=True)
    except PairedError as e:
        sys.exit(f"paired.py: {e}")
    except KeyboardInterrupt:
        sys.exit("\npaired.py: stopped")
    result = summarize(opts, baseline, mtp)
    if opts.json_out:
        try:
            Path(opts.json_out).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        except OSError as e:
            sys.exit(f"paired.py: can't write {opts.json_out}: {e}")
    if opts.json_output:
        print(json.dumps(result))
    else:
        print(format_text(result))


if __name__ == "__main__":
    main()
