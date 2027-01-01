# RTX 3060 Full Audit 10/10 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close every verified finding in the full-project audit across all tracked files, add cross-platform CI, and reach 10/10 on Spec, Design, Correctness, and Quality.

**Architecture:** Keep the existing single-repository tool layout and stdlib-only design. Factor duplicated Bash logic into one shared `rtx-3060/lib.sh`, harden each Python/Bash tool at its own boundary, add regression tests beside each change, then add a Linux + Windows CI workflow and a focused docs/terminal UX pass. No new runtime dependencies, no web app, and no changes to pinned model data, hashes, or measured results.

**Tech Stack:** Bash 4+ (Linux and Git Bash on Windows), Python 3.7+ stdlib (`unittest`, `dataclasses`), Markdown, GitHub Actions.

**Spec:** `docs/superpowers/specs/2027-01-01-rtx3060-full-audit.md`

## Global Constraints

- Work only in tracked project files plus the new files named in the spec; never touch `llama.cpp-3060/`, model folders, or ignored third-party files.
- Do not change pinned model URLs, file sizes, SHA-256 hashes, tested llama.cpp commit `8326b562193de2755c46e908ac4809fec089aa58`, `msvc-fixes.patch`, measured benchmark numbers, or `cards/rtx-3060.md` data.
- No new runtime or test dependencies; keep Python 3.7+ compatible and Python tests stdlib/`unittest` only.
- Keep scripts Bash 4+ compatible on Linux and Git Bash/WSL; avoid GNU-only flags in tests unless guarded.
- Every test must be hermetic and offline; keep the live probe test skipped unless a real server is present.
- Help goes to stdout and exits 0; usage errors go to stderr and exit 2 where the program already uses that contract.
- Never print raw tracebacks for bad files, bad JSON, or malformed HTTP responses.
- Commit one task at a time with `Fix:`, `Feat:`, `Refactor:`, `Test:`, or `Docs:` style; do not push.

## Review Focus

1. **Malformed or hostile files/configs:** invalid `card.conf`/`presets.conf`/card fields, non-ASCII digits, Unicode/UTF-8 errors, control bytes, and malformed SSE/JSON must fail with a clear one-line error and no traceback or invalid JSON. Owning tests: Tasks 1, 4, 7, 8, 9, 10, 11, 13.
2. **Windows vs POSIX behavior:** RAM fallback, Linux builds without the MSVC patch, paths with spaces, signal/process-tree cleanup, and test stubs using the wrong Python/paths must work on both. Owning tests: Tasks 1, 2, 3, 6, 9, 12, 15, 16.
3. **Interrupted or failing network/process operations:** hard-link races, partial chunk resume, signal cleanup, TERM-ignoring servers, failed cleanup in paired/serverctl, stale/concurrent locks, and health-then-exit races must not orphan processes or delete progress. Owning tests: Tasks 3, 5, 6, 11, 12, 14.
4. **Invalid numeric/timing payloads:** bool, string, `NaN`, `Inf`, negative, non-integer, and `accepted > drafted` values must be rejected before arithmetic/output; identity mismatch must not stop an unrelated PID. Owning tests: Tasks 10, 11, 14.
5. **CLI contracts and generated-doc/prose drift:** `--help`, unknown arguments, option-looking/misplaced options, blank paths, stale preset prose in README/CONTRIBUTING, and exact README JSON keys must match code. Owning tests: Tasks 4, 7, 13, 14, 15, 18.

## Visual and Performance Recommendations

These are part of the plan, not extra features bolted on. No first-party web UI exists, so the visual target is terminal and documentation presentation.

| Priority | Area | Recommendation | Task |
|---|---|---|---|
| P0 | Terminal UX | Aligned `serve.sh --help` columns plus a preset choice/decision table and compact ASCII OOM step-down flow in both READMEs | 18 |
| P0 | Docs visual | Wrap long prose lines, correct stale JSON/field lists and doctor sizing; archive stale historical docs | 18 |
| P0 | Performance | Download completion poll 0.2 s (progress cadence unchanged); incremental log offsets instead of full-log rereads in serverctl/smoke; `compgen -e` env clearing | 3, 5, 14, 15 |
| P1 | Performance | Health polling backoff in serve (0.2 s checks for the first 5 s, then 1 s) and shared shell helpers to reduce forks | 1, 6 |
| P1 | Test speed | Shared hermetic test helpers, explicit repo preset data, cross-platform stubs; avoids slow duplicated setup | 16, 17 |
| Later | Visual/dashboard | Optional `serverctl.py status --json`/`logs --json`; `table.py --html PATH` static benchmark dashboard; TTY color with `NO_COLOR`; download TTY progress bar | Follow-up (out of scope) |
| Later | Performance | Optional `depth.py` token cache, HTTP keep-alive probes, split/parallel test runner | Follow-up (out of scope) |

## Scope Trims Applied Before Implementation

This review cut work that was not needed to close a verified finding:

- `serverctl.py status --json` / `logs --json`: deferred to the Later list. Keep human output and close SC1-SC7 only.
- `QWEN4_STOP_WAIT_SECS`: removed. `serve.sh` uses a fixed 5-second TERM wait (50 polls of 0.1 s), so there is no new env knob to document or test.
- `MIN_FREE_DISK_BOTH_GB`: removed. `card.conf` gets one key, `MIN_FREE_DISK_GB=40`; about 60 GB for both models stays README guidance.
- Shared test helper `clean_env`: removed because no task uses it. Keep `BASH`, `free_port`, `write_stub`, `copy_rtx_tree`, and `VOCAB_SHA256`.
- `build.sh --jobs` cap: removed the arbitrary `<= 1024` limit. Keep canonical `[1-9][0-9]*` validation.

All verified findings still have a task and test: SH1, B1-B4, L1-L4, D1-D5, S1-S9, P1-P2, V1, PT1, PR1-PR2, DP1-DP4, PA1-PA3, T1-T5, SC1-SC7, SM1-SM2, TF1-TF4, DOC1-DOC3, and HELP1.

---

### Task 1: Shared shell helpers, card config, and initial test helpers

**Files:**
- Create: `rtx-3060/lib.sh`
- Create: `tests/test_lib.py`
- Modify: `rtx-3060/card.conf` (add disk floor key)
- Modify: `rtx-3060/moe-cache.sh` (validate numeric inputs)
- Modify: `tests/helpers.py` (add reusable helper contract)

**Interfaces:**
- Consumes: nothing.
- Produces in `rtx-3060/lib.sh` (source with `. "$HERE/lib.sh"`):
  - `num N -> string` comma-grouped decimal.
  - `version_ge VER MIN -> exit 0/1` numeric dotted-version compare.
  - `ram_available_mib [MEMFILE] -> string` integer MiB or empty; `MEMFILE` defaults to `${QWEN4_MEMINFO:-/proc/meminfo}`; reads `MemAvailable`, else PowerShell `(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory`, else `wmic.exe OS get FreePhysicalMemory /Value`.
  - `load_card_conf FILE -> exit 0/1`; sources file and validates required integer keys `REF_FREE_MIB`, `MIN_FREE_VRAM_MIB`, `WARN_FREE_VRAM_MIB`, `MIN_RAM_AVAIL_MIB`, `MIN_FREE_DISK_GB` as plain ASCII decimal (`0` or `[1-9][0-9]*`); prints `rtx-3060/card.conf: KEY must be a whole number` on error.
  - `json_escape TEXT -> string` escaped JSON string contents for quotes, backslash, `\b`, `\f`, `\n`, `\r`, `\t`, and other bytes `0x00-0x1f` as `\u00xx`.
- `rtx-3060/card.conf` adds `MIN_FREE_DISK_GB=40`.
- `rtx-3060/moe-cache.sh`: `moe_cache_shrinks FREE_MIB` and `moe_cache_size BASE_MIB FREE_MIB` reject empty or non-ASCII-integer arguments with `moe-cache.sh: ... must be a whole number` and return 1.
- `tests/helpers.py` adds the shared contract used by later tasks: `BASH`, `VOCAB_SHA256` (moved from `tests/test_vocab.py` without changing its value), `free_port() -> int`, `write_stub(directory, name, text) -> Path`, `copy_rtx_tree(dst, source=None) -> Path` (copies the `rtx-3060/` files into `dst/rtx-3060/` and returns `dst`; `source` defaults to the repo root), and makes `SHARED_PRESETS`/`CARD_LIMITS` read explicit repo paths instead of env-sensitive calls.

- [ ] **Step 1: Write failing helper tests**

Create `tests/test_lib.py` with these imports and fixture (`ROOT = Path(__file__).resolve().parent.parent`, `BASH = shutil.which("bash") or "bash"`):

```python
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import helpers

ROOT = Path(__file__).resolve().parent.parent
BASH = shutil.which("bash") or "bash"

class LibTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()

    def write_stub(self, directory, name, text):
        return helpers.write_stub(directory, name, text)

    def run(self, code, *args, env=None):
        script = self.tmp / "run.sh"
        lib = ROOT / "rtx-3060" / "lib.sh"
        script.write_text('. "' + lib.as_posix() + '"\n' + code + '\n', encoding="utf-8")
        full = {"PATH": os.environ.get("PATH", ""), "LC_ALL": "C.UTF-8"}
        full.update(env or {})
        return subprocess.run([BASH, str(script), *map(str, args)], capture_output=True,
                              text=True, env=full)

def test_version_ge_boundaries(self):
    self.assertEqual(self.run("version_ge 3.18 3.18 && echo yes").stdout.strip(), "yes")
    self.assertEqual(self.run("version_ge 3.17.9 3.18 || echo no").stdout.strip(), "no")
    self.assertEqual(self.run("version_ge 3.24.0 3.18 && echo yes").stdout.strip(), "yes")

def test_load_card_conf_rejects_bad_values(self):
    bad = self.tmp / "card.conf"
    bad.write_text("REF_FREE_MIB=06000\nMIN_FREE_VRAM_MIB=0\n", encoding="utf-8")
    r = self.run('load_card_conf "$1"', bad)
    self.assertNotEqual(r.returncode, 0)
    self.assertIn("card.conf", r.stderr)
    self.assertIn("REF_FREE_MIB", r.stderr)

def test_ram_available_prefers_memavailable_and_falls_back(self):
    mem = self.tmp / "meminfo"
    mem.write_text("MemTotal: 1000 kB\nMemAvailable: 2048 kB\n", encoding="utf-8")
    self.assertEqual(self.run('ram_available_mib "$1"', mem).stdout.strip(), "2")
    empty = self.tmp / "no-avail"
    empty.write_text("MemTotal: 1000 kB\n", encoding="utf-8")
    self.write_stub(self.bin, "powershell.exe", "#!/bin/sh\necho 3145728\n")
    env = {"PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}"}
    self.assertEqual(self.run('ram_available_mib "$1"', empty, env=env).stdout.strip(), "3072")

def test_json_escape_controls_quotes_and_backslash(self):
    r = self.run('json_escape "$1"', 'a"b\\c\n\t\x01')
    self.assertEqual(r.stdout, 'a\\"b\\\\c\\n\\t\\u0001')

def test_moe_cache_rejects_bad_numbers(self):
    r = self.run('REF_FREE_MIB=6000; . "$1/moe-cache.sh"; moe_cache_size x 100', ROOT / "rtx-3060")
    self.assertNotEqual(r.returncode, 0)
    self.assertIn("whole number", r.stderr)

def test_shared_test_helpers_are_hermetic(self):
    with mock.patch.dict(os.environ, {"QWEN4_PRESETS_FILE": "/missing"}):
        self.assertIn("REF_FREE_MIB", helpers.CARD_LIMITS)
    tree = helpers.copy_rtx_tree(self.tmp / "tree")
    self.assertTrue((tree / "rtx-3060" / "lib.sh").is_file())
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_lib -v`
Expected: FAIL because `rtx-3060/lib.sh` and the helper contract do not exist.

- [ ] **Step 3: Implement `rtx-3060/lib.sh`, update `card.conf`/`moe-cache.sh`, and add the helper contract in `tests/helpers.py`**

Use pure Bash/awk (`awk` only for `num` and version split; no Python dependency). Validate all lines of `card.conf` with `grep -Ev '^[[:space:]]*(#|$)'` before sourcing so shell injection/typos are rejected. `ram_available_mib` uses `awk` on `MEMFILE`, then `command -v powershell.exe` / `wmic.exe` and validates the captured integer. `json_escape` loops over characters/bytes with `LC_ALL=C` and emits control escapes with `printf '\\u%04x'`. Add `MIN_FREE_DISK_GB=40` to `rtx-3060/card.conf`. Add integer guards to both functions in `moe-cache.sh`. Add the helper contract to `tests/helpers.py` (leave existing test modules working; Task 16 migrates them).

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_lib -v`
Expected: PASS. Also run `python3 -m unittest tests.test_doctor -v` and `python3 table.py --check` to confirm extra card keys do not break existing consumers.

- [ ] **Step 5: Commit**

```bash
git add rtx-3060/lib.sh rtx-3060/card.conf rtx-3060/moe-cache.sh tests/helpers.py tests/test_lib.py
git commit -m "Refactor: add shared shell helpers and validated card limits"
```

---

### Task 2: Harden `build.sh`

**Files:**
- Modify: `rtx-3060/build.sh`
- Modify: `tests/test_build.py`

**Interfaces:**
- Consumes: `version_ge` from Task 1.
- Produces: CMake floor 3.18, native floor 3.24, strict option validation, tested-commit patch failure, clone cleanup, log path output. `build.sh` sources `rtx-3060/lib.sh` via `HERE`.

- [ ] **Step 1: Write failing tests in `tests/test_build.py`**

Extend the existing build test tree so it copies `helpers.copy_rtx_tree` (or at least `rtx-3060/lib.sh`) next to `build.sh`; keep the existing `self.stub()` writer. Add tests (overwrite the cmake stub with `self.stub("cmake", ...)`; in the git stub make `*" apply "*` exit `${GIT_APPLY_RC:-0}`, make its clone branch `mkdir -p "$CLONE/.git"` and exit 1 when `GIT_CLONE_RC=1` (take `CLONE` as the last argument), and change the uname stub to `echo "${UNAME_OUT:-MINGW64_NT-10.0}"`):

```python
def test_cmake_versions_and_native_floor(self):
    self.stub("cmake", "#!/bin/sh\necho 'cmake version 3.17.5'\n")
    r = self.run_build()
    self.assertNotEqual(r.returncode, 0)
    self.assertIn("need 3.18", r.stderr)
    self.stub("cmake", "#!/bin/sh\necho 'cmake version 3.23.0'\n")
    self.stub("nvidia-smi", "#!/bin/sh\nexit 0\n")
    r = self.run_build("--arch", "native")
    self.assertNotEqual(r.returncode, 0)
    self.assertIn("need 3.24", r.stderr)

