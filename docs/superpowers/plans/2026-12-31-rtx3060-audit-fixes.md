# RTX 3060 Audit Fixes Implementation Plan

> **Status: archived; implemented in commits `137c845..444a1be`; superseded by the 2027-01-01 full-audit [spec](../specs/2027-01-01-rtx3060-full-audit.md) and [plan](2027-01-01-rtx3060-full-audit-plan.md).**

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Bring every tracked file of the RTX 3060 repo to 10/10 by fixing all verified audit findings with tests, and record visual and performance recommendations.

**Architecture:** Ten small tasks: pure helper functions and CLI hardening for `depth.py`, `probe.py`, `table.py` and `rtx-3060/strata_vocab.py`; black-box shell tests with stub binaries for `serve.sh`, `build.sh` and `download.sh`; a data trim of `draft_vocab.txt`; and doc fixes. New tests live in `tests/` and use stdlib `unittest`. Tasks 1-2 touch `depth.py` only; all other tasks touch disjoint files.

**Tech Stack:** Python 3.11 stdlib (`unittest`, `urllib`, `pathlib`, `tempfile`), Bash 5 (Git Bash on Windows, Linux-compatible), git, existing scripts only. No new runtime dependencies.

**Spec:** `docs/superpowers/specs/2026-12-31-rtx3060-audit-fixes.md` (the audit report and acceptance criteria this plan implements).

## Global Constraints

- Work from the repo root in Git Bash on Windows; keep all shell scripts valid Bash on Linux too.
- No new runtime dependencies. Tests use `unittest`; run them with `python -m unittest ... -v` (pytest is not required).
- Tests must not need a GPU, network, llama-server, nvidia-smi, or model weights. Use temp dirs and stub executables on `PATH`.
- Never change measured numbers, the pinned commit `8326b562193de2755c46e908ac4809fec089aa58`, pinned URLs, file sizes, or SHA-256 values.
- Keep `rtx-3060/strata_vocab.py` output byte-identical: SHA-256 `9dbc21f91b07a11a20d0475bbfea98f2c9362d6ea1c51e6e85154f10eb200634` from the first 32,768 ids.
- Every script error exits nonzero with a message that includes the script name; no Python traceback for bad input or I/O errors.
- Commit style: `Fix:` / `Docs:` / `Feat:` with a colon, bullet body. No AI attribution footer (the local commit-msg hook strips them). Nothing was pushed during that audit pass. Never modify `llama.cpp-3060/` or model folders.
- Keep help text accurate for Windows Git Bash paths and aliases.

## Review Focus

1. **Fork build layout:** a server built by `build.sh` sits at `<tree>/build/bin/Release/llama-server.exe` (Windows) or `<tree>/build/bin/llama-server` (Linux); `depth.py` must find `<tree>` from `LLAMA_SERVER` or the repo's `llama.cpp-3060/`, and `probe.py` must check those candidates too. Pinned by Task 1 `test_finds_tree_from_windows_release_server` and Task 4 `test_local_server_candidates_find_release_exe`.
2. **Truncated or timings-less server stream:** `/completion` ends with no `stop` chunk, the stop chunk has no `timings`, or a chat reply lacks `timings`; `depth.py` and `probe.py` must exit nonzero with a clear message, not print zeros or crash. Pinned by Task 2 `test_run_without_stop_chunk_raises`, `test_run_without_timings_raises`, and Task 4 `test_request_timings_errors`.
3. **Non-numeric environment readings:** empty or `N/A` free VRAM from `nvidia-smi`, non-numeric shard suffix, or a failed `df`; `serve.sh` and `download.sh` must exit nonzero with a clear message, not a bash arithmetic error. Pinned by Task 3 `test_rejects_non_numeric_free_vram`, `test_rejects_bad_shard_suffix`, and Task 8 `test_bad_df_rejected`.
4. **Hostile CLI input:** missing or invalid option values (`--runs 0`, `--runs abc`, `--foo`, `--jobs 0`, `--port 0`, extra strata args, `depth.py 0`), or a missing `--out` parent; each tool must reject with a clear message, exit nonzero, and write no file. Pinned by Tasks 2, 3, 4, 6 and 7 arg tests.
5. **Partial generated docs state:** README missing, markers missing or inverted, stale generated table, zero cards, or a dirty build clone; `table.py --check` and `build.sh` must fail before writing or fetching. Pinned by Task 5 check tests and Task 7 `test_dirty_clone_rejected_before_fetch`.

---

### Task 1: depth.py corpus discovery

**Files:**
- Modify: `depth.py:45-56` (`find_corpus`), `depth.py:2-21` (docstring discovery text)
- Create: `tests/__init__.py` (empty), `tests/test_depth.py`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: `find_corpus(given: str | None) -> str`; returns the real path of a directory containing `ggml/src`. Candidate order: `given`; ancestors of `LLAMA_SERVER` and `shutil.which("llama-server")` up to 5 directory levels above the executable (covers `<tree>/build/bin/Release/llama-server.exe` and `<tree>/build/bin/llama-server`); then `llama.cpp-3060`, `llama.cpp`, `../llama.cpp-3060`, `../llama.cpp` relative to the repo root, then `~/llama.cpp`. Invalid `given` exits with the existing "isn't a llama.cpp source tree" message; no match exits with a message that names `--corpus` and `./rtx-3060/build.sh`.

- [x] **Step 1: Write the failing test `tests/test_depth.py`**

```python
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import depth


def fake_tree(root: Path, name: str) -> Path:
    tree = root / name
    (tree / "ggml" / "src").mkdir(parents=True)
    return tree.resolve()


class FindCorpusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def find_without_env(self, here: Path, env=None):
        clean = {k: v for k, v in os.environ.items() if k != "LLAMA_SERVER"}
        clean["PATH"] = ""
        clean.update(env or {})
        with mock.patch.object(depth, "__file__", str(here / "depth.py")), \
             mock.patch.dict(os.environ, clean, clear=True), \
             mock.patch.object(depth.os.path, "expanduser", lambda p: p):
            return depth.find_corpus(None)

    def test_finds_repo_llama_cpp_3060(self):
        here = self.root / "repo"
        tree = fake_tree(here, "llama.cpp-3060")
        self.assertEqual(self.find_without_env(here), str(tree))

    def test_finds_parent_llama_cpp_3060(self):
        here = self.root / "repo"
        here.mkdir()
        tree = fake_tree(self.root, "llama.cpp-3060")
        self.assertEqual(self.find_without_env(here), str(tree))

    def test_finds_tree_from_windows_release_server(self):
        tree = fake_tree(self.root, "tree")
        srv = tree / "build" / "bin" / "Release" / "llama-server.exe"
        srv.parent.mkdir(parents=True)
        srv.write_text("stub")
        here = self.root / "empty"
        here.mkdir()
        self.assertEqual(self.find_without_env(here, {"LLAMA_SERVER": str(srv)}), str(tree))

    def test_finds_tree_from_linux_server(self):
        tree = fake_tree(self.root, "tree")
        srv = tree / "build" / "bin" / "llama-server"
        srv.parent.mkdir(parents=True)
        srv.write_text("stub")
        here = self.root / "empty"
        here.mkdir()
        self.assertEqual(self.find_without_env(here, {"LLAMA_SERVER": str(srv)}), str(tree))

    def test_invalid_given_exits_clearly(self):
        with self.assertRaises(SystemExit) as cm:
            depth.find_corpus(str(self.root / "nope"))
        self.assertIn("isn't a llama.cpp source tree", str(cm.exception))

    def test_no_tree_message_mentions_build_and_corpus(self):
        here = self.root / "empty"
        here.mkdir()
        with self.assertRaises(SystemExit) as cm:
            self.find_without_env(here)
        msg = str(cm.exception)
        self.assertIn("./rtx-3060/build.sh", msg)
        self.assertIn("--corpus", msg)
```

