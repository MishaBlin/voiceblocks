#!/usr/bin/env python3
"""Phase A: report which graph-reconstruction artifacts vosk-model-ru-0.42 ships.

Reads only; never modifies the baseline model. Exit code 2 when an artifact that
the rebuild cannot work without is missing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from common import (base_phone, load_commands, read_align_lexicon, read_phones,
                    read_words, trigger_phrases)

REQUIRED_AM = ["am/final.mdl", "am/tree", "am/frame_subsampling_factor"]
REQUIRED_GRAPH = ["graph/words.txt", "graph/phones.txt",
                  "graph/phones/align_lexicon.txt", "graph/phones/disambig.txt",
                  "graph/phones/optional_silence.csl", "graph/phones/silence.csl",
                  "graph/phones/word_boundary.int"]
REQUIRED_CONF = ["conf/mfcc.conf", "conf/online.conf", "conf/model.conf"]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--commands", type=Path, required=True)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    model = args.model

    missing = [p for p in REQUIRED_AM + REQUIRED_GRAPH + REQUIRED_CONF
               if not (model / p).is_file()]
    layout = "compiled_HCLG" if (model / "graph" / "HCLG.fst").is_file() else "dynamic_HCLr_Gr"

    phones = read_phones(model / "graph" / "phones.txt")
    words = read_words(model / "graph" / "words.txt")
    inventory = {base_phone(p) for p in phones}
    lexicon_words, bad_phones, entries = set(), [], 0
    for word, pron in read_align_lexicon(model / "graph" / "phones" / "align_lexicon.txt"):
        entries += 1
        lexicon_words.add(word)
        bad_phones.extend((word, p) for p in pron if base_phone(p) not in inventory)

    domain = sorted({w for phrase in trigger_phrases(load_commands(args.commands))
                     for w in phrase.split()})
    oov = [w for w in domain if w not in words]
    report = {
        "model": str(model),
        "layout": layout,
        "missing_required": missing,
        "acoustic_sha256": {p: sha256(model / p) for p in REQUIRED_AM if (model / p).is_file()},
        "phones": len(phones),
        "words": len(words),
        "lexicon_entries": entries,
        "lexicon_words": len(lexicon_words),
        "words_without_pronunciation": sorted(set(words) - lexicon_words),
        "pronunciation_phones_outside_inventory": len(bad_phones),
        "domain_words": len(domain),
        "domain_oov": oov,
        "has_rescore": (model / "rescore").is_dir(),
        "has_rnnlm": (model / "rnnlm").is_dir(),
        "has_unigram_probs": (model / "rnnlm" / "unigram_probs.txt").is_file(),
        "has_reference_text": sorted(p.name for p in (model / "extra").glob("*.ref")),
    }
    print(json.dumps(report, ensure_ascii=False, indent=1))
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 2 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
