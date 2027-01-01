#!/usr/bin/env python3
"""Speed probe for a live llama-server running Qwen4-35B-A3B.

It sends the request behind the speed table (the is_prime chat, greedy, 512 tokens out) and reads the server's own
timings: decode tok/s, and with MTP on, how many drafted tokens the model accepted. Run it once against
`./rtx-3060/serve.sh --no-mtp` and once against `./rtx-3060/serve.sh`, same card, same window, nothing else changed.
The paired difference is the number worth sharing.

Usage:
    python3 probe.py                              # http://127.0.0.1:8080, one warmup and 3 runs
    python3 probe.py http://127.0.0.1:8090 --runs 5
    python3 probe.py --prompt "Explain what a hash table is." --json
    python3 probe.py --messages chat.json --runs 5

Arguments:
    URL             server address (default http://127.0.0.1:8080)
    --runs N        timed runs after one warmup (default 3)
    --prompt TEXT   use TEXT as the user message instead of the built-in is_prime chat
    --messages FILE JSON chat messages: a list or {"messages": [...]} (OpenAI format)
    --json          print one JSON result object to stdout, no human progress lines
    -h, --help      show this help
"""
from dataclasses import dataclass
import ipaddress
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

PROMPT = "Write a Python function is_prime(n), then say in one sentence how it works."
DEFAULT_URL = "http://127.0.0.1:8080"
DEFAULT_RUNS = 3


def call(url, body=None, timeout=900):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


@dataclass
class Options:
    url: str
    runs: int
    prompt: object = None
    messages: object = None
    json_output: bool = False
    help_requested: bool = False


def parse_args(argv):
    """Command line: URL, --runs N, --prompt TEXT, --messages FILE, --json. Exits on bad input."""
    url, runs, seen_url = DEFAULT_URL, DEFAULT_RUNS, False
    prompt = messages = None
    json_output = help_requested = False
    args = list(argv)
    while args:
        a = args.pop(0)
        if a == "--runs":
            if not args:
                sys.exit("probe.py: --runs needs a number (see --help)")
            value = args.pop(0)
            try:
                runs = int(value)
            except ValueError:
                runs = 0
            if runs < 1:
                sys.exit(f"probe.py: --runs takes a whole number of at least 1, not {value!r} (see --help)")
        elif a == "--prompt":
            if not args:
                sys.exit("probe.py: --prompt needs text (see --help)")
            prompt = args.pop(0)
        elif a == "--messages":
            if not args:
                sys.exit("probe.py: --messages needs a file (see --help)")
            messages = args.pop(0)
        elif a == "--json":
            json_output = True
        elif a in ("-h", "--help"):
            help_requested = True
        elif a.startswith("-"):
            sys.exit(f"probe.py: unknown argument {a} (see --help)")
        elif not a.startswith(("http://", "https://")):
            sys.exit(f"probe.py: not an http(s) URL: {a} (see --help)")
        elif seen_url:
            sys.exit(f"probe.py: only one URL, got {a!r} (see --help)")
        else:
            url, seen_url = a, True
    if prompt is not None and messages is not None:
        sys.exit("probe.py: use either --prompt or --messages, not both (see --help)")
    return Options(url, runs, prompt, messages, json_output, help_requested)


def load_messages(path):
    """Load an OpenAI-style chat message list from a JSON file, or exit with a clear message."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError as e:
        sys.exit(f"probe.py: can't read messages file {path}: {e}")
    except ValueError as e:
        sys.exit(f"probe.py: messages file {path} isn't valid JSON: {e}")
    if isinstance(data, dict):
        data = data.get("messages")
    if not isinstance(data, list) or not data:
        sys.exit(f"probe.py: messages file {path} needs a non-empty list of chat messages")
    for i, item in enumerate(data):
        if not isinstance(item, dict) or not isinstance(item.get("role"), str) \
                or not isinstance(item.get("content"), str):
            sys.exit(f"probe.py: message {i + 1} in {path} needs string 'role' and 'content'")
    return data


def messages_for(options):
    """Return (messages, source) for the chosen prompt option."""
    if options.messages is not None:
        return load_messages(options.messages), "messages"
    if options.prompt is not None:
        return [{"role": "user", "content": options.prompt}], "prompt"
    return [{"role": "user", "content": PROMPT}], "default"


def is_local(url):
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def local_server_candidates(here=None):
    """Existing llama-server paths to ask for --list-devices, in preference order."""
    here = os.path.dirname(os.path.abspath(__file__)) if here is None else here
    raw = [os.environ.get("LLAMA_SERVER"), shutil.which("llama-server")]
    for tree in ("llama.cpp-3060", "llama.cpp"):
        base = os.path.join(here, tree, "build", "bin")
        raw += [os.path.join(base, "llama-server"),
                os.path.join(base, "Release", "llama-server.exe"),
                os.path.join(base, "llama-server.exe")]
    out = []
    for path in raw:
        if path and os.path.isfile(path) and path not in out:
            out.append(path)
    return out


def _finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _non_negative_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def validate_timings(timings):
    """Validate and normalize server timings, raising ValueError with a clear reason."""
    if not isinstance(timings, dict):
        raise ValueError("timings must be an object")
    missing = [key for key in ("predicted_n", "predicted_per_second") if key not in timings]
    if missing:
        raise ValueError("missing " + ", ".join(missing))
    out = dict(timings)
    if not _non_negative_int(timings["predicted_n"]):
        raise ValueError("predicted_n must be a non-negative integer")
    speed = timings["predicted_per_second"]
    if not _finite_number(speed) or speed <= 0:
        raise ValueError("predicted_per_second must be a finite number greater than 0")
    out["predicted_n"] = timings["predicted_n"]
    out["predicted_per_second"] = float(speed)
    drafted = timings.get("draft_n", 0)
    accepted = timings.get("draft_n_accepted", 0)
    if not _non_negative_int(drafted):
        raise ValueError("draft_n must be a non-negative integer")
    if not _non_negative_int(accepted):
        raise ValueError("draft_n_accepted must be a non-negative integer")
    if accepted > drafted:
        raise ValueError("draft_n_accepted cannot be greater than draft_n")
    out["draft_n"] = drafted
    out["draft_n_accepted"] = accepted
    return out


def request_timings(url, body):
    """POST a chat request and return the server's timings, or exit with a clear message."""
    try:
        reply = call(url, body)
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode(errors="ignore")[:300]
        finally:
            e.close()
        sys.exit(f"probe.py: the server answered {e.code}: {detail}")
    except (urllib.error.URLError, OSError, ValueError) as e:
        sys.exit(f"probe.py: request to {url} failed: {e}")
    timings = reply.get("timings") if isinstance(reply, dict) else None
    if not isinstance(timings, dict):
        sys.exit("probe.py: the server reply has no timings")
    try:
        normalized = validate_timings(timings)
    except ValueError as e:
        sys.exit(f"probe.py: the server timings are invalid: {e}")
    timings.update(normalized)
    return timings