- [x] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_depth -v`
Expected: FAIL. The repo/parent `llama.cpp-3060` tests exit with "no llama.cpp source tree found"; the Windows Release test gets `<tree>/build` instead of `<tree>`.

- [x] **Step 3: Implement `find_corpus` in `depth.py`**

Keep the `ggml/src` directory check. For each server path (`LLAMA_SERVER`, `shutil.which("llama-server")`), start at `os.path.dirname(os.path.realpath(srv))` and walk up to 5 parent directories, adding each candidate. Add the `llama.cpp-3060` and `llama.cpp` repo and parent candidates, and `~/llama.cpp`. Keep `given` first. Update the docstring to say the tree comes from `--corpus`, the tree that `LLAMA_SERVER` or `llama-server` on `PATH` was built in (including `llama.cpp-3060` and Windows `build/bin/Release/`), or `./llama.cpp-3060`, `./llama.cpp`, `../llama.cpp-3060`, `../llama.cpp`, `~/llama.cpp`. Wrap docstring lines 10 and 12 to match the rest of the file.

- [x] **Step 4: Run tests to verify they pass**

Run: `python -m unittest tests.test_depth -v`
Expected: PASS (all 6 tests).

- [x] **Step 5: Commit**

```bash
git add depth.py tests/__init__.py tests/test_depth.py
git commit -m "Fix: find the llama.cpp-3060 tree in depth.py" -m "- search llama.cpp-3060 next to the repo and one level up
- walk up from LLAMA_SERVER and PATH builds, including bin/Release
- document the discovery candidates in the docstring"
```

---

### Task 2: depth.py CLI, window and stream hardening

**Files:**
- Modify: `depth.py:91-121` (`run`), `depth.py:130-190` (`main`), `depth.py:2-21` (docstring usage), `.gitignore`
- Test: `tests/test_depth.py`

**Interfaces:**
- Consumes: `find_corpus` from Task 1.
- Produces: `N_OUT = 256`; `class StreamError(RuntimeError)`; `window_error(deepest: int, n_ctx: int | None) -> str | None` returns the window error text when `n_ctx` is truthy and `deepest + N_OUT > n_ctx`, with the hint `go {n_ctx - N_OUT:,} deep at most`, else `None`; `run(url: str, depth: int, toks: list[int]) -> dict` raises `StreamError` when the stream ends without a `stop` chunk or the stop chunk has no `timings` key.
- CLI contract: depths must be positive whole numbers; `--out` parent directory must exist, checked before contacting the server; `--label` and `--out` are documented in the docstring; `.gitignore` ignores `*.jsonl`.

- [x] **Step 1: Add failing tests to `tests/test_depth.py`**

```python
import io
import subprocess
import sys
from unittest import mock

class FakeResponse:
    def __init__(self, lines):
        self.lines = lines
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False
    def __iter__(self):
        return iter(self.lines)


class StreamAndCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_depth(self, payload):
        with mock.patch.object(depth, "call", return_value=FakeResponse(payload)):
            return depth.run("http://x", 1, [1])

    def test_run_without_stop_chunk_raises(self):
        with self.assertRaises(depth.StreamError) as cm:
            self.run_depth([b'data: {"content": "x"}\n', b"\n"])
        self.assertIn("stop chunk", str(cm.exception))

    def test_run_without_timings_raises(self):
        with self.assertRaises(depth.StreamError) as cm:
            self.run_depth([b'data: {"content": "x"}\n', b'data: {"stop": true}\n'])
        self.assertIn("no timings", str(cm.exception))

    def test_run_reads_timings(self):
        payload = [
            b'data: {"content": "a"}\n',
            b'data: {"stop": true, "tokens_predicted": 2, "timings": {"prompt_n": 1, '
            b'"predicted_n": 2, "prompt_per_second": 100.0, "predicted_per_second": 50.0, '
            b'"draft_n": 2, "draft_n_accepted": 1}}\n',
        ]
        r = self.run_depth(payload)
        self.assertEqual(r["prefill_tok_s"], 100.0)
        self.assertEqual(r["decode_tok_s"], 50.0)
        self.assertEqual(r["draft_n_accepted"], 1)

    def test_window_error_boundary(self):
        self.assertIsNone(depth.window_error(768, 1024))
        self.assertIn("go 768 deep at most", depth.window_error(769, 1024))
        self.assertIsNone(depth.window_error(5, None))

    def cli(self, *args):
        path = Path(depth.__file__).resolve()
        return subprocess.run([sys.executable, str(path), *args],
                              capture_output=True, text=True, timeout=30)

    def test_cli_rejects_zero_depth(self):
        r = self.cli("0")
        self.assertEqual(r.returncode, 1)
        self.assertIn("at least 1", r.stderr)

    def test_cli_rejects_missing_out_parent(self):
        out = Path(self.tmp.name) / "missing" / "d.jsonl"
        r = self.cli("1", "--out", str(out))
        self.assertEqual(r.returncode, 1)
        self.assertIn("output folder", r.stderr)

    def test_cli_help_documents_options(self):
        r = self.cli("--help")
        self.assertEqual(r.returncode, 0)
        for flag in ("--corpus", "--out", "--label"):
            self.assertIn(flag, r.stdout)
```

- [x] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_depth -v`
Expected: FAIL with `AttributeError: module 'depth' has no attribute 'StreamError'` (and `window_error`).

- [x] **Step 3: Implement the hardening in `depth.py` and `.gitignore`**

- In `run`, after the stream loop: if `final is None`, raise `StreamError("stream ended without a stop chunk")`; if `"timings" not in final`, raise `StreamError("the stop chunk has no timings")`.
- In `main`, catch `(StreamError, urllib.error.URLError, OSError)` around `run` (after the existing `HTTPError` branch) and `sys.exit(f"\ndepth.py: {e}")`.
- Add `window_error(deepest, n_ctx)` and use it in place of the inline check; keep the rest of the message unchanged except the hint uses `n_ctx - N_OUT`.
- Require every depth to be `> 0`: if any depth is zero, exit `depth.py: depths must be at least 1 token, like 131072 (see --help)`.
- After parsing `--out`, check `os.path.isdir(os.path.dirname(os.path.abspath(out)))`; if not, exit `depth.py: output folder {parent} doesn't exist`.
- Wrap docstring lines and add a usage example with `--out depth.jsonl --label mtp`; document `--corpus PATH`, `--out FILE`, `--label NAME`.
- Add `*.jsonl` to `.gitignore`.

- [x] **Step 4: Run tests to verify they pass**

Run: `python -m unittest tests.test_depth -v`
Expected: PASS. Also run `git check-ignore depth.jsonl`; expected output: `depth.jsonl`.

- [x] **Step 5: Commit**

```bash
git add depth.py tests/test_depth.py .gitignore
git commit -m "Fix: harden depth.py inputs and server stream handling" -m "- reject zero depths and missing --out folders before any request
- raise a clear error when the stop chunk or its timings are missing
- use n_ctx - N_OUT in the window hint and document --label
- ignore depth.py JSONL output in git"
```

---

### Task 3: serve.sh help, env sourcing, validation and OOM step budget

**Files:**
- Modify: `rtx-3060/serve.sh`, `rtx-3060/env.sh` (header comment)
- Create: `tests/test_serve.py`

**Interfaces:**
- Consumes: `env.sh` variables (`LLAMA_KOPT_QSA_LIMIT`, `LLAMA_KOPT_DRAFT_UB`).
- Produces: `source "$HERE/env.sh" short` / `deep` in `serve.sh`; `env.sh deep` sets `LLAMA_KOPT_QSA_LIMIT=1` and `LLAMA_KOPT_DRAFT_UB=512`, `env.sh short` unsets both; `serve.sh --help` prints comment lines 2-20 only; whole-number option ranges `--n-max 1..64`, `--threads 1..256`, `--port 1..65535`, `--cache 0..65536`; invalid values exit 1 with `serve.sh: <flag> ...`; non-numeric free VRAM exits 1 with `nvidia-smi gave no free VRAM number`; bad shard suffix exits 1 with `can't read the shard count`; OOM regex includes `OutOfDeviceMemory`; OOM retries keep stepping cache down 512 MiB to 256, then window down 16,384 to 16,384, ignore `rc=2` retries, and die only when both floors are reached.

- [x] **Step 1: Write the failing test `tests/test_serve.py`**

