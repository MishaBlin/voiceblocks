#!/usr/bin/env python3
"""Keep the original general G and adapt it to the rebuilt vocabulary.

The shipped `rescore/G.fst` is the model's real bigram backoff LM (state 0 is
the unigram state, every other state backs off to it). Reusing it preserves the
genuine Russian n-gram probabilities instead of approximating them from a text
corpus. This script:

* relabels the LM to the new `words.txt` ids (words outside the new lexicon get
  dead dummy ids, so composition simply drops them),
* multiplies the probability of every domain word by ``--boost``,
* adds a unigram self-loop for words that the original LM did not contain.

No space-split aliases are introduced. Arcs are written numerically; no symbol
ids are invented for the real vocabulary.
"""
from __future__ import annotations

import argparse
import math
import subprocess
import sys
from pathlib import Path

from common import DOMAIN_DATA, read_words

DUMMY_BASE = 5_000_000
DISAMBIG = "#0"


def arpa_unigrams(path: Path) -> dict[str, float]:
    """word -> probability from the \\1-grams section of an ARPA file."""
    probs: dict[str, float] = {}
    section = 0
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.rstrip("\n")
            if line.startswith("\\1-grams:"):
                section = 1
                continue
            if line.startswith("\\"):
                section = 0
                continue
            parts = line.split("\t")
            if section and len(parts) >= 2:
                probs[parts[1]] = 10 ** float(parts[0])
    return probs


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-g", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--words", type=Path, required=True, help="new lang/words.txt")
    parser.add_argument("--domain-words", type=Path, default=DOMAIN_DATA / "domain_words.txt")
    parser.add_argument("--arpa", type=Path, help="domain ARPA, for new-word unigram probabilities")
    parser.add_argument("--boost", type=float, default=3.0)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    old = read_words(args.model / "graph" / "words.txt")
    new = read_words(args.words)
    domain = {line.strip() for line in args.domain_words.read_text(encoding="utf-8").splitlines()
              if line.strip() and not line.startswith("#")}
    unigrams = arpa_unigrams(args.arpa) if args.arpa and args.arpa.is_file() else {}

    label = {}
    for word, oid in old.items():
        if word in new:
            label[oid] = new[word]
        else:
            label[oid] = DUMMY_BASE + oid
    if DISAMBIG not in new:
        print(f"{DISAMBIG} missing from {args.words}", file=sys.stderr)
        return 1
    label[old[DISAMBIG]] = new[DISAMBIG]

    boosted = {new[w] for w in domain if w in new}
    domain_delta = -math.log(args.boost)
    # fstprint has no symbol table: recover the new label of the backoff
    # disambiguation arc from the old symbol table instead of the arc label.
    old_disambig = old.get(DISAMBIG)
    new_words = sorted(w for w in domain if w not in old and w in new)

    # Reference unigram probability for new words: the median unigram of the
    # domain words that the original LM already knows. Without this, new words
    # get the ARPA's aggregate domain mass and outcompete the correct form
    # (бедроку over бедрок, криппер over крипера).
    old_domain_ids = {old[w] for w in domain if w in old}
    domain_probs = []
    with subprocess.Popen(["fstprint", str(args.base_g)], stdout=subprocess.PIPE,
                          text=True, encoding="utf-8") as scan:
        assert scan.stdout is not None
        for line in scan.stdout:
            fields = line.rstrip("\n").split("\t")
            if len(fields) == 5 and fields[0] == "0" and int(fields[3]) in old_domain_ids:
                domain_probs.append(math.exp(-float(fields[4])))
    domain_probs.sort()
    reference = domain_probs[len(domain_probs) // 2] if domain_probs else 1e-6
    reference = max(reference, 1e-7) * args.boost

    printer = subprocess.Popen(["fstprint", str(args.base_g)], stdout=subprocess.PIPE,
                               text=True, encoding="utf-8")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    compiled = args.out.open("w", encoding="utf-8", newline="\n")
    compiler = subprocess.Popen(["fstcompile"], stdin=subprocess.PIPE, stdout=compiled,
                                text=True, encoding="utf-8")
    assert printer.stdout is not None and compiler.stdin is not None
    unigram_state = None
    for line in printer.stdout:
        fields = line.rstrip("\n").split("\t")
        if len(fields) < 5:
            compiler.stdin.write(line)
            continue
        src, dst, ilabel, olabel, weight = fields[0], fields[1], int(fields[2]), int(fields[3]), float(fields[4])
        if olabel != 0:
            new_label = label.get(olabel, DUMMY_BASE + olabel)
            ilabel = new_label
            olabel = new_label
            if new_label in boosted:
                weight = max(weight + domain_delta, 0.0)
        else:
            # Backoff arcs carry the disambiguation symbol on the input side.
            ilabel = new[DISAMBIG] if old_disambig is not None and ilabel == old_disambig else label.get(ilabel, DUMMY_BASE + ilabel)
        compiler.stdin.write(f"{src}\t{dst}\t{ilabel}\t{olabel}\t{weight:.6f}\n")
    printer.wait()
    if printer.returncode:
        return printer.returncode

    # Words absent from the original LM: unigram self-loop at the unigram state
    # (state 0), reachable from every history through backoff.
    added = 0
    for word in new_words:
        prob = min(unigrams.get(word, reference), reference)
        weight = -math.log(prob) if prob > 0 else 25.0
        compiler.stdin.write(f"0\t0\t{new[word]}\t{new[word]}\t{weight:.6f}\n")
        added += 1
    compiler.stdin.close()
    compiler.wait()
    compiled.close()
    print(f"G adapt: {len(old)} source words, {len(new)} target words, "
          f"{len(boosted)} boosted x{args.boost}, {added} new-word arcs "
          f"(new-word p={reference:.3g}, old domain median={reference / args.boost:.3g}) -> {args.out}")
    return compiler.returncode


if __name__ == "__main__":
    sys.exit(main())
