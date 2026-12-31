# This fork: RTX 3060 12GB

This fork keeps only the RTX 3060 12GB card: [cards/rtx-3060.md](cards/rtx-3060.md) and the recipe in [rtx-3060/](rtx-3060/).

The card's contract: a paired A/B on one machine with the GGUF and serving config unchanged, only the MTP flags changing. Run `./rtx-3060/serve.sh --no-mtp` and `python3 probe.py`, then `./rtx-3060/serve.sh` and `python3 probe.py`, same window, nothing else on the card changing in between.

`python3 table.py` rebuilds the README speed table from `cards/`, and `python3 table.py --check` checks the cards and that README.md's speed table is up to date.
