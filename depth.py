#!/usr/bin/env python3
"""Deep-window speed probe for a live llama-server running Qwen4-35B-A3B.

probe.py times a short chat. depth.py fills the window first: exactly <depth>
tokens of real source code as the prompt, then 256 tokens out, greedy, every
token clocked as it streams in. It prints the time to the first token, the
prefill and decode speed from the server's own timings, and with MTP on, how
many drafted tokens were accepted. It's the request behind deep-window depth
measurements.

The prompt is llama.cpp's source tree, tokenized by the server: --corpus PATH,
or else the tree that LLAMA_SERVER or the llama-server on your PATH was built
in (including llama.cpp-3060 and Windows build/bin/Release), or ./llama.cpp-3060,
./llama.cpp, ../llama.cpp-3060, ../llama.cpp, ~/llama.cpp. Check out the
llama.cpp tag a measurement was run on to send the same tokens. Each depth is
one request with the prompt cache off, since each depth is a prefix of the next
and a cache hit would fake the prefill. Run it against `./rtx-3060/serve.sh
--no-mtp` and `./rtx-3060/serve.sh` with the same window, as with probe.py. A
1M-deep prompt can take an hour to prefill.

Usage:
    python3 depth.py 131072                                # http://127.0.0.1:8080
    python3 depth.py 1024 32768 131072 --out depth.jsonl --label mtp
    python3 depth.py 1024 32768 --json
    python3 depth.py http://127.0.0.1:8090 262144 --corpus ~/src/llama.cpp

Options:
    --corpus PATH   the llama.cpp source tree to tokenize (see above)
    --out FILE      append one JSON line per depth to FILE
    --label NAME    label stored in each JSON line
    --json          print one JSON object per depth on stdout, no human progress lines
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

N_OUT = 256
CHUNK = 400_000  # characters of source per /tokenize call
PATTERNS = ["src/*.cpp", "src/*.h", "ggml/src/*.c", "ggml/src/*.cpp", "ggml/src/ggml-cuda/*.cu",
            "ggml/src/ggml-cuda/*.cuh", "tools/server/*.cpp", "common/*.cpp", "ggml/src/ggml-cpu/*.c",
            "ggml/src/ggml-cpu/*.cpp", "ggml/src/ggml-vulkan/*.cpp", "ggml/src/ggml-sycl/*.cpp",
            "ggml/src/ggml-metal/*.m", "ggml/src/ggml-metal/*.metal", "tests/*.cpp", "tools/*/*.cpp",
            "examples/*/*.cpp", "vendor/*/*.hpp", "vendor/*/*.h"]


class StreamError(RuntimeError):
    pass


def call(url, body=None, timeout=10800):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data, {"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=timeout)


def _http_error_text(e, url):
    try:
        detail = e.read().decode(errors="ignore")[:300]
    finally:
        e.close()
    return f"the server answered {e.code}: {detail}"


def post_json(url, body=None, timeout=10800):
    """POST or GET one JSON response, with a closed response and one-line errors."""
    try:
        with call(url, body, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        raise StreamError(_http_error_text(e, url))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise StreamError(f"request to {url} failed: {e}")


def tokenize_content(url, content):
    """Tokenize a prompt chunk and validate the server's token list."""
    reply = post_json(url + "/tokenize", {"content": content, "add_special": False})
    if not isinstance(reply, dict):
        raise StreamError("/tokenize response is not an object")
    tokens = reply.get("tokens")
    if not isinstance(tokens, list):
        raise StreamError("/tokenize response has no list of tokens")
    for token in tokens:
        if not isinstance(token, int) or isinstance(token, bool):
            raise StreamError("/tokenize response tokens must be integers")
    return tokens


def find_corpus(given):
    if given:
        c = os.path.realpath(os.path.expanduser(given))
        if os.path.isdir(os.path.join(c, "ggml", "src")):
            return c
        sys.exit(f"depth.py: {given} isn't a llama.cpp source tree (no ggml/src in it)")
    here = os.path.dirname(os.path.abspath(__file__))
    cands = []
    for srv in (os.environ.get("LLAMA_SERVER"), shutil.which("llama-server")):
        if not srv:
            continue
        c = os.path.dirname(os.path.realpath(srv))
        for _ in range(5):  # <tree>/build/bin/[Release/]llama-server[.exe]
            cands.append(c)
            parent = os.path.dirname(c)
            if parent == c:
                break
            c = parent
    cands += [os.path.join(here, "llama.cpp-3060"), os.path.join(here, "llama.cpp"),
              os.path.join(here, "..", "llama.cpp-3060"), os.path.join(here, "..", "llama.cpp"), "~/llama.cpp"]
    for c in cands:
        c = os.path.realpath(os.path.expanduser(c))
        if os.path.isdir(os.path.join(c, "ggml", "src")):
            return c
    sys.exit("depth.py: no llama.cpp source tree found for the prompt, point --corpus at one, "
             "git clone https://github.com/ggml-org/llama.cpp, or build the fork with ./rtx-3060/build.sh")


