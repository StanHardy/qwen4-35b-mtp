# This fork: RTX 3060 12GB

This fork keeps only the RTX 3060 12GB card: [cards/rtx-3060.md](cards/rtx-3060.md) and the recipe in [rtx-3060/](rtx-3060/).

The card's contract: a paired A/B on one machine with the GGUF and serving config unchanged, only the MTP flags changing. `python3 paired.py` runs the contract for you: it starts `./rtx-3060/serve.sh --no-mtp`, runs `python3 probe.py --json`, stops the server, repeats with MTP on using the same settings, and prints the paired difference. For a manual run, start `./rtx-3060/serve.sh --no-mtp` and `python3 probe.py`, then `./rtx-3060/serve.sh` and `python3 probe.py`, same window, nothing else on the card changing in between. `python3 paired.py --card cards/my-3060.md --by "@myhandle"` writes a card that `table.py` validates; `--markdown` prints the table row and footnote directly. `--by`, `--card-name` and `--note` set the contributor, title and footnote; `--card` can combine with `--json`/`--json-out`, while `--markdown` cannot.

`python3 table.py` rebuilds the README speed table from `cards/` and the preset table in `rtx-3060/README.md` from `rtx-3060/presets.conf`, the shared preset source read by `serve.sh`, `paired.py` and `smoke.py`. `python3 table.py --check` validates the cards, README.md's speed table, and the preset table generated from `presets.conf`.

## Tests

The unit tests use stubs for the GPU, `llama-server`, `curl` and `nvidia-smi`, so they need no GPU, model weights or internet access (the serverctl and smoke tests use small local loopback fake servers). Run them with `python3 -m unittest discover -s tests -v`. They cover the scripts and tools, including download progress and quiet mode, serve startup feedback, API keys, log retention and `latest.log`, `--dry-run --json`, `doctor.sh --json`, paired card/Markdown output, `serverctl.py`, and `smoke.py` with fake servers. The live hardware smoke test in `tests/test_smoke.py` is skipped unless `QWEN4_LIVE_SMOKE=1`; run `python3 smoke.py` directly for a real model/GPU check, and `python3 paired.py --preset 64k` to measure the 64k preset.