Build a temp `bin/` of executable stubs (use `os.chmod(path, 0o755)`; if Windows drops the bit, run `chmod +x` through `shutil.which("bash")`'s folder):

- `llama-server`: `--help` prints lines containing `draft-mtp` and `--moe-cache-mib` (and `--backend-sampling` when `STUB_BS=1`); `--version` prints `version: 1 (build 1, commit abcdef1)`; on a normal start it appends one line to `$STUB_STARTS`, appends `LLAMA_KOPT_QSA_LIMIT=${LLAMA_KOPT_QSA_LIMIT:-unset}` to `$STUB_ENV_LOG`, then exits 1 with a stderr line: `boom` if `STUB_MODE=boom`; if `STUB_MODE=bsfail`, `boom` when its arguments contain `-bs` and `ggml_cuda: OutOfDeviceMemory` otherwise; default mode prints `ggml_cuda: OutOfDeviceMemory`.
- `nvidia-smi`: prints `NVIDIA GeForce RTX 3060, 12288, ${STUB_FREE:-11962}`.
- `sleep`: exits 0 (skips real waits).

Harness in `tests/test_serve.py`: `setUp` creates `self._tmp = tempfile.TemporaryDirectory()` (cleaned up with `addCleanup`), sets `self.tmp = Path(self._tmp.name)`, a `bin/` directory with stubs written executable (`os.chmod(path, 0o755)`; if Windows drops the bit, call `chmod +x` through Git Bash), an empty `good.gguf` as `self.model`, and `self.port` from binding `127.0.0.1:0` then closing. `run_serve(*args, env=None)` runs `bash rtx-3060/serve.sh ...` with `PATH=<bin>:<PATH>`, `LLAMA_SERVER=<bin>/llama-server`, `QWEN4_LOG_DIR=<tmp>/logs`, `STUB_STARTS=<tmp>/starts.log`, `STUB_ENV_LOG=<tmp>/env.log`, `timeout=60`, and extra env from `env`. Write these as methods of `class ServeTest(unittest.TestCase)` built on that harness (indent each `def` one level inside the class):

```python
def test_help_hides_shell_options(self):
    r = subprocess.run([bash, str(SERVE), "--help"], capture_output=True, text=True)
    self.assertEqual(r.returncode, 0)
    self.assertNotIn("set -u", r.stdout)
    self.assertNotIn("pipefail", r.stdout)
    self.assertIn("min(nproc, 8)", r.stdout)

def test_rejects_bad_option_values(self):
    for flag, value in (("--port", "0"), ("--port", "65536"), ("--n-max", "0"),
                        ("--threads", "0"), ("--threads", "abc"), ("--cache", "65537")):
        r = self.run_serve(flag, value)
        self.assertEqual(r.returncode, 1, (flag, value))
        self.assertIn(f"serve.sh: {flag}", r.stderr)
        self.assertNotIn("unbound variable", r.stderr)
        self.assertFalse((self.tmp / "logs").exists())

def test_rejects_non_numeric_free_vram(self):
    r = self.run_serve("--port", str(self.port), env={"STUB_FREE": "N/A"})
    self.assertEqual(r.returncode, 1)
    self.assertIn("nvidia-smi gave no free VRAM number", r.stderr)

def test_rejects_bad_shard_suffix(self):
    bad = self.tmp / "m-00001-of-xx.gguf"
    bad.write_text("")
    r = self.run_serve("--model", str(bad), "--port", str(self.port))
    self.assertEqual(r.returncode, 1)
    self.assertIn("can't read the shard count", r.stderr)

def test_walks_cache_then_window_then_dies(self):
    r = self.run_serve("--no-bs", "--model", str(self.model), "--port", str(self.port))
    self.assertEqual(r.returncode, 1)
    starts = (self.tmp / "starts.log").read_text().splitlines()
    self.assertEqual(len(starts), 16)  # 1 + 14 cache steps + 1 window step
    self.assertEqual(r.stdout.count("stepping the MoE cache down"), 14)
    self.assertEqual(r.stdout.count("stepping the window down"), 1)
    self.assertIn("stepping the MoE cache down to 256 MiB", r.stdout)
    self.assertIn("stepping the window down to 16,384", r.stdout)
    self.assertIn("still out of GPU memory", r.stderr)
    logs = list((self.tmp / "logs").glob("*.log"))
    self.assertTrue(logs)
    self.assertEqual(logs[0].read_text(encoding="utf-8", errors="ignore").splitlines()[0],
                     "# source rtx-3060/env.sh short")

def test_bs_retry_does_not_consume_a_step(self):
    r = self.run_serve("--cache", "300", "--model", str(self.model),
                       "--port", str(self.port),
                       env={"STUB_BS": "1", "STUB_MODE": "bsfail"})
    self.assertEqual(r.returncode, 1)
    self.assertEqual(len((self.tmp / "starts.log").read_text().splitlines()), 4)
    self.assertEqual(r.stdout.count("stepping the MoE cache down"), 1)
    self.assertEqual(r.stdout.count("stepping the window down"), 1)
    self.assertIn("still out of GPU memory", r.stderr)

def test_extra_deep_does_not_enable_deep_env(self):
    r = self.run_serve("--model", str(self.model), "--port", str(self.port),
                       "--", "deep", env={"STUB_MODE": "boom"})
    self.assertEqual(r.returncode, 1)
    self.assertIn("LLAMA_KOPT_QSA_LIMIT=unset", (self.tmp / "env.log").read_text())
```

Also add these two methods to the same `ServeTest` class (they run env.sh directly with bash from the repo root):

```python
def test_env_short_ignores_caller_deep(self):
    r = subprocess.run([bash, "-c",
        'set -- deep; source rtx-3060/env.sh short; printf "%s|%s" '
        '"${LLAMA_KOPT_QSA_LIMIT:-}" "${LLAMA_KOPT_DRAFT_UB:-}"'],
        capture_output=True, text=True)
    self.assertEqual(r.stdout, "|")

def test_env_deep_sets_switches(self):
    r = subprocess.run([bash, "-c",
        'source rtx-3060/env.sh deep; printf "%s|%s" '
        '"${LLAMA_KOPT_QSA_LIMIT:-}" "${LLAMA_KOPT_DRAFT_UB:-}"'],
        capture_output=True, text=True)
    self.assertEqual(r.stdout, "1|512")
```

- [x] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_serve -v`
Expected: FAIL. Help contains `set -u -o pipefail`; bad options reach server checks; `N/A` fails arithmetic; `last` validation crashes; the OOM loop stops after 9 starts; `-- deep` leaks `LLAMA_KOPT_QSA_LIMIT=1`.

- [x] **Step 3: Implement the fixes in `rtx-3060/serve.sh` and `rtx-3060/env.sh`**

- Help: change `sed -n '2,22p'` to `sed -n '2,20p'`. Update help lines: `--threads N (default min(nproc, 8))`; env default `LLAMA_SERVER (default ./llama.cpp-3060/build/bin/llama-server, or build/bin/Release/llama-server.exe on Windows)`; describe step-down as "cache steps down 512 MiB (to 256 MiB), then the window 16,384 tokens (to 16,384)". In `env.sh` header, document `source rtx-3060/env.sh short` for the short-chat set and `deep` past 32K.
- Add an `in_range NAME VALUE MIN MAX` shell helper: non-digit or empty → `die "$NAME takes a whole number, not '$VALUE'"`; outside range → `die "$NAME must be $MIN to $MAX, not $VALUE"`. Call it after defaults: `in_range --n-max "$NMAX" 1 64`; `in_range --port "$PORT" 1 65535`; `in_range --threads "$THREADS" 1 256`; `in_range --cache "${CACHE:-0}" 0 65536`. Remove the old combined non-digit check.
- After `FREE=$(...)`: `case $FREE in ''|*[!0-9]*) die "nvidia-smi gave no free VRAM number: $GPUQ" ;; esac` before the `-ge 9000` test.
- After `LAST=${LAST%.gguf}`: `case $LAST in ''|*[!0-9]*) die "can't read the shard count from $MODEL" ;; esac`.
- Source env with explicit mode: `source "$HERE/env.sh" deep ...` and `source "$HERE/env.sh" short ...`.
- In `try()`, write the log header switch command with the explicit mode: `source rtx-3060/env.sh short`, or `QWEN4_DRAFT_UB=$DRAFT_UB source rtx-3060/env.sh deep` when `DRAFT_UB` is set, matching the README instructions.
- Add `OutOfDeviceMemory` to the OOM grep pattern.
- Replace the fixed 9-step loop with a `while :;` loop. On `rc=2`, `continue` without stepping. On `rc=1` (OOM): if `CACHE > 256`, subtract 512 and clamp at 256; else if `CTX > 16384`, subtract 16,384; else `die "still out of GPU memory: free some VRAM (nvidia-smi shows what holds it) or pick a smaller preset"`. Keep the 2-second sleep after each step.
- Health wait: record `local t0=$SECONDS` in `try()` and loop `while [ $((SECONDS - t0)) -lt 1800 ]`; if the process is still alive and `/health` fails after the loop, die with the same "no /health after 30 minutes, see $LOG" message.

- [x] **Step 4: Run tests to verify they pass**

Run: `python -m unittest tests.test_serve -v && bash -n rtx-3060/serve.sh rtx-3060/env.sh`
Expected: PASS (all 9 tests) and no syntax errors.

- [x] **Step 5: Commit**

```bash
git add rtx-3060/serve.sh rtx-3060/env.sh tests/test_serve.py
git commit -m "Fix: harden serve.sh help, env sourcing, validation and OOM retries" -m "- print only the comment header in --help and correct defaults
- source env.sh with an explicit short/deep argument
- validate numeric option ranges, free VRAM and shard suffixes
- step cache to 256 MiB then window to 16,384 before giving up
- accept OutOfDeviceMemory and keep the health wait at 30 minutes"
```

---

### Task 4: probe.py arguments, server errors and local GPU detection

**Files:**
- Modify: `probe.py`
- Create: `tests/test_probe.py`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: `parse_args(argv: list[str]) -> tuple[str, int]` (default URL `http://127.0.0.1:8080`, default runs `3`; exits with a message for missing/bad `--runs`, unknown `-` options, non-http(s) URLs, or more than one URL); `is_local(url: str) -> bool`; `local_server_candidates(here: str | None = None) -> list[str]` (existing files only, in order: `LLAMA_SERVER`, `which("llama-server")`, fork `llama.cpp-3060` `build/bin/llama-server`, `build/bin/Release/llama-server.exe`, `build/bin/llama-server.exe`, then stock `llama.cpp` equivalents); `request_timings(url: str, body: dict) -> dict` returns `reply["timings"]` or exits with `the server answered <code>: <body>`, `request to <url> failed: <error>`, or `the server reply has no timings`.

