#!/usr/bin/env python3
"""Post-build invariants: the acoustic model is untouched, phone ids match, and
every generated word survived into the graph vocabulary."""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

from common import DOMAIN_DATA, read_phones


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("baseline", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("build", type=Path)
    args = parser.parse_args()

    problems = []
    for name in ("am/final.mdl", "am/tree", "am/frame_subsampling_factor"):
        if sha256(args.baseline / name) != sha256(args.output / name):
            problems.append(f"acoustic file changed: {name}")

    baseline_phones = read_phones(args.baseline / "graph" / "phones.txt")
    output_phones = read_phones(args.output / "graph" / "phones.txt")
    for phone, index in baseline_phones.items():
        if phone.startswith("#") or phone == "<eps>":
            continue  # disambiguation symbols are graph-local, not acoustic
        if output_phones.get(phone) != index:
            problems.append(f"phone id changed or missing: {phone} {index} -> {output_phones.get(phone)}")

    vocab_path = args.build / "vocab.txt"
    if not vocab_path.is_file():
        vocab_path = DOMAIN_DATA / "vocab.txt"
    vocab = {line.strip() for line in vocab_path.read_text(encoding="utf-8").splitlines()
             if line.strip()}
    words = read_phones(args.output / "graph" / "words.txt")
    missing = sorted(w for w in vocab if w not in words and w != "</s>")
    if missing:
        problems.append(f"vocabulary missing from words.txt: {missing[:20]}")

    lexicon = {}
    with (args.build / "dict" / "lexicon.txt").open(encoding="utf-8") as handle:
        for line in handle:
            parts = line.split()
            if parts:
                lexicon.setdefault(parts[0], []).append(parts[1:])
    nopron = sorted(w for w in vocab if w not in lexicon and w not in {"[unk]"})
    if nopron:
        problems.append(f"vocabulary without pronunciation: {nopron[:20]}")

    print(f"output: {args.output}")
    print(f"phones: {len(output_phones)}; words: {len(words)}; vocabulary: {len(vocab)}")
    for name in ("am/final.mdl", "am/tree"):
        print(f"sha256 {name}: {sha256(args.output / name)}")
    if problems:
        print("FAILED:", *problems, sep="\n  ", file=sys.stderr)
        return 1
    print("invariants: acoustic model unchanged, phone ids preserved, vocabulary complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
