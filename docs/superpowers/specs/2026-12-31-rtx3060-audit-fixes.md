# RTX 3060 Repo Audit and 10/10 Hardening Spec

> **Status: archived; implemented in earlier commits on `master`; superseded by the 2027-01-01 full-audit [spec](2027-01-01-rtx3060-full-audit.md) and [plan](../plans/2027-01-01-rtx3060-full-audit-plan.md).**

**Date:** 2026-12-31
**Repo:** `qwen4-35b-mtp` at commit `db9d35c` (working tree clean before this audit)
**Target:** Spec, Design, Correctness and Quality at 10/10, with no regression in measured numbers or supported workflows.

## Method

Six read-only audit passes covered every tracked file: docs and card, build and download scripts, serve and env scripts,
Python tools, vocabulary and Strata data, and performance/visual review. Every finding below was then reproduced by hand
(tree-wide search plus live commands), and the clean items were verified the same way.

## File-by-file audit

| File | Verdict | Finding IDs |
|---|---|---|
| `.gitignore` | Fix | R7 |
| `CONTRIBUTING.md` | Fix | T4 |
| `LICENSE` | Clean | Apache-2.0, matches README |
| `README.md` | Fix | R3, R4, R5, R6 |
| `cards/rtx-3060.md` | Fix | T3 |
| `depth.py` | Fix | D1, D2, D3 |
| `probe.py` | Fix | P1, P2, P3, P4 |
| `table.py` | Fix | T1, T2, T3 |
| `rtx-3060/README.md` | Fix | R1, R2, W1 |
| `rtx-3060/build.sh` | Fix | B1 |
| `rtx-3060/download.sh` | Fix | L1 |
| `rtx-3060/draft_vocab.txt` | Fix | W1 |
| `rtx-3060/env.sh` | Fix | S2, W1 |
| `rtx-3060/msvc-fixes.patch` | Clean | identical to the `llama.cpp-3060` clone diff; applies and reverse-applies |
| `rtx-3060/serve.sh` | Fix | S1, S2, S3, S4 |
| `rtx-3060/strata_vocab.py` | Fix | V1 |

## Verified requirements (findings)

### depth.py

- **D1 Corpus discovery fails on this repo's layout.** `find_corpus` only checks `llama.cpp`, not `llama.cpp-3060`, in the
  repo or its parent. From `LLAMA_SERVER=<clone>/build/bin/Release/llama-server.exe` it derives `<clone>/build` (two levels
  up) instead of the tree root, because the Visual Studio layout has an extra `Release/` folder. Live result:
  `find_corpus(None)` exits "no llama.cpp source tree found", and with `LLAMA_SERVER` set to the fork build it returns
  `...\llama.cpp-3060\build`.
- **D2 A stream without a stop chunk or timings prints zeros and exits 0.** `run()` returns zero values when the server
  closes early or the final chunk lacks `timings`, so the user sees `prefill 0.0 tok/s, decode 0.0 tok/s` as if it were a
  valid measurement.
- **D3 CLI and docstring gaps.** `depth.py 0` is accepted as a depth. `--out` in a missing folder fails with a traceback
  after all the prompt work. The window error says "go `n_ctx - 512` deep at most" while the check allows `n_ctx - 256`.
  `--label` works but is not documented. Docstring lines 10 and 12 exceed the file's own line width.

### probe.py

- **P1 Argument parsing crashes or misleads.** `--runs` with no value raises `IndexError`; `--runs abc` raises
  `ValueError`; `--foo` is treated as a URL (`ValueError: unknown url type: '--foo/props'`); `--runs 0` runs zero times and
  then divides by zero on the MTP summary.
- **P2 Server errors and missing timings are uncaught.** HTTP errors or timeouts during warmup or timed runs end in a
  traceback, and a reply without `timings` raises `KeyError`.
- **P3 GPU detection and fallback paths.** Local detection uses substring matching (`h in url`), so
  `http://localhost.example.com:8080` counts as local. The fallback server list has only
  `llama.cpp/build/bin/llama-server`, not the fork's `llama.cpp-3060` paths or Windows `.exe` paths.
