# This fork: RTX 3060 12GB

This fork keeps only the RTX 3060 12GB card: [cards/rtx-3060.md](cards/rtx-3060.md) and the recipe in [rtx-3060/](rtx-3060/).

The card's contract: a paired A/B on one machine with the GGUF and serving config unchanged, only the MTP flags changing. `python3 paired.py` runs the contract for you: it starts `./rtx-3060/serve.sh --no-mtp`, runs `python3 probe.py --json`, stops the server, repeats with MTP on using the same settings, and prints the paired difference. For a manual run, start `./rtx-3060/serve.sh --no-mtp` and `python3 probe.py`, then `./rtx-3060/serve.sh` and `python3 probe.py`, same window, nothing else on the card changing in between.

`python3 table.py` rebuilds the README speed table from `cards/` and the preset table in `rtx-3060/README.md` from `rtx-3060/serve.sh`. `python3 table.py --check` validates the cards, README.md's speed table, and the preset table generated from `serve.sh`.
