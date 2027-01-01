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
import re
import struct
import sys
import tempfile

N_KEEP, N_VOCAB = 32768, 248320
TOKEN_RE = re.compile(r"(?:0|[1-9][0-9]*)\Z")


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


def token_ids(path, keep=N_KEEP):
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except UnicodeDecodeError as e:
        raise ValueError(f"can't read {path}: {e}") from e
    ids, seen = [], set()
    for lineno, raw in enumerate(lines, 1):
        tok = raw.strip(" \t\r")
        if not tok:
            continue
        if not TOKEN_RE.fullmatch(tok):
            raise ValueError(f"line {lineno}: bad token id {tok!r}")
        v = int(tok)
        if len(ids) < keep and v < N_VOCAB and v not in seen:
            seen.add(v)
            ids.append(v)
    if len(ids) < keep:
        raise ValueError(f"only {len(ids)} usable token ids, need {keep}")
    return sorted(ids)


def write_ids(path, ids):
    blob = struct.pack("<%di" % len(ids), *ids)
    target = os.path.abspath(path)
    folder = os.path.dirname(target)
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(target) + ".", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    src = os.path.join(here, "draft_vocab.txt")
    out = parse_args(sys.argv[1:]) or os.path.join(here, "draft_vocab_32k.bin")
    try:
        ids = token_ids(src)
    except OSError as e:
        sys.exit(f"strata_vocab.py: can't read {src}: {e}")
    except ValueError as e:
        sys.exit(f"strata_vocab.py: {e}")
    try:
        write_ids(out, ids)
    except OSError as e:
        sys.exit(f"strata_vocab.py: can't write {out}: {e}")
    blob = struct.pack("<%di" % len(ids), *ids)
    print(f"{out}: {len(ids)} token ids, sha256 {hashlib.sha256(blob).hexdigest()[:16]}")


if __name__ == "__main__":
    main()