def git_rev(root):
    try:
        return subprocess.run(["git", "-C", root, "describe", "--tags", "--always"],
                              capture_output=True, text=True, timeout=10).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def corpus_tokens(url, root, need):
    """The first `need` tokens of the tree in a fixed file order, tokenized by the server ~400 KB at a time."""
    seen = set()
    files = []
    for pattern in PATTERNS:
        for path in glob.glob(os.path.join(root, pattern)):
            if not os.path.isfile(path):
                continue
            real = os.path.realpath(path)
            if real not in seen:
                seen.add(real)
                files.append(real)
    files.sort()
    toks, chunk, size = [], [], 0
    for f in files:
        with open(f, encoding="utf-8", errors="ignore") as fh:
            rel = os.path.relpath(f, root).replace(os.sep, "/")
            part = f"// file: {rel}\n" + fh.read() + "\n\n"
        chunk.append(part)
        size += len(part)
        if size > CHUNK:
            toks += tokenize_content(url, "".join(chunk))
            chunk, size = [], 0
            if len(toks) >= need:
                return toks
    if chunk:
        toks += tokenize_content(url, "".join(chunk))
    if len(toks) < need:
        sys.exit(f"depth.py: {root} gives {len(toks):,} tokens of prompt, {need:,} needed")
    return toks


def window_error(deepest, n_ctx):
    if n_ctx and deepest + N_OUT > n_ctx:
        return (f"depth.py: {deepest:,} deep plus {N_OUT} tokens out doesn't fit the server's "
                f"window of {n_ctx:,}, start it with a bigger --ctx or go {n_ctx - N_OUT:,} deep at most")
    return None