- [x] **Step 1: Write the failing test `tests/test_probe.py`**

```python
import io
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import probe


class ProbeTest(unittest.TestCase):
    def assert_usage_error(self, argv, text):
        with self.assertRaises(SystemExit) as cm:
            probe.parse_args(argv)
        self.assertIn(text, str(cm.exception))

    def test_parse_args_defaults(self):
        self.assertEqual(probe.parse_args([]), ("http://127.0.0.1:8080", 3))

    def test_parse_args_url_and_runs(self):
        self.assertEqual(probe.parse_args(["http://127.0.0.1:8090", "--runs", "5"]),
                         ("http://127.0.0.1:8090", 5))

    def test_parse_args_rejects_bad_values(self):
        self.assert_usage_error(["--runs"], "--runs needs a number")
        for value in ("abc", "0", "-1"):
            self.assert_usage_error(["--runs", value], "--runs takes a whole number of at least 1")
        self.assert_usage_error(["--foo"], "unknown argument --foo")

    def test_is_local(self):
        for url in ("http://127.0.0.1:8080", "http://localhost:8080",
                    "http://[::1]:8080", "http://127.0.0.2:8080"):
            self.assertTrue(probe.is_local(url), url)
        for url in ("http://localhost.example.com:8080", "http://192.168.1.5:8080"):
            self.assertFalse(probe.is_local(url), url)

    def test_local_server_candidates_find_release_exe(self):
        with tempfile.TemporaryDirectory() as tmp:
            here = Path(tmp)
            exe = here / "llama.cpp-3060" / "build" / "bin" / "Release" / "llama-server.exe"
            exe.parent.mkdir(parents=True)
            exe.write_text("stub")
            clean = {k: v for k, v in os.environ.items() if k != "LLAMA_SERVER"}
            clean["PATH"] = ""
            with mock.patch.dict(os.environ, clean, clear=True):
                found = probe.local_server_candidates(str(here))
            self.assertIn(str(exe), [str(Path(p)) for p in found])

    def test_request_timings_errors(self):
        err = urllib.error.HTTPError("http://x", 500, "Server Error", {}, io.BytesIO(b"boom"))
        with mock.patch.object(probe, "call", side_effect=err):
            with self.assertRaises(SystemExit) as cm:
                probe.request_timings("http://x", {})
        self.assertIn("the server answered 500: boom", str(cm.exception))

        with mock.patch.object(probe, "call", side_effect=urllib.error.URLError("refused")):
            with self.assertRaises(SystemExit) as cm:
                probe.request_timings("http://x", {})
        self.assertIn("request to http://x failed", str(cm.exception))

        with mock.patch.object(probe, "call", return_value={"choices": []}):
            with self.assertRaises(SystemExit) as cm:
                probe.request_timings("http://x", {})
        self.assertIn("no timings", str(cm.exception))

        with mock.patch.object(probe, "call", return_value={"timings": {"predicted_n": 5}}):
            self.assertEqual(probe.request_timings("http://x", {}), {"predicted_n": 5})

    def test_help_exits_zero(self):
        path = Path(probe.__file__).resolve()
        r = subprocess.run([sys.executable, str(path), "--help"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0)
        self.assertIn("Usage:", r.stdout)
```

- [x] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_probe -v`
Expected: FAIL with `AttributeError: module 'probe' has no attribute 'parse_args'`.

- [x] **Step 3: Implement in `probe.py`**

- Add `parse_args`, `is_local`, `local_server_candidates`, `request_timings` with the interfaces above. `is_local` uses `urllib.parse.urlparse(url).hostname` and accepts `127.0.0.1`, `localhost`, `::1`, or a host starting with `127.`.
- In `main`, handle `-h`/`--help` in `sys.argv[1:]` before parsing, then `url, runs = parse_args(sys.argv[1:])`. Use `request_timings(url, dict(body, max_tokens=32))` for warmup and `request_timings(url, body)` for each run.
- Rewrite `gpu_name` to check `is_local(url)` and loop over `local_server_candidates()`.
- Docstring: say "the request behind the speed table (the is_prime chat, greedy, 512 tokens out)" instead of "every number in the README"; wrap the long line; keep the Usage lines.

- [x] **Step 4: Run tests to verify they pass**

Run: `python -m unittest tests.test_probe -v`
Expected: PASS (all 7 tests).

- [x] **Step 5: Commit**

```bash
git add probe.py tests/test_probe.py
git commit -m "Fix: validate probe.py arguments and server errors" -m "- parse --runs strictly and reject unknown options cleanly
- exit with a clear message on HTTP errors, timeouts and missing timings
- match local hosts by hostname and include llama.cpp-3060 build paths
- describe the docstring as the speed-table request"
```

---

### Task 5: table.py check, markers, zero cards and dead build key

**Files:**
- Modify: `table.py`, `cards/rtx-3060.md` (remove `build: stock`), `CONTRIBUTING.md`
- Test: `tests/test_table.py`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: `KEYS = ("card", "baseline", "mtp", "n-max", "acceptance", "by")`; `load(path: pathlib.Path) -> dict` rejects `build` as an unknown key; `table(rows) -> str` always returns one table (no patched section); `main(argv: list[str] | None = None) -> None` accepts `[]` or `["--check"]`, uses module globals `ROOT` and `README`, and exits with a message (nonzero) for: no cards (`cards/: no card files found`), missing README (`README.md not found`), missing markers, inverted markers (`README.md needs speed-table:start before speed-table:end`), or stale table in `--check` (`README.md: speed table is out of date, run python3 table.py`). `--check` prints `<n> card(s), all good` on success; write mode writes through a temp file in `ROOT` and `os.replace`, then prints `README.md: <n> card(s)`.

- [x] **Step 1: Write the failing test `tests/test_table.py`**

```python
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import table

CARD = """---
card: Test GPU
baseline: 60.0
mtp: 90.0
n-max: 4
acceptance: 0.75
by: "@tester"
---
A test note.
"""


def readme_for(table_text):
    return f"# Test\n\n{table.START}\n{table_text}\n{table.END}\n"


class TableTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "cards").mkdir()
        self.readme = self.root / "README.md"

    def write_card(self, text=CARD, name="test.md"):
        (self.root / "cards" / name).write_text(text, encoding="utf-8")

    def call_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(table, "ROOT", self.root), \
             mock.patch.object(table, "README", self.readme), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                table.main(argv)
            except SystemExit as e:
                return e.code, out.getvalue(), err.getvalue()
        return 0, out.getvalue(), err.getvalue()

    def write_synced_readme(self):
        self.write_card()
        rows = [table.load(self.root / "cards" / "test.md")]
        self.readme.write_text(readme_for(table.table(rows)), encoding="utf-8")

    def test_check_ok(self):
        self.write_synced_readme()
        code, out, _ = self.call_main(["--check"])
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "1 card, all good")

    def test_check_rejects_stale_table(self):
        self.write_synced_readme()
        self.readme.write_text(self.readme.read_text().replace("| 60.0 |", "| 61.0 |"))
        code, _, _ = self.call_main(["--check"])
        self.assertIn("out of date", str(code))
        self.assertIn("| 61.0 |", self.readme.read_text())

    def test_check_rejects_missing_readme(self):
        self.write_card()
        code, _, _ = self.call_main(["--check"])
        self.assertIn("README.md not found", str(code))

    def test_check_rejects_missing_markers(self):
        self.write_card()
        self.readme.write_text("# No markers\n")
        code, _, _ = self.call_main(["--check"])
        self.assertIn("speed-table markers", str(code))

    def test_check_rejects_inverted_markers(self):
        self.write_card()
        self.readme.write_text(f"# Test\n{table.END}\n{table.START}\n")
        code, _, _ = self.call_main(["--check"])
        self.assertIn("speed-table:start before speed-table:end", str(code))

    def test_check_rejects_zero_cards(self):
        self.readme.write_text("# Test\n")
        code, _, _ = self.call_main(["--check"])
        self.assertIn("no card files", str(code))

    def test_write_rejects_inverted_markers(self):
        self.write_card()
        text = f"# Test\n{table.END}\n{table.START}\n"
        self.readme.write_text(text)
        code, _, _ = self.call_main([])
        self.assertIn("speed-table:start before speed-table:end", str(code))
        self.assertEqual(self.readme.read_text(), text)

    def test_load_rejects_build_key(self):
        self.write_card(CARD.replace("by:", "build: stock\nby:"))
        with self.assertRaises(ValueError) as cm:
            table.load(self.root / "cards" / "test.md")
        self.assertIn("unknown line", str(cm.exception))

    def test_table_row_and_footnote(self):
        self.write_card()
        text = table.table([table.load(self.root / "cards" / "test.md")])
        self.assertTrue(text.startswith(
            "| Card | Baseline tok/s | With MTP tok/s | n-max | Acceptance | Contributor |\n"
            "|---|---|---|---|---|---|\n"
            "| Test GPU | 60.0 | 90.0 | 4 | 0.75 | @tester |"))
        self.assertIn("\\* Test GPU: A test note.", text)
        self.assertNotIn("patched llama.cpp", text)

    def test_write_mode_updates_readme_without_leftovers(self):
        self.write_synced_readme()
        self.readme.write_text(self.readme.read_text().replace("| 60.0 |", "| 61.0 |"))
        code, out, _ = self.call_main([])
        self.assertEqual(code, 0)
        self.assertIn("README.md: 1 card", out)
        self.assertIn("| 60.0 |", self.readme.read_text())
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["README.md", "cards"])
```

- [x] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_table -v`
Expected: FAIL. `table.main` reads the real README, stale/missing/inverted cases do not exit cleanly, zero cards pass, and `build` is still accepted.

