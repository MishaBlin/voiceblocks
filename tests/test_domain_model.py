"""Self-checks for the domain graph rebuild text stages (no Kaldi required)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "domain_model"))

import g2p_ru  # noqa: E402
from common import DOMAIN_DATA, base_phone, read_phones  # noqa: E402

MODEL = ROOT / "models" / "ru-large"


def _inventory() -> set[str]:
    phones = read_phones(MODEL / "graph" / "phones.txt")
    return {base_phone(p) for p in phones} - {"<eps>"} - {f"#{i}" for i in range(8)}


def test_g2p_uses_only_model_phones():
    inventory = _inventory()
    for word in ["бедрок", "незерит", "пилладжер", "зельеварка", "эндерман"]:
        phones = g2p_ru.transcribe(word)
        assert phones, word
        assert not g2p_ru.validate(phones, inventory), (word, phones)


def test_overrides_cover_new_domain_words_and_are_valid():
    inventory = _inventory()
    words = {w for w in (DOMAIN_DATA / "domain_words.txt").read_text(encoding="utf-8").split()}
    existing = set()
    with (MODEL / "graph" / "phones" / "align_lexicon.txt").open(encoding="utf-8") as handle:
        for line in handle:
            existing.add(line.split()[0])
    overrides = {}
    for line in (DOMAIN_DATA / "pronunciations_override.txt").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            word, pron = line.split("\t")
            overrides[word] = pron.split()
    missing = {w for w in words if w not in existing}
    assert missing <= set(overrides), sorted(missing - set(overrides))
    for word, phones in overrides.items():
        assert not g2p_ru.validate(phones, inventory), (word, phones)


def test_aliases_are_not_lexicon_entries():
    aliases = json.loads((DOMAIN_DATA / "aliases.json").read_text(encoding="utf-8"))
    lexicon = {line.split()[0] for line in
               (ROOT / "output" / "build" / "dict" / "lexicon.txt").read_text(encoding="utf-8").splitlines()
               if line.strip()}
    assert aliases
    for alias, canonical in aliases.items():
        assert " " not in canonical
        if " " in alias:  # multi-word spelling must be resolved after recognition
            assert alias not in lexicon
    assert set(aliases.values()) & lexicon


def test_language_model_is_well_formed():
    path = ROOT / "output" / "build" / "lm.arpa"
    lines = path.read_text(encoding="utf-8").splitlines()
    counts = {}
    section = 0
    unigrams, seen = {}, {}
    for line in lines:
        if line.startswith("ngram "):
            order, count = line.split()[1].split("=")
            counts[int(order)] = int(count)
        elif line.startswith("\\1-grams:"):
            section = 1
        elif line.startswith("\\2-grams:"):
            section = 2
        elif line.startswith("\\"):
            section = 0
        elif section and line.strip():
            parts = line.split("\t")
            seen[section] = seen.get(section, 0) + 1
            if section == 1:
                unigrams[parts[1]] = 10 ** float(parts[0])
                assert len(parts) == 3
            else:
                history, word = parts[1].split(" ")
                assert history in unigrams and word in unigrams
    assert seen[1] == counts[1] and seen.get(2, 0) == counts[2]
    assert 0.99 <= sum(unigrams.values()) <= 1.01
    assert "<s>" in unigrams and "</s>" in unigrams and "[unk]" in unigrams