- **P4 Docstring overclaims.** It says the script sends "the request behind every number in the README"; it sends the
  request behind the speed table (the is_prime chat). One line is overlong.

### serve.sh and env.sh

- **S1 `--help` leaks shell code.** The header comment block ends at line 20, but help runs `sed -n '2,22p'`, so it prints
  `set -u -o pipefail`. Help also says the default `LLAMA_SERVER` is only `./llama.cpp-3060/build/bin/llama-server` and
  `--threads N (default 8)`, while the code also checks `bin/Release/llama-server.exe` and uses `min(nproc, 8)`.
- **S2 env.sh inherits positional arguments.** `serve.sh` calls `source "$HERE/env.sh"` without an argument. A call such as
  `./rtx-3060/serve.sh -- deep` leaves `$1=deep` in the script, so env.sh turns on the deep switch set on the 32k preset.
- **S3 Validation gaps.** Non-numeric or out-of-range `--port`, `--n-max`, `--threads` and `--cache` are not rejected
  (for example `--port 0`, `--n-max 0`, `--cache 70000`). A non-numeric `nvidia-smi` free-VRAM value crashes in `[ "$FREE" -ge 9000 ]`.
  A shard name such as `X-00001-of-xx.gguf` crashes in `$((10#$LAST))`. The OOM log pattern lacks `OutOfDeviceMemory`.
  The 30-minute health timeout claims 30 minutes but each failed 5-second curl adds time.
- **S4 OOM retry loop is too short.** The loop runs only 9 steps (`for step in 0 1 ... 8`). The 32k preset's cache
  (7,424 MiB) needs 14 steps of 512 MiB to reach 256 MiB before the window can step down even once; 256k (5,200 MiB) needs
  10, so neither ever reaches the window step. A `rc=2` retry without `-bs` also consumes a step.

### table.py and card

- **T1 `table.py --check` does not check README.md.** It validates cards only: a stale speed table, a missing README.md,
  or missing markers all exit 0 (`1 card, all good`). Inverted markers crash with `IndexError` in write mode.
- **T2 Zero cards pass.** With no card files, `--check` reports success and write mode writes a header-only table.
- **T3 Dead `build` machinery and non-atomic write.** `build: stock|patched` is still a required key and splits the table
  into two sections, but the fork has one card. README.md is rewritten in place instead of through a temp file and
  `os.replace`.
- **T4 CONTRIBUTING.md is stale.** It says `--check` "validates the card file"; after T1 it validates cards and that
  README.md's generated table matches.

### rtx-3060/strata_vocab.py

- **V1 Unsafe CLI and raw tracebacks.** `--help` is treated as the output file name and creates a 131,072-byte file called
  `--help`. Extra arguments are ignored. A missing `draft_vocab.txt`, unreadable source, non-numeric id, or unwritable
  output path ends in a traceback.

### build.sh and download.sh

- **B1 build.sh guards and hints.** `--jobs 0` is accepted and continues into fetch/checkout. The dirty-clone guard
  reverse-applies the MSVC patch and then treats the clone as clean without checking for other local changes. The final
  `next` hint tells the user to run a raw `hf download ...` command instead of `./rtx-3060/download.sh`.
- **L1 download.sh resume/share/disk checks.** The table-sharing fallback `ln -s` can silently copy 11.5 GB on Windows
  (Git Bash symlink emulation) and still prints "shared". An oversized `.part` file loops through retries and reports a
  misleading "connection keeps stopping" error. A failed `df` makes the free-space arithmetic fail with a shell error.
  `stat -Lc`, `sha256sum` and `df -Pk` are GNU-only; Git Bash has them, but other shells (macOS) do not.

### Vocabulary and docs

