# RTX 3060 12GB: Qwen4-35B-A3B on a patched llama.cpp

Qwen4-35B-A3B at UD-IQ4_XS is 17.4 GB of experts and 3.0 GB of everything else, so on a 12 GB RTX 3060 the
experts live in system RAM and llama.cpp's MoE cache keeps the ones in use on the card. On Dec 16 and 17 I
wrote new CUDA kernels and fusions for that setup and tuned the MTP draft side, and on Dec 23 I rebased them
onto llama.cpp master `b580dc116e` (Dec 22) and measured again on my RTX 3060. The build is
[sudoingX/llama.cpp, branch `qwen4-rtx3060`](https://github.com/sudoingX/llama.cpp/tree/qwen4-rtx3060), one
commit on that master. [`build.sh`](build.sh) builds it and [`serve.sh`](serve.sh) runs it with the switches
in [`env.sh`](env.sh) turned on.

## Contents

- [Run it](#run-it)
- [Preset choice](#preset-choice)
- [Out-of-memory step-down](#out-of-memory-step-down)
- [The numbers](#the-numbers)
- [Uncensored](#uncensored)
- [Strata](#strata)
- [What's in the branch](#whats-in-the-branch)
- [What it costs](#what-it-costs)

## Run it

```bash
git clone https://github.com/StanHardy/qwen4-35b-mtp && cd qwen4-35b-mtp
./rtx-3060/doctor.sh   # optional: check tools, GPU, VRAM, RAM and disk
./rtx-3060/build.sh
./rtx-3060/download.sh --uncensored
./rtx-3060/serve.sh
```

That serves the uncensored model with the default preset (256K window) as an OpenAI-compatible API at
`http://127.0.0.1:8080/v1` (model `qwen4-35b-a3b-uncensored`), and `python3 probe.py` in a second terminal
gives the one-chat number. To serve the official model instead, run `./rtx-3060/download.sh` and
`./rtx-3060/serve.sh --official`. An agent like Hermes wants a window of at least 64K, so serve a preset with
a window that size or larger. The table below is generated from `rtx-3060/presets.conf`; the first row is the
default preset, and `./rtx-3060/serve.sh --help` prints the same presets and values in aligned columns. Use a
name from the table for `PRESET` in the commands below.

The 64K-window preset was sized from the 32K and 256K memory budgets when it was added, and validated live on
Dec 31, 2026 with the uncensored model on an RTX 3060 12 GB on a shared desktop (about 10.6-11.0 GiB free
VRAM): `smoke.py --preset PRESET --uncensored` passed with a 75.3 tok/s one-probe result, and `paired.py
--preset PRESET --uncensored --runs 3` measured a 45.0 tok/s baseline and 45.4 tok/s with MTP (1.01x, 69.5%
acceptance) while the MoE cache sized itself to 3,904-4,160 MiB. Desktop load moved the numbers, so measure it
on a quiet card with `python3 paired.py --preset PRESET` or check it with `python3 smoke.py --preset PRESET`.
Both accept `--probe-timeout SECS` for the timeout of each `probe.py` run (default 3600).

<!-- preset-table:start -->
| preset | window | KV cache | MTP n-max | MoE cache on the card | Fast-prefill |
|---|---|---|---|---|---|
| `./rtx-3060/serve.sh` (256k) | 262,144 | q4_0 | 2 | 5,200 MiB | - |
| `./rtx-3060/serve.sh 32k` | 32,768 | f16 | 4 | 7,424 MiB | 4,200 MiB cache, batch 4,096 |
| `./rtx-3060/serve.sh 64k` | 65,536 | f16 | 4 | 5,200 MiB | - |
| `./rtx-3060/serve.sh 512k` | 557,056 | q4_0 | 2 | 3,150 MiB | - |
| `./rtx-3060/serve.sh 1m` | 1,048,576 | q4_0 | 2 | 500 MiB | - |
<!-- preset-table:end -->

- `doctor.sh` checks git, curl, Python 3.7+ (tested 3.11), CMake 3.18+, nvcc (CUDA 12.4+), a C++17 compiler,
  the NVIDIA GPU and free VRAM, system RAM and free disk against the limits in `rtx-3060/card.conf`, prints
  `ok`, `warn`, `fail` or `note` lines, with fixes when needed, and exits 1 if a check fails. The disk floor
  is 40 GB for one model plus the build, and about 60 GB with both models. `--json` prints the same checks as
  one JSON object (`ok`, ok/warn/note/fail counts, and `checks` entries with `name`, `status` and `message`;
  names `git`, `curl`, `python`, `cmake`, `nvcc`, `compiler`, `gpu`, `ram`, `disk`) with no human lines and
  the same exit code. `--preset NAME` adds a `preset` check (after `ram`, before `disk`) with that preset's
  window, KV cache, MTP n-max, batch, MoE cache, fast-prefill values when present, and the MoE cache and
  fast-prefill cache `serve.sh` would size for the free VRAM.
- `build.sh` clones the branch into `llama.cpp-3060/` and builds `llama-server` for CUDA arch 86, the RTX
  3060's. `--arch native` builds for the card in the machine, `--dir` puts the clone elsewhere, `--jobs`
  sets the compile jobs, `--repo URL` sets the clone source and `--ref BRANCH|COMMIT` sets the branch or
  commit to build. It needs git, CMake 3.18 or newer, a C++17 compiler (MSVC with the CUDA toolkit on
  Windows) and the CUDA toolkit 12.4 or newer, and it uses `ccache` automatically when `ccache` is on `PATH`.
  A clone that is already at the wanted commit skips `git fetch` and checkout. On Windows Git Bash, `build.sh`
  applies `msvc-fixes.patch` and builds `llama.cpp-3060/build/bin/Release/llama-server.exe`; `serve.sh` finds
  it. My builds took 13 and 25 minutes on about 6 CPU threads, the second a fresh clone from GitHub with the
  default 24 jobs.
- `download.sh` gets the 32 GB UD-IQ4_XS into `qwen4/`, checks its sha256, and picks up where it was if you
  run it again after a dropped connection. It downloads in 4 parallel range requests with per-chunk resume,
  and falls back to one stream if the server does not honor byte ranges. After a full sha256 check it writes a
  `.verified` marker next to each file; later runs skip the hash while size and mtime stay the same
  (`--no-check` skips the check and the marker). Downloads show a progress line with total size and percent,
  per-chunk percentages, speed and rough time left; `--progress-interval SECS` sets the interval (default 2; 0
  shows only start and finish) and `--quiet`/`-q` hides progress lines and the single-stream curl bar for
  scripts while errors stay on stderr. A dropped connection resumes where it stopped, with retry delays of
  3, 6, 12 and 24 seconds; each retry reports the saved bytes or chunk. If you already have the files from
  `hf download unsloth/Qwen4-35B-A3B-GGUF --include "UD-IQ4_XS/*" --local-dir qwen4`, they work as they are.
  `--uncensored` gets the uncensored model that `serve.sh` uses by default, see [below](#uncensored).
- `serve.sh` finds that build on its own, checks the card, the shards and the RAM against
  `rtx-3060/card.conf`, sizes the MoE cache to the VRAM that's free, sends one real request after the start
  and steps the cache down, then the window, if the card runs out of memory. The cache sizes above are for the
  reference free VRAM in `rtx-3060/card.conf` with nothing else on the card. With a monitor on the 3060 there
  is less free and the cache shrinks by the difference, which costs some speed. `--dry-run` prints the
  resolved engine, GPU, model, URL, cache, switch source and full command, then exits without starting the
  server; `--dry-run --json` prints the same resolved configuration as one JSON object for scripts (`--json`
  requires `--dry-run`; keys `engine`, `version`, `gpu`, `free_vram_mib`, `model`, `url`, `preset`, `ctx`,
  `kv`, `mtp`, `n_max`, `threads`, `cache_mib`, `fast_prefill`, `stock`, `mode`, `switches`, `warnings`,
  `host`, `port`, `model_name`, `uncensored`, `api_key_source`, `api_key_path`, `api_key_env`, `log_dir`,
  `log_keep` and `command`). Each start prints `loading waiting for /health...` with periodic elapsed-time
  updates and the last log line while it waits (`--start-timeout SECS`, default 1800), and prints the `log:`
  and `latest:` paths; `--log-keep N` (default 10 or `QWEN4_LOG_KEEP`, 1 to 1000) removes old
  `serve3060_*.log` files and `latest.log` links live to the newest log.
- `--fast-prefill` works on presets that have a fast-prefill cache in `rtx-3060/presets.conf`
  (`./rtx-3060/serve.sh --help` and the table above list them): it sets the base MoE cache to that preset's
  fast-prefill cache, which shrinks with free VRAM like the other presets unless `--cache` is given, and
  passes that preset's fast-prefill batch size before extra args. Both values come from the preset row in
  `rtx-3060/presets.conf`. On the 32K preset, a 30K prompt then reads at 1,500 tok/s (20 s) instead of 694
  tok/s (43 s), and decode there is 124.4 instead of 148.3 tok/s. `serve.sh` binds `127.0.0.1` by default;
  with `--host` on another interface it warns that anyone who can reach the port can use the model unless
  `--api-key-file PATH` or `--api-key-env VAR` is set. `--api-key-file` passes llama-server's `--api-key-file`
  (the secret stays in the file); `--api-key-env` reads that environment variable and passes it as
  `LLAMA_API_KEY`; both are mutually exclusive, inherited `LLAMA_API_KEY`/`LLAMA_ARG_API_KEY_FILE` values are
  cleared so only these flags turn auth on, and the secret stays out of logs and dry-run output.
- `--stock` runs the same preset with every switch off, and with `LLAMA_SERVER` pointing at a stock
  llama-server it runs stock llama.cpp the same way. `--no-mtp` turns MTP off, and `./rtx-3060/serve.sh
  --help` lists the rest: `--dry-run`, `--dry-run --json`, `--fast-prefill`, `--start-timeout`,
  `--api-key-file`, `--api-key-env`, `--log-keep`, `--n-max`, `--cache`, `--threads` (default
  `min(nproc, 8)`), `--no-bs`, `--host`, `--port`, `--model`, and extra llama-server flags after `--`.
- `serverctl.py` runs serve.sh in the background: `python3 serverctl.py start [--wait-timeout SECS] [serve.sh
  args...]` detaches it, waits for the serving line and `/health` 200, and prints the pid, URL and log path;
  `status` exits 0 when healthy and 1 when stopped or unhealthy; `stop [--timeout SECS]` stops the whole
  process tree (idempotent); `logs [--lines N]` prints the log path and tail. State (`server.json`) and log
  (`server.log`) live in `QWEN4_SERVERCTL_DIR` (default `~/.cache/qwen4-35b-mtp/serverctl`).
- `smoke.py` is the opt-in live smoke test: it starts serve.sh, waits for the serving line and `/health` 200,
  runs `probe.py`, stops the whole process tree and checks cleanup. Options: `--preset`, `--port`, `--runs`,
  `--uncensored`, `--official`, `--fast-prefill`, `--model`, `--timeout`, `--probe-timeout` and `--json`. Unit
  tests use stubs; the live test is skipped unless `QWEN4_LIVE_SMOKE=1`.
- `presets.py` is the CLI for the shared preset file: `python3 presets.py --validate` checks it, `--list`
  prints the preset names, `--json` prints every row as JSON (`--name NAME --json` prints one row), and
  `--file PATH` reads another table. `QWEN4_PRESETS_FILE` sets another path for `presets.py`, `serve.sh`,
  `paired.py`, `smoke.py` and `doctor.sh --preset`; `table.py` keeps using `rtx-3060/presets.conf`.
- To run llama-server yourself, the first two lines of `serve.sh`'s log are the switches to source (`source
  rtx-3060/env.sh short`, or `QWEN4_DRAFT_UB=<ubatch> source rtx-3060/env.sh deep` past 32K) and the full
  llama-server command.

### Preset choice

| Need | Pick |
|---|---|
| Default agent and chat work on 12 GB | the default preset (first table row, 256K window) |
| Faster prompt prefill on a smaller window | a preset whose table row shows a fast-prefill cache (`--fast-prefill`) |
| Longest context, accepting a smaller MoE cache and slower decode | a 512K-window or 1M-window preset |
| Less free VRAM (for example, a monitor on the card) | any preset; `serve.sh` shrinks the MoE cache by the difference |

### Out-of-memory step-down

When llama-server exits with a GPU memory error, `serve.sh` retries with smaller settings:

```text
start with the chosen preset and MoE cache
  |
  +-- server runs out of GPU memory?
        |
        +-- yes and cache > 256 MiB: cache = max(256, cache - 512), retry
        |
        +-- yes and window > 16,384: window = max(16,384, window - 16,384), retry
        |
        +-- yes and cache = 256 MiB and window = 16,384: stop and show the log
```

## The numbers

My RTX 3060 on Dec 23, one chat with `probe.py`'s request (median of 3 after a warmup), 32,768 window, f16
K/V, MTP n-max 4 and `-bs` everywhere:

| llama.cpp | setup | tok/s |
|---|---|---|
| master `b580dc116e` | `-cmoe`, MoE cache 6,912 MiB, 8 threads | 108.1 |
| master | `--moe-cache-fit`, which picked 5,381 MiB, `-ub 8192` and 12 threads | 107.6 |
| master | `-ncmoe 40`, the MTP layer's experts on the card, cache 6,400 MiB | 116.1 |
| this branch | `./rtx-3060/serve.sh`, cache 7,424 MiB | **170.5** |

- That's 1.58x master with the same flags and 1.47x the best stock setting I found. Across server starts
  master ran 105.1 to 108.1 tok/s at those flags and the branch 167.4 to 170.5.
- With MTP off the branch runs 77.5 tok/s against master's 68.3, and at n-max 6 157.7 against 95.5, both times
  with master's exact reply.

A long prompt with six vault codes hidden from 3% to 97% of the way through and a question at the end, every
run found all six:

| window | prompt | branch decode | branch prefill | master decode | master prefill |
|---|---|---|---|---|---|
| 32,768 | 29,954 | 148.3 tok/s | 694 tok/s (43 s) | 100.1 tok/s | 670 tok/s (45 s) |
| 262,144 | 256,585 | 101.9 tok/s | 1,166 tok/s (3.7 min) | 58.5 tok/s | 1,282 tok/s (3.3 min) |
| 557,056 | 524,527 | 74.0 tok/s | 997 tok/s (8.8 min) | 40.4 tok/s | 666 tok/s (13.1 min) |
| 1,048,576 | 1,033,591 | 36.7 tok/s | 700 tok/s (24.6 min) | doesn't load | |

- Master at 256K and 512K ran its own `--moe-cache-fit`, which picked a 1,996 MiB cache with `-ub 4096` at
  256K and 1,836 MiB with `-ub 1024` at 512K, 12 threads both times. At 256K it reads the prompt 10% faster
  than the branch and decodes at 57% of its speed, at 512K it reads at 67% of the branch's speed and decodes
  at 55%.
- Master doesn't open the 1M window on this card. Its `--moe-cache-fit` gives up there, and with the branch's
  1M flags, or with `-ub 512` and a 256 MiB cache, it runs out of memory reserving its compute buffers, 3,547
  and 2,515 MiB.

## Uncensored

```bash
./rtx-3060/download.sh --uncensored
./rtx-3060/serve.sh
```

The uncensored model is the default for `serve.sh`; `--uncensored` is accepted for compatibility, and
`--official` serves the official model. The model is [OS-Software's Heretic
v3](https://huggingface.co/OS-Software/Qwen4-35B-A3B-Uncensored-Heretic-v3-GGUF) of Qwen4-35B-A3B in the same
UD-IQ4_XS, with MTP built in. It runs on the same build and presets (`./rtx-3060/serve.sh PRESET`), shows up
as `qwen4-35b-a3b-uncensored` in the API, and shares its 11.5 GB n-gram table with the official model, so
having both takes 52.6 GB of disk (`doctor.sh` asks for about 60 GB free with both models).

Both on my RTX 3060 on Dec 24, same build and flags:

| | official | uncensored |
|---|---|---|
| eight everyday questions, answered to the end | 120.4 tok/s | 122.2 tok/s |
| time for all eight | 109.6 s | 84.9 s |
| `probe.py`, one chat, two starts | 168.0 and 159.9 tok/s | 150.4 and 150.9 tok/s |
| the same chat, MTP off | 77.3 tok/s | 77.2 tok/s |
| the same chat with a 256K window | 123.6 tok/s | 121.4 tok/s |
| 30K deep | 140.2 tok/s | 138.1 tok/s |
| 256K deep | 101.9 tok/s (Dec 23) | 101.8 tok/s |

- With MTP off the two are the same speed, so what's left is how often MTP's drafts fit the text. Question by
  question the uncensored model is 3.4% slower on average, from 10% slower on `probe.py`'s chat to 2% faster
  on an LRU cache.
- It finishes the eight questions 23% sooner because it thinks less: 37% less thinking text, and answers about
  as long.
- It found all six codes in the 30K and 256K prompts, and the Python I ran from both models passed its tests.
- OS-Software counts 2 refusals in 208 prompts against 206 for the official model, on the bigger UD-Q4_K_XL. I
  didn't measure refusals. It does what it's told, so set your own limits before you hand it tools or other
  people's prompts.

## Strata

[Strata](https://github.com/Niko1221/Strata) is a separate engine for MoE models bigger than the card, and it
runs this same GGUF. On the same machine on Dec 23, Strata 0.2.40 with this folder's 32K draft list and its
RTX 30 feature set:

| | one chat | 30K deep | 1M deep | 1M prompt read in |
|---|---|---|---|---|
| Strata 0.2.40 | 128.4 tok/s | 103.7 tok/s | 83.9 tok/s | 12.8 min |
| this branch | 170.5 tok/s | 148.3 tok/s | 36.7 tok/s | 24.6 min |

<details>
<summary>Strata measurement details</summary>

So for chats up to 32K the branch is the faster one here, and for long documents Strata is, 2.3x the branch's
decode at 1M deep. On Dec 17, on a machine with an i5-12400F, Strata 0.2.33 rebuilt with its long-context
kernels for sm_86, which every release since 0.2.37 builds in, beat the branch at every depth with the same
draft list: 179.0 against 164.3 tok/s in one chat, 155.2 against 148.4 at 30K deep, and 97.4 against 35.6
tok/s at 1M deep with the prompt read in 15.1 min against 28.3. The Dec 17 build ran the same on both
machines, 164.3 and 163.7 tok/s, while Strata, a newer release here, ran slower at short context and read the
1M prompt faster. Strata computes part of the missed experts on the CPU, and this machine runs the server on
about 6 threads of a Zen 2 Threadripper PRO 3945WX against the i5's 12, with RAM reads at 55.9 GB/s against
75.4. Sending all the missed experts over PCIe instead made Strata slower here, 103.8 against 122.5 tok/s, so
its CPU matters and the branch's barely does.

- Strata installs with its own script from its releases, and the first launch prepares about 27 GB of its own
  files from the GGUF.
- RAM: Strata took 32.3 GiB at 32K and 43.0 GiB at 1M, the branch up to 27.7 and 25.2 GiB.
- `suffix-draft=0` and `lookup-max-t=0` turn off Strata's other drafters so MTP alone drafts, as in the
  branch. Strata's replies change from run to run on a 12 GB card, and its log says why: ADAPT_FETCH, on by
  default below 16 GB, doesn't give bit-for-bit the same text.

</details>

```bash
python3 rtx-3060/strata_vocab.py     # writes rtx-3060/draft_vocab_32k.bin
STRATA_RTX30_Q4_EXACT=1 strata launch --family qwen4-35b-a3b --model ud-iq4_xs \
  --model-path qwen4/UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf \
  --context 32k --kv fp16 --parallel 1 --mtp on --drafting mtp --vision off \
  --set mtp-draft-vocab=$PWD/rtx-3060/draft_vocab_32k.bin --set suffix-draft=0 --set lookup-max-t=0
```

For the 1M window, which keeps 16,384 tokens of K/V on the card and the rest in RAM:

```bash
STRATA_RTX30_Q4_EXACT=1 STRATA_SELECT_LONG=1 STRATA_TOPK_MULTI=1 STRATA_SCORES_DX=1 STRATA_SELECT_TWO_PASS=1 \
strata launch --family qwen4-35b-a3b --model ud-iq4_xs \
  --model-path qwen4/UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf \
  --context 1048576 --kv int8 --parallel 1 --mtp on --drafting mtp --vision off --set spec=3 \
  --set mtp-draft-vocab=$PWD/rtx-3060/draft_vocab_32k.bin --set kv-resident=16384 \
  --set conversation-spill-mib=0 --set suffix-draft=0 --set lookup-max-t=0
```

## What's in the branch

A stock decode cycle on the 3060 (Nsight Systems, MTP n-max 5, Dec 16) took 43.3 ms for 4.68 tokens: 31.5 ms
of verify pass, 7.1 ms for five draft heads scoring the full 248,320-token vocabulary, 3.2 ms for the MTP
layer's experts on the CPU, because the draft has no MoE cache and `-cmoe` keeps them in RAM, and 6.5 ms with
the GPU idle. The branch goes after each part, in the groups `env.sh` sets:

- **Draft side:** the MTP head scores the 32,768 token ids in `draft_vocab.txt` (the first 33 are control
  ids), the MTP layer's weights move to the card, the draft attends its newest 32K cells kept in a ring and
  gets its own scheduler. The full model still verifies every draft.
- **Experts:** the shared expert runs while the MoE cache copies the missed experts in over PCIe, and the
  expert matvecs take a swapped grid, 4 rows per warp at the verify width and whole rows per warp for one
  token.
- **Verify-width matmuls:** few-row MMQ for the dense layers at 5 tokens, with a register cap and 8 rows per
  warp.
- **Fusions:** the hyper-connection mix, the gated norm, the shared expert's gate with its SwiGLU, small-K
  matmuls with every lane busy (`hc_up` ran at 28% of the card's bandwidth) and one cached CUDA graph per
  graph shape.
- **Deep context:** a decode indexer kernel that reads the quantized pooled keys in place, exact top-k
  kernels, a chunked top-k for prompt batches and quantized K/V converted inside flash attention instead of a
  whole f16 copy. They shrink the compute buffers enough for 12 GB to hold the whole 1M window with MTP on,
  where master runs out of memory before it starts.

One chat after each change, Dec 16-17 on master `3f4c934`, 32,768 window, n-max 4:

| step | tok/s |
|---|---|
| stock, MoE cache 6,912 MiB | 110.1 |
| 32K draft head, MTP layer on the card | 133.6 |
| draft attention window, second scheduler | 136.1 |
| MoE cache 7,424 MiB | 139.7 |
| expert kernels and the decode fusions | 158.5 |
| verify-width matmuls, a CUDA graph per shape | 164.4 |

- Every kernel switch was checked op by op against the same build with the switch off. On my RTX 3060
  `test-backend-ops` passes 13,045 of 13,047 cases of the ops the branch touches with the switches off, on and
  with every check mode on, 0 differences. The two that fail are flash-attention cases with the `n_kv_max`
  hint that unpatched master fails on the 3060 by the same margin. The run also skips one MUL_MAT case, f32
  with permuted batches, that aborts on unpatched master too.
- The CPU does little in this setup, since `--moe-cache-cpu-share 0` copies every missed expert to the card
  and computes it there: the 32K-window preset ran 168.3 tok/s with 6 threads against 167.4 with 8.

## What it costs

- **VRAM:** the 32K-window preset fills the card, 11,535 MiB after the start and up to 11,663 MiB in a
  request, where master with its 6,912 MiB cache takes 10,459 MiB and up to 10,525. Nothing else fits next to
  it.
- **System RAM:** 17.4 GB of experts live there in pinned memory. The server took 18.4 GiB after the start,
  22.3 and 27.7 GiB after the 32K requests in two starts and 25.2 GiB after the 1M prompt, so 32 GB of RAM is
  the floor, and `serve.sh` warns below the RAM limit in `rtx-3060/card.conf`.
- **The draft side changed.** The MTP head scores only the 32,768 token ids in
  [`draft_vocab.txt`](draft_vocab.txt) (the first 33 are control ids), counted over wikitext-2 train and 24 MB
  of llama.cpp sources, never the test prompts. The full model verifies every draft, so a token outside the
  list costs a rejected draft and never a wrong token.
- **Text:** greedy replies to the short chat change between server starts even on master, which wrote three
  different replies in four starts with the same flags, and the branch with every switch off wrote the same
  three. With MTP off and at n-max 6 the branch wrote master's replies byte for byte in every start, and at
  n-max 4 its 30K recall answer matched master's word for word, and in the last pair of starts its short-chat
  reply did too, while two earlier starts wrote a fourth one. The `deep` set isn't text-exact by design, and
  its 256K answer still matched master's and the Dec 17 build's, and its 512K answer matched the Dec 17
  build's but not master's.
- **Prefill at 32K is the weak spot.** With the 32K preset (llama.cpp's default batch size) a 30K prompt reads
  at 694 tok/s (43 s). `--fast-prefill` uses the preset's fast-prefill cache and fast-prefill batch size from
  `rtx-3060/presets.conf` (shown in the table above); less free VRAM shrinks the cache like the other presets.
  On the 32K preset, `./rtx-3060/serve.sh --fast-prefill` reads that prompt at 1,500 tok/s (20 s) and then
  decodes 124.4 tok/s there instead of 148.3, and master's `--moe-cache-fit` (`-ub 8192`) reads it at 1,740
  tok/s and decodes 93.4.
- Tested on my RTX 3060 12GB only. The other switches in the branch are experiments I measured and dropped,
  all off unless set.