def test_patch_failure_on_tested_commit_fails(self):
    self.make_clone()
    env = {"GIT_APPLY_RC": "1", "GIT_FIRST_STATUS": "", "GIT_SECOND_STATUS": ""}
    r = self.run_build("--dir", str(self.root / "clone"), env=env)
    self.assertNotEqual(r.returncode, 0)
    self.assertIn("doesn't apply to the tested commit", r.stderr)

def test_linux_build_does_not_apply_msvc_patch(self):
    self.make_clone()
    env = {"UNAME_OUT": "Linux", "GIT_FIRST_STATUS": "", "GIT_SECOND_STATUS": ""}
    r = self.run_build("--dir", str(self.root / "clone"), env=env)
    self.assertEqual(r.returncode, 0, r.stderr)
    self.assertNotIn(" apply ", self.git_log.read_text())

def test_build_rejects_bad_values_and_prints_log_before_build(self):
    self.assertEqual(self.run_build("--jobs", "08").returncode, 1)
    self.assertEqual(self.run_build("--arch", "native;bad").returncode, 1)
    self.assertEqual(self.run_build("--dir", "--jobs").returncode, 1)
    r = self.run_build("--dir", str(self.make_clone()))
    self.assertEqual(r.returncode, 0, r.stderr)
    self.assertIn("log", r.stdout.lower())

def test_fresh_clone_failure_removes_partial_dir(self):
    clone = self.root / "fresh"
    r = self.run_build("--jobs", "1", "--dir", str(clone),
                       env={"GIT_CLONE_RC": "1", "GIT_FIRST_STATUS": "", "GIT_SECOND_STATUS": ""})
    self.assertEqual(r.returncode, 1)
    self.assertIn("git clone failed", r.stderr)
    self.assertFalse(clone.exists())

def test_fresh_clone_does_not_redundant_fetch(self):
    clone = self.root / "fresh"
    r = self.run_build("--jobs", "1", "--dir", str(clone),
                       env={"GIT_FIRST_STATUS": "", "GIT_SECOND_STATUS": ""})
    self.assertEqual(r.returncode, 0, r.stderr)
    log = self.git_log.read_text(encoding="utf-8")
    self.assertIn(" clone ", log)
    self.assertNotIn(" fetch ", log)
```

Keep existing `test_no_ccache_launchers_when_ccache_missing` and the repo's exit-code contract: `die` exits 1, not 2.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_build -v`
Expected: FAIL in the new tests (old CMake/native/patch/option checks not implemented).

- [ ] **Step 3: Implement in `rtx-3060/build.sh`**

- Source `lib.sh`; read `cmake --version` first line and require `version_ge "$CMAKE_VER" 3.18`; when `ARCH=native`, require `version_ge "$CMAKE_VER" 3.24`.
- Validate option values with a helper that rejects missing, empty, or option-looking values (`--jobs 08`, `--arch native;bad`); keep `--ref` and `--dir` paths sensible. `--jobs` must be `[1-9][0-9]*`.
- In the MSVC patch branch: if `git apply --check` and `git apply --reverse --check` both fail and the checkout is the tested commit, exit nonzero with `"$PATCH doesn't apply to the tested commit $COMMIT in $DIR; fix the patch or pass --ref"`. Other refs keep the notice-and-build-unpatched behavior.
- Clone into a temporary sibling or remove a freshly created partial directory on failure, keeping `git clone failed` on stderr; skip the redundant fetch after a successful clone.
- Print the log path before compiling.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_build -v`
Expected: PASS, including existing `test_build.py` tests.

- [ ] **Step 5: Commit**

```bash
git add rtx-3060/build.sh tests/test_build.py
git commit -m "Fix: validate CMake, options, and patch state in build.sh"
```

---

### Task 3: Make `download.sh` resume-safe and race-safe

**Files:**
- Modify: `rtx-3060/download.sh`
- Modify: `tests/test_download.py`

**Interfaces:**
- Consumes: existing pinned sizes/URLs and test stubs.
- Produces: atomic hard-link/copy publication, parallel worker exit codes (`1` transient exhausted, `2` ignored/oversized range), chunk retention on transient failure, signal cleanup trap, temp+rename marker, 0.2 s completion polling. The CLI and pinned constants stay unchanged.

- [ ] **Step 1: Write failing tests in `tests/test_download.py`**

Add `import time` to `tests/test_download.py`. Replace the existing `test_range_failure_falls_back_to_single_stream` with `test_parallel_transient_failure_keeps_chunks_and_asks_to_resume`; transient range failure no longer falls back. Keep `test_small_download_succeeds` expecting no markers with `--no-check`. Extend the curl stub, inside its `--range` branch after the `-w` and `-o` branches, to handle `CURL_WAIT=1`: append `$$` to `$CURL_PIDS`, touch `$CURL_READY`, then `exec python3 -c 'import time; time.sleep(60)'`. Add tests using the existing `self.run_small` and `self.stub` helpers:

```python
def test_hardlink_race_does_not_delete_concurrent_destination(self):
    other = self.root / OTHER_REL
    other.parent.mkdir(parents=True)
    other.write_bytes(b"y" * 16)
    table = (self.root / TABLE_REL).as_posix()
    self.stub("ln", f"""#!/bin/sh
printf 'RRRRRRRRRRRRRRRR' > "{table}"
exit 1
""")
    r = self.run_small("--no-check")
    self.assertEqual(r.returncode, 0, r.stderr)
    self.assertEqual((self.root / TABLE_REL).read_bytes(), b"R" * 16)

def test_parallel_transient_failure_keeps_chunks_and_asks_to_resume(self):
    r = self.run_small("--no-check", env={"RANGE_FAIL": "1"})
    self.assertEqual(r.returncode, 1, r.stderr)
    self.assertIn("download.sh: range download stopped; run again to resume", r.stderr)
    self.assertTrue(list((self.root / "qwen4").rglob("*.part.*")))

def test_parallel_ignored_range_falls_back_to_single_stream(self):
    r = self.run_small("--no-check", env={"RANGE_IGNORED_AFTER_PROBE": "1"})
    self.assertEqual(r.returncode, 0, r.stderr)
    self.assertIn("falling back", r.stdout)
    self.assertEqual((self.root / MODEL_REL).read_bytes(), PATTERN)
    self.assertEqual((self.root / TABLE_REL).read_bytes(), PATTERN)
    self.assertFalse(list((self.root / "qwen4").rglob("*.part.*")))

def test_uncensored_download_path_and_verified_marker(self):
    self.set_valid_sha()
    r = self.run_small("--uncensored")
    self.assertEqual(r.returncode, 0, r.stderr)
    self.assertEqual((self.root / OTHER_REL).read_bytes(), PATTERN)
    markers = list((self.root / "qwen4-uncensored").glob("*.gguf.verified"))
    self.assertEqual(len(markers), 2)

def test_paths_with_spaces(self):
    out = self.root / "dir with spaces"
    self.set_valid_sha()
    r = self.run_small("--dir", out.as_posix())
    self.assertEqual(r.returncode, 0, r.stderr)
    self.assertEqual((out / MODEL_REL).read_bytes(), PATTERN)
    self.assertEqual((out / TABLE_REL).read_bytes(), PATTERN)
    marker = out / (str(MODEL_REL) + ".verified")
    fields = marker.read_text(encoding="utf-8").rstrip("\n").split("\t")
    self.assertEqual(fields[3], (out / MODEL_REL).as_posix())

@unittest.skipIf(os.name == "nt", "POSIX signal cleanup")
def test_sigterm_stops_workers_and_keeps_chunks(self):
    ready, pid_log = self.root / "worker.ready", self.root / "curl.pids"
    env = dict(os.environ)
    env.update({
        "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
        "CURL_LOG": str(self.root / "curl.log"),
        "LN_LOG": str(self.root / "ln.log"),
        "CURL_WAIT": "1",
        "CURL_READY": str(ready),
        "CURL_PIDS": str(pid_log),
    })
    proc = subprocess.Popen([BASH, str(self.script), "--no-check"], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, env=env)
    pids = []
    try:
        deadline = time.time() + 10
        while time.time() < deadline and not (ready.exists() and pid_log.exists()
                                               and len(pid_log.read_text().split()) >= 4):
            if proc.poll() is not None:
                self.fail("download.sh exited early: " + proc.stderr.read())
            time.sleep(0.05)
        self.assertTrue(pid_log.exists() and len(pid_log.read_text().split()) >= 4,
                        "four range workers did not start")
        pids = [int(value) for value in pid_log.read_text().split()]
        proc.terminate()
        out, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 130, out + err)
        self.assertTrue(list((self.root / "qwen4").rglob("*.part.*")))
        for pid in pids:
            with self.assertRaises(OSError):
                os.kill(pid, 0)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for pid in pids:
            try:
                os.kill(pid, 9)
            except OSError:
                pass
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_download -v`
Expected: FAIL in new tests (race deletion, chunk deletion, missing signal handling/marker).

- [ ] **Step 3: Implement in `rtx-3060/download.sh`**

- Replace hard-link publication with a temp hard link (or copy) in the destination directory. After the temp file is ready, if the destination exists already, remove the temp file and keep the destination; otherwise `mv -f` the temp into place. Never `rm -f "$DEST"` before a successful link.
- `fetch_chunk` returns `2` when it sees an oversized response (server ignored range) and `1` after retry exhaustion; `parallel_get` returns `1` when ranges are unsupported/ignored (cleanup chunks, single-stream fallback) and `2` on transient worker failure (keep chunks). `get()` on return `2` prints `download.sh: range download stopped; run again to resume` and exits nonzero without falling back to single stream.
- Install a trap around parallel workers that kills/wait-children, keeps chunk files, and exits 130 on INT/TERM; restore/clear trap afterward.
- Write each per-file `.gguf.verified` marker (format `<sha>\t<size>\t<mtime>\t<path>`) via temp file + `mv` when `CHECK=1`; keep the existing marker fields and paths and the existing no-marker behavior with `--no-check`.
- Poll running workers every 0.2 s; keep progress output at `PROGRESS_INTERVAL` cadence using timestamps instead of sleeping the full interval. Preserve all pinned sizes/URLs/hashes.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_download -v`
Expected: PASS (updated existing range-failure test now expects the resume message).

- [ ] **Step 5: Commit**

```bash
git add rtx-3060/download.sh tests/test_download.py
git commit -m "Fix: keep download progress and avoid hardlink races"
```

---

### Task 4: Harden `doctor.sh`

**Files:**
- Modify: `rtx-3060/doctor.sh`
- Modify: `tests/test_doctor.py`

**Interfaces:**
- Consumes: `rtx-3060/lib.sh` functions and new `card.conf` keys from Task 1.
- Produces: clean config load failures, disk check from card floors, Python >= 3.7, option-looking `--preset` rejection, shared RAM/JSON/version helpers.

- [ ] **Step 1: Write failing tests in `tests/test_doctor.py`**

Add:

```python
def test_preset_rejects_option_looking_value(self):
    r = self.run_doctor("--preset", "--json")
    self.assertEqual(r.returncode, 2)
    self.assertIn("--preset needs a name", r.stderr)

def test_disk_uses_card_floors(self):
    df = ("#!/bin/sh\nprintf 'Filesystem 1024-blocks Used Available Capacity Mounted on\\n"
          "fake 999999999 0 39000000 1%% /\\n'\n")
    self.make_stubs({"df": df})
    low = self.run_doctor("--json")
    disk = next(c for c in json.loads(low.stdout)["checks"] if c["name"] == "disk")
    self.assertEqual(disk["status"], "fail")
    self.assertIn(f"{LIMITS['MIN_FREE_DISK_GB']} GB", disk["message"])
    high = df.replace("39000000", "41000000")
    self.make_stubs({"df": high})
    self.assertEqual(self.run_doctor("--json").returncode, 0)

def test_python_36_is_rejected_and_python_fallback_works(self):
    self.make_stubs({"python3": "#!/bin/sh\necho 'Python 3.6.8'\n",
                     "python": "#!/bin/sh\necho 'Python 3.11.9'\n"})
    r = self.run_doctor("--json")
    py = next(c for c in json.loads(r.stdout)["checks"] if c["name"] == "python")
    self.assertEqual(py["status"], "ok")
    self.assertIn("3.11.9", py["message"])

def test_bad_card_conf_fails_cleanly_without_json_traceback(self):
    tree = helpers.copy_rtx_tree(self.root / "bad-card")
    (tree / "rtx-3060" / "card.conf").write_text("REF_FREE_MIB=06000\n", encoding="utf-8")
    r = subprocess.run([BASH, str(tree / "rtx-3060" / "doctor.sh"), "--json"],
                       capture_output=True, text=True, timeout=30)
    self.assertEqual(r.returncode, 2)
    self.assertNotIn("Traceback", r.stderr)
    self.assertIn("card.conf", r.stderr)
```

