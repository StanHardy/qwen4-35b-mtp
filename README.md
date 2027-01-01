# Qwen4-35B-A3B on an RTX 3060 12GB with llama.cpp and MTP

Qwen4-35B-A3B at UD-IQ4_XS is 17.4 GB of experts and 3.0 GB of everything else, so on a 12 GB RTX 3060 the
experts live in system RAM and llama.cpp's MoE cache keeps the ones in use on the card.
[`rtx-3060/`](rtx-3060/) has the full recipe: a patched llama.cpp branch with new CUDA kernels for that setup,
`build.sh`, `download.sh`, `serve.sh`, the numbers, the uncensored model (default) and a Strata comparison.

> **At a glance, one RTX 3060 12 GB:** stock llama.cpp goes from **68.3 to 108.1 tok/s** with MTP on; the
> patched branch goes from **77.5 to 170.5 tok/s**. The whole 1M-token window fills and decodes **36.7 tok/s
> at 1,033,591 tokens deep**, where stock llama.cpp cannot open it on 12 GB.

## RTX 3060 on a patched llama.cpp

On my RTX 3060 12GB, one chat (`probe.py`'s request, median of 3 runs after a warmup, 32,768 window, f16
cache, MTP n-max 4 and `-bs` everywhere): llama.cpp master b580dc116e runs 68.3 tok/s with MTP off and 108.1
with it, and the patched branch (`./rtx-3060/serve.sh`) goes from 77.5 to 170.5 tok/s. The whole 1M window
fills and decodes 36.7 tok/s 1,033,591 tokens deep, where master can't open it on 12 GB.

## Speed table

Each row is a paired A/B on one machine with the GGUF and config unchanged and only the MTP flags changing.
The test is the is_prime chat, greedy, 512 tokens out, read from the server's own timings, which is exactly
what `probe.py` runs.

The row below is the published stock llama.cpp baseline (68.3 / 108.1 tok/s). The patched branch's 77.5 /
170.5 tok/s above is a separate measurement, not a row in this table.