- **W1 draft_vocab.txt carries dead data.** The file has 58,765 ids but `LLAMA_DRAFT_VOCAB_N=32768` and
  `strata_vocab.py` use only the first 32,768 ids. The first 33 ids are control tokens. `env.sh` and `rtx-3060/README.md`
  describe the list as "the 32,768 most frequent tokens". Trimming to the first 32,768 lines keeps strata's output
  byte-identical: SHA-256 `9dbc21f91b07a11a20d0475bbfea98f2c9362d6ea1c51e6e85154f10eb200634` (checked before writing this
  spec).
- **R1 README typo.** `rtx-3060/README.md:136` has "by the same margin, The run also skips one MUL_MAT case" (comma
  followed by capital `The`).
- **R2 Build/log requirements and Windows notes.** `rtx-3060/README.md` line 49 omits CMake 3.18+ and a C++17 compiler.
  The log shorthand at line 53 omits that deep presets also need `QWEN4_DRAFT_UB` from the log's first line. Windows/MSVC
  support (`msvc-fixes.patch`, `Release/llama-server.exe`) is undocumented.
- **R3 Missing requirements.** Root README has no requirements block: 32 GB RAM floor (server peaks near 28 GiB,
  `serve.sh` warns below 28,000 MiB available), about 32 GB disk for the official model (52.6 GB with both), CUDA 12.4+,
  CMake 3.18+, C++17 compiler, git, curl, Python 3, and the monitor effect on free VRAM.
- **R4 Stock table vs patched headline.** The generated table row shows stock llama.cpp (68.3 / 108.1 tok/s); the
  headline shows the patched branch's 77.5 / 170.5 tok/s. Nothing next to the table explains that the patched number is
  not a second row.
- **R5 Duplicate preset table.** Root README and `rtx-3060/README.md` both list the four presets; they match today but can
  drift from each other and from `serve.sh`. Fix: keep the table in `rtx-3060/README.md` and link to it from root README.
- **R6 Windows/MSVC support missing from root docs.** Root README does not say that Windows with Git Bash and MSVC works.
- **R7 .gitignore misses JSONL output.** `depth.py --out depth.jsonl` produces files that git would track; `*.jsonl` is
  not ignored.

### Verified clean

- `table.py --check` prints `1 card, all good`; `py_compile` passes for all four Python files; `bash -n` passes for all
  four shell scripts; `build.sh --help` and `download.sh --help` do not leak shell code.
- All 37 switches exported by `env.sh` exist in the `qwen4-rtx3060` branch. Pinned model URLs, file sizes and SHA-256
  values in `download.sh` were verified against the Hugging Face repos.
- `msvc-fixes.patch` matches the diff in `llama.cpp-3060/` and reverse-applies cleanly.

## Non-goals

- No rewrite of git history (old commit subjects mention removed cards), no push to `origin` or the fork.
- No changes to `llama.cpp-3060/`, the patched branch, model files, pinned hashes, or measured numbers.
- No new runtime dependencies; tests use Python's standard library `unittest` only.
- No web UI or large visual redesign; visual and performance work beyond the fixes is listed as recommendations in the
  plan.

## Acceptance criteria

1. Every finding above is fixed by a task in the plan, with a test where the behavior is practical to exercise in seconds without a GPU, and a text/code check for docs, docstrings, OS-fallback branches and the 30-minute health deadline.
2. `python -m unittest discover -s tests -v` passes without a GPU, network, llama-server, nvidia-smi, or model weights.
3. `python table.py --check` prints `1 card, all good`; `python -m py_compile depth.py probe.py table.py rtx-3060/strata_vocab.py`
   and `bash -n` on all four shell scripts pass.
4. `strata_vocab.py` output from the trimmed `draft_vocab.txt` still has SHA-256
   `9dbc21f91b07a11a20d0475bbfea98f2c9362d6ea1c51e6e85154f10eb200634`.
5. READMEs state the real requirements and Windows/MSVC path, and contain no known typo or stale behavior claim.
6. Commits use `Fix:` / `Docs:` / `Feat:` with bullet bodies and no AI attribution footer. Nothing was pushed during that audit pass.