def gpu_name(url):
    """the GPU behind a local server: nvidia-smi, else the first device llama-server lists"""
    if not is_local(url):
        return None
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=10).stdout.strip()
        if out:
            return out.splitlines()[0]
    except (OSError, subprocess.SubprocessError):
        pass
    for srv in local_server_candidates():
        try:
            r = subprocess.run([srv, "--list-devices"], capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            continue
        # e.g. "  Vulkan0: Generic GPU (driver) (8192 MiB, 8000 MiB free)"
        # or "  device 0: NVIDIA GeForce RTX 3060 (12288 MiB, 12000 MiB free)"
        names = re.findall(
            r"^\s*[A-Za-z][A-Za-z0-9_ ]*?\s*\d*\s*:\s*(.+?)\s*"
            r"\(\d+\s*MiB,\s*\d+\s*MiB free\)\s*$",
            r.stdout + r.stderr, re.M)
        if names:
            return names[0]
    return None


def main():
    opts = parse_args(sys.argv[1:])
    if opts.help_requested:
        print(__doc__.strip())
        return
    url = opts.url.rstrip("/")
    messages, source = messages_for(opts)

    try:
        props = call(url + "/props", timeout=10)
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode(errors="ignore")[:300]
        finally:
            e.close()
        sys.exit(f"probe.py: the server answered {e.code}: {detail}")
    except (urllib.error.URLError, OSError, ValueError) as e:
        sys.exit(f"probe.py: no llama-server at {url} ({e}). Start one with ./rtx-3060/serve.sh first.")
    build = props.get("build_info", "unknown build") if isinstance(props, dict) else "unknown build"
    body = {"messages": messages, "max_tokens": 512,
            "temperature": 0, "top_k": 1, "stream": False}

    if not opts.json_output:
        print(f"server  {url}, llama.cpp {build}")
    request_timings(url + "/v1/chat/completions", dict(body, max_tokens=32))          # warmup
    speeds, drafted, accepted = [], 0, 0
    for i in range(1, opts.runs + 1):
        t = request_timings(url + "/v1/chat/completions", body)
        speeds.append(t["predicted_per_second"])
        dn, da = t.get("draft_n") or 0, t.get("draft_n_accepted") or 0
        drafted, accepted = drafted + dn, accepted + da
        if not opts.json_output:
            acc = f", drafts accepted {da}/{dn} ({da / dn:.0%})" if dn else ", no drafts (MTP off)"
            print(f"run {i}   {t['predicted_n']} tokens, {t['predicted_per_second']:.2f} tok/s{acc}")

    med, mean = statistics.median(speeds), statistics.mean(speeds)
    gpu = gpu_name(url)
    if opts.json_output:
        result = {
            "url": url,
            "build": build,
            "runs": opts.runs,
            "speeds": speeds,
            "median_tok_s": med,
            "mean_tok_s": mean,
            "draft_n": drafted,
            "draft_n_accepted": accepted,
            "acceptance": (accepted / drafted) if drafted else None,
            "gpu": gpu,
            "prompt_source": source,
        }
        print(json.dumps(result))
    else:
        mtp = f"MTP on, {accepted / drafted:.0%} of drafts accepted" if drafted else "MTP off"
        print(f"\nmedian  {med:.1f} tok/s (mean {mean:.1f}) over {opts.runs} runs, {mtp}")
        print(f"share   Qwen4-35B-A3B{' on ' + gpu if gpu else ''}, llama.cpp {build}: {med:.1f} tok/s, {mtp}")


if __name__ == "__main__":
    main()
