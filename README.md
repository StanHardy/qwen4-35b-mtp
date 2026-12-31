# Qwen4-35B-A3B on an RTX 3060 12GB with llama.cpp and MTP

Qwen4-35B-A3B at UD-IQ4_XS is 17.4 GB of experts and 3.0 GB of everything else, so on a 12 GB RTX 3060 the experts live in system RAM and llama.cpp's MoE cache keeps the ones in use on the card. [`rtx-3060/`](rtx-3060/) has the full recipe: a patched llama.cpp branch with new CUDA kernels for that setup, `build.sh`, `download.sh`, `serve.sh`, the numbers, an uncensored option and a Strata comparison.

> **At a glance, one RTX 3060 12 GB:** stock llama.cpp goes from **68.3 to 108.1 tok/s** with MTP on; the patched branch goes from **77.5 to 170.5 tok/s**. The whole 1M-token window fills and decodes **36.7 tok/s at 1,033,591 tokens deep**, where stock llama.cpp cannot open it on 12 GB.

## RTX 3060 on a patched llama.cpp

On my RTX 3060 12GB, one chat (`probe.py`'s request, median of 3 runs after a warmup, 32,768 window, f16 cache, MTP n-max 4 and `-bs` everywhere): llama.cpp master b580dc116e runs 68.3 tok/s with MTP off and 108.1 with it, and the patched branch (`./rtx-3060/serve.sh`) goes from 77.5 to 170.5 tok/s. The whole 1M window fills and decodes 36.7 tok/s 1,033,591 tokens deep, where master can't open it on 12 GB.

## Speed table

Each row is a paired A/B on one machine with the GGUF and config unchanged and only the MTP flags changing. The test is the is_prime chat, greedy, 512 tokens out, read from the server's own timings, which is exactly what `probe.py` runs.

The row below is the published stock llama.cpp baseline (68.3 / 108.1 tok/s). The patched branch's 77.5 / 170.5 tok/s above is a separate measurement, not a row in this table.

<!-- speed-table:start -->
| Card | Baseline tok/s | With MTP tok/s | Gain | n-max | Acceptance | Contributor |
|---|---|---|---|---|---|---|
| RTX 3060 12GB | 68.3 | 108.1 | 1.58x | 4 | 0.79 | [@sudoingX](https://x.com/sudoingX) |

\* RTX 3060 12GB: UD-IQ4_XS, 32,768 window, f16 cache, the experts in system RAM with llama.cpp's MoE cache on the card (`-cmoe -lm none --moe-cache-mib 6912 --moe-cache-cpu-share 0 -t 8`), llama.cpp master b580dc116e (Dec 22 2026) with `-bs` in both arms, Linux/CUDA, 170 W, VRAM 10,223 MiB off / 10,459 MiB on, `probe.py`'s request, median of 3 runs after a warmup, both arms launched directly with `--parallel 1 --fit off`. The [patched branch](rtx-3060/) runs 77.5 / 170.5 tok/s on the same card.
<!-- speed-table:end -->

## Requirements

> [!IMPORTANT]
> - **GPU:** NVIDIA RTX 3060 12 GB (tested); the presets expect about 11.5 GiB free VRAM. A monitor on the card reduces free VRAM and `serve.sh` shrinks the MoE cache to match.
> - **RAM:** 32 GB system RAM or more; the server takes about 19 GB after the start and up to 28 GiB after long prompts, and `serve.sh` warns below 28,000 MiB available.
> - **Disk:** about 32 GB for the official model, 52.6 GB with the uncensored model too, plus space for the `llama.cpp-3060` build.
> - **Software:** CUDA toolkit 12.4 or newer, CMake 3.18 or newer, a C++17 compiler, git, curl, and Python 3 for `probe.py`, `depth.py`, `table.py`, `paired.py` and `rtx-3060/strata_vocab.py`. Run `./rtx-3060/doctor.sh` to check them all before a build or download.
> - **OS:** Linux/CUDA, or Windows with Git Bash and MSVC. On Windows, `build.sh` applies `rtx-3060/msvc-fixes.patch` and builds `llama.cpp-3060/build/bin/Release/llama-server.exe`; `serve.sh` finds it.

## Run it

```bash
git clone https://github.com/StanHardy/qwen4-35b-mtp && cd qwen4-35b-mtp
./rtx-3060/doctor.sh   # optional: check tools, GPU, VRAM, RAM and disk
./rtx-3060/build.sh
./rtx-3060/download.sh
./rtx-3060/serve.sh
```

That serves an OpenAI-compatible API at `http://127.0.0.1:8080/v1` (model `qwen4-35b-a3b`), and `python3 probe.py` in a second terminal gives the one-chat number. An agent like Hermes wants a window of at least 64K, so serve the `256k` preset for it.

The four presets (`32k` default, `256k`, `512k`, `1m`) and their window, KV cache, MTP n-max and MoE cache sizes are in [rtx-3060/README.md](rtx-3060/README.md#run-it).

`./rtx-3060/serve.sh --dry-run` prints the resolved engine, GPU, model, URL, cache and exact llama-server command without starting it. `./rtx-3060/serve.sh --fast-prefill` (32k preset only) uses a base MoE cache of 4,200 MiB that shrinks with free VRAM like the other presets unless `--cache` is given, and passes `-b 4096 -ub 4096`: a 30K prompt reads at 1,500 tok/s (20 s) instead of 694 tok/s (43 s), and decode there is 124.4 instead of 148.3 tok/s. The API has no password: `serve.sh` binds `127.0.0.1` by default and prints a warning when `--host` points anywhere other than `127.0.0.1`, `localhost` or `::1`.

`./rtx-3060/serve.sh --uncensored` serves the uncensored model, `--no-mtp` turns MTP off (the baseline for `probe.py`), `--stock` turns every switch off, and `./rtx-3060/serve.sh --help` lists the rest. The full flags, the preset details, the uncensored numbers and the Strata comparison are in [rtx-3060/README.md](rtx-3060/README.md).

## Thinking

- Thinking is on by default (`--reasoning auto` reads it from the template). `--reasoning off` turns it off for the server, `--reasoning-effort low|medium|high` sets the level, and `"reasoning_effort": "off"` turns it off per request.
- Sampling per Qwen's card:
  - thinking: `--temp 1.0 --top-p 0.95 --top-k 20 --min-p 0`
  - non-thinking: `--temp 0.7 --top-p 0.8 --top-k 20 --min-p 0 --presence-penalty 1.5`
- `--no-reasoning-preserve` keeps old reasoning out of long multi-turn histories (it's on by default and costs context).

## How it works

Qwen trained a multi-token-prediction (nextn) layer into Qwen4-35B-A3B, and unsloth's GGUF keeps it: one nextn layer, 0.594 GB inside the main file. llama.cpp only loads it when `--spec-type draft-mtp` asks for it. The head then drafts N tokens a step at n-max N (4 in the 32k preset, 2 in the longer ones), the main model checks them in one batched forward pass, and every accepted draft is a token that didn't need a pass of its own.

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

In short: the 12 GB card holds attention, the KV cache, the MTP draft layer and a cache of hot experts. The other 17.4 GB of experts stay in system RAM and cross PCIe when the cache misses.

## Caveats

- **Acceptance depends on the text and the sampler:** 79% on the RTX 3060 card's greedy chat, lower on sampled agent work, so the gain shrinks there too. Measure your own workload, `probe.py` or the `draft acceptance` lines in the server log.
- **`--parallel 1`, always:** speculative decoding is a single-stream speedup, and a baseline measured with more slots reads low and inflates the gain. `rtx-3060/serve.sh` sets it.
- **MTP costs prefill and VRAM that grows with the window,** which is why the `rtx-3060` presets trade window, MoE cache and draft width (n-max 2 instead of 4) for the 12 GB card while keeping MTP on; see [What it costs](rtx-3060/README.md#what-it-costs).
- **Your absolute numbers will differ** with the card, driver and power limit. The paired deltas are the durable part.

## Measure it yourself

`paired.py` runs the paired A/B contract for you: it starts `serve.sh` with `--no-mtp`, runs `probe.py --json`, stops the server, repeats with MTP on using the same settings, and prints the median speeds, acceptance, delta and gain.

```bash
python3 paired.py                              # default 32k preset, 3 runs per arm
python3 paired.py --preset 256k --runs 5 --uncensored
python3 paired.py --model qwen4/UD-IQ4_XS --json --json-out paired.json
```

`paired.py` accepts `--preset`, `--port`, `--runs`, `--uncensored`, `--fast-prefill`, `--model`, `--timeout`, `--json` and `--json-out`. It needs nothing running on the port it uses.

`probe.py` sends the request behind the speed table and reads the server's timings: decode tok/s and, with MTP on, how many drafted tokens were accepted. By default it sends the is_prime chat. `--prompt TEXT` sends one custom user message instead; `--messages FILE` reads OpenAI-format chat messages from a JSON list or an object with a `messages` list; `--json` prints one machine-readable result object (median and mean tok/s, speeds, draft counts, acceptance, build and GPU) with no human progress lines. `python3 probe.py --help` lists the flags.

```bash
./rtx-3060/serve.sh --no-mtp   # terminal 1: the baseline
python3 probe.py               # terminal 2
# Ctrl+C the server, then
./rtx-3060/serve.sh            # terminal 1: MTP on
python3 probe.py --prompt "Explain what a hash table is." --runs 5
```

Keep the card and the window fixed between the two runs, that pairing is the whole method. `python3 table.py` rebuilds the Gain-column speed table above from [cards/rtx-3060.md](cards/rtx-3060.md) and the preset table in [rtx-3060/README.md](rtx-3060/README.md#run-it) from `rtx-3060/serve.sh`.

`depth.py` does the same deeper in the window: each depth you pass is one request with exactly that many tokens of llama.cpp's own source as the prompt and 256 tokens out. It takes the prompt from the llama.cpp tree your llama-server was built in, or from `--corpus PATH`. `--json` prints one JSON object per depth with the same fields as `--out`. A 1M-deep prompt can take close to an hour to prefill.

```bash
python3 depth.py 32768 131072   # terminal 2, against each of the two servers
python3 depth.py 32768 --label mtp --json --out depth.jsonl
```

## License

Apache-2.0. The numbers and verdicts are real, the conclusions are mine.
