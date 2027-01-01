#!/usr/bin/env python3
"""Paired A/B speed test for Qwen4-35B-A3B on the RTX 3060 recipe.

Starts ./rtx-3060/serve.sh twice with the same configuration: baseline (--no-mtp) and MTP on.
Each arm waits for "serving", runs ./probe.py --json against it, then stops the server.
The output is the paired difference, which is the number the card contract asks for.

Usage:
    python3 paired.py
    python3 paired.py --preset PRESET --port 8090 --runs 5
    python3 paired.py --preset 32k --fast-prefill --json --json-out paired.json
    python3 paired.py --official --model qwen4/UD-IQ4_XS --json
    python3 paired.py --card cards/my-3060.md --by "@myhandle"
    python3 paired.py --preset PRESET --markdown --by "@myhandle"

Options:
    --preset NAME     {presets} (default {default})
    --port N          server port on 127.0.0.1 (default 8080)
    --runs N          timed probe runs per arm after one warmup (default 3)
    --uncensored      serve the uncensored model in both arms (default; kept for compatibility)
    --official        serve the official model in both arms
    --fast-prefill    use serve.sh --fast-prefill in both arms (fast-prefill preset: {fast_presets})
    --model PATH      pass PATH to serve.sh --model in both arms
    --timeout SECS    seconds to wait for "serving" after each start (default 1800)
    --probe-timeout SECS  seconds before probe.py times out (default 3600)
    --json            print one JSON result object to stdout
    --json-out FILE   also write the JSON result to FILE
    --card FILE       write a cards/*.md card for the speed table to FILE
    --markdown        print a speed-table Markdown row and footnote instead of text
    --by NAME         contributor name for --card or --markdown (default @your-handle)
    --card-name NAME  card title for --card or --markdown (default the probe GPU name)
    --note TEXT       footnote note for --card or --markdown (default from the run config)
    -h, --help        show this help
"""
from dataclasses import dataclass
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import presets
import proctree

ROOT = Path(__file__).resolve().parent
SERVE = ROOT / "rtx-3060" / "serve.sh"
PROBE = ROOT / "probe.py"
BASH = shutil.which("bash") or "bash"
PRESET_DATA, PRESETS, DEFAULT_PRESET = presets.cli_setup("paired.py")
DEFAULT_PORT = 8080
DEFAULT_RUNS = 3
DEFAULT_TIMEOUT = 1800
DEFAULT_BY = "@your-handle"


class PairedError(RuntimeError):
    """A clear failure from starting a server, running probe.py or reading its result."""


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
    json_out: object = None
    help_requested: bool = False
    card: object = None
    markdown: bool = False
    by: str = DEFAULT_BY
    card_name: object = None
    note: object = None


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
        elif a in ("--port", "--runs", "--timeout", "--probe-timeout", "--model", "--json-out",
                   "--card", "--by", "--card-name", "--note"):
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
                opts.probe_timeout = parse_number(a, value, 1)
            elif a == "--model":
                if not value.strip():
                    usage_error("--model needs a value")
                opts.model = value
            elif a == "--json-out":
                if not value.strip():
                    usage_error("--json-out needs a value")
                opts.json_out = value
            elif a == "--card":
                if not value.strip():
                    usage_error("--card needs a file")
                opts.card = value
            elif a == "--by":
                if not value.strip():
                    usage_error("--by needs a name")
                if "|" in value or "\n" in value or "\r" in value:
                    usage_error("--by must not contain '|' or a newline")
                opts.by = value
            elif a == "--card-name":
                if not value.strip():
                    usage_error("--card-name needs a name")
                if "|" in value or "\n" in value or "\r" in value:
                    usage_error("--card-name must not contain '|' or a newline")
                opts.card_name = value
            else:
                if not value.strip():
                    usage_error("--note needs text")
                if "|" in value or "\n" in value or "\r" in value:
                    usage_error("--note must not contain '|' or a newline")
                opts.note = value
        elif a == "--uncensored":
            opts.uncensored = True
        elif a == "--official":
            opts.uncensored = False
        elif a == "--fast-prefill":
            opts.fast_prefill = True
        elif a == "--json":
            opts.json_output = True
        elif a == "--markdown":
            opts.markdown = True
        elif a in ("-h", "--help"):
            opts.help_requested = True
        elif a.startswith("-"):
            usage_error(f"unknown argument {a}")
        else:
            usage_error(f"unexpected argument {a}")
    if opts.fast_prefill and not presets.supports_fast_prefill(opts.preset, PRESET_DATA):
        usage_error(presets.fast_prefill_message(PRESET_DATA))
    if opts.markdown and opts.json_output:
        usage_error("use either --json or --markdown, not both")
    return opts


