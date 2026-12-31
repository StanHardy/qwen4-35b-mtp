#!/usr/bin/env python3
"""strata_vocab.py [OUT.bin]: write draft_vocab.txt as the draft token file Strata's --mtp-draft-vocab reads.

Takes the same tokens the llama.cpp branch drafts over: the ids in file order, without repeats or ids past the
248,320-token vocabulary, the first 32,768 of them, sorted. Strata reads raw little-endian int32 ids.

Usage:
    python3 rtx-3060/strata_vocab.py             # writes draft_vocab_32k.bin next to this script
    python3 rtx-3060/strata_vocab.py OUT.bin     # writes OUT.bin instead
"""
import hashlib
import os
import struct
import sys

N_KEEP, N_VOCAB = 32768, 248320


def usage_error(message):
    print(f"strata_vocab.py: {message} (see --help)", file=sys.stderr)
    sys.exit(2)


def parse_args(argv):
    output = None
    for arg in argv:
        if arg in ("-h", "--help"):
            print(__doc__.strip())
            sys.exit(0)
        if arg.startswith("-"):
            usage_error(f"unknown argument {arg}")
        if output is not None:
            usage_error("give at most one output path")
        output = arg
    return output


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    src = os.path.join(here, "draft_vocab.txt")
    out = parse_args(sys.argv[1:]) or os.path.join(here, "draft_vocab_32k.bin")

    ids, seen = [], set()
    try:
        with open(src, encoding="ascii") as f:
            data = f.read()
    except (OSError, UnicodeDecodeError) as e:
        sys.exit(f"strata_vocab.py: can't read {src}: {e}")
    for tok in data.split():
        if len(ids) >= N_KEEP:
            break
        try:
            v = int(tok)
        except ValueError:
            sys.exit(f"strata_vocab.py: draft_vocab.txt has a bad token id: {tok!r}")
        if 0 <= v < N_VOCAB and v not in seen:
            seen.add(v)
            ids.append(v)
    ids.sort()
    blob = struct.pack("<%di" % len(ids), *ids)
    try:
        with open(out, "wb") as f:
            f.write(blob)
    except OSError as e:
        sys.exit(f"strata_vocab.py: can't write {out}: {e}")
    print(f"{out}: {len(ids)} token ids, sha256 {hashlib.sha256(blob).hexdigest()[:16]}")


if __name__ == "__main__":
    main()
