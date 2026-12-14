#!/usr/bin/env python3
"""Build the domain vocabulary and the alias-to-canonical mapping.

Aliases stay outside the lexicon: they are ordinary word sequences that the
rebuilt decoder can already produce, mapped back to a canonical trigger after
recognition. The lexicon only ever contains real pronunciations.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from common import DOMAIN_DATA, ROOT, load_commands, normalize, tokenize, trigger_phrases


def split_aliases(triggers: list[str], vocabulary: set[str], max_splits: int = 2) -> dict[str, str]:
    """Two-word spellings of a compound whose halves are separately decodable."""
    aliases: dict[str, str] = {}
    for trigger in triggers:
        for word in trigger.split():
            if word in vocabulary or len(word) < 6:
                continue
            splits = [(i, f"{word[:i]} {word[i:]}") for i in range(3, len(word) - 2)
                      if word[:i] in vocabulary and word[i:] in vocabulary]
            splits.sort(key=lambda item: abs(item[0] - len(word) / 2))
            for _, phrase in splits[:max_splits]:
                aliases[phrase] = word
    return aliases


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--commands", type=Path, default=ROOT / "config" / "commands.json")
    parser.add_argument("--model-words", type=Path,
                        help="words.txt of the baseline model, for split-alias generation")
    parser.add_argument("--extra-aliases", type=Path, default=ROOT / "benchmark" / "aliases.json")
    parser.add_argument("--out-dir", type=Path, default=DOMAIN_DATA)
    args = parser.parse_args()

    commands = load_commands(args.commands)
    # The model is Russian: English spellings are not words a user says. Keep
    # only Cyrillic trigger phrases (e.g. "фроглайт", "светильник").
    triggers = [t for t in trigger_phrases(commands)
                if all(w.isalpha() and w.isascii() is False for w in t.split())]
    words = sorted({w for phrase in triggers for w in phrase.split()})

    vocabulary = set()
    if args.model_words and args.model_words.is_file():
        with args.model_words.open(encoding="utf-8") as handle:
            vocabulary = {line.split()[0] for line in handle if line.split()}

    aliases: dict[str, str] = {}
    if args.extra_aliases.is_file():
        aliases.update({normalize(k): normalize(v) for k, v in
                        json.loads(args.extra_aliases.read_text(encoding="utf-8")).items()})
    if vocabulary:
        for alias, canonical in split_aliases(triggers, vocabulary).items():
            aliases.setdefault(alias, canonical)
    aliases = {k: v for k, v in sorted(aliases.items()) if k and v}

    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "domain_words.txt").write_text("\n".join(words) + "\n", encoding="utf-8", newline="\n")
    (args.out_dir / "aliases.json").write_text(
        json.dumps(aliases, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"commands: {len(commands)}; trigger phrases: {len(triggers)}; domain words: {len(words)}")
    print(f"aliases: {len(aliases)} -> {args.out_dir / 'aliases.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