- [x] **Step 3: Implement in `table.py`, `cards/rtx-3060.md`, `CONTRIBUTING.md`**

- Remove `"build"` from `KEYS` and its validation; delete the `build` field from `cards/rtx-3060.md`; remove the stock/patched split from `main` and the "On a patched llama.cpp" section from `table`.
- Add `main(argv=None)` and set `argv = sys.argv[1:] if argv is None else argv`. Reject other args as before.
- Load all cards first; if none, exit `cards/: no card files found`.
- Add a README validation helper used by both modes: missing file → `README.md not found`; each marker count must be 1 (`README.md needs one pair of speed-table markers`); `START` must come before `END` (`README.md needs speed-table:start before speed-table:end`); extract the block and compare it to `f"{START}\n{table(rows)}\n{END}"`. In `--check`, mismatch exits `README.md: speed table is out of date, run python3 table.py`.
- Write mode: write the new contents to a temp file in `ROOT` (`tempfile.NamedTemporaryFile(..., dir=ROOT, delete=False, encoding="utf-8")`), close it, then `os.replace(tmp, README)`; remove the temp on failure.
- Update `CONTRIBUTING.md`: `--check` "checks the cards and that README.md's speed table is up to date".

- [x] **Step 4: Run tests to verify they pass**

Run: `python -m unittest tests.test_table -v && python table.py --check`
Expected: PASS (all 10 tests), then `1 card, all good`. Confirm `git diff --stat README.md` shows no change after `python table.py` (run `python table.py` once; the regenerated table is identical).

- [x] **Step 5: Commit**

```bash
git add table.py cards/rtx-3060.md CONTRIBUTING.md tests/test_table.py
git commit -m "Fix: make table.py --check verify README and drop dead build key" -m "- fail --check on stale tables, missing README and bad markers
- reject zero-card repos instead of writing a header-only table
- remove the unused build key and patched-table split
- write README atomically through a temp file
- update CONTRIBUTING.md to match --check"
```

---

### Task 6: strata_vocab.py CLI and clean errors

**Files:**
- Modify: `rtx-3060/strata_vocab.py`
- Create: `tests/test_strata_vocab.py`

**Interfaces:**
- Consumes: `rtx-3060/draft_vocab.txt` (58,765 lines before Task 9; first 32,768 ids are used).
- Produces: CLI `strata_vocab.py [-h] [OUT.bin]`; `-h`/`--help` prints the docstring and exits 0 without writing; 0 or 1 positional output path (default next to the script); errors exit 1 with `strata_vocab.py: ...` (`can't read ...`, `draft_vocab.txt has a bad token id: '<tok>'`, `can't write ...`); usage errors exit 2 with `<message> (see --help)`; valid output keeps the same bytes/SHA-256.

- [x] **Step 1: Write the failing test `tests/test_strata_vocab.py`**

```python
import hashlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path("rtx-3060/strata_vocab.py").resolve()
SHA = "9dbc21f91b07a11a20d0475bbfea98f2c9362d6ea1c51e6e85154f10eb200634"


class StrataVocabTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def run_script(self, script, *args):
        return subprocess.run([sys.executable, str(script), *args],
                              capture_output=True, text=True, cwd=self.root, timeout=30)

    def test_help_prints_usage_without_writing(self):
        before = {p.name for p in SCRIPT.parent.iterdir()}
        r = self.run_script(SCRIPT, "--help")
        after = {p.name for p in SCRIPT.parent.iterdir()}
        self.assertEqual(r.returncode, 0)
        self.assertIn("Usage", r.stdout)
        self.assertEqual(before, after)
        self.assertFalse((self.root / "--help").exists())

    def test_usage_errors_write_nothing(self):
        a, b = self.root / "a.bin", self.root / "b.bin"
        r = self.run_script(SCRIPT, str(a), str(b))
        self.assertEqual(r.returncode, 2)
        self.assertIn("one output path", r.stderr)
        self.assertFalse(a.exists() or b.exists())
        r = self.run_script(SCRIPT, "--foo")
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown argument --foo", r.stderr)
        self.assertFalse((self.root / "--foo").exists())

    def test_missing_vocab_clean_error(self):
        script = self.root / "strata_vocab.py"
        shutil.copy(SCRIPT, script)
        r = self.run_script(script, str(self.root / "out.bin"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("strata_vocab.py: can't read", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_bad_token_clean_error(self):
        script = self.root / "strata_vocab.py"
        shutil.copy(SCRIPT, script)
        (self.root / "draft_vocab.txt").write_text("12\nabc\n")
        r = self.run_script(script, str(self.root / "out.bin"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("bad token id", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_missing_output_folder_clean_error(self):
        out = self.root / "missing" / "out.bin"
        r = self.run_script(SCRIPT, str(out))
        self.assertEqual(r.returncode, 1)
        self.assertIn("can't write", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_output_hash_matches(self):
        out = self.root / "out.bin"
        r = self.run_script(SCRIPT, str(out))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("32768 token ids", r.stdout)
        self.assertEqual(hashlib.sha256(out.read_bytes()).hexdigest(), SHA)
```

- [x] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_strata_vocab -v`
Expected: FAIL. `--help` creates a file, extra args are ignored, and missing/bad inputs end in tracebacks.

- [x] **Step 3: Implement in `rtx-3060/strata_vocab.py`**

- Update the docstring to include a `Usage:` block (`strata_vocab.py [-h] [OUT.bin]`) and describe the default output.
- Parse `sys.argv[1:]` before opening any file: `-h`/`--help` prints the docstring and exits 0; any other `-` arg → usage error exit 2 `unknown argument <arg>`; more than one positional → exit 2 `give at most one output path`; keep 0/1 positional.
- Wrap the source read in `try/except OSError` → `sys.exit(f"strata_vocab.py: can't read {src}: {e}")`. Wrap `int(tok)` in `try/except ValueError` → `sys.exit(f"strata_vocab.py: draft_vocab.txt has a bad token id: {tok!r}")`. Keep skipping duplicates and ids outside `0 <= v < n_vocab`.
- Wrap the output write in `try/except OSError` → `sys.exit(f"strata_vocab.py: can't write {out}: {e}")`.

- [x] **Step 4: Run tests to verify they pass**

Run: `python -m unittest tests.test_strata_vocab -v`
Expected: PASS (all 6 tests).

- [x] **Step 5: Commit**

```bash
git add rtx-3060/strata_vocab.py tests/test_strata_vocab.py
git commit -m "Fix: make strata_vocab.py CLI safe and its errors clean" -m "- handle --help and reject unknown or extra arguments before writing
- report read, token and write failures with the script name, no traceback
- keep the output bytes unchanged"
```

---

### Task 7: build.sh jobs, dirty-clone guard and next hint

**Files:**
- Modify: `rtx-3060/build.sh`
- Create: `tests/test_build.py`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: `--jobs` must be a whole number ≥ 1 (`--jobs 0` and non-digits exit 1 with `build.sh: --jobs takes a whole number of at least 1`); a clone with local changes is accepted only when reverse-applying `msvc-fixes.patch` leaves `git status --porcelain --untracked-files=no` empty, otherwise exit 1 with `build.sh: <dir> has local changes, commit or stash them first`; the final `next` hint prints `./rtx-3060/download.sh` (no raw `hf download` line).

- [x] **Step 1: Write the failing test `tests/test_build.py`**

```python
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