Add the control-byte JSON integration test below to `DoctorTest`; keep the existing `test_json_escapes_quotes_and_backslashes` and `test_windows_ram_fallback_*` tests, which exercise the shared PowerShell fallback:

```python
def test_json_escaping_handles_control_bytes(self):
    self.make_stubs({"nvidia-smi": "#!/bin/sh\nprintf 'NVIDIA \"RTX\" \x013060, 12288, N/A\\n'\n"})
    r = self.run_doctor("--json")
    self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
    data = json.loads(r.stdout)
    gpu = next(c for c in data["checks"] if c["name"] == "gpu")
    self.assertEqual(gpu["status"], "fail")
    self.assertIn('NVIDIA "RTX"', gpu["message"])
    self.assertIn("\x01", gpu["message"])
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_doctor -v`
Expected: FAIL in new tests.

- [ ] **Step 3: Implement in `rtx-3060/doctor.sh`**

Source `lib.sh`; replace direct `source card.conf` with `load_card_conf "$HERE/card.conf" || exit 2`; replace local `num`, `ver_ge` logic, RAM detection, and JSON string escaping with shared functions. Use `MIN_FREE_DISK_GB` in the disk check and message; report Python <3.7 as fail with `Python 3.7 or newer not found`. Make `--preset` reject empty/option-looking next values before consuming. Ensure the preset message still includes fast-prefill sizing.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_doctor -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add rtx-3060/doctor.sh tests/test_doctor.py
git commit -m "Fix: validate doctor inputs and use shared shell helpers"
```

---

### Task 5: Fix `serve.sh` input, JSON, log, and preflight correctness

**Files:**
- Modify: `rtx-3060/serve.sh`
- Modify: `tests/test_serve.py`

**Interfaces:**
- Consumes: `json_escape` from Task 1.
- Produces: strict canonical integer validation for all serve options and `QWEN4_LOAD_REPORT_SECS` (`1..86400`), unique log names per attempt (`..._<date>_<pid>_<seq>.log`), OOM window floor 16,384, valid JSON for control bytes, snapshot warning on `latest.log` copy fallback, host-aware port probe, `compgen -e` env clearing.

- [ ] **Step 1: Write failing tests in `tests/test_serve.py`**

Add `rtx-3060/lib.sh` to `make_custom_serve` (copy it next to `serve.sh`). Add tests using the existing `run_serve`/`run_serve_script` helpers and `self.tmp / "logs"`:

```python
def test_leading_zero_and_invalid_options_are_rejected(self):
    for flag, value in (("--port", "08080"), ("--n-max", "04"), ("--cache", "01"),
                        ("--threads", "08"), ("--log-keep", "01")):
        with self.subTest(flag=flag, value=value):
            r = self.run_serve(flag, value)
            self.assertEqual(r.returncode, 1)
            self.assertIn("leading zero", r.stderr)
            self.assertIn(f"serve.sh: {flag}", r.stderr)
    r = self.run_serve("--dry-run", "--json", env={"QWEN4_LOAD_REPORT_SECS": "09"})
    self.assertEqual(r.returncode, 1)
    self.assertIn("QWEN4_LOAD_REPORT_SECS", r.stderr)

def test_same_second_retry_creates_distinct_logs(self):
    r = self.run_serve("--cache", "300", "--no-bs", "--model", self.model.as_posix(),
                       "--port", str(self.port), env={"STUB_MODE": "oom"})
    starts = (self.tmp / "starts.log").read_text().splitlines()
    logs = list((self.tmp / "logs").glob("serve3060_*.log"))
    self.assertEqual(len(logs), len(starts))

def test_custom_window_oom_clamps_to_16384(self):
    script = self.make_custom_serve("small 20000 f16 1 0 256 0 0 0\n")
    r = self.run_serve_script(script, "small", "--no-bs", "--model", self.model.as_posix(),
                              "--port", str(self.port), env={"STUB_MODE": "oom"})
    self.assertEqual(r.returncode, 1)
    self.assertIn("stepping the window down to 16,384", r.stdout)
    self.assertNotIn("3,616", r.stdout)

def test_latest_copy_fallback_warns(self):
    self.write_stub("ln", "#!/bin/sh\nexit 1\n")
    r = self.run_serve("--cache", "300", "--no-bs", "--model", self.model.as_posix(),
                       "--port", str(self.port), env={"STUB_MODE": "oom"})
    self.assertNotEqual(r.returncode, 0)
    self.assertIn("snapshot", r.stdout)
    self.assertTrue((self.tmp / "logs" / "latest.log").is_file())

def test_dry_run_json_escapes_control_bytes(self):
    self.write_stub("nvidia-smi", "#!/bin/sh\nprintf 'NVIDIA \"RTX\" \x013060, 12288, 12000\\n'\n")
    r = self.run_serve("--dry-run", "--json", "--model", self.model.as_posix(), "--port", str(self.port))
    self.assertEqual(r.returncode, 0, r.stderr)
    data = json.loads(r.stdout)
    self.assertEqual(data["gpu"], 'NVIDIA "RTX" \x013060')

@unittest.skipIf(os.name == "nt", "IPv6 /dev/tcp is not available in Git Bash")
def test_port_precheck_probes_bound_ipv6_host(self):
    try:
        sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        sock.bind(("::1", 0))
        sock.listen(1)
    except OSError:
        self.skipTest("IPv6 loopback is not available")
    try:
        port = sock.getsockname()[1]
        r = self.run_serve("--host", "::1", "--port", str(port),
                           "--model", self.model.as_posix(), env={"STUB_MODE": "boom"})
    finally:
        sock.close()
    self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
    self.assertIn(f"port {port} is already taken", r.stderr)
```

Keep existing tests for port validation range, ambient env, JSON keys, wall-clock warnings, and API key handling. Control-byte escaping is also covered directly by `tests/test_lib.py`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_serve -v`
Expected: FAIL in new tests.

- [ ] **Step 3: Implement in `rtx-3060/serve.sh`**

- Source `lib.sh` and use `json_escape` in `json_string`; remove local duplicated escape logic. Keep `die` exit code 1 to match existing `serve.sh` tests.
- Make `in_range NAME VALUE MIN MAX` reject non-digits, leading zeros except `0`, and out-of-range values with `NAME must not have a leading zero` or the existing range, preserving `serve.sh: $NAME ...` on stderr. Validate every option value before use. If `QWEN4_LOAD_REPORT_SECS` is unset/empty use 15; otherwise require `1..86400` via `in_range`.
- Add `LOG_SEQ=0` near `PID='' LOG=''`; in `try()` increment it and include `$$` and `$LOG_SEQ` in the log filename. Task 6 and Task 18 preserve this variable/name shape.
- Clamp window step-down: `CTX=$((CTX - 16384)); [ "$CTX" -lt 16384 ] && CTX=16384`.
- In `update_latest`, if copy fallback succeeds print a warning that `latest.log` is a snapshot; if copy fails keep the existing warning and return 1.
- Host-aware port probe: map `0.0.0.0` to `127.0.0.1`, `::` to `::1`, else use `$HOST`; probe with `(exec 3<>"/dev/tcp/$probe_host/$PORT") 2>/dev/null`; keep failure behavior.
- Replace `for v in $(env | grep -oE ...)` with `for v in $(compgen -e); do case $v in (GGML_CUDA_KOPT_*|...|LLAMA_KPOOL_*) unset "$v";; esac; done` (match original prefixes).

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_serve -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add rtx-3060/serve.sh tests/test_serve.py
git commit -m "Fix: validate serve inputs and escape JSON safely"
```

---

### Task 6: Fix `serve.sh` lifecycle, RAM fallback, and add success coverage

**Files:**
- Modify: `rtx-3060/serve.sh`
- Modify: `tests/test_serve.py`

**Interfaces:**
- Consumes: `lib.sh` helpers from Task 1.
- Produces: 5-second TERM wait then SIGKILL and reap for server and tail, shared RAM detection with Windows fallback, health poll backoff (0.2 s for first 5 s then 1 s), and success-path tests. No new environment variable.

- [ ] **Step 1: Write failing tests in `tests/test_serve.py`**

Add `import sys` to `tests/test_serve.py`. Add a CURL stub mode returning success for `/health` and `/v1/chat/completions` with `{"choices":[...]}` when `STUB_CURL=ok`; add `serve` and `ignore-term` modes in the llama-server stub. `serve` prints progress, waits with `exec "$STUB_PY" -c 'import time; time.sleep(1)'`, and exits 0. `ignore-term` prints `loading model test`, writes its PID to `$STUB_CHILD_PID`, ignores TERM, and executes `$STUB_PY -c 'import time; time.sleep(60)'`. Tests:

```python
def test_successful_start_health_and_shutdown(self):
    r = self.run_serve("--model", self.model.as_posix(), "--port", str(self.port),
                       env={"STUB_CURL": "ok", "STUB_MODE": "serve", "STUB_PY": sys.executable})
    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
    self.assertIn("serving ", r.stdout)
    self.assertIn("llama-server exited", r.stdout)

def test_low_ram_warning_uses_shared_meminfo_and_powershell(self):
    mem = self.tmp / "meminfo"
    mem.write_text("MemTotal: 1000 kB\nMemAvailable: 8388608 kB\n", encoding="utf-8")
    r = self.run_serve("--dry-run", "--json", "--model", self.model.as_posix(),
                       env={"QWEN4_MEMINFO": str(mem)})
    data = json.loads(r.stdout)
    self.assertTrue(any("8,192 MiB" in w for w in data["warnings"]))
    self.write_stub("powershell.exe", "#!/bin/sh\necho 3145728\n")
    empty = self.tmp / "meminfo-empty"
    empty.write_text("MemTotal: 1000 kB\n", encoding="utf-8")
    r = self.run_serve("--dry-run", "--json", "--model", self.model.as_posix(),
                       env={"QWEN4_MEMINFO": str(empty)})
    self.assertTrue(any("3,072 MiB" in w for w in json.loads(r.stdout)["warnings"]))

