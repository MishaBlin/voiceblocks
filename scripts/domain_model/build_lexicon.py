#!/usr/bin/env python3
"""Assemble the Kaldi dictionary and lexicon from model + generated pronunciations."""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

from common import (DOMAIN_DATA, base_inventory, base_phone, read_align_lexicon,
                    read_phones, read_tsv_pairs)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--vocab", type=Path, default=DOMAIN_DATA / "vocab.txt")
    parser.add_argument("--pronunciations", type=Path, default=DOMAIN_DATA / "pronunciations.txt")
    parser.add_argument("--out-dir", type=Path, default=DOMAIN_DATA / "dict")
    args = parser.parse_args()

    phones = read_phones(args.model / "graph" / "phones.txt")
    silence, nonsilence = base_inventory(phones)
    inventory = set(nonsilence) | set(silence)
    vocab = {line.strip() for line in args.vocab.read_text(encoding="utf-8").splitlines()
             if line.strip() and not line.startswith("#")}
    generated = read_tsv_pairs(args.pronunciations)

    wanted = vocab | {"[unk]"}
    pronunciations: dict[str, list[list[str]]] = defaultdict(list)
    missing = []
    for word, pron in read_align_lexicon(args.model / "graph" / "phones" / "align_lexicon.txt"):
        if word not in wanted:
            continue
        stripped = [base_phone(p) for p in pron]
        if word == "[unk]":
            stripped = [p for p in stripped if p in inventory] or ["GBG"]
        if stripped and stripped not in pronunciations[word]:
            pronunciations[word].append(stripped)
    for word, pron in generated.items():
        if word in wanted:
            phones_list = pron.split()
            if phones_list and phones_list not in pronunciations[word]:
                pronunciations[word].append(phones_list)
    for word in sorted(wanted):
        if word not in pronunciations:
            missing.append(word)
    if missing:
        print(f"no pronunciation for {len(missing)} words: {' '.join(missing[:20])}", file=sys.stderr)
        return 1

    bad = [(w, p) for w in wanted for pron in pronunciations[w] for p in pron if p not in inventory]
    if bad:
        print(f"phones outside inventory: {bad[:10]}", file=sys.stderr)
        return 1

    args.out_dir.mkdir(parents=True, exist_ok=True)
    with (args.out_dir / "lexicon.txt").open("w", encoding="utf-8", newline="\n") as handle:
        for word in sorted(wanted):
            for pron in pronunciations[word]:
                handle.write(f"{word}\t{' '.join(pron)}\n")
    (args.out_dir / "silence_phones.txt").write_text("\n".join(silence) + "\n", encoding="utf-8", newline="\n")
    (args.out_dir / "nonsilence_phones.txt").write_text("\n".join(nonsilence) + "\n", encoding="utf-8", newline="\n")
    (args.out_dir / "optional_silence.txt").write_text("SIL\n", encoding="utf-8", newline="\n")
    total = sum(len(v) for v in pronunciations.values())
    print(f"lexicon: {len(wanted)} words, {total} pronunciations, "
          f"{len(nonsilence)} nonsilence + {len(silence)} silence phones -> {args.out_dir}")
    variants = [(w, len(p)) for w, p in pronunciations.items() if len(p) > 1]
    print(f"words with multiple pronunciations: {len(variants)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
