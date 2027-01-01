# This fork: RTX 3060 12GB

This fork keeps only the RTX 3060 12GB card: [cards/rtx-3060.md](cards/rtx-3060.md) and the recipe in
[rtx-3060/](rtx-3060/).

The card's contract: a paired A/B on one machine with the GGUF and serving config unchanged, only the MTP
flags changing. `python3 paired.py` runs the contract for you: it starts `./rtx-3060/serve.sh --no-mtp`, runs
`python3 probe.py --json`, stops the server, repeats with MTP on using the same settings, and prints the
paired difference. For a manual run, start `./rtx-3060/serve.sh --no-mtp` and `python3 probe.py`, then
`./rtx-3060/serve.sh` and `python3 probe.py`, same window, nothing else on the card changing in between.
`python3 paired.py --card cards/my-3060.md --by "@myhandle"` writes a card that `table.py` validates;
`--markdown` prints the table row and footnote directly. `--by`, `--card-name` and `--note` set the
contributor, title and footnote; `--card` can combine with `--json`/`--json-out`, while `--markdown` cannot.
`--probe-timeout SECS` sets the timeout for each `probe.py` run (default 3600).

`python3 table.py` rebuilds the README speed table from `cards/` and the preset table in `rtx-3060/README.md`
from `rtx-3060/presets.conf`, the shared preset source read by `serve.sh`, `paired.py` and `smoke.py`.
`python3 table.py --check` validates the cards, README.md's speed table, and the preset table generated from
`presets.conf`, and rejects preset names or `--preset` examples written into README prose outside the
generated table. `python3 presets.py --validate`, `--list`, `--json [--name NAME]` and `--file PATH` inspect
the preset file; `QWEN4_PRESETS_FILE` points the preset readers at another file, so it overrides the table
for those readers while `table.py --check` still uses `rtx-3060/presets.conf` (the card limits shared by
`serve.sh`, `doctor.sh` and the tests live in `rtx-3060/card.conf`, and the MoE cache shrink formula shared
by `serve.sh` and `doctor.sh` lives in `rtx-3060/moe-cache.sh`).

## Tests

The checks run on Windows with Git Bash. The unit tests use stubs for the GPU, `llama-server`, `curl` and
`nvidia-smi`, so they need no GPU, model weights or internet access (the serverctl and smoke tests use small
local loopback fake servers). Run
`python3 check.py` for all local checks in one step: Python compile, `bash -n`, preset validation, table check
and the full test suite. `python3 check.py --fast` skips the slow test modules (`test_serve`, `test_download`,
`test_paired`, `test_smoke`, `test_serverctl`) for a quicker check. You can also run
`python3 -m unittest discover -s tests -v`. The tests cover the scripts and tools, including download
progress and quiet mode, serve startup feedback, API keys, log retention and `latest.log`,
`--dry-run --json`, `doctor.sh --json`, paired card/Markdown output, `serverctl.py`, and `smoke.py` with
fake servers. The live hardware smoke test in `tests/test_smoke.py` is skipped unless `QWEN4_LIVE_SMOKE=1`;
run `python3 smoke.py` directly for a real model/GPU check, and `python3 paired.py --preset PRESET` to
measure a preset.