def serve_command(opts, mtp):
    """The serve.sh command for one arm: baseline has --no-mtp, MTP arm does not."""
    cmd = [BASH, str(SERVE), opts.preset]
    if not mtp:
        cmd.append("--no-mtp")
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


def finite_speed(value, label):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value <= 0):
        raise PairedError(f"{label} must be a finite number greater than 0, got {value!r}")
    return float(value)


def stop_server(proc, known_pids=()):
    """Stop serve.sh and its whole process tree; wait until the log file is free."""
    return proctree.stop_popen(proc, 5, known_pids=known_pids)


def run_probe(opts):
    cmd = probe_command(opts)
    try:
        r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                           timeout=opts.probe_timeout)
    except subprocess.TimeoutExpired:
        raise PairedError(f"probe.py timed out after {opts.probe_timeout} seconds")
    except OSError as e:
        raise PairedError(f"can't run probe.py: {e}")
    if r.returncode != 0:
        detail = (r.stderr or r.stdout).strip()
        raise PairedError(f"probe.py failed with code {r.returncode}: {detail or 'no output'}")
    try:
        data = json.loads(r.stdout)
    except ValueError as e:
        raise PairedError(f"probe.py did not print one JSON object: {e}")
    if not isinstance(data, dict):
        raise PairedError("probe.py JSON has no numeric median_tok_s")
    finite_speed(data.get("median_tok_s"), "median_tok_s")
    for key in ("draft_n", "draft_n_accepted"):
        if key in data:
            value = data[key]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise PairedError(f"probe.py JSON {key} must be a non-negative integer, got {value!r}")
    return data


def run_arm(opts, mtp):
    """Start serve.sh, wait for it, run probe.py, and always stop the server."""
    with tempfile.TemporaryDirectory() as td:
        log = Path(td) / "serve.log"
        cmd = serve_command(opts, mtp)
        with open(log, "wb") as fh:
            try:
                proc = proctree.start_popen(cmd, cwd=str(ROOT), stdout=fh,
                                            stderr=subprocess.STDOUT)
            except OSError as e:
                raise PairedError(f"can't start serve.sh: {e}")
        known = proctree.snapshot_descendants(proc.pid)
        primary = None
        data = None
        try:
            wait_for_serving(log, proc, opts.timeout)
            data = run_probe(opts)
        except PairedError as e:
            text = read_log(log)
            if text.strip() and "--- serve.sh output ---" not in str(e):
                e = PairedError(f"{e}\n--- serve.sh output ---\n{tail(text)}")
            primary = e
        finally:
            if not stop_server(proc, known):
                message = f"serve.sh did not stop (pid {proc.pid}); stop it manually"
                if primary is not None:
                    raise PairedError(f"{primary}; {message}")
                raise PairedError(message)
        if primary is not None:
            raise primary
        return data


def read_config(opts):
    """Resolve the exact serving config with serve.sh --dry-run --json."""
    cmd = serve_command(opts, mtp=True) + ["--dry-run", "--json"]
    try:
        r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True)
    except OSError as e:
        raise PairedError(f"can't run serve.sh --dry-run --json: {e}")
    if r.returncode != 0:
        detail = (r.stderr or r.stdout).strip()
        raise PairedError(f"serve.sh --dry-run --json failed with code {r.returncode}: {detail or 'no output'}")
    try:
        config = json.loads(r.stdout)
    except ValueError as e:
        raise PairedError(f"serve.sh --dry-run --json did not print one JSON object: {e}")
    if not isinstance(config, dict):
        raise PairedError("serve.sh --dry-run --json did not print a JSON object")
    nmax = config.get("n_max")
    if not isinstance(nmax, int) or isinstance(nmax, bool):
        raise PairedError("serve.sh --dry-run --json has no integer n_max")
    return config