@unittest.skipIf(os.name == "nt", "POSIX signal cleanup")
def test_term_ignoring_server_is_killed_after_stop_wait(self):
    pid_file = self.tmp / "child.pid"
    env = dict(os.environ)
    env.update({
        "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
        "LLAMA_SERVER": (self.bin / "llama-server").as_posix(),
        "QWEN4_LOG_DIR": (self.tmp / "logs").as_posix(),
        "STUB_MODE": "ignore-term",
        "STUB_CHILD_PID": pid_file.as_posix(),
        "STUB_PY": sys.executable,
    })
    proc = subprocess.Popen(
        [BASH, SERVE.as_posix(), "--no-bs", "--model", self.model.as_posix(),
         "--port", str(self.port)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, cwd=str(ROOT))
    deadline = time.time() + 10
    while time.time() < deadline and not pid_file.exists():
        if proc.poll() is not None:
            self.fail("serve.sh exited early: " + proc.stderr.read())
        time.sleep(0.05)
    self.assertTrue(pid_file.exists(), "llama-server stub did not start")
    child = int(pid_file.read_text(encoding="utf-8").strip())
    try:
        proc.terminate()
        out, err = proc.communicate(timeout=15)
        self.assertEqual(proc.returncode, 130, out + err)
        with self.assertRaises(OSError):
            os.kill(child, 0)
    finally:
        if proc.poll() is None:
            proc.kill()
        try:
            os.kill(child, 9)
        except OSError:
            pass
```

Use `OSError` in the death check so both `ProcessLookupError` and Windows-style failures pass on POSIX; the test is skipped on Windows. The test's `sleep` stub makes the fixed 50 x 0.1 s poll loop instant.

Port precheck is covered in Task 5 by `test_port_precheck_probes_bound_ipv6_host`. Add these tests for model validation, `--uncensored`, `--no-mtp`, and `--model` precedence:

```python
def test_model_folder_and_shard_validation(self):
    quant = self.tmp / "quant"
    quant.mkdir()
    first = quant / "m-00001-of-00002.gguf"
    first.write_bytes(b"")
    r = self.run_serve("--dry-run", "--json", "--model", quant.as_posix(), "--port", str(self.port))
    self.assertEqual(r.returncode, 0, r.stderr)
    self.assertEqual(json.loads(r.stdout)["model"], first.as_posix())
    r = self.run_serve("--dry-run", "--model", first.as_posix(), "--port", str(self.port))
    self.assertEqual(r.returncode, 1)
    self.assertIn("shard 2 of 2 isn't next to the first", r.stderr)
    (quant / "m-00002-of-00002.gguf").write_bytes(b"")
    (quant / "other.gguf").write_bytes(b"")
    r = self.run_serve("--dry-run", "--model", quant.as_posix(), "--port", str(self.port))
    self.assertEqual(r.returncode, 1)
    self.assertIn("more than one model", r.stderr)

def test_uncensored_no_mtp_and_model_override(self):
    other = self.tmp / "other.gguf"
    other.write_bytes(b"")
    r = self.run_serve("--dry-run", "--json", "--uncensored", "--no-mtp",
                       "--model", other.as_posix(), "--port", str(self.port),
                       env={"QWEN4_MODEL": self.model.as_posix()})
    self.assertEqual(r.returncode, 0, r.stderr)
    data = json.loads(r.stdout)
    self.assertIs(data["uncensored"], True)
    self.assertEqual(data["model_name"], "qwen4-35b-a3b-uncensored")
    self.assertEqual(data["model"], other.as_posix())
    self.assertIs(data["mtp"], False)
    self.assertNotIn("--spec-type", " ".join(data["command"]))
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_serve -v`
Expected: FAIL in new tests / timeout test hangs until fixed.

- [ ] **Step 3: Implement in `rtx-3060/serve.sh`**

- Add `stop_child PID` that sends TERM, polls `kill -0` with `sleep 0.1` up to 50 times (5 seconds), sends KILL if still alive, then `wait`; call it for `PID` and `TAILPID` in `cleanup`, clearing variables. Use `trap 'cleanup; exit 130' INT TERM` and `trap cleanup EXIT`.
- Replace `/proc/meminfo` parsing with `ram_available_mib "${QWEN4_MEMINFO:-/proc/meminfo}"`; format the warning value with `$(num "$MEM_AVAIL")` (for example `8,192 MiB`) and keep JSON warning behavior; empty value skips warning.
- Poll `/health` with `sleep 0.2` for the first 5 seconds of elapsed time, then `sleep 1`; keep `LOAD_REPORT` periodic messages.
- Ensure `set -u` safety for unset trap variables and preserve exit status.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_serve -v`
Expected: PASS; the stop-timeout test completes quickly because its sleep stub makes the fixed 5-second loop instant.

- [ ] **Step 5: Commit**

```bash
git add rtx-3060/serve.sh tests/test_serve.py
git commit -m "Fix: bound serve shutdown and add success-path coverage"
```

---

### Task 7: Fix presets label and validation coverage

**Files:**
- Modify: `presets.py`
- Modify: `rtx-3060/presets.conf`
- Modify: `tests/test_presets.py`

**Interfaces:**
- Consumes: existing `load_presets`, `presets_path`, `presets_label`.
- Produces: `fast_prefill_message(data=None, label=None) -> str` using explicit `label` or `presets_label()` when reading the shared file; clarifies `presets.conf` fast-prefill comment.

- [ ] **Step 1: Write failing tests in `tests/test_presets.py`**

```python
def test_fast_prefill_message_uses_custom_label(self):
    path = self.tmp / "other.conf"
    path.write_text("tiny 4096 f16 2 0 1000 0 900 200\n", encoding="utf-8")
    data = presets.load_presets(path)
    self.assertIn("other.conf", presets.fast_prefill_message(data, label="other.conf"))
    os.environ["QWEN4_PRESETS_FILE"] = str(path)
    self.addCleanup(os.environ.pop, "QWEN4_PRESETS_FILE", None)
    self.assertIn("other.conf", presets.fast_prefill_message(data))

def test_missing_file_and_bad_values_have_clear_errors(self):
    r = run_presets_cli("--file", str(self.tmp / "missing.conf"), "--list")
    self.assertNotEqual(r.returncode, 0)
    self.assertIn("can't read", r.stderr)
    self.assertNotIn("Traceback", r.stderr)
```

Also assert boundary values (`ctx=1`, `nmax=64`, max int accepted; `0`, leading zeros, negative, Unicode digits rejected), duplicate names, and `--file` precedence over `QWEN4_PRESETS_FILE`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_presets -v`
Expected: FAIL because `fast_prefill_message` has no `label` parameter/custom path handling.

- [ ] **Step 3: Implement in `presets.py` and `presets.conf`**

Add `label=None` to `fast_prefill_message`; resolve `label = presets_label() if label is None else label` and use it in the cache message. Keep callers and output otherwise unchanged. Fix the `presets.conf` header/comment wording for the fast-prefill columns without changing any values.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_presets -v` and `python3 presets.py --validate`
Expected: PASS / valid summary.

- [ ] **Step 5: Commit**

```bash
git add presets.py rtx-3060/presets.conf tests/test_presets.py
git commit -m "Fix: label custom preset messages and cover preset validation"
```

---

### Task 8: Make `strata_vocab.py` strict and atomic

**Files:**
- Modify: `rtx-3060/strata_vocab.py`
- Modify: `tests/test_strata_vocab.py`

**Interfaces:**
- Consumes: existing `draft_vocab.txt` format and constants `N_KEEP=32768`, `N_VOCAB=248320`.
- Produces:
  - `token_ids(path: str, keep: int = N_KEEP) -> list[int]` validating every non-blank line with ASCII `0|[1-9][0-9]*`, skipping duplicates/out-of-vocab ids, returning sorted first `keep`, and raising `ValueError` on bad tokens or fewer than `keep`.
  - `write_ids(path: str, ids: list[int]) -> None` temp file in destination directory, write/flush/fsync, `os.replace`, cleanup temp on error.

- [ ] **Step 1: Write failing tests in `tests/test_strata_vocab.py`**

Load the script with `importlib.util` and add:

```python
def test_rejects_non_decimal_and_leading_zero_tokens(self):
    for bad in ("+13", "1_4", "0013", "-5", "\u0661\u0663"):
        with self.subTest(bad=bad):
            p = self.tmp / "tokens.txt"
            p.write_text(f"1\n{bad}\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                vocab.token_ids(str(p), keep=2)

def test_short_input_and_trailing_bad_line_fail(self):
    p = self.tmp / "short.txt"; p.write_text("1\n2\n", encoding="utf-8")
    with self.assertRaisesRegex(ValueError, "only 2 usable token ids"):
        vocab.token_ids(str(p), keep=3)
    q = self.tmp / "trailing.txt"; q.write_text("1\n2\nbad\n", encoding="utf-8")
    with self.assertRaises(ValueError):
        vocab.token_ids(str(q), keep=2)

def test_atomic_write_keeps_old_file_on_failure(self):
    out = self.tmp / "out.bin"; out.write_bytes(b"old")
    with mock.patch.object(vocab.os, "replace", side_effect=OSError("disk full")):
        with self.assertRaises(OSError):
            vocab.write_ids(str(out), [1, 2])
    self.assertEqual(out.read_bytes(), b"old")
    self.assertEqual(list(self.tmp.glob("out.bin.*")), [])
```

Keep the existing real-vocabulary hash test passing.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_strata_vocab -v`
Expected: FAIL/import error for missing functions or wrong validation.

- [ ] **Step 3: Implement in `rtx-3060/strata_vocab.py`**

Implement `token_ids` with an ASCII regex compiled as `re.compile(r"(?:0|[1-9][0-9]*)\Z")`; validate every non-blank token before selecting the first `keep` unique in-range ids; raise clear `ValueError` including line number, token, and the substring `bad token id` (existing `tests/test_strata_vocab.py` asserts it). Implement `write_ids` with `tempfile.mkstemp`/`NamedTemporaryFile(delete=False)` in the destination directory, `flush`+`os.fsync`, `os.replace`, and cleanup in `finally`. Update `main()` to call these, catch `(OSError, ValueError)` with `sys.exit("strata_vocab.py: can't write ...")` for OSError (preserving the existing `can't write` assertion) or `strata_vocab.py: ...` for ValueError, and keep the success line format. Preserve sorted ids and struct packing.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_strata_vocab tests.test_vocab -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add rtx-3060/strata_vocab.py tests/test_strata_vocab.py
git commit -m "Fix: validate and atomically write the draft vocabulary"
```

---

### Task 9: Harden `proctree.py` and add direct tests

**Files:**
- Modify: `proctree.py`
- Create: `tests/test_proctree.py`

**Interfaces:**
- Consumes: existing `pid_alive`, `_windows_tree_pids`, `stop_pid`.
- Produces:
  - `start_popen(cmd, **kwargs) -> subprocess.Popen`: POSIX uses `start_new_session=True`; Windows uses `CREATE_NEW_PROCESS_GROUP|CREATE_NO_WINDOW` and assigns a kill-on-close job object to the child when possible, storing the handle as `proc._proctree_job` (and clearing it on close). If assignment fails, close the job immediately and set `_proctree_job = None`, then rely on snapshot/known PIDs plus `_windows_tree_pids`.
  - `windows_make_kill_job(assign_pid=None)` (shared with serverctl; `None` assigns the current process; no Python 3.10 union syntax in code).
  - `close_kill_job(handle)`: closes one job handle safely (no-op on None/non-Windows); caller owns every handle.
  - `snapshot_descendants(pid) -> set`: Windows returns current descendant PIDs (including pid), POSIX returns the process group if manageable or empty.
  - `stop_popen(proc, timeout=8, known_pids=()) -> bool`: POSIX waits until the entire process group is gone (TERM then KILL); Windows stops the job (TERMINATE + close), known PIDs, and current tree PIDs, and returns True only when all known PIDs are gone. The job handle is closed before return and `proc._proctree_job` cleared.

- [ ] **Step 1: Write failing tests in `tests/test_proctree.py`**

Use real child processes with `sys.executable`; skip Windows-only or POSIX-only tests with reasons.

```python
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import proctree

class ProctreeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def wait_for_pid(self, path, timeout=5):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if path.is_file() and path.read_text(encoding="utf-8").strip():
                return int(path.read_text(encoding="utf-8").strip())
            time.sleep(0.05)
        self.fail(f"pid file {path} was not written")

    def kill_leftover(self, pid):
        if proctree.pid_alive(pid):
            proctree.stop_pid(pid, timeout=1)

    @unittest.skipIf(os.name == "nt", "POSIX process groups")
    def test_posix_stop_popen_kills_group_after_leader_exits(self):
        script = self.root / "group.py"
        script.write_text(
            "import subprocess, sys, time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "open(sys.argv[1], 'w').write(str(child.pid))\n"
            "time.sleep(0.2)\n",
            encoding="utf-8")
        pidfile = self.root / "child.pid"
        proc = proctree.start_popen([sys.executable, str(script), str(pidfile)],
                                    cwd=str(self.root))
        self.assertEqual(proc.wait(timeout=5), 0)
        child = self.wait_for_pid(pidfile)
        self.addCleanup(self.kill_leftover, child)
        self.assertTrue(proctree.pid_alive(child))
        self.assertTrue(proctree.stop_popen(proc, timeout=3))
        self.assertFalse(proctree.pid_alive(child))

    @unittest.skipIf(os.name == "nt", "POSIX process groups")
    def test_posix_stop_popen_kills_term_ignoring_group(self):
        script = self.root / "ignore.py"
        script.write_text(
            "import signal, subprocess, sys, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "child = subprocess.Popen([sys.executable, '-c', "
            "'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)'])\n"
            "open(sys.argv[1], 'w').write(str(child.pid))\n"
            "time.sleep(60)\n",
            encoding="utf-8")
        pidfile = self.root / "child.pid"
        proc = proctree.start_popen([sys.executable, str(script), str(pidfile)],
                                    cwd=str(self.root))
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        child = self.wait_for_pid(pidfile)
        self.addCleanup(self.kill_leftover, child)
        self.assertTrue(proctree.pid_alive(proc.pid))
        self.assertTrue(proctree.pid_alive(child))
        self.assertTrue(proctree.stop_popen(proc, timeout=1))
        self.assertFalse(proctree.pid_alive(child))

    @unittest.skipUnless(os.name == "nt", "Windows job objects")
    def test_windows_stop_popen_kills_children_when_parent_exited(self):
        script = self.root / "win_parent.py"
        script.write_text(
            "import os, subprocess, sys, time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "open(sys.argv[1], 'w').write(str(child.pid))\n"
            "while not os.path.exists(sys.argv[2]):\n"
            "    time.sleep(0.05)\n",
            encoding="utf-8")
        pidfile = self.root / "child.pid"
        sentinel = self.root / "go"
        proc = proctree.start_popen([sys.executable, str(script), str(pidfile), str(sentinel)],
                                    cwd=str(self.root))
        child = self.wait_for_pid(pidfile)
        self.addCleanup(self.kill_leftover, child)
        known = proctree.snapshot_descendants(proc.pid)
        self.assertIn(child, known)
        sentinel.write_text("go", encoding="utf-8")
        self.assertEqual(proc.wait(timeout=5), 0)
        self.assertTrue(proctree.stop_popen(proc, timeout=5, known_pids=known))
        self.assertFalse(proctree.pid_alive(child))
        self.assertIsNone(getattr(proc, "_proctree_job", None))

    @unittest.skipIf(os.name == "nt", "POSIX process groups")
    def test_stop_popen_returns_false_when_group_stays_alive(self):
        proc = mock.Mock(pid=4321)
        proc.poll.return_value = None
        proc.wait.side_effect = subprocess.TimeoutExpired([], 1)
        clock = [0.0]
        def tick():
            clock[0] += 10.0
            return clock[0]
        with mock.patch.object(proctree.os, "getpgid", return_value=4321), \
             mock.patch.object(proctree.os, "killpg") as killpg, \
             mock.patch.object(proctree, "pid_alive", return_value=True), \
             mock.patch.object(proctree.time, "sleep"), \
             mock.patch.object(proctree.time, "monotonic", side_effect=tick):
            self.assertFalse(proctree.stop_popen(proc, timeout=0.01))
        self.assertTrue(killpg.called)
```

The tests use existing `proctree.pid_alive` and `stop_pid` helpers for cleanup; Windows-only and POSIX-only cases skip with reasons.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_proctree -v`
Expected: FAIL because `start_popen`/`snapshot_descendants` do not exist and current stop logic misses group completion.

- [ ] **Step 3: Implement in `proctree.py`**

Move the Job object ctypes helper from `serverctl.py` into `proctree.windows_make_kill_job` (parameterize assignment target PID; default current process) and expose `close_kill_job(handle)` as the single handle-lifecycle API. Implement `start_popen` (job assignment failure closes the job and falls back to snapshot/tree PIDs) and `snapshot_descendants`. Fix `stop_popen` so POSIX always waits for the process group to disappear after TERM/KILL, and Windows collects job/known/tree PIDs, terminates/closes the job, and verifies all known PIDs are gone before returning True. Keep `stop_pid` API compatible. Serverctl owns only the keeper job via `proctree.windows_make_kill_job()` and closes it with `proctree.close_kill_job()` in `finally`; paired/smoke own Popen job handles via `start_popen`/`stop_popen`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_proctree -v`
Expected: PASS (platform-specific tests run or skip with explicit reason).

- [ ] **Step 5: Commit**

```bash
git add proctree.py tests/test_proctree.py
git commit -m "Fix: stop full process trees and test proctree directly"
```

---

### Task 10: Harden `probe.py` timing validation and GPU parsing

**Files:**
- Modify: `probe.py`
- Modify: `tests/test_probe.py`

**Interfaces:**
- Consumes: existing `call`, `request_timings`, `gpu_name`, CLI options.
- Produces: `validate_timings(timings: object) -> dict` exported from `probe.py`; raises/prints clean validation errors; closes HTTPError; widened `--list-devices` parser.

- [ ] **Step 1: Write failing tests in `tests/test_probe.py`**

```python
def test_validate_timings_rejects_bad_types_and_accepts_valid(self):
    good = {"predicted_n": 10, "predicted_per_second": 42.5,
            "draft_n": 8, "draft_n_accepted": 5}
    self.assertEqual(probe.validate_timings(good)["predicted_per_second"], 42.5)
    for bad in (
        {"predicted_n": 10, "predicted_per_second": float("nan")},
        {"predicted_n": 10, "predicted_per_second": True},
        {"predicted_n": 10, "predicted_per_second": "4.2"},
        {"predicted_n": -1, "predicted_per_second": 4.2},
        {"predicted_n": 10, "predicted_per_second": 4.2,
         "draft_n": 2, "draft_n_accepted": 3},
    ):
        with self.subTest(bad=bad):
            with self.assertRaises(ValueError):
                probe.validate_timings(bad)
```

Keep the existing `test_request_timings_errors`, `test_help_exits_zero`, and `test_json_output_prompt` tests. Add these tests:

```python
def test_request_timings_reads_and_closes_http_error(self):
    fp = io.BytesIO(b"boom")
    err = urllib.error.HTTPError("http://x", 500, "Server Error", {}, fp)
    with mock.patch.object(probe, "call", side_effect=err):
        with self.assertRaises(SystemExit) as cm:
            probe.request_timings("http://x", {})
    self.assertIn("the server answered 500: boom", str(cm.exception))
    self.assertTrue(fp.closed)

def test_main_rejects_nan_timings_without_json_output(self):
    def fake_call(url, body=None, timeout=900):
        if url.endswith("/props"):
            return {"build_info": "build test"}
        if body["max_tokens"] == 32:
            return {"timings": {"predicted_n": 32, "predicted_per_second": 1.0}}
        return {"timings": {"predicted_n": 10, "predicted_per_second": float("nan")}}
    out = io.StringIO()
    with mock.patch.object(probe, "call", side_effect=fake_call), \
         mock.patch.object(sys, "argv", ["probe.py", "--runs", "1", "--prompt", "hi", "--json"]), \
         contextlib.redirect_stdout(out):
        with self.assertRaises(SystemExit) as cm:
            probe.main()
    self.assertIn("server timings are invalid", str(cm.exception))
    self.assertNotIn("Traceback", str(cm.exception))
    self.assertEqual(out.getvalue(), "")

def test_human_output_reports_draft_acceptance(self):
    def fake_call(url, body=None, timeout=900):
        if url.endswith("/props"):
            return {"build_info": "build test"}
        if body["max_tokens"] == 32:
            return {"timings": {"predicted_n": 32, "predicted_per_second": 1.0}}
        return {"timings": {"predicted_n": 128, "predicted_per_second": 42.5,
                            "draft_n": 8, "draft_n_accepted": 6}}
    out = io.StringIO()
    with mock.patch.object(probe, "call", side_effect=fake_call), \
         mock.patch.object(probe, "gpu_name", return_value="RTX 3060"), \
         mock.patch.object(sys, "argv", ["probe.py", "--runs", "1", "--prompt", "hi"]), \
         contextlib.redirect_stdout(out):
        probe.main()
    text = out.getvalue()
    self.assertIn("run 1   128 tokens, 42.50 tok/s, drafts accepted 6/8 (75%)", text)
    self.assertIn("median  42.5 tok/s (mean 42.5) over 1 runs, MTP on, 75% of drafts accepted", text)

def test_gpu_name_parses_device_prefix(self):
    output = subprocess.CompletedProcess([], 0,
        "  device 0: NVIDIA GeForce RTX 3060 (12288 MiB, 12000 MiB free)\n", "")
    with mock.patch.object(probe, "is_local", return_value=True), \
         mock.patch.object(probe, "local_server_candidates", return_value=["/fake/llama-server"]), \
         mock.patch.object(probe.subprocess, "run", side_effect=[OSError("no nvidia-smi"), output]):
        self.assertEqual(probe.gpu_name("http://127.0.0.1:8080"),
                         "NVIDIA GeForce RTX 3060")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_probe -v`
Expected: FAIL.

- [ ] **Step 3: Implement in `probe.py`**

Add `validate_timings` checking finite numbers (reject `bool`, non-number, `NaN`, `Inf`), positive `predicted_per_second`, non-negative integer `predicted_n`, optional non-negative integer `draft_n`/`draft_n_accepted` with `accepted <= drafted`; normalize missing drafts to 0. Call it in `request_timings`; use `sys.exit("probe.py: the server timings are invalid: ...")`. Keep `missing predicted_per_second` and `missing predicted_n` in the validation message when a required key is absent so the existing `test_request_timings_errors` assertion still passes. Close `HTTPError` after reading details in `request_timings` and `main`/props paths. Widen the GPU regex to accept `prefix0: name (N MiB, M MiB free)` with letters/digits/space/underscore prefixes, and keep JSON finite via validated values.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_probe -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add probe.py tests/test_probe.py
git commit -m "Fix: validate probe timings and close HTTP errors"
```

---

### Task 11: Harden `depth.py`

**Files:**
- Modify: `depth.py`
- Modify: `tests/test_depth.py`

**Interfaces:**
- Consumes: existing CLI, `call`, `find_corpus`, `run`.
- Produces: deduplicated sorted corpus, clean SSE/error handling, validated `/props` and `/tokenize` responses, strict URL/options/depths parsing.

- [ ] **Step 1: Write failing tests in `tests/test_depth.py`**

Add these tests to `StreamAndCliTest` (reuse `fake_tree`, `self.run_depth`, `self.tmp`, `self.cli`, and existing `io`, `json`, `mock`, `sys`, `contextlib` imports):

```python
def test_corpus_tokens_deduplicates_overlapping_patterns(self):
    tree = fake_tree(Path(self.tmp.name), "dedup")
    for rel, text in (("tools/server/a.cpp", "// a\n"), ("tools/other/b.cpp", "// b\n")):
        path = tree / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    contents = []
    def fake_call(url, body=None, timeout=None):
        contents.append(body["content"])
        return io.StringIO(json.dumps({"tokens": [1] * 10}))
    with mock.patch.object(depth, "call", side_effect=fake_call):
        toks = depth.corpus_tokens("http://x", str(tree), 10)
    self.assertEqual(toks, [1] * 10)
    headers = [line for line in "".join(contents).splitlines() if line.startswith("// file: ")]
    self.assertEqual(headers, ["// file: tools/other/b.cpp", "// file: tools/server/a.cpp"])

def test_run_rejects_malformed_sse_and_error_chunk(self):
    for payload, needle in (
        ([b"data: not-json\n\n"], "not-json"),
        ([b'data: {"error": "boom"}\n\n'], "boom"),
    ):
        with self.subTest(payload=payload):
            with self.assertRaises(depth.StreamError) as cm:
                self.run_depth(payload)
            self.assertIn(needle, str(cm.exception))
            self.assertNotIn("Traceback", str(cm.exception))

def test_props_and_tokenize_bad_payloads_exit_cleanly(self):
    tree = fake_tree(Path(self.tmp.name), "badjson")
    (tree / "src").mkdir()
    (tree / "src" / "x.cpp").write_text("int x;\n", encoding="utf-8")
    def bad_props(url, body=None, timeout=None):
        return io.BytesIO(b"[]")
    def bad_tokens(url, body=None, timeout=None):
        if url.endswith("/props"):
            return io.BytesIO(json.dumps({"build_info": "b",
                "default_generation_settings": {"n_ctx": 4096}}).encode())
        return io.BytesIO(json.dumps({"tokens": "nope"}).encode())
    for fake_call, needle in ((bad_props, "props"), (bad_tokens, "token")):
        with self.subTest(payload=needle):
            err = io.StringIO()
            argv = ["depth.py", "4", "--corpus", str(tree)]
            with mock.patch.object(depth, "call", side_effect=fake_call), \
                 mock.patch.object(depth, "git_rev", return_value="rev1"), \
                 mock.patch.object(sys, "argv", argv), \
                 contextlib.redirect_stdout(io.StringIO()), \
                 contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit) as cm:
                    depth.main()
            message = str(cm.exception)
            self.assertTrue(message.startswith("depth.py:"), message)
            self.assertIn(needle, message.lower())
            self.assertNotIn("Traceback", err.getvalue())

def test_cli_rejects_bad_urls_options_and_depths(self):
    for args, needle in (
        (("1", "--corpus", "--json"), "--corpus needs a value"),
        (("httpfoo://127.0.0.1:8080", "4"), "http://"),
        (("http://", "4"), "host"),
        (("http://127.0.0.1:8080", "http://127.0.0.1:8080", "4"), "one url"),
        (("01",), "depth"),
        (("-1",), "depth"),
        (("١٢",), "depth"),
    ):
        with self.subTest(args=args):
            r = self.cli(*args)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn(needle, r.stderr.lower())
            self.assertNotIn("Traceback", r.stderr)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_depth -v`
Expected: FAIL.

- [ ] **Step 3: Implement in `depth.py`**

- Rewrite the `corpus_tokens` file collection to use normalized real paths in a set, sort globally, and pass each file once; keep `find_corpus` directory discovery behavior.
- In `run`, parse each SSE `data:` JSON in `try/except ValueError`, reject non-dict payloads, raise `StreamError` for `{"error": ...}` and malformed lines with line snippet; keep stop-chunk handling.
- Add a small `post_json(url, body=None, timeout=...) -> dict | list` helper using `with call(...) as response`, closing `HTTPError` after reading detail, catching `URLError/OSError/ValueError` and raising `StreamError` with one-line text; validate `/props` dict and `/tokenize` response `tokens` as a list of ints (not bool); error text names `/props` or `/tokenize` and `tokens`. Wrap `/props` and tokenization in clean `sys.exit("depth.py: ...")` in `main`.
- CLI: reject missing or option-looking (starts with `-`) values for `--corpus`, `--out`, and `--label` with `depth.py: <flag> needs a value`, for example `depth.py: --corpus needs a value`; validate URL scheme `http`/`https` and non-empty host (`depth.py: URL must start with http:// or https://`, `depth.py: URL needs a host`), reject duplicate URL args (`depth.py: give only one URL`), require ASCII decimal depths (`0|[1-9][0-9]*`), and reject negative/leading-zero/Unicode-digit/zero depths with `depth.py: depth must be a positive whole number, like 131072`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_depth -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add depth.py tests/test_depth.py
git commit -m "Fix: deduplicate corpus and harden depth error handling"
```

---

### Task 12: Harden `paired.py`

**Files:**
- Modify: `paired.py`
- Modify: `tests/test_paired.py`

**Interfaces:**
- Consumes: `proctree.start_popen`, `proctree.stop_popen`, `proctree.snapshot_descendants` from Task 9.
- Produces: `stop_server(proc, known_pids=()) -> bool` forwarding to `proctree.stop_popen(proc, 5, known_pids=known_pids)`; `finite_speed(value, label) -> float`; checked cleanup failure, finite positive speed validation, preflight validation of card/output options, `--probe-timeout SECS` (default 3600, min 1) passed to `run_probe`.

- [ ] **Step 1: Write failing tests in `tests/test_paired.py`**

Add to `PairedUnitTest` (imports already present: `paired`, `mock`, `subprocess`, `json`, `Path`):

```python
def test_probe_timeout_parsing_and_finite_speed(self):
    self.assertEqual(paired.parse_args([]).probe_timeout, 3600)
    self.assertEqual(paired.parse_args(["--probe-timeout", "7"]).probe_timeout, 7)
    self.assert_usage_error(["--probe-timeout"], "--probe-timeout needs a value")
    self.assert_usage_error(["--probe-timeout", "0"], "--probe-timeout must be at least 1")
    self.assertEqual(paired.finite_speed(60.0, "median"), 60.0)
    for bad in (True, False, 0, -1.0, float("nan"), float("inf"), "60"):
        with self.subTest(bad=bad):
            with self.assertRaises(paired.PairedError):
                paired.finite_speed(bad, "median")

def test_probe_timeout_and_nonfinite_result(self):
    opts = paired.parse_args(["--probe-timeout", "7", "--runs", "1"])
    done = subprocess.CompletedProcess([], 0, stdout=json.dumps({"median_tok_s": 60.0}), stderr="")
    with mock.patch.object(paired.subprocess, "run", return_value=done) as run:
        self.assertEqual(paired.run_probe(opts)["median_tok_s"], 60.0)
    self.assertEqual(run.call_args.kwargs["timeout"], 7)
    for bad in ("NaN", "true", "0", "-1", '"60"'):
        done = subprocess.CompletedProcess([], 0, stdout='{"median_tok_s": %s}' % bad, stderr="")
        with mock.patch.object(paired.subprocess, "run", return_value=done):
            with self.assertRaises(paired.PairedError):
                paired.run_probe(opts)
    with mock.patch.object(paired.subprocess, "run",
                           side_effect=subprocess.TimeoutExpired(["probe.py"], 7)):
        with self.assertRaises(paired.PairedError) as cm:
            paired.run_probe(opts)
    self.assertIn("probe.py timed out after 7 seconds", str(cm.exception))

def test_cleanup_failure_keeps_primary_error(self):
    opts = paired.parse_args(["--runs", "1"])
    proc = mock.Mock(pid=4321)
    with mock.patch.object(paired.proctree, "start_popen", return_value=proc), \
         mock.patch.object(paired.proctree, "snapshot_descendants",
                           return_value={4321}) as snap, \
         mock.patch.object(paired, "wait_for_serving",
                           side_effect=paired.PairedError("serve.sh wasn't ready")), \
         mock.patch.object(paired, "stop_server", return_value=False) as stop:
        with self.assertRaises(paired.PairedError) as cm:
            paired.run_arm(opts, mtp=False)
    self.assertEqual(snap.call_args.args[0], proc.pid)
    self.assertEqual(stop.call_args.args, (proc, {4321}))
    self.assertIn("serve.sh wasn't ready", str(cm.exception))
    self.assertIn("serve.sh did not stop (pid 4321)", str(cm.exception))
```

Add to `PairedLifecycleTest` (existing `run_paired`, `serve_log`, `probe_counter` helpers):

```python
def test_preflight_rejects_bad_outputs_before_serving(self):
    missing = self.root / "missing"
    cases = (
        (["--model", " "], "--model needs a value"),
        (["--json-out", " "], "--json-out needs a value"),
        (["--by", "bad|name"], "--by must not contain '|' or a newline"),
        (["--card-name", "bad\nname"], "--card-name must not contain '|' or a newline"),
        (["--note", "bad|note"], "--note must not contain '|' or a newline"),
        (["--card", str(missing / "card.md")], "--card folder"),
        (["--json-out", str(missing / "out.json")], "--json-out folder"),
    )
    for args, expected in cases:
        with self.subTest(args=args):
            r = self.run_paired(*args)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn("paired.py: ", r.stderr)
            self.assertIn(expected, r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            self.assertFalse(self.serve_log.exists())
            self.assertFalse(self.probe_counter.exists())
```

Replace the body of the existing `test_card_write_failure_is_clean` (`tests/test_paired.py:365-372`) with these exact assertions; do not keep the old `can't write` expectation for a missing folder:

```python
def test_card_write_failure_is_clean(self):
    card = self.root / "missing" / "card.md"
    r = self.run_paired("--card", str(card), "--by", "@tester")
    self.assertEqual(r.returncode, 1)
    self.assertIn("paired.py: --card folder", r.stderr)
    self.assertNotIn("Traceback", r.stderr)
    self.assertFalse(card.exists())
    self.assertFalse(card.parent.exists())
    self.assertFalse(self.serve_log.exists())
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_paired -v`
Expected: FAIL in the new tests.

- [ ] **Step 3: Implement in `paired.py`**

- Use `proctree.start_popen` in `run_arm`; capture `known = proctree.snapshot_descendants(proc.pid)` right after spawn; change `stop_server(proc, known_pids=())` to forward to `proctree.stop_popen(proc, 5, known_pids=known_pids)`; in `finally` call `stop_server(proc, known)` and capture failure. If stop fails, use message `f"serve.sh did not stop (pid {proc.pid}); stop it manually"`; if an earlier `PairedError` exists, raise `PairedError(f"{failure}; {message}")` so both messages stay visible.
- Add `finite_speed(value, label) -> float` rejecting bool, non-number, `NaN`, `Inf`, and `<=0`; apply in `run_probe`, `summarize`, and `card_details`. Reject bool in read JSON counts (`draft_n`, `draft_n_accepted`); error text includes the `label` and value.
- Add `parse_args` validation: reject blank `--model`/`--json-out` with `needs a value`, keep existing messages for `--card`/`--by`/`--card-name`/`--note`, and validate `--by`/`--card-name`/`--note` with `f"{flag} must not contain '|' or a newline"`; paired usage errors keep their existing exit code 1. In `main` before `run_arm`, check `--card`/`--json-out` parent folders exist and are directories, failing with `paired.py: --card folder <parent> doesn't exist` or `--json-out folder <parent> doesn't exist` before any serve invocation.
- Add `--probe-timeout SECS` (default 3600, min 1) to usage/options and use `timeout=opts.probe_timeout` in `run_probe`, converting `subprocess.TimeoutExpired` into `PairedError(f"probe.py timed out after {opts.probe_timeout} seconds")`. Add `probe_timeout: int = 3600` to `Options`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_paired -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add paired.py tests/test_paired.py
git commit -m "Fix: validate paired inputs and report cleanup failures"
```

---

### Task 13: Harden `table.py`

**Files:**
- Modify: `table.py`
- Modify: `tests/test_table.py`

**Interfaces:**
- Consumes: `presets` module and existing markers.
- Produces: strict ASCII card numeric validation, `--help`/unknown argument contracts, clean UTF-8 errors, custom-name prose drift detection including `CONTRIBUTING.md`, fsync/rollback reporting, real-repo check test.

- [ ] **Step 1: Write failing tests in `tests/test_table.py`**

Add `import subprocess` and `import sys` to `tests/test_table.py`. Add these tests to `TableTest` (reuse `self.root`, `self.readme`, `self.rtx_readme`, `self.write_card`, `self.write_synced_readme`, `self.change_default_cache`, `self.call_main`, `CARD`):

```python
def test_card_rejects_non_ascii_and_bad_nmax(self):
    cases = (
        ("n-max: 4", "n-max: 0", "n-max"),
        ("n-max: 4", "n-max: 65", "n-max"),
        ("n-max: 4", "n-max: 04", "n-max"),
        ("n-max: 4", "n-max: ١٢", "n-max"),
        ("baseline: 60.0", "baseline: ١٢.٣", "baseline"),
    )
    for old, new, field in cases:
        with self.subTest(value=new):
            self.write_card(CARD.replace(old, new))
            code, _, err = self.call_main(["--check"])
            self.assertEqual(code, 1)
            self.assertIn("cards/test.md", err)
            self.assertIn(field, err)
            self.assertNotIn("Traceback", err)

def test_help_and_unknown_arguments(self):
    code, out, err = self.call_main(["--help"])
    self.assertEqual(code, 0)
    self.assertIn("Usage:", out)
    self.assertEqual(err, "")
    for bad in ("--no-such-option", "extra"):
        code, _, err = self.call_main([bad])
        self.assertEqual(code, 2)
        self.assertIn("table.py: unknown argument", err)
        self.assertIn(bad, err)

def test_bad_utf8_and_stale_custom_prose(self):
    self.write_synced_readme()
    self.readme.write_bytes(b"# Test\n\xff\n")
    code, _, err = self.call_main(["--check"])
    self.assertNotEqual(code, 0)
    self.assertIn("README.md", err)
    self.assertNotIn("Traceback", err)

    self.write_synced_readme()
    (self.root / "cards" / "test.md").write_bytes(b"---\ncard: \xff\n---\nnote\n")
    code, _, err = self.call_main(["--check"])
    self.assertNotEqual(code, 0)
    self.assertIn("cards/test.md", err)
    self.assertNotIn("Traceback", err)

    self.write_synced_readme()
    self.readme.write_text(self.readme.read_text(encoding="utf-8") + "\nRun --preset stale.\n",
                          encoding="utf-8")
    code, _, err = self.call_main(["--check"])
    self.assertNotEqual(code, 0)
    self.assertIn("stale", err)

    self.write_synced_readme()
    self.rtx_readme.write_text(self.rtx_readme.read_text(encoding="utf-8") + "\nThe stale preset is best.\n",
                               encoding="utf-8")
    code, _, err = self.call_main(["--check"])
    self.assertNotEqual(code, 0)
    self.assertIn("stale", err)

    self.write_synced_readme()
    contributing = self.root / "CONTRIBUTING.md"
    contributing.write_text("Run ./rtx-3060/serve.sh --preset PRESET\n", encoding="utf-8")
    code, _, err = self.call_main(["--check"])
    self.assertEqual(code, 0, err)
    contributing.write_text("Run ./rtx-3060/serve.sh --preset stale\n", encoding="utf-8")
    code, _, err = self.call_main(["--check"])
    self.assertNotEqual(code, 0)
    self.assertIn("CONTRIBUTING.md", err)
    self.assertIn("stale", err)

def test_check_real_repository_tables(self):
    r = subprocess.run([sys.executable, str(ROOT / "table.py"), "--check"], cwd=str(ROOT),
                       capture_output=True, text=True)
    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
    self.assertIn("1 card, all good", r.stdout)

def test_rollback_failure_is_reported_with_original_error(self):
    self.write_synced_readme()
    self.readme.write_text(self.readme.read_text(encoding="utf-8").replace("| 60.0 |", "| 61.0 |"),
                           encoding="utf-8")
    self.change_default_cache()
    real = os.replace
    calls = []
    def flaky(src, dst):
        calls.append(dst)
        if len(calls) >= 2:
            raise OSError("replace failed")
        return real(src, dst)
    with mock.patch.object(table.os, "replace", side_effect=flaky):
        code, _, err = self.call_main([])
    self.assertNotEqual(code, 0)
    self.assertIn("rtx-3060/README.md: can't write: replace failed", str(code))
    self.assertIn(f"table.py: rollback failed for {self.readme}", err)
    self.assertEqual(sorted(p.name for p in self.root.iterdir()),
                     ["README.md", "cards", "rtx-3060"])

def test_stage_file_fsyncs_before_cleanup(self):
    target = self.root / "target.txt"
    target.write_text("old\n", encoding="utf-8")
    with mock.patch.object(table.os, "fsync") as fsync:
        tmp = table.stage_file(target, "new\n", "table.py: can't write")
    try:
        self.assertEqual(fsync.call_count, 1)
        self.assertEqual(Path(tmp).read_text(encoding="utf-8"), "new\n")
    finally:
        os.unlink(tmp)
```

Keep existing card marker tests. For temp-root cases use the existing `self.call_main([...])` helper; create/write `self.root / "CONTRIBUTING.md"` only for the CONTRIBUTING prose test.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_table -v`
Expected: FAIL.

- [ ] **Step 3: Implement in `table.py`**

- Use ASCII regexes `[0-9]+` for integer fields and `[0-9]+\.[0-9]+` for speeds; enforce `1 <= n-max <= 64`, no leading zeros; include field and card path in errors.
- Catch `UnicodeError` in `read_readme`, card loading, and CONTRIBUTING loading with a one-line error and nonzero exit; card errors still start with `cards/<name>:` and README errors name `README.md`.
- `main`: `-h/--help` prints docstring to stdout and exits 0; unknown arguments print `table.py: unknown argument ... (see --help)` to stderr and exit 2; validate no positional args.
- Extend `prose_errors(label, text, names)` to flag any `--preset <literal>` or `<literal> preset` token matching preset-name grammar that is not in `names`, excluding placeholders `PRESET`/`NAME`; scan `README.md`, `rtx-3060/README.md`, and `ROOT / "CONTRIBUTING.md"` when that file exists (label `CONTRIBUTING.md` in errors). Keep numeric backtick checks working.
- In `stage_file`, flush/fsync temp before replace. In `write_files`, if a later replace fails, roll back all replaced files; if rollback itself fails, print `table.py: rollback failed for {old_path}` to stderr where `old_path` is the full absolute destination path `str(path)`; then keep the original error as the nonzero exit message (`sys.exit(f"{error_label}: {e}")`).

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_table -v` and `python3 table.py --check`
Expected: PASS / `1 card, all good`.

- [ ] **Step 5: Commit**

```bash
git add table.py tests/test_table.py
git commit -m "Fix: validate table inputs and extend prose drift checks"
```

---

### Task 14: Harden `serverctl.py`

**Files:**
- Modify: `serverctl.py`
- Modify: `tests/test_serverctl.py`

**Interfaces:**
- Consumes: `proctree` helpers from Task 9.
- Produces: checked cleanup failure and state retention, liveness recheck after health, strict identity matching, atomic start lock with stale recovery, `HTTPException` handling, `parse_start` extracting `--wait-timeout` before `--` while preserving `--` and later args, `read_new_log(path, offset) -> (text, new_offset)`, and `tail_file(path, lines, max_bytes=65536) -> str`.

- [ ] **Step 1: Write failing tests in `tests/test_serverctl.py`**

Add imports at the top of `tests/test_serverctl.py`: `contextlib`, `http.client`, `io`, and `from unittest import mock`. Add these methods to `ServerctlTest` (reuse `run_ctl`, `start`, `write_state`, `state_dir`, and `os.getpid()`):

```python
def test_wait_ready_rejects_health_then_exit(self):
    log = self.root / "serve.log"
    log.write_text("serving qwen4-35b-a3b at http://127.0.0.1:1234/v1 (OpenAI compatible)\n",
                   encoding="utf-8")
    proc = mock.Mock()
    proc.poll.side_effect = [None, 1]
    with mock.patch.object(serverctl, "http_ok", return_value=True), \
         mock.patch.object(serverctl.time, "sleep"):
        with self.assertRaises(serverctl.CtlError) as cm:
            serverctl.wait_ready(log, proc, 5)
    self.assertIn("exited with code 1", str(cm.exception))

def test_start_lock_rejects_concurrent_and_recovers_stale(self):
    self.state_dir.mkdir(parents=True, exist_ok=True)
    lock = self.state_dir / "start.lock"
    lock.write_text(str(os.getpid()), encoding="utf-8")
    r = self.run_ctl("start", "--wait-timeout", "1")
    self.assertEqual(r.returncode, 1)
    self.assertIn("another serverctl.py start is in progress", r.stderr)
    self.assertTrue(lock.exists())
    self.assertFalse((self.state_dir / "server.log").exists())
    self.assertFalse((self.state_dir / "server.json").exists())
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait(timeout=10)
    lock.write_text(str(dead.pid), encoding="utf-8")
    r, port = self.start(wait="10")
    self.assertEqual(r.returncode, 0, r.stderr)
    self.assertFalse(lock.exists())
    self.run_ctl("stop")

def test_state_alive_requires_identity_match_when_recorded(self):
    state = {"pid": os.getpid(), "identity": "win:1"}
    with mock.patch.object(serverctl.proctree, "process_start_stamp", return_value=None):
        self.assertFalse(serverctl.state_alive(state))
    with mock.patch.object(serverctl.proctree, "process_start_stamp", return_value="win:1"):
        self.assertTrue(serverctl.state_alive(state))
    with mock.patch.object(serverctl.proctree, "process_start_stamp", return_value="win:2"):
        self.assertFalse(serverctl.state_alive(state))

def test_cleanup_failure_keeps_state_and_http_exception_is_unhealthy(self):
    state_file = self.state_dir / "server.json"
    proc = mock.Mock(pid=4242)
    err = io.StringIO()
    with mock.patch.object(serverctl, "SERVE", self.serve), \
         mock.patch.dict(os.environ, {"QWEN4_SERVERCTL_DIR": str(self.state_dir)}), \
         mock.patch.object(serverctl.subprocess, "Popen", return_value=proc), \
         mock.patch.object(serverctl.proctree, "process_start_stamp", return_value="id1"), \
         mock.patch.object(serverctl, "wait_ready",
                           side_effect=serverctl.CtlError("serve.sh wasn't ready after 1 seconds")), \
         mock.patch.object(serverctl, "stop_proc", return_value=False), \
         contextlib.redirect_stderr(err):
        with self.assertRaises(SystemExit) as cm:
            serverctl.cmd_start(["--wait-timeout", "1"])
    self.assertEqual(cm.exception.code, 1)
    self.assertTrue(state_file.exists())
    self.assertIn("process 4242 did not stop", err.getvalue())
    self.assertIn("wasn't ready after 1 seconds", err.getvalue())
    with mock.patch.object(serverctl.urllib.request, "urlopen",
                           side_effect=http.client.HTTPException("bad status")):
        self.assertFalse(serverctl.http_ok("http://127.0.0.1:1/health", timeout=0.1))

def test_wait_timeout_after_serve_args_is_extracted(self):
    self.assertEqual(
        serverctl.parse_start(["--port", "8080", "--wait-timeout", "10", "--uncensored"]),
        (10, ["--port", "8080", "--uncensored"]))
    self.assertEqual(serverctl.parse_start(["--wait-timeout", "10", "--", "--wait-timeout", "5"]),
                     (10, ["--", "--wait-timeout", "5"]))
    with self.assertRaises(SystemExit) as cm:
        serverctl.parse_start(["--wait-timeout", "5", "--port", "8080", "--wait-timeout", "6"])
    self.assertEqual(cm.exception.code, 2)

def test_wait_ready_and_cmd_logs_avoid_full_reads(self):
    log = self.root / "ready.log"
    log.write_text("serving qwen4-35b-a3b at http://127.0.0.1:1/v1\n", encoding="utf-8")
    proc = mock.Mock()
    proc.poll.return_value = None
    with mock.patch.object(Path, "read_text", side_effect=AssertionError("read whole log")), \
         mock.patch.object(serverctl, "http_ok", return_value=True):
        found = serverctl.wait_ready(log, proc, 1)
    self.assertEqual(found[0], "http://127.0.0.1:1/v1")
    logs_dir = self.root / "logs_only_state"
    logs_dir.mkdir()
    big = logs_dir / "server.log"
    big.write_text("".join(f"line {i}\n" for i in range(1, 60001)), encoding="utf-8")
    real_read_text = Path.read_text
    def read_text_except_log(path, *args, **kwargs):
        if path.name == "server.log":
            raise AssertionError("read whole log")
        return real_read_text(path, *args, **kwargs)
    out = io.StringIO()
    with mock.patch.object(Path, "read_text", read_text_except_log), \
         mock.patch.dict(os.environ, {"QWEN4_SERVERCTL_DIR": str(logs_dir)}), \
         contextlib.redirect_stdout(out):
        code = serverctl.cmd_logs(["--lines", "2"])
    self.assertEqual(code, 0)
    self.assertIn("line 59999\nline 60000", out.getvalue())

def test_incremental_log_helpers(self):
    log = self.root / "big.log"
    log.write_text("".join(f"line {i}\n" for i in range(1, 60001)), encoding="utf-8")
    with mock.patch.object(Path, "read_text", side_effect=AssertionError("read whole log")):
        self.assertEqual(serverctl.tail_file(log, 2), "line 59999\nline 60000")
    size = log.stat().st_size
    self.assertEqual(serverctl.read_new_log(log, size), ("", size))
    with open(log, "a", encoding="utf-8") as fh:
        fh.write("line 60001\n")
    text, offset = serverctl.read_new_log(log, size)
    self.assertEqual(text, "line 60001\n")
    self.assertGreater(offset, size)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_serverctl -v`
Expected: FAIL.

- [ ] **Step 3: Implement in `serverctl.py`**

- Delete the local `_windows_make_kill_job` implementation; in `cmd_keep` call `proctree.windows_make_kill_job()`, wrap `proc.wait()` in `finally: proctree.close_kill_job(job)`; keep `stop_proc(proc, timeout)` forwarding to `proctree.stop_popen(proc, timeout)`. Check the bool result of `stop_proc` in all failure cleanup paths. If cleanup fails, keep the state file and print `serverctl.py: process <pid> did not stop; run serverctl.py stop` (combined with the original error if any).
- `wait_ready`: after HTTP success, call `proc.poll()` again and raise `CtlError(f"serve.sh exited with code {rc} before it was ready")` when it is not None; poll once more with the exit check so health-then-exit fails. Catch `http.client.HTTPException` in `http_ok`.
- `state_alive`: if state has an identity/stamp value and the current stamp cannot be read or mismatches, return False; only accept missing identity when the saved format truly has none.
- Add atomic lock: create `state_dir()/start.lock` with `O_CREAT|O_EXCL` containing the current PID as a plain decimal string before creating the log/spawning; if it exists, read the PID and if alive fail with `another serverctl.py start is in progress` leaving the live lock; if dead remove it and retry once; release only the lock this process created in `finally`.
- Parse `start` args: scan all tokens before a literal `--` and extract every `--wait-timeout SECS` pair; reject duplicates with a usage error (`--wait-timeout given more than once`, exit 2), missing/non-numeric/non-positive values as today; forward all other tokens in order, and keep the literal `--` plus every token after it in `serve_args` unchanged. `start --help` alone still prints serverctl help.
- Add `read_new_log(path, offset) -> (text, new_offset)` (seek to offset, read new bytes) and `tail_file(path, lines, max_bytes=65536)` reading from the end (no full-file read, no trailing newline added); use `read_new_log` in `wait_ready`/startup polling and `tail_file` in `cmd_logs`. Keep the existing human `status` and `logs` output and exit codes unchanged.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_serverctl -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add serverctl.py tests/test_serverctl.py
git commit -m "Fix: harden serverctl locking, cleanup, and log reads"
```

---

### Task 15: Harden `smoke.py`

**Files:**
- Modify: `smoke.py`
- Modify: `tests/test_smoke.py`

**Interfaces:**
- Consumes: `proctree.start_popen`/`stop_popen`/`snapshot_descendants` from Task 9.
- Produces: `--probe-timeout SECS` (default 3600, min 1) used only for the probe subprocess; `--timeout` remains readiness timeout; `tail_file(path, lines, max_bytes=65536) -> str` and `read_new_log(path, offset) -> (text, new_offset)` in `smoke.py`; `stop_server(proc, known_pids=()) -> bool` forwarding to `proctree.stop_popen(proc, 8, known_pids=known_pids)`; cleanup failure reported.

- [ ] **Step 1: Write failing tests in `tests/test_smoke.py`**

Add `from unittest import mock` to the imports. Update the existing `test_probe_timeout_stops_server` to pass `--timeout 10 --probe-timeout 1` and keep expecting `probe.py timed out after 1 seconds`. Add these tests to `SmokeTest` (reuse `run_smoke`, `free_port`, `server_pid`, `assert_dead`, `assert_clean`, `self.root`):

```python
def test_probe_timeout_is_separate_from_ready_timeout(self):
    r = self.run_smoke("--port", str(free_port()), "--timeout", "2",
                       "--probe-timeout", "1", env={"FAKE_PROBE_MODE": "slow"})
    self.assertEqual(r.returncode, 1, r.stderr)
    self.assertIn("smoke.py: probe.py timed out after 1 seconds", r.stderr)
    self.assertIn("--- serve.sh output ---", r.stderr)
    self.assert_dead(self.server_pid())
    self.assert_clean()

def test_probe_timeout_help_and_validation(self):
    h = self.run_smoke("--help")
    self.assertEqual(h.returncode, 0, h.stderr)
    self.assertIn("--probe-timeout", h.stdout)
    r = self.run_smoke("--probe-timeout", "0")
    self.assertEqual(r.returncode, 1, r.stderr)
    self.assertIn("smoke.py: --probe-timeout must be at least 1", r.stderr)
    self.assertFalse(self.serve_args.exists())
    self.assertFalse(self.probe_args.exists())

def test_tail_file_is_bounded(self):
    log = self.root / "big.log"
    log.write_text("".join(f"line {i}\n" for i in range(80000)), encoding="utf-8")
    with mock.patch.object(Path, "read_text", side_effect=AssertionError("read full log")):
        self.assertEqual(smoke.tail_file(log, 2), "line 79998\nline 79999")
    size = log.stat().st_size
    with open(log, "a", encoding="utf-8") as fh:
        fh.write("after\n")
    self.assertEqual(smoke.read_new_log(log, size), ("after\n", log.stat().st_size))
    self.assertEqual(smoke.read_new_log(log, log.stat().st_size), ("", log.stat().st_size))

def test_wait_for_ready_failure_reads_incrementally_and_tails(self):
    log = self.root / "serve.log"
    lines = ["serving qwen4-35b-a3b at http://127.0.0.1:8080/v1"]
    lines += [f"line {i}" for i in range(5000)]
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    proc = mock.Mock()
    proc.poll.return_value = 3
    with mock.patch.object(smoke, "health_ok", return_value=False), \
         mock.patch.object(Path, "read_text", side_effect=AssertionError("read full log")):
        with self.assertRaises(smoke.SmokeError) as cm:
            smoke.wait_for_ready(log, proc, 8080, 1)
    self.assertIn("exited with code 3", str(cm.exception))
    self.assertIn("line 4999", str(cm.exception))
    self.assertNotIn("line 100\n", str(cm.exception))

def test_cleanup_failure_reports_pid(self):
    opts = smoke.parse_args(["--runs", "1"])
    proc = mock.Mock(pid=4321)
    with mock.patch.object(smoke.proctree, "start_popen", return_value=proc), \
         mock.patch.object(smoke.proctree, "snapshot_descendants",
                           return_value={4321}) as snap, \
         mock.patch.object(smoke, "wait_for_ready"), \
         mock.patch.object(smoke, "run_probe", return_value={"median_tok_s": 60.0}), \
         mock.patch.object(smoke, "stop_server", return_value=False) as stop:
        with self.assertRaises(smoke.SmokeError) as cm:
            smoke.run_smoke(opts)
    self.assertEqual(snap.call_args.args[0], proc.pid)
    self.assertEqual(stop.call_args.args, (proc, {4321}))
    self.assertIn("serve.sh did not stop after kill (pid 4321)", str(cm.exception))
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_smoke -v`
Expected: FAIL in the new tests.

- [ ] **Step 3: Implement in `smoke.py`**

Add `probe_timeout: int = 3600` to `Options`, usage, and `parse_args` (validate integer 1..86400 with `--probe-timeout must be at least 1` for 0 and `--probe-timeout needs a value` when missing); use it in `run_probe` subprocess timeout while `--timeout` remains in `wait_for_ready`. Add local helpers `tail_file(path, lines, max_bytes=65536)` (seek from the end, return up to `lines` lines joined by `\n` with no trailing newline) and `read_new_log(path, offset)` (return new text and new byte offset); use incremental reading in `wait_for_ready` and `tail_file` for failure excerpts in `wait_for_ready`/`run_smoke` so polling never calls `read_log`/`Path.read_text` on the full log. Keep these two helpers local to `smoke.py` rather than importing `serverctl.py`; smoke stays standalone and test trees copy only smoke/proctree/presets. Use `proctree.start_popen`, capture `known = proctree.snapshot_descendants(proc.pid)`, change `stop_server(proc, known_pids=())` to forward to `proctree.stop_popen(proc, 8, known_pids=known_pids)`, and call `stop_server(proc, known)` positionally in `run_smoke`; if stop fails, raise `SmokeError(f"serve.sh did not stop after kill (pid {proc.pid})")`, combined with any primary error as today. Keep output text/JSON keys unchanged except help.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_smoke -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add smoke.py tests/test_smoke.py
git commit -m "Fix: separate smoke probe timeout and bound log polling"
```

---

### Task 16: Shared hermetic test helpers and portability

**Files:**
- Modify: `tests/test_lib.py` (helper regression tests only)
- Modify: `tests/test_build.py`, `tests/test_depth.py`, `tests/test_doctor.py`, `tests/test_download.py`, `tests/test_paired.py`, `tests/test_presets.py`, `tests/test_probe.py`, `tests/test_serve.py`, `tests/test_serverctl.py`, `tests/test_smoke.py`, `tests/test_table.py`, `tests/test_vocab.py`, `tests/test_strata_vocab.py`

**Interfaces:**
- Consumes: all prior tasks' test files and the `tests/helpers.py` contract created in Task 1 (`REPO_ROOT`, `BASH`, `VOCAB_SHA256`, `SHARED_PRESETS`, `DEFAULT_PRESET`, `FAST_PRESET`, `SLOW_PRESET`, `CARD_LIMITS`, `free_port`, `write_stub`, `copy_rtx_tree`).
- Produces: no new helper names; migrates every test module to the Task 1 helpers and `VOCAB_SHA256`.

- [ ] **Step 1: Add helper regression tests**

In `tests/test_lib.py`, reuse the existing `LibTest` fixture and add:

```python
def test_shared_helpers_ignore_environment_presets(self):
    with mock.patch.dict(os.environ, {"QWEN4_PRESETS_FILE": "/does/not/exist"}):
        self.assertEqual(helpers.SHARED_PRESETS[0]["name"], helpers.DEFAULT_PRESET)
        self.assertIn("REF_FREE_MIB", helpers.CARD_LIMITS)

def test_copy_rtx_tree_includes_shared_lib(self):
    tree = helpers.copy_rtx_tree(self.tmp)
    self.assertTrue((tree / "rtx-3060" / "lib.sh").is_file())
    self.assertTrue((tree / "rtx-3060" / "serve.sh").is_file())

def test_free_port_and_write_stub(self):
    port = helpers.free_port()
    self.assertGreater(port, 0)
    stub = helpers.write_stub(self.bin, "stub", "#!/bin/sh\necho ok\n")
    self.assertTrue(stub.is_file())
    self.assertEqual(stub.read_bytes(), b"#!/bin/sh\necho ok\n")
```

Portability is verified by the Linux + Windows CI matrix in Task 17, not by source-text scanning.

- [ ] **Step 2: Confirm the helper contract baseline**

Run: `python3 -m unittest tests.test_lib -v`
Expected: PASS (Task 1 already defines the contract; these tests guard it while test modules migrate).

- [ ] **Step 3: Refactor tests onto the Task 1 helpers**

Do not redefine the helper contract from Task 1; use it as-is. Replace duplicated `free_port`/stub helpers and `exec python` in test stubs with the shared helpers and `sys.executable`; use `helpers.BASH` in every test module; guard POSIX-only symlink/ln tests with `@unittest.skipIf(os.name == "nt" and not shutil.which("ln"), "needs ln")`; make Windows `tasklist` parsing compare integer PIDs exactly. Move `VOCAB_SHA` to `helpers.VOCAB_SHA256` and update both vocab tests. Use `helpers.copy_rtx_tree` in serve/doctor/build tests so `lib.sh` is present. Keep all existing test behavior and coverage.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest discover -s tests`
Expected: all tests PASS (live test skipped when no server); no collection errors on missing `lib.sh` copies.

- [ ] **Step 5: Commit**

```bash
git add tests
git commit -m "Test: share hermetic test helpers and remove portability traps"
```

---

### Task 17: Add cross-platform CI workflow

**Files:**
- Create: `.github/workflows/ci.yml`
- Create: `tests/test_repo_checks.py`

**Interfaces:**
- Consumes: all checks above (`bash -n`, presets validate, table check, unit suite).
- Produces: a CI workflow that runs on push and pull requests for Ubuntu and Windows, plus a regression test reading it.

- [ ] **Step 1: Write the failing test**

Create `tests/test_repo_checks.py` with `RepoChecksTest(unittest.TestCase)`:

```python
def test_ci_runs_linux_and_windows_and_all_checks(self):
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    for needle in ("ubuntu-latest", "windows-latest", "bash -n rtx-3060/*.sh",
                   "python presets.py --validate", "python table.py --check",
                   "python -m unittest discover -s tests"):
        self.assertIn(needle, text)
```

Run: `python3 -m unittest tests.test_repo_checks -v`
Expected: FAIL because the workflow file does not exist.

- [ ] **Step 2: Create `.github/workflows/ci.yml`**

```yaml
name: ci
on:
  push:
  pull_request:
jobs:
  test:
    strategy:
      fail-fast: false
      matrix:
        os: [ubuntu-latest, windows-latest]
    runs-on: ${{ matrix.os }}
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - name: Compile Python
        shell: bash
        run: python -m py_compile *.py
      - name: Bash syntax
        shell: bash
        run: bash -n rtx-3060/*.sh
      - name: Presets validate
        shell: bash
        run: python presets.py --validate
      - name: Table check
        shell: bash
        run: python table.py --check
      - name: Unit tests
        shell: bash
        run: python -m unittest discover -s tests -v
```

- [ ] **Step 3: Verify locally**

Run: `python3 -m unittest tests.test_repo_checks -v && bash -n rtx-3060/*.sh && python3 -m py_compile *.py && python3 presets.py --validate && python3 table.py --check && python3 -m unittest discover -s tests`
Expected: all exit 0, unittest reports OK with 1 skipped live test. Inspect YAML indentation/commands carefully; report that actual GitHub-hosted runs cannot be executed locally.

- [ ] **Step 4: Commit**

```bash
git add .github/workflows/ci.yml tests/test_repo_checks.py
git commit -m "Test: add Linux and Windows CI workflow"
```

---

### Task 18: Documentation, terminal UX, and visual polish

**Files:**
- Modify: `README.md`, `rtx-3060/README.md`, `CONTRIBUTING.md`, `.gitignore`
- Modify: `rtx-3060/serve.sh`
- Modify: `docs/superpowers/specs/2026-12-31-rtx3060-audit-fixes.md`
- Modify: `docs/superpowers/plans/2026-12-31-rtx3060-audit-fixes.md`
- Modify: `tests/test_presets.py`, `tests/test_serve.py`, `tests/test_table.py` (help/prose assertions)

**Interfaces:**
- Consumes: actual JSON keys from `serve.sh --dry-run --json`, doctor disk floor (`40` GB), Python 3.7+ floor, and `--probe-timeout` flags from Tasks 12/15.
- Produces: accurate docs, wrapped prose <= 110 columns (except generated table blocks/code fences), decision table + ASCII OOM flow, aligned `serve.sh --help` columns (HELP1), archive banners on old docs, `.gitignore` additions.

- [ ] **Step 1: Write failing doc/help tests**

Add `import re` and this test to `tests/test_serve.py` (reuse `self.run_serve`, `DEFAULT_PRESET`):

```python
def test_help_has_aligned_preset_columns(self):
    r = self.run_serve("--help")
    self.assertEqual(r.returncode, 0, r.stderr)
    self.assertRegex(r.stdout, r"preset\s+window\s+KV\s+n-max\s+batch\s+MoE cache\s+fast-prefill")
    p = DEFAULT_PRESET
    self.assertRegex(r.stdout,
                     rf"(?m)^\s*{re.escape(p['name'])}\s+{p['ctx']:,}\s+{re.escape(p['kv'])}\b")
```

Update `make_serve_tree` in `tests/test_presets.py` (lines 39-44) to also copy `ROOT / "rtx-3060" / "lib.sh"` to `rtx / "lib.sh"` before running `serve.sh`. Then update the existing parity loop in `tests/test_presets.py` (around lines 250-260, using its `run_serve_help(tmp, text)` helper and `data` list) from the prose assertions to aligned-row assertions:

```python
for i, p in enumerate(data):
    row = next(line for line in r.stdout.splitlines()
               if line.strip().startswith(p["name"] + " "))
    self.assertIn(f"{p['ctx']:,}", row)
    self.assertIn(p["kv"], row)
    self.assertIn(str(p["nmax"]), row)
    if i == 0:
        self.assertIn("(default)", row)
    if p["fast_cache"] > 0:
        self.assertIn(f"{p['fast_cache']:,}", r.stdout)
        self.assertIn(f"{p['fast_batch']:,}", r.stdout)
```

Keep the Python-vs-shell parity assertion and the `Presets from ...`/invalid-table cases unchanged.

Add `import shutil` to `tests/test_table.py` (`subprocess` and `sys` were added in Task 13) and add these tests to `TableTest` (reuse `ROOT`, `call_main`, `write_synced_readme`, `self.root`):

```python
def test_repo_docs_and_gitignore_are_current(self):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    rtx_readme = (ROOT / "rtx-3060" / "README.md").read_text(encoding="utf-8")
    docs = readme + "\n" + rtx_readme
    self.assertIn("free_vram_mib", readme)
    self.assertNotIn("cache, flags", readme)
    for text in ("--probe-timeout", "Python 3.7+"):
        self.assertIn(text, docs)
    contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    self.assertIn("--preset PRESET", contributing)
    self.assertIn("QWEN4_PRESETS_FILE", contributing)
    r = subprocess.run([sys.executable, str(ROOT / "table.py"), "--check"], cwd=str(ROOT),
                       capture_output=True, text=True)
    self.assertEqual(r.returncode, 0, r.stderr)
    if shutil.which("git") and (ROOT / ".git").exists():
        for name in ("paired.json", "model.part", "model.part.0", "model.gguf.verified"):
            g = subprocess.run(["git", "check-ignore", "-q", name], cwd=str(ROOT))
            self.assertEqual(g.returncode, 0, name)

def test_check_accepts_placeholder_and_rejects_stale_contributing_preset(self):
    self.write_synced_readme()
    contributing = self.root / "CONTRIBUTING.md"
    contributing.write_text("Run ./rtx-3060/serve.sh --preset PRESET\n", encoding="utf-8")
    code, _, err = self.call_main(["--check"])
    self.assertEqual(code, 0, err)
    contributing.write_text("Run ./rtx-3060/serve.sh --preset stale\n", encoding="utf-8")
    code, _, err = self.call_main(["--check"])
    self.assertEqual(code, 1)
    self.assertIn("CONTRIBUTING.md", err)
    self.assertIn("stale", err)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_serve tests.test_table -v`
Expected: FAIL in the new help/docs tests.

- [ ] **Step 3: Implement docs and help**

- `serve.sh` `show_help`: keep the header comment block behavior, then print an aligned table header `preset window KV n-max batch MoE cache fast-prefill` using `printf '  %-6s %-8s %-5s %-6s %-7s %-10s %s\n' ...`; show each preset's name, `$(num ctx)`, KV, n-max, batch (`default` when 0), MoE cache, and fast cache/batch (`-` when none), with `(default)` after the first row's values. Keep existing preset names/values and `--help` exit 0 behavior; update the prose help assertions in `tests/test_presets.py` to the aligned-row assertions above.
- `README.md` / `rtx-3060/README.md`: replace stale serve JSON key list with the exact key list from the spec; update disk guidance to 40 GB official / about 60 GB both models, keep the exact phrase `Python 3.7+` (tested 3.11), doctor fast-prefill sizing, and `--probe-timeout` where paired/smoke are documented; note `QWEN4_MEMINFO`/`QWEN4_DOCTOR_MEMINFO` as test-only overrides in code comments (not user docs). Wrap long prose lines to <= 110 chars; add a concise "Which preset?" decision table and an ASCII OOM step-down flow; describe `serve.sh --help` as the same presets/values with aligned columns.
- `CONTRIBUTING.md`: replace hardcoded `--preset 64k` with the exact placeholder `--preset PRESET`; mention `QWEN4_PRESETS_FILE` for table exceptions; wrap long prose.
- `.gitignore`: add `/paired.json`, `*.part`, `*.part.[0-9]*`, `*.verified`.
- Old spec/plan: add a top archive banner (`> Status: archived; implemented in commits ...; superseded by 2027-01-01 full-audit spec/plan`), replace stale "Nothing is pushed" note with historical wording, and mark old plan task checkboxes `[x]`. Do not alter historical findings/data.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_serve tests.test_presets tests.test_table -v && python3 table.py --check && python3 presets.py --validate`
Expected: PASS and tables current. Manually inspect rendered Markdown headings/tables for alignment; note this is a docs/CLI visual check, not a browser screenshot.

- [ ] **Step 5: Commit**

```bash
git add README.md rtx-3060/README.md CONTRIBUTING.md .gitignore rtx-3060/serve.sh \
  docs/superpowers/specs/2026-12-31-rtx3060-audit-fixes.md \
  docs/superpowers/plans/2026-12-31-rtx3060-audit-fixes.md \
  tests/test_serve.py tests/test_presets.py tests/test_table.py
git commit -m "Docs: refresh guides and align terminal help output"
```

---

## Final Verification Checklist

- [ ] `bash -n rtx-3060/*.sh`
- [ ] `python3 -m py_compile *.py`
- [ ] `python3 presets.py --validate`
- [ ] `python3 table.py --check`
- [ ] `python3 -m unittest discover -s tests` (all pass, live test skipped only when no live server)
- [ ] `git diff` review confirms no pinned constants, hashes, URLs, patch content, measured results, or card data changed.
- [ ] Review Focus items 1-5 each map to a passing regression test named in the tasks above.