<!-- speed-table:start -->
| Card | Baseline tok/s | With MTP tok/s | Gain | n-max | Acceptance | Contributor |
|---|---|---|---|---|---|---|
| RTX 3060 12GB | 68.3 | 108.1 | 1.58x | 4 | 0.79 | [@sudoingX](https://x.com/sudoingX) |

\* RTX 3060 12GB: UD-IQ4_XS, 32,768 window, f16 cache, the experts in system RAM with llama.cpp's MoE cache on the card (`-cmoe -lm none --moe-cache-mib 6912 --moe-cache-cpu-share 0 -t 8`), llama.cpp master b580dc116e (Dec 22 2026) with `-bs` in both arms, Linux/CUDA, 170 W, VRAM 10,223 MiB off / 10,459 MiB on, `probe.py`'s request, median of 3 runs after a warmup, both arms launched directly with `--parallel 1 --fit off`. The [patched branch](rtx-3060/) runs 77.5 / 170.5 tok/s on the same card.
<!-- speed-table:end -->

## Requirements

> [!IMPORTANT]
> - **GPU:** NVIDIA RTX 3060 12 GB (tested); the free VRAM limits live in
>   [`rtx-3060/card.conf`](rtx-3060/card.conf). A monitor on the card reduces free VRAM and `serve.sh` shrinks
>   the MoE cache to match.
> - **RAM:** 32 GB system RAM or more; the server takes about 19 GB after the start and up to 28 GiB after
>   long prompts, and `serve.sh` warns below the RAM limit in [`rtx-3060/card.conf`](rtx-3060/card.conf).
> - **Disk:** the uncensored model is about 32 GB. `doctor.sh` requires at least 40 GB free for one model plus
>   the `llama.cpp-3060` build, and about 60 GB free with both models.
> - **Software:** CUDA toolkit 12.4 or newer, CMake 3.18 or newer, a C++17 compiler, git, curl, and Python
>   3.7+ (tested 3.11) for `probe.py`, `depth.py`, `paired.py`, `smoke.py`, `serverctl.py`, `table.py`,
>   `presets.py` and `rtx-3060/strata_vocab.py`. Run `./rtx-3060/doctor.sh` to check them all before a build
>   or download; `./rtx-3060/doctor.sh --json` prints the same checks as one JSON object (`ok`, counts and
>   `checks` with `name`, `status`, `message`), and `./rtx-3060/doctor.sh --preset NAME` adds a `preset` check
>   with that preset's settings, fast-prefill values when present, and the MoE cache and fast-prefill cache
>   `serve.sh` would size for the free VRAM.
> - **OS:** Linux/CUDA, or Windows with Git Bash and MSVC. On Windows, `build.sh` applies
>   `rtx-3060/msvc-fixes.patch` and builds `llama.cpp-3060/build/bin/Release/llama-server.exe`; `serve.sh`
>   finds it.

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
a window that size or larger; `./rtx-3060/serve.sh --help` prints the same presets and values in aligned
columns.

The presets, their windows, KV caches, MTP n-max, MoE cache sizes and fast-prefill settings are generated from
`rtx-3060/presets.conf` in [rtx-3060/README.md](rtx-3060/README.md#run-it); the first row is the default
preset, and `./rtx-3060/serve.sh --help` prints them too. `python3 presets.py --validate` checks the file,
`--list` prints the preset names, `--json` prints every row as JSON (`--name NAME --json` prints one row), and
`--file PATH` reads another table; `QWEN4_PRESETS_FILE` sets another path for `presets.py`, `serve.sh`,
`paired.py`, `smoke.py` and `doctor.sh --preset`. The 64K-window preset was sized from the 32K and 256K memory
budgets when it was added; it passed a live `smoke.py` run on Dec 31, 2026 with the uncensored model on an RTX
3060 12 GB, and a shared-desktop paired run measured 45.0 tok/s baseline and 45.4 tok/s with MTP (1.01x, 69.5%
acceptance) at 3,904-4,160 MiB MoE cache (see [rtx-3060/README.md](rtx-3060/README.md#run-it)). Measure it on
your own quiet card with `python3 paired.py --preset PRESET` or check it with `python3 smoke.py --preset
PRESET`, with `PRESET` a name from `rtx-3060/presets.conf`.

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

`download.sh` prints progress during its 4 parallel range requests: total size and percent, each chunk, speed
and a rough time left. `--progress-interval SECS` sets the interval (default 2; 0 shows only start and
finish), and `--quiet`/`-q` hides the progress lines and the single-stream curl bar for scripts while errors
stay on stderr. A dropped connection resumes where it stopped, with retry delays of 3, 6, 12 and 24 seconds;
each retry reports the saved bytes or chunk.

`./rtx-3060/serve.sh --dry-run` prints the resolved engine, GPU, model, URL, cache and exact llama-server
command without starting it. `--dry-run --json` prints one JSON object with keys `engine`, `version`, `gpu`,
`free_vram_mib`, `model`, `url`, `preset`, `ctx`, `kv`, `mtp`, `n_max`, `threads`, `cache_mib`,
`fast_prefill`, `stock`, `mode`, `switches`, `warnings`, `host`, `port`, `model_name`, `uncensored`,
`api_key_source`, `api_key_path`, `api_key_env`, `log_dir`, `log_keep` and `command` (`--json` requires
`--dry-run`). Each start prints a `loading` line and periodic updates with elapsed time and the last log line
while it waits for `/health` (`--start-timeout SECS`, default 1800). Logs are kept to the newest 10 by default
(`--log-keep N` or `QWEN4_LOG_KEEP`, 1 to 1000); older `serve3060_*.log` files are removed and `latest.log`
points at the newest log, with both `log:` and `latest:` paths printed. `./rtx-3060/serve.sh --fast-prefill`
works on presets with a fast-prefill cache in `rtx-3060/presets.conf` (`./rtx-3060/serve.sh --help` and the
table in [rtx-3060/README.md](rtx-3060/README.md#run-it) list them): it uses that preset's fast-prefill MoE
cache, which shrinks with free VRAM like the other presets unless `--cache` is given, and passes that preset's
fast-prefill batch size. Both values come from the preset row in `rtx-3060/presets.conf`. On the 32K preset a
30K prompt reads at 1,500 tok/s (20 s) instead of 694 tok/s (43 s), and decode there is 124.4 instead of 148.3
tok/s. `serve.sh` binds `127.0.0.1` by default. On another interface (`--host`) it warns that the API has no
password unless `--api-key-file PATH` or `--api-key-env VAR` is set; the file option passes llama-server's
`--api-key-file`, the env option reads that variable into `LLAMA_API_KEY`, inherited
`LLAMA_API_KEY`/`LLAMA_ARG_API_KEY_FILE` values are cleared so only these flags turn auth on, and neither
prints the secret in logs or dry-run output.

By default `./rtx-3060/serve.sh` serves the uncensored model; `--uncensored` is accepted for compatibility,
and `--official` serves the official model. `--no-mtp` turns MTP off (the baseline for `probe.py`), `--stock`
turns every switch off, and `./rtx-3060/serve.sh --help` lists the rest. To run it in the background, `python3
serverctl.py start [--wait-timeout SECS] [serve.sh args...]` detaches `serve.sh`, waits for the serving line
and `/health` 200, and prints the pid, URL and log path; `python3 serverctl.py status` exits 0 when healthy
and 1 when stopped or unhealthy, `python3 serverctl.py stop [--timeout SECS]` stops the whole process tree
(idempotent), and `python3 serverctl.py logs [--lines N]` prints the log path and tail. State and log live in
`QWEN4_SERVERCTL_DIR` (default `~/.cache/qwen4-35b-mtp/serverctl`, with `server.json` and `server.log`).
`python3 smoke.py` is the opt-in real hardware check: it starts `serve.sh`, waits for the serving line and
`/health` 200, runs `probe.py`, stops the whole process tree and checks cleanup; its options are `--preset`,
`--port`, `--runs`, `--uncensored`, `--official`, `--fast-prefill`, `--model`, `--timeout`, `--probe-timeout`
and `--json`. The full flags, the preset details, the uncensored numbers and the Strata comparison are in
[rtx-3060/README.md](rtx-3060/README.md).

## Thinking

- Thinking is on by default (`--reasoning auto` reads it from the template). `--reasoning off` turns it off
  for the server, `--reasoning-effort low|medium|high` sets the level, and `"reasoning_effort": "off"` turns
  it off per request.
- Sampling per Qwen's card:
  - thinking: `--temp 1.0 --top-p 0.95 --top-k 20 --min-p 0`
  - non-thinking: `--temp 0.7 --top-p 0.8 --top-k 20 --min-p 0 --presence-penalty 1.5`
- `--no-reasoning-preserve` keeps old reasoning out of long multi-turn histories (it's on by default and costs
  context).

## How it works

Qwen trained a multi-token-prediction (nextn) layer into Qwen4-35B-A3B, and unsloth's GGUF keeps it: one nextn
layer, 0.594 GB inside the main file. llama.cpp only loads it when `--spec-type draft-mtp` asks for it. The
head then drafts N tokens a step at n-max N from the selected preset, the main model checks them in one
batched forward pass, and every accepted draft is a token that didn't need a pass of its own.

```mermaid
flowchart LR
    subgraph RAM["System RAM, 32 GB"]
        E["17.4 GB of experts in pinned memory"]
    end
    subgraph GPU["RTX 3060, 12 GB VRAM"]
        A["Attention, KV cache and MTP draft layer"]
        C["MoE cache: hot experts on the card"]
    end
    E -- "PCIe: experts copied on a cache miss" --> C
    C -- "expert compute on the card" --> A
```

In short: the 12 GB card holds attention, the KV cache, the MTP draft layer and a cache of hot experts. The
other 17.4 GB of experts stay in system RAM and cross PCIe when the cache misses.

## Caveats

- **Acceptance depends on the text and the sampler:** 79% on the RTX 3060 card's greedy chat, lower on sampled
  agent work, so the gain shrinks there too. Measure your own workload, `probe.py` or the `draft acceptance`
  lines in the server log.
- **`--parallel 1`, always:** speculative decoding is a single-stream speedup, and a baseline measured with
  more slots reads low and inflates the gain. `rtx-3060/serve.sh` sets it.
- **MTP costs prefill and VRAM that grows with the window,** which is why the `rtx-3060` presets trade window,
  MoE cache and draft width for the 12 GB card while keeping MTP on; see [What it
  costs](rtx-3060/README.md#what-it-costs).
- **Your absolute numbers will differ** with the card, driver and power limit. The paired deltas are the
  durable part.

## Measure it yourself

`paired.py` runs the paired A/B contract for you: it starts `serve.sh` with `--no-mtp`, runs `probe.py
--json`, stops the server, repeats with MTP on using the same settings, and prints the median speeds,
acceptance, delta and gain.

```bash
python3 paired.py                              # default preset, 3 runs per arm
python3 paired.py --preset PRESET --runs 5 --uncensored
python3 paired.py --model qwen4/UD-IQ4_XS --json --json-out paired.json
python3 paired.py --preset PRESET --card cards/my-3060.md --by "@myhandle"
python3 paired.py --preset PRESET --markdown --by "@myhandle"
```

Without `--preset`, `paired.py` uses the default preset (the first row of `rtx-3060/presets.conf`).
`paired.py` accepts `--preset`, `--port`, `--runs`, `--uncensored`, `--official`, `--fast-prefill`, `--model`,
`--timeout`, `--probe-timeout`, `--json`, `--json-out`, `--card FILE`, `--markdown`, `--by NAME`, `--card-name
NAME` and `--note TEXT`. `--probe-timeout SECS` sets the timeout for each `probe.py` run (default 3600). It
needs nothing running on the port it uses. `--card` writes a `cards/*.md` card that `table.py` validates, with
the measured speeds, acceptance, n-max and a default note built from the run config (preset, window, KV,
cache, switches, runs, GPU and build); `--by` sets the contributor (default `@your-handle`), and
`--card-name`/`--note` override the title and note. `--markdown` prints the speed-table row and footnote
directly. `--card` can combine with `--json`/`--json-out`; `--markdown` cannot combine with `--json`.

`probe.py` sends the request behind the speed table and reads the server's timings: decode tok/s and, with MTP
on, how many drafted tokens were accepted. By default it sends the is_prime chat. `--prompt TEXT` sends one
custom user message instead; `--messages FILE` reads OpenAI-format chat messages from a JSON list or an object
with a `messages` list; `--json` prints one machine-readable result object (median and mean tok/s, speeds,
draft counts, acceptance, build and GPU) with no human progress lines. `python3 probe.py --help` lists the
flags.

```bash
./rtx-3060/serve.sh --no-mtp   # terminal 1: the baseline
python3 probe.py               # terminal 2
# Ctrl+C the server, then
./rtx-3060/serve.sh            # terminal 1: MTP on
python3 probe.py --prompt "Explain what a hash table is." --runs 5
```

Keep the card and the window fixed between the two runs, that pairing is the whole method. `python3 table.py`
rebuilds the Gain-column speed table above from [cards/rtx-3060.md](cards/rtx-3060.md) and the preset table in
[rtx-3060/README.md](rtx-3060/README.md#run-it) from `rtx-3060/presets.conf`.

`depth.py` does the same deeper in the window: each depth you pass is one request with exactly that many
tokens of llama.cpp's own source as the prompt and 256 tokens out. It takes the prompt from the llama.cpp tree
your llama-server was built in, or from `--corpus PATH`. `--json` prints one JSON object per depth with the
same fields as `--out`. A 1M-deep prompt can take close to an hour to prefill.

```bash
python3 depth.py 32768 131072   # terminal 2, against each of the two servers
python3 depth.py 32768 --label mtp --json --out depth.jsonl
```

## License

Apache-2.0. The numbers and verdicts are real, the conclusions are mine.