def run(url, depth, toks):
    body = {"prompt": toks[:depth], "n_predict": N_OUT, "ignore_eos": True, "temperature": 0,
            "cache_prompt": False, "stream": True}
    t0 = time.perf_counter()
    first = last = None
    chunks, final = 0, None
    try:
        stream = call(url + "/completion", body)
    except urllib.error.HTTPError as e:
        raise StreamError(_http_error_text(e, url + "/completion"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise StreamError(f"request to {url + '/completion'} failed: {e}")
    with stream as r:
        for raw in r:
            line = raw.decode(errors="ignore").strip()
            if not line.startswith("data:"):
                continue
            data_text = line[5:].strip()
            if data_text == "[DONE]":
                continue
            try:
                d = json.loads(data_text)
            except ValueError:
                raise StreamError(f"invalid JSON in stream chunk: {data_text[:200]}")
            if not isinstance(d, dict):
                raise StreamError(f"stream chunk is not an object: {data_text[:200]}")
            if "error" in d:
                raise StreamError(f"server stream error: {d.get('error')}")
            now = time.perf_counter()
            if d.get("content"):
                first = first or now
                last = now
                chunks += 1
            if d.get("stop"):
                final = d
                break
    if final is None:
        raise StreamError("stream ended without a stop chunk")
    t = final.get("timings")
    if not isinstance(t, dict):
        raise StreamError("the stop chunk has no timings")
    n = final.get("tokens_predicted") or t.get("predicted_n") or chunks
    return {
        "depth": depth, "prompt_n": t.get("prompt_n"), "n_out": n,
        "ttft_s": round(first - t0, 3) if first else None,
        "prefill_tok_s": round(t.get("prompt_per_second", 0), 1),
        "decode_tok_s": round(t.get("predicted_per_second", 0), 2),
        "decode_tok_s_client": round((n - 1) / (last - first), 2) if first and last and last > first and n > 1 else None,
        "draft_n": t.get("draft_n") or 0, "draft_n_accepted": t.get("draft_n_accepted") or 0,
        "wall_s": round(time.perf_counter() - t0, 1),
    }


def took(s):
    if s is None:
        return "?"
    return f"{s / 60:.1f} min" if s >= 120 else f"{s:.1f} s"


def _depth_usage_error():
    sys.exit("depth.py: depth must be a positive whole number (at least 1), like 131072")


def main():
    args, url, depths = sys.argv[1:], "http://127.0.0.1:8080", []
    opts = {"--corpus": None, "--out": None, "--label": None}
    as_json = False
    seen_url = False
    while args:
        a = args.pop(0)
        if a in ("-h", "--help"):
            print(__doc__.strip())
            return
        if a == "--json":
            as_json = True
        elif a in opts:
            if not args or not args[0] or args[0].startswith("-"):
                sys.exit(f"depth.py: {a} needs a value")
            opts[a] = args.pop(0)
        elif "://" in a or a.lower().startswith("http"):
            parsed = urllib.parse.urlparse(a)
            if parsed.scheme.lower() not in ("http", "https"):
                sys.exit("depth.py: URL must start with http:// or https://")
            if not parsed.hostname:
                sys.exit("depth.py: URL needs a host")
            if seen_url:
                sys.exit("depth.py: give only one URL")
            url = a
            seen_url = True
        elif (a.replace(",", "").replace("_", "").lstrip("+-").isdigit()
              or a.isdigit()
              or (a.startswith("-") and a[1:].isdigit())):
            if not (a.isascii() and a.isdigit() and a != "0" and not a.startswith("0")):
                _depth_usage_error()
            depths.append(int(a))
        else:
            sys.exit(f"depth.py: unknown argument {a} (see --help)")
    if not depths:
        sys.exit("depth.py: give at least one depth in tokens, like: python3 depth.py 131072 (see --help)")
    url, corpus, out, label = url.rstrip("/"), opts["--corpus"], opts["--out"], opts["--label"]
    if out:
        if os.path.isdir(out):
            sys.exit(f"depth.py: --out {out} is a directory, give a file path")
        parent = os.path.dirname(os.path.abspath(out))
        if not os.path.isdir(parent):
            sys.exit(f"depth.py: output folder {parent} doesn't exist")

    try:
        props = post_json(url + "/props", timeout=10)
    except StreamError as e:
        sys.exit(f"depth.py: /props response is invalid: {e}. "
                 f"Start one with ./rtx-3060/serve.sh first.")
    if not isinstance(props, dict):
        sys.exit("depth.py: /props response is not an object")
    build = props.get("build_info", "unknown build")
    settings = props.get("default_generation_settings")
    n_ctx = settings.get("n_ctx") if isinstance(settings, dict) else None
    deepest = max(depths)
    err = window_error(deepest, n_ctx)
    if err:
        sys.exit(err)
    root = find_corpus(corpus)
    rev = git_rev(root)

    nl = "" if as_json else "\n"
    if not as_json:
        print(f"server  {url}, llama.cpp {build}" + (f", window {n_ctx:,}" if n_ctx else ""))
    try:
        toks = corpus_tokens(url, root, deepest)
    except StreamError as e:
        sys.exit(f"depth.py: {e}")
    if not as_json:
        print(f"prompt  llama.cpp source from {root}" + (f" ({rev})" if rev else "") + f", {len(toks):,} tokens read")
    try:
        for d in depths:
            if not as_json:
                print(f"depth {d:<11,}", end="", flush=True)
            try:
                r = run(url, d, toks)
            except urllib.error.HTTPError as e:
                try:
                    detail = e.read().decode(errors="ignore")[:300]
                finally:
                    e.close()
                sys.exit(f"{nl}depth.py: the server answered {e.code}: {detail}")
            except (StreamError, urllib.error.URLError, OSError, ValueError) as e:
                sys.exit(f"{nl}depth.py: {e}")
            row = dict(r, time=time.strftime("%Y-%m-%d %H:%M:%S %Z"), url=url, build=build, n_ctx=n_ctx,
                       corpus=root, corpus_rev=rev, label=label)
            if as_json:
                print(json.dumps(row), flush=True)
            else:
                acc = (f", drafts accepted {r['draft_n_accepted']}/{r['draft_n']} ({r['draft_n_accepted'] / r['draft_n']:.0%})"
                       if r["draft_n"] else ", no drafts (MTP off)")
                clock = f" (client {r['decode_tok_s_client']})" if r["decode_tok_s_client"] else ""
                short = f", only {r['n_out']} tokens out: the window filled up" if r["n_out"] < N_OUT else ""
                print(f"first token {took(r['ttft_s'])}, prefill {r['prefill_tok_s']} tok/s, "
                      f"decode {r['decode_tok_s']} tok/s{clock}{acc}{short}", flush=True)
            if out:
                try:
                    with open(out, "a") as f:
                        f.write(json.dumps(row) + "\n")
                except OSError as e:
                    sys.exit(f"{nl}depth.py: can't write {out}: {e}")
    except KeyboardInterrupt:
        sys.exit("\nstopped")


if __name__ == "__main__":
    main()
