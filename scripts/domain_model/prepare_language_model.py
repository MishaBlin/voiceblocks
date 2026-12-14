#!/usr/bin/env python3
"""Build a pruned, domain-weighted ARPA bigram LM over the rebuilt vocabulary.

Vocabulary = every concrete word in config/commands.json triggers, plus the
top-N general Russian words taken from the model's own unigram probabilities.
The general unigram distribution is interpolated with a domain distribution;
bigrams are Witten-Bell smoothed over the shipped Russian reference transcripts
and generated command phrases. No space-split aliases are used anywhere here.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

from common import (DOMAIN_DATA, OUTPUT_ROOT, ROOT, base_phone, load_commands,
                    normalize, read_align_lexicon, read_words, trigger_phrases)

CARRIERS = ("убери", "удали", "уберите", "удалите", "убрать", "удалить",
            "поставь", "поставить", "сломай", "сломать", "найди", "найти",
            "дай", "дать", "добавь", "добавить", "включи", "отключи")
SPECIALS = ("<s>", "</s>", "[unk]")


def read_domain_words(path: Path) -> list[str]:
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")]


def read_unigrams(model: Path) -> tuple[dict[str, float], dict[str, int]]:
    words = read_words(model / "graph" / "words.txt")
    ids = {i: w for w, i in words.items()}
    probs = {}
    path = model / "rnnlm" / "unigram_probs.txt"
    with path.open(encoding="utf-8") as handle:
        for index, line in enumerate(handle):
            value = float(line.split()[1]) if len(line.split()) == 2 else None
            if value is None:
                continue
            word = ids.get(index)
            if word is not None:
                probs[word] = value
    return probs, words


def corpus_lines(model: Path) -> list[list[str]]:
    lines = []
    for path in sorted((model / "extra").glob("*.ref")):
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = raw.split(None, 1)
            text = parts[1] if len(parts) == 2 else ""
            tokens = normalize(text).split()
            if tokens:
                lines.append(tokens)
    return lines


def domain_sentences(triggers: list[str]) -> list[list[str]]:
    sentences = []
    for phrase in triggers:
        tokens = phrase.split()
        sentences.append(tokens)
        for carrier in CARRIERS:
            sentences.append([carrier, *tokens])
    return sentences


def log10(value: float) -> float:
    return math.log10(max(value, 1e-30))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--commands", type=Path, default=ROOT / "config" / "commands.json")
    parser.add_argument("--domain-words", type=Path, default=DOMAIN_DATA / "domain_words.txt")
    parser.add_argument("--vocab-size", type=int, default=100000,
                        help="general Russian words kept, in addition to the domain vocabulary")
    parser.add_argument("--domain-weight", type=float, default=20.0)
    parser.add_argument("--domain-mass", type=float, default=0.3,
                        help="unigram probability mass moved from general Russian to the domain LM")
    parser.add_argument("--out-dir", type=Path, default=OUTPUT_ROOT / "build")
    args = parser.parse_args()

    domain = read_domain_words(args.domain_words)
    triggers = trigger_phrases(load_commands(args.commands))
    unigrams, model_words = read_unigrams(args.model)
    lexicon_words = set()
    for word, _ in read_align_lexicon(args.model / "graph" / "phones" / "align_lexicon.txt"):
        lexicon_words.add(word)

    # General vocabulary: top unigram-probability words, normalized like the
    # recognizer's text, with a pronunciation in the original lexicon.
    general: dict[str, float] = {}
    for word, prob in unigrams.items():
        if word in SPECIALS or word in {"<eps>", "!SIL"} or word.startswith("#"):
            continue
        norm = normalize(word)
        if not norm or " " in norm or norm not in lexicon_words:
            continue
        if prob > general.get(norm, -1.0):
            general[norm] = prob
    ranked = sorted(general.items(), key=lambda item: item[1], reverse=True)
    kept_general = [w for w, _ in ranked[: args.vocab_size]]
    vocab = sorted(set(domain) | set(kept_general) | {c for c in CARRIERS if c in lexicon_words}
                   | {"[unk]"})
    distributed = vocab + ["</s>"]

    # Unigram mixture over the new vocabulary. </s> and [unk] take their
    # probabilities from the original model's unigram distribution.
    gen_mass = sum(general[w] for w in distributed if w in general)
    gen = {w: (general.get(w, 0.0) / gen_mass if gen_mass else 0.0) for w in distributed}
    domain_counts = Counter()
    domain_sentences_list = domain_sentences(triggers)
    for sentence in domain_sentences_list:
        domain_counts.update(sentence)
    domain_total = sum(domain_counts.values())
    smooth = 0.001
    dom = {w: (domain_counts.get(w, 0) + smooth) / (domain_total + smooth * len(distributed))
           for w in distributed}
    mass = args.domain_mass
    unigram = {w: (1.0 - mass) * gen[w] + mass * dom[w] for w in distributed}
    total = sum(unigram.values())
    unigram = {w: p / total for w, p in unigram.items()}

    # Bigram counts: shipped Russian transcripts + repeated command phrases.
    counts: dict[str, Counter] = defaultdict(Counter)
    general_sentences = corpus_lines(args.model)
    weighted = [(s, 1) for s in general_sentences]
    weighted += [(s, args.domain_weight) for s in domain_sentences_list]
    vocab_set = set(vocab)
    for sentence, weight in weighted:
        tokens = [t for t in sentence if t in vocab_set]
        if not tokens:
            continue
        sequence = ["<s>", *tokens, "</s>"]
        for left, right in zip(sequence, sequence[1:]):
            counts[left][right] += weight

    bigrams = []
    backoff = {}
    for history, nexts in counts.items():
        c = sum(nexts.values())
        types = len(nexts)
        bo = types / (c + types)
        if history != "<s>":
            backoff[history] = bo
        for word, count in nexts.items():
            prob = count / (c + types) + bo * unigram.get(word, 0.0)
            bigrams.append((history, word, log10(prob)))
    for word in vocab:
        backoff.setdefault(word, 1.0)

    unigram_rows = [("<s>", -99.0, backoff.get("<s>", 1.0))]
    for word in vocab:
        if word == "[unk]":
            continue
        unigram_rows.append((word, log10(unigram[word]), backoff.get(word, 1.0)))
    for word in ("</s>", "[unk]"):
        unigram_rows.append((word, log10(unigram[word]), backoff.get(word, 1.0)))

    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "lm.arpa").write_text(_arpa(unigram_rows, bigrams), encoding="utf-8", newline="\n")
    (DOMAIN_DATA / "vocab.txt").write_text("\n".join(sorted(vocab)) + "\n", encoding="utf-8", newline="\n")
    with (DOMAIN_DATA / "lm_corpus.txt").open("w", encoding="utf-8", newline="\n") as handle:
        for sentence in domain_sentences_list:
            handle.write(" ".join(sentence) + "\n")

    stats = {
        "domain_words": len(domain),
        "general_words_available": len(general),
        "general_words_kept": len(kept_general),
        "vocabulary": len(vocab),
        "unigram_mass_domain": mass,
        "domain_corpus_sentences": len(domain_sentences_list),
        "general_corpus_sentences": len(general_sentences),
        "bigram_types": len(bigrams),
        "domain_word_unigram_mean": sum(unigram.get(w, 0.0) for w in domain) / max(len(domain), 1),
    }
    (args.out_dir / "lm_stats.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    unigram_sum = sum(10 ** p for _, p, _ in unigram_rows)
    print(f"vocabulary: {len(vocab)} ({len(domain)} domain + {len(kept_general)} general)")
    print(f"general corpus: {len(general_sentences)} sentences; "
          f"domain corpus: {len(domain_sentences_list)} sentences x{args.domain_weight}")
    print(f"unigram rows: {len(unigram_rows)}; bigram types: {len(bigrams)}; "
          f"unigram mass: {unigram_sum:.6f}")
    if not 0.99 <= unigram_sum <= 1.01:
        print("unigram probabilities do not sum to 1", file=sys.stderr)
        return 1
    return 0


def _arpa(unigrams, bigrams) -> str:
    unigram_lines = [f"{p:.6f}\t{w}\t{b:.6f}" for w, p, b in sorted(unigrams)]
    bigram_lines = [f"{p:.6f}\t{h} {w}" for h, w, p in sorted(bigrams)]
    return ("\\data\\\n"
            f"ngram 1={len(unigram_lines)}\n"
            f"ngram 2={len(bigram_lines)}\n\n"
            "\\1-grams:\n" + "\n".join(unigram_lines) + "\n\n"
            "\\2-grams:\n" + "\n".join(bigram_lines) + "\n\n"
            "\\end\\\n")


if __name__ == "__main__":
    sys.exit(main())
