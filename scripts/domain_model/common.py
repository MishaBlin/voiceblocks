"""Shared helpers for the vosk-model-ru-0.42 domain graph rebuild."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL = ROOT / "models" / "ru-large"
DOMAIN_DATA = ROOT / "data" / "domain"
OUTPUT_ROOT = ROOT / "output"
BUILT_MODEL = OUTPUT_ROOT / "vosk-model-ru-0.42-domain"

SPECIAL_WORDS = {"<eps>", "!SIL", "<s>", "</s>", "[unk]"}
WORD_POSITION = ("_B", "_I", "_E", "_S")
SILENCE_PHONES = ("SIL", "GBG")


def normalize(text: str) -> str:
    return " ".join(re.findall(r"[\w]+", text.casefold().replace("ё", "е")))


def tokenize(text: str) -> list[str]:
    """Same normalization as production matching, one token per word."""
    return normalize(text).split()


def base_phone(phone: str) -> str:
    return phone[:-2] if phone.endswith(WORD_POSITION) else phone


def read_words(path: Path) -> dict[str, int]:
    words = {}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            parts = line.split()
            if len(parts) == 2:
                words[parts[0]] = int(parts[1])
    return words


def read_align_lexicon(path: Path):
    """Yield (word, [word-position phones]) from Kaldi's align_lexicon.txt."""
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            parts = line.split()
            if len(parts) >= 3:
                yield parts[0], parts[2:]


def read_phones(path: Path) -> dict[str, int]:
    return read_words(path)


def base_inventory(phones: dict[str, int]) -> tuple[list[str], list[str]]:
    """Split base phones into (silence, nonsilence) preserving model order."""
    silence, nonsilence = [], []
    for phone in sorted(phones, key=phones.get):
        if phone == "<eps>" or phone.startswith("#"):
            continue
        base = base_phone(phone)
        if base in SILENCE_PHONES:
            if base not in silence:
                silence.append(base)
        elif base not in nonsilence:
            nonsilence.append(base)
    return silence, nonsilence


def load_commands(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    return data.get("voiceCommands") or data.get("commands") or []


def trigger_phrases(commands: list[dict]) -> list[str]:
    phrases = []
    for entry in commands:
        for trigger in entry.get("triggers", []):
            phrase = normalize(trigger)
            if phrase:
                phrases.append(phrase)
    return sorted(set(phrases))


def read_tsv_pairs(path: Path) -> dict[str, str]:
    pairs = {}
    if not path.is_file():
        return pairs
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(None, 1)
            if len(parts) == 2:
                pairs[parts[0]] = parts[1].strip()
    return pairs