BUILD = Path("rtx-3060/build.sh").resolve()
BASH = shutil.which("bash")


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.git_log = self.root / "git.log"
        self.status_count = self.root / "status.count"
        self.stub("cmake", "#!/bin/sh\nexit 0\n")
        self.stub("nvcc", '#!/bin/sh\necho "Cuda compilation tools, release 12.4, V12.4.131"\n')
        # Force the Windows/MSVC branch (USE_PATCH=1) on every test OS.
        self.stub("uname", '#!/bin/sh\necho "MINGW64_NT-10.0"\n')
        self.stub("git", """#!/bin/sh
echo "$*" >> "$GIT_LOG"
case " $* " in
  *" status "*)
    n=$(cat "$GIT_STATUS_COUNT" 2>/dev/null || echo 0)
    n=$((n + 1))
    echo "$n" > "$GIT_STATUS_COUNT"
    if [ "$n" = 1 ]; then echo " M ggml/src/ggml-cuda/mmvq.cu"; else echo " M other.txt"; fi ;;
  *" apply "*) exit 0 ;;
  *" fetch "*) echo "fetch called unexpectedly" >&2; exit 1 ;;
esac
exit 0
""")

    def stub(self, name, text):
        path = self.bin / name
        path.write_text(text)
        os.chmod(path, 0o755)

    def run_build(self, *args, env=None):
        e = dict(os.environ)
        e["PATH"] = str(self.bin) + os.pathsep + e["PATH"]
        e["GIT_LOG"] = str(self.git_log)
        e["GIT_STATUS_COUNT"] = str(self.status_count)
        e.update(env or {})
        return subprocess.run([BASH, str(BUILD), *args], capture_output=True,
                              text=True, timeout=30, env=e)

    def test_jobs_zero_and_non_numeric_rejected(self):
        clone = self.root / "clone"
        for value in ("0", "abc"):
            r = self.run_build("--jobs", value, "--dir", str(clone))
            self.assertEqual(r.returncode, 1)
            self.assertIn("--jobs takes a whole number of at least 1", r.stderr)
            self.assertFalse(clone.exists())
        self.assertFalse(self.git_log.exists())  # rejected before any git call

    def test_dirty_clone_rejected_before_fetch(self):
        clone = self.root / "clone"
        clone.mkdir()
        (clone / ".git").mkdir()
        r = self.run_build("--jobs", "1", "--dir", str(clone))
        self.assertEqual(r.returncode, 1)
        self.assertIn("has local changes", r.stderr)
        self.assertNotIn("fetch called unexpectedly", r.stderr)
        self.assertEqual(self.status_count.read_text().strip(), "2")
        log = self.git_log.read_text()
        self.assertIn("apply -R", log)
        self.assertNotIn(" fetch ", log)

    def test_help_clean(self):
        r = subprocess.run([BASH, str(BUILD), "--help"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("set -u", r.stdout)
        self.assertIn("--jobs N", r.stdout)

    def test_next_hint_uses_download_script(self):
        text = BUILD.read_text(encoding="utf-8")
        self.assertIn("./rtx-3060/download.sh", text)
        self.assertNotIn("hf download", text)
```

- [x] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_build -v`
Expected: FAIL. `--jobs 0` continues past the guard, and the hint still has `hf download`.

- [x] **Step 3: Implement in `rtx-3060/build.sh`**

- Replace the jobs digit check with: reject anything non-digit or `0` using the message `--jobs takes a whole number of at least 1`.
- In the existing-clone block: if `git status --porcelain --untracked-files=no` is non-empty, reverse-apply the MSVC patch only when `USE_PATCH=1` and `git apply -R --check "$PATCH"` succeeds; after reverse-applying, re-check that status is empty, else `die "$DIR has local changes, commit or stash them first"`. If the patch cannot be reversed, die with the same message.
- Change the final hint lines to print `next    ./rtx-3060/download.sh` and `        ./rtx-3060/serve.sh`.

- [x] **Step 4: Run tests to verify they pass**

Run: `python -m unittest tests.test_build -v && bash -n rtx-3060/build.sh`
Expected: PASS (all 4 tests) and no syntax errors.

- [x] **Step 5: Commit**

```bash
git add rtx-3060/build.sh tests/test_build.py
git commit -m "Fix: harden build.sh options and dirty-clone guard" -m "- reject --jobs 0 and non-numeric values
- check for other local changes after undoing the MSVC patch
- point the next hint at ./rtx-3060/download.sh"
```

---

### Task 8: download.sh disk, share and .part handling

**Files:**
- Modify: `rtx-3060/download.sh`
- Create: `tests/test_download.py`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: `size()` tries GNU `stat -Lc %s`, then BSD `stat -Lf %z`, then `wc -c`, returning 0 for a missing file; `sha256` accepts `sha256sum` or `shasum -a 256`; a missing `sha256sum` message names both; table sharing only succeeds with a hardlink (`ln -L` plus `[ "$TABLE" -ef "$OTHER" ]`) and never creates a symlink; a `.part` file larger than its expected size exits 1 with `... is <n> bytes and should be <size>: delete it and run this again` before any curl; `df` output that is not a number exits 1 with `can't read the free space at <OUT> (df failed)`.

- [x] **Step 1: Write the failing test `tests/test_download.py`**

Use a small copy of the script so tests need only 16-byte files:

```python
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SRC = Path("rtx-3060/download.sh").resolve()
BASH = shutil.which("bash")
MODEL_REL = Path("qwen4/UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf")
TABLE_REL = Path("qwen4/UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf")
OTHER_REL = Path("qwen4-uncensored/Qwen4-35B-A3B-Uncensored-Heretic-v3-UD-IQ4_XS-00002-of-00002.gguf")
```

`setUp` creates a temp root `self.root` and writes the small copy at `self.script = self.root / "rtx-3060" / "download.sh"` from `SRC` with `MODEL_SIZE=16` and `TABLE_SIZE=16` (regex replace `MODEL_SIZE=\d+` and `TABLE_SIZE=\d+`), so the script's `DIR` is `self.root`. It also creates a stub `bin/` containing:

- `curl`: logs its arguments to `$CURL_LOG`, finds the `-o` argument, writes 16 bytes `0123456789abcdef` to it, exits 0.
- `df`: if `$DF_BAD=1`, prints `garbage`; else prints two lines `Filesystem 1024-blocks Used Available Capacity Mounted on` / `fake 999999999 0 500000000 1% /`.
- `ln`: if `LN_FAIL=1`, appends `$*` to `$LN_LOG` and exits 1; otherwise it runs the real `ln` (resolve `shutil.which("ln")` before building the stub `PATH` and `exec` it).

The class defines `run_small(*args, env=None)` that runs `[BASH, str(self.script), *args]` with `PATH=<stub bin>:<PATH>`, `CURL_LOG=<root>/curl.log`, `LN_LOG=<root>/ln.log`, and extra env from `env`. Most tests pass `--no-check` in `args`; the SHA test passes no check flag so the real `sha256sum`/`shasum` path runs. Write these as methods of `class DownloadTest(unittest.TestCase)` built on that harness (indent each `def` one level inside the class):

```python
def test_help_clean(self):
    r = subprocess.run([BASH, str(SRC), "--help"], capture_output=True, text=True)
    self.assertEqual(r.returncode, 0)
    self.assertNotIn("set -u", r.stdout)

def test_oversized_part_rejected(self):
    part = self.root / (str(MODEL_REL) + ".part")
    part.parent.mkdir(parents=True)
    part.write_bytes(b"x" * 20)
    r = self.run_small("--no-check")
    self.assertEqual(r.returncode, 1)
    self.assertIn("delete it and run this again", r.stderr)
    self.assertFalse((self.root / "curl.log").exists())

def test_bad_df_rejected(self):
    r = self.run_small("--no-check", env={"DF_BAD": "1"})
    self.assertEqual(r.returncode, 1)
    self.assertIn("can't read the free space", r.stderr)

def test_small_download_succeeds(self):
    r = self.run_small("--no-check")
    self.assertEqual(r.returncode, 0, r.stderr)
    self.assertIn("ready", r.stdout)
    self.assertEqual((self.root / MODEL_REL).stat().st_size, 16)
    self.assertEqual((self.root / TABLE_REL).stat().st_size, 16)
    self.assertEqual(len((self.root / "curl.log").read_text().splitlines()), 2)

def test_bad_sha_removes_part_and_fails(self):
    r = self.run_small()
    self.assertEqual(r.returncode, 1)
    self.assertIn("came down damaged", r.stderr)
    self.assertFalse((self.root / (str(MODEL_REL) + ".part")).exists())
    self.assertFalse((self.root / MODEL_REL).exists())

def test_shared_table_is_hardlink(self):
    other = self.root / OTHER_REL
    other.parent.mkdir(parents=True)
    other.write_bytes(b"y" * 16)
    r = self.run_small("--no-check")
    self.assertEqual(r.returncode, 0, r.stderr)
    self.assertIn("table   shared with", r.stdout)
    self.assertTrue(os.path.samefile(self.root / TABLE_REL, other))
    self.assertEqual(len((self.root / "curl.log").read_text().splitlines()), 1)

def test_hardlink_failure_never_symlinks(self):
    other = self.root / OTHER_REL
    other.parent.mkdir(parents=True)
    other.write_bytes(b"y" * 16)
    r = self.run_small("--no-check", env={"LN_FAIL": "1"})
    self.assertEqual(r.returncode, 0, r.stderr)
    table = self.root / TABLE_REL
    self.assertFalse(table.is_symlink())
    self.assertEqual(len((self.root / "curl.log").read_text().splitlines()), 2)
    tokens = [tok for line in (self.root / "ln.log").read_text().splitlines() for tok in line.split()]
    self.assertNotIn("-s", tokens)
```

The hardlink-failure test passes `LN_FAIL=1`; the `ln` stub logs each invocation's argument line to `$LN_LOG` before failing.

- [x] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_download -v`
Expected: FAIL. The oversized part is not rejected, bad `df` triggers arithmetic errors, hardlink failure falls back to `ln -s` (so `-s` appears in `ln.log`).

- [x] **Step 3: Implement in `rtx-3060/download.sh`**

- `size()`: try GNU `stat -Lc %s "$1" 2>/dev/null`; if unsupported, try BSD `stat -Lf %z "$1" 2>/dev/null`; else `wc -c < "$1" 2>/dev/null | tr -d ' '`; return 0 when the file is missing. Detect support once near the top to avoid repeated failures.
- SHA check: accept `sha256sum` or `shasum -a 256`; update the missing-tool error to `needs sha256sum or shasum (or skip the check with --no-check)`; use a `sha()` helper in the check loop.
- `df`: `avail=$(df -Pk "$OUT" | awk 'NR == 2 {print $4}')`; `case $avail in ''|*[!0-9]*) die "can't read the free space at $OUT (df failed)" ;; esac`; then `FREE=$((avail * 1024))`.
- Table sharing: replace the `ln -L ... || ln -s ...` line with:
  `if ln -L "$OTHER" "$TABLE" 2>/dev/null && [ "$TABLE" -ef "$OTHER" ]; then say "table   shared with $OTHER, nothing to download"; rm -f "$TABLE.part"; else rm -f "$TABLE" 2>/dev/null; fi`
  so a failed hardlink leaves `$TABLE` absent and the normal download path runs.
- In `get()`, before the retry loop: if `$2.part` exists and `$(size "$2.part")` is greater than `$3`, `die "$2.part is $(size "$2.part") bytes and should be $3: delete it and run this again"`.

- [x] **Step 4: Run tests to verify they pass**

Run: `python -m unittest tests.test_download -v && bash -n rtx-3060/download.sh`
Expected: PASS (all 7 tests) and no syntax errors.

- [x] **Step 5: Commit**

```bash
git add rtx-3060/download.sh tests/test_download.py
git commit -m "Fix: harden download.sh disk, share and resume handling" -m "- reject oversized .part files before retrying curl
- fail clearly when df gives no free-space number
- share the n-gram table with a hardlink only, never a symlink copy
- fall back to BSD stat and shasum for non-GNU shells"
```

---

### Task 9: trim draft_vocab.txt and fix its description

**Files:**
- Modify: `rtx-3060/draft_vocab.txt`, `rtx-3060/env.sh`, `rtx-3060/README.md`
- Create: `tests/test_vocab.py`

**Interfaces:**
- Consumes: `rtx-3060/strata_vocab.py` from Task 6.
- Produces: `rtx-3060/draft_vocab.txt` has exactly 32,768 lines (one id per line, unique, `0 <= id < 248320`); `strata_vocab.py` output SHA-256 stays `9dbc21f91b07a11a20d0475bbfea98f2c9362d6ea1c51e6e85154f10eb200634`; `env.sh` and `rtx-3060/README.md` describe the list as the 32,768 token ids in `draft_vocab.txt` (the first 33 are control ids).

- [x] **Step 1: Write the failing test `tests/test_vocab.py`**

```python
import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SHA = "9dbc21f91b07a11a20d0475bbfea98f2c9362d6ea1c51e6e85154f10eb200634"


class VocabTest(unittest.TestCase):
    def test_vocab_has_exactly_32768_unique_ids(self):
        lines = Path("rtx-3060/draft_vocab.txt").read_text(encoding="ascii").splitlines()
        self.assertEqual(len(lines), 32768)
        self.assertEqual(lines[:3], ["248044", "248045", "248046"])
        self.assertEqual(lines[32], "248076")
        self.assertEqual(lines[-1], "22999")
        ids = [int(x) for x in lines]
        self.assertEqual(len(set(ids)), 32768)
        self.assertTrue(all(0 <= i < 248320 for i in ids))

    def test_strata_vocab_hash_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "v.bin"
            r = subprocess.run([sys.executable, "rtx-3060/strata_vocab.py", str(out)],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(hashlib.sha256(out.read_bytes()).hexdigest(), SHA)
```

- [x] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_vocab -v`
Expected: FAIL. `draft_vocab.txt` has 58,765 lines; the hash test may already pass.

- [x] **Step 3: Trim the file and update the wording**

- Truncate `rtx-3060/draft_vocab.txt` to its first 32,768 lines without changing the order or values (for example `head -n 32768 rtx-3060/draft_vocab.txt > rtx-3060/draft_vocab.txt.tmp && mv rtx-3060/draft_vocab.txt.tmp rtx-3060/draft_vocab.txt`; keep CRLF if the file uses it, so use `head -n 32768` on the raw bytes).
- `rtx-3060/env.sh:14`: replace "the 32,768 most frequent tokens" with "the 32,768 token ids in draft_vocab.txt (the first 33 are control ids, then the most frequent text tokens)".
- `rtx-3060/README.md:119` and `:143`: describe the list as "the 32,768 token ids in `draft_vocab.txt` (the first 33 are control ids)" instead of "32,768 most frequent tokens" / "32,768 tokens".

- [x] **Step 4: Run tests to verify they pass**

Run: `python -m unittest tests.test_vocab -v && grep -n "most frequent tokens" rtx-3060/README.md rtx-3060/env.sh; echo "grep exit: $?"`
Expected: PASS (2 tests); grep finds no match (exit 1) because both phrases were reworded.

- [x] **Step 5: Commit**

```bash
git add rtx-3060/draft_vocab.txt rtx-3060/env.sh rtx-3060/README.md tests/test_vocab.py
git commit -m "Fix: trim draft_vocab.txt to the 32,768 ids in use" -m "- drop the 25,997 unused ids from the end of the file
- keep the strata output byte-identical (same sha256)
- describe the list as 32,768 token ids with 33 control ids first"
```

---

### Task 10: docs requirements, Windows notes and typo

**Files:**
- Modify: `README.md`, `rtx-3060/README.md`

**Interfaces:**
- Consumes: behavior from Tasks 1-9 (accurate option names, Windows build path, requirements).
- Produces: no code interfaces; docs only.

- [x] **Step 1: Edit `rtx-3060/README.md`**

- Line 136: change `by the same margin, The run also skips` to `by the same margin. The run also skips`.
- In the `build.sh` bullet (around line 49), add: "It also needs CMake 3.18 or newer and a C++17 compiler (MSVC with the CUDA toolkit on Windows). On Windows Git Bash, `build.sh` applies `msvc-fixes.patch` and builds `llama.cpp-3060/build/bin/Release/llama-server.exe`; `serve.sh` finds it."
- In the log-shorthand bullet (around line 53), change the parenthetical to: "(the first two lines of the log: `source rtx-3060/env.sh short`, or `QWEN4_DRAFT_UB=<ubatch> source rtx-3060/env.sh deep` past 32K, and the full llama-server command)".

- [x] **Step 2: Edit `README.md`**

- Add a `## Requirements` section right before `## Run it` with a `> [!IMPORTANT]` block:
  - **GPU:** NVIDIA RTX 3060 12 GB (tested); the presets expect about 11.5 GiB free VRAM. A monitor on the card reduces free VRAM and `serve.sh` shrinks the MoE cache to match.
  - **RAM:** 32 GB system RAM or more; the server takes about 19 GB after the start and up to 28 GiB after long prompts, and `serve.sh` warns below 28,000 MiB available.
  - **Disk:** about 32 GB for the official model, 52.6 GB with the uncensored model too, plus space for the `llama.cpp-3060` build.
  - **Software:** CUDA toolkit 12.4 or newer, CMake 3.18 or newer, a C++17 compiler, git, curl, and Python 3 for `probe.py`, `depth.py`, `table.py` and `rtx-3060/strata_vocab.py`.
  - **OS:** Linux/CUDA, or Windows with Git Bash and MSVC. On Windows, `build.sh` applies `rtx-3060/msvc-fixes.patch` and builds `llama.cpp-3060/build/bin/Release/llama-server.exe`; `serve.sh` finds it.
- Add a sentence immediately before `<!-- speed-table:start -->`: "The row below is the published stock llama.cpp baseline (68.3 / 108.1 tok/s). The patched branch's 77.5 / 170.5 tok/s above is a separate measurement, not a row in this table."
- Remove the duplicate four-row preset table from root README (keep the table in `rtx-3060/README.md` as the single docs copy); replace it with: "The four presets (`32k` default, `256k`, `512k`, `1m`) and their window, KV cache, MTP n-max and MoE cache sizes are in [rtx-3060/README.md](rtx-3060/README.md#run-it)."

- [x] **Step 3: Verify the docs**

Run: `git diff --check && ! grep -n "margin, The" rtx-3060/README.md && grep -n "CMake 3.18" README.md rtx-3060/README.md && grep -n "msvc-fixes.patch" README.md rtx-3060/README.md && [ "$(grep -c '^| preset |' README.md)" = 0 ] && [ "$(grep -c '^| preset |' rtx-3060/README.md)" = 1 ] && python table.py --check`
Expected: `git diff --check` prints nothing; the typo grep finds nothing; both READMEs show CMake 3.18 and `msvc-fixes.patch`; only `rtx-3060/README.md` has the preset table; `table.py --check` prints `1 card, all good`.

- [x] **Step 4: Read the changed sections once**

Read the new Requirements section, the sentence before the speed table, and the edited bullets in `rtx-3060/README.md`. Check that all values match `rtx-3060/serve.sh` (`REF_FREE=11962`, warning at `MEM_AVAIL < 28000`) and the existing model sizes in `rtx-3060/README.md`.

- [x] **Step 5: Commit**

```bash
git add README.md rtx-3060/README.md
git commit -m "Docs: add requirements and Windows notes, fix README typo" -m "- list GPU, RAM, disk, software and OS requirements in README.md
- explain the stock table row against the patched headline
- keep one preset table in rtx-3060/README.md and link to it from root
- document Windows/MSVC build and the deep log source line
- fix the comma splice in rtx-3060/README.md"
```

---

## Visual and Performance Recommendations

These are follow-ups beyond the fixes above. None changes the measured numbers or adds runtime dependencies. Effort: S = under an hour, M = a few hours, L = a day or more.

### Visual

| # | Recommendation | Why | Where | Effort |
|---|---|---|---|---|
| V1 | Add an at-a-glance headline box at the top: "RTX 3060 12 GB: 68.3 → 108.1 tok/s (stock + MTP), 77.5 → 170.5 tok/s (patched + MTP), 1M-token window at 36.7 tok/s". | A visitor sees the result before the dense paragraphs. | `README.md` top | S |
| V2 | Add a VRAM/RAM diagram (Mermaid on GitHub, with an ASCII fallback): GPU 12 GB holds attention/KV, draft layer and MoE cache; system RAM holds the 17.4 GB of experts; missed experts cross PCIe into the cache. | Explains why the setup needs 32 GB RAM and why long context slows decode. | `README.md` "How it works" or `rtx-3060/README.md` | S |
| V3 | Add static shields only: `RTX 3060 12GB`, `CUDA 12.4+`, `Python 3`, `Apache-2.0`. Do not add a CI badge because there is no CI workflow. | Quick orientation without claiming tests that do not run. | `README.md` top | S |
| V4 | Keep the requirements alert from Task 10 and add a short `> [!NOTE]` in "Run it" about the monitor taking VRAM and `serve.sh` shrinking the MoE cache; link "What it costs". | Prevents "why is my cache smaller than the table" questions. | `README.md` "Run it" | S (done partly in Task 10) |
| V5 | Give the speed table a `Gain` column computed by `table.py` from `mtp / baseline` (for example `1.58x`), and label the row as stock llama.cpp. Task 10 adds a clarifying sentence; the column is the durable fix. | Makes the stock 108.1 vs patched 170.5 distinction visible in the table itself. | `table.py`, `cards/rtx-3060.md`, generated README block | M |
| V6 | Single-source the preset table: have `table.py` generate the preset block in both READMEs from one data list (or read the defaults straight from `serve.sh`), or keep it only in `rtx-3060/README.md` and link to it from the root. | The four-row preset table is duplicated today and can drift from `serve.sh`. | `table.py`, `README.md`, `rtx-3060/README.md` | M |
| V7 | Restructure `rtx-3060/README.md`: move "Run it" before "The numbers", add a short linked table of contents, and put the long measurement/Strata detail under `<details>` blocks or clear subsections. | The recipe is 146 dense lines; new users must scroll past history before the commands. | `rtx-3060/README.md` | M |
| V8 | Wrap long prose lines in both READMEs to roughly 100-120 characters. | Cleaner diffs and easier review; the rendered page does not change. | `README.md`, `rtx-3060/README.md` | S |
| V9 | Add `--json` to `probe.py` and `depth.py` that prints one JSON object per run (the same fields written to `depth.jsonl` plus the probe median). | Lets scripts, gists and future tables consume paired results without parsing text. | `probe.py`, `depth.py` | S |
| V10 | Add a tiny ASCII flow of the OOM step-down in `rtx-3060/README.md`: cache -512 MiB to 256, then window -16,384 to 16,384, then stop. | Makes the retry behavior predictable and matches Task 3. | `rtx-3060/README.md` "Run it" | S |

### Performance

| # | Recommendation | Why / expected effect | Where | Effort |
|---|---|---|---|---|
| P1 | Add a `--fast-prefill` flag to `serve.sh` that applies the measured trade-off `--cache 4200 -- -b 4096 -ub 4096` (30K prompt prefill 694 → 1,500 tok/s, 43 s → 20 s; decode there 148.3 → 124.4 tok/s). Document it for document Q&A; keep the current 32k default for chat. | Already measured in `rtx-3060/README.md`; removes the need to remember raw extra flags. | `rtx-3060/serve.sh`, `rtx-3060/README.md` | S |
| P2 | In `download.sh`, download the two pinned files with parallel HTTP range requests (4-8 connections) and merge on resume; keep the same pinned URLs, sizes and SHA-256 checks. | The model is 20.5 GB and the table 11.5 GB; parallel ranges usually shorten wall time on fast links. Measure on the user's line before claiming a factor. | `rtx-3060/download.sh` | L |
| P3 | In `download.sh`, skip re-hashing a whole file on repeat runs when a verified marker file (path, size, mtime, SHA-256) still matches; keep the full check when the marker is missing or stale. | Reruns after a failed model fetch currently re-hash 30 GB. Expected: near-instant skip when nothing changed; no change to first-download safety. | `rtx-3060/download.sh` | M |
| P4 | In `build.sh`, skip `git fetch` and checkout when the clone's `HEAD` already equals the wanted commit and the patch state already matches; optionally pass `ccache` as the CMake compiler launcher when available. | Saves network round trips and full rebuild time on repeat runs; no change to the pinned commit or flags. | `rtx-3060/build.sh` | M |
| P5 | In `depth.py`, add an opt-in token cache (`--token-cache FILE`) keyed by corpus path, git revision, server `build_info` and depth, so repeated depth sweeps against MTP-off and MTP-on servers do not re-tokenize the corpus over HTTP. | The tokenize step repeats for every server and every depth request; prefill still dominates, so measure the saved seconds before advertising a speedup. | `depth.py` | M |
| P6 | In `serve.sh`, replace the 1-second `/health` polling with a short exponential backoff (1, 1, 2, 3, 5 seconds, then 5-second repeats) inside the same 30-minute deadline. | Expected to trim startup poll noise and a few seconds of startup latency; measure on a cold start before claiming a gain. | `rtx-3060/serve.sh` | S |
| P7 | Keep `probe.py`, `table.py` and `strata_vocab.py` single-process and dependency-free; do not add HTTP keep-alive or async IO to `probe.py` (the 512-token request dominates; connection setup is noise). | Avoids complexity with no measurable gain; this is a deliberate non-change. | `probe.py` | — |