def card_details(opts, result, config):
    """Build the validated card and Markdown text from the result and serve config."""
    baseline = result["baseline"]
    mtp = result["mtp"]
    base_speed = finite_speed(baseline.get("median_tok_s"), "baseline median_tok_s")
    mtp_speed = finite_speed(mtp.get("median_tok_s"), "mtp median_tok_s")
    acc = mtp.get("acceptance")
    if not isinstance(acc, (int, float)) or isinstance(acc, bool):
        raise PairedError("the MTP arm has no draft acceptance, so no card or Markdown row can be made")
    acc_text = f"{float(acc):.2f}"
    if not 0 < float(acc_text) <= 1:
        raise PairedError(f"MTP acceptance {acc!r} can't be written in a card (need 0.01 to 1.00)")
    if opts.card:
        if base_speed <= 0 or mtp_speed <= 0:
            raise PairedError("baseline and MTP median_tok_s must be greater than 0 for a card")
        if float(f"{base_speed:.1f}") <= 0 or float(f"{mtp_speed:.1f}") <= 0:
            raise PairedError("speeds round to 0.0, which a card can't use")
    nmax = config["n_max"]
    name = opts.card_name
    if not name:
        for probe in (mtp, baseline):
            gpu = probe.get("gpu")
            if isinstance(gpu, str) and gpu.strip():
                name = gpu.strip()
                break
    if not name:
        name = "RTX 3060 12GB"
    name = str(name).strip()
    by = str(opts.by).strip()
    if opts.note is not None:
        note = " ".join(opts.note.split())
    else:
        preset = config.get("preset") or result.get("preset") or opts.preset
        ctx = config.get("ctx")
        ctx_text = f"{ctx:,}" if isinstance(ctx, int) and not isinstance(ctx, bool) else str(ctx if ctx is not None else "?")
        kv = config.get("kv") or "?"
        cache = config.get("cache_mib")
        cache_text = (f"{cache:,} MiB" if isinstance(cache, int) and not isinstance(cache, bool)
                      else f"{cache if cache is not None else '?'} MiB")
        switches = config.get("switches") or "unknown switches"
        gpu = mtp.get("gpu") or baseline.get("gpu") or config.get("gpu") or name
        build = mtp.get("build") or baseline.get("build") or "unknown build"
        note = (f"{gpu}, {preset} preset, {ctx_text} window, {kv} KV cache, MTP n-max {nmax}, "
                f"MoE cache {cache_text}, {switches}, probe.py median of {result['runs']} runs after one warmup, "
                f"llama.cpp {build}.")
    for label, value in (("card name", name), ("--by", by), ("note", note)):
        if not value:
            raise PairedError(f"{label} can't be empty")
        if "|" in value or "\n" in value or "\r" in value:
            raise PairedError(f"{label} can't contain | or newlines (it breaks the table)")
    gain = result.get("gain")
    gain_text = f"{gain:.2f}x" if isinstance(gain, (int, float)) and not isinstance(gain, bool) else "n/a"
    row = (f"| {name} | {base_speed:.1f} | {mtp_speed:.1f} | {gain_text} | {nmax} | {acc_text} | {by} |")
    footnote = f"\\* {name}: {note}"
    card = (f"---\ncard: {name}\nbaseline: {base_speed:.1f}\nmtp: {mtp_speed:.1f}\n"
            f"n-max: {nmax}\nacceptance: {acc_text}\nby: \"{by}\"\n---\n{note}\n")
    return {"name": name, "note": note, "card": card, "markdown": f"{row}\n\n{footnote}"}


def summarize(opts, baseline, mtp):
    base_speed = finite_speed(baseline.get("median_tok_s"), "baseline median_tok_s")
    mtp_speed = finite_speed(mtp.get("median_tok_s"), "mtp median_tok_s")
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
        print(presets.help_text(__doc__, PRESET_DATA))
        return
    for flag, value in (("--card", opts.card), ("--json-out", opts.json_out)):
        if value:
            parent = Path(value).parent
            if not parent.is_dir():
                sys.exit(f"paired.py: {flag} folder {parent} doesn't exist")
    try:
        baseline = run_arm(opts, mtp=False)
        mtp = run_arm(opts, mtp=True)
    except PairedError as e:
        sys.exit(f"paired.py: {e}")
    except KeyboardInterrupt:
        sys.exit("\npaired.py: stopped")
    result = summarize(opts, baseline, mtp)
    details = None
    if opts.card or opts.markdown:
        try:
            details = card_details(opts, result, read_config(opts))
        except PairedError as e:
            sys.exit(f"paired.py: {e}")
        if opts.card:
            try:
                Path(opts.card).write_text(details["card"], encoding="utf-8")
            except OSError as e:
                sys.exit(f"paired.py: can't write {opts.card}: {e}")
    if opts.json_out:
        try:
            Path(opts.json_out).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        except OSError as e:
            sys.exit(f"paired.py: can't write {opts.json_out}: {e}")
    if opts.json_output:
        print(json.dumps(result))
    elif opts.markdown:
        print(details["markdown"])
    else:
        print(format_text(result))


if __name__ == "__main__":
    main()
