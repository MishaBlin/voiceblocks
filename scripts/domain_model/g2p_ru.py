"""Rule-based Russian G2P for the vosk-model-ru-0.42 phone set.

Produces base (word-position-free) phones such as ``bj e0 d r o0 k``. Stress is
not guessed: every vowel is emitted as unstressed (``0``); the model's own
lexicon contains 7.5% unstressed entries (including ``бедрок``), and hand
overrides supply stress where it matters. Output is always validated against the
acoustic model's phone inventory by the caller.
"""
from __future__ import annotations

VOWEL = {"а": "a", "о": "o", "у": "u", "ы": "y", "э": "e", "и": "i"}
IOTATED = {"е": "e", "ё": "o", "ю": "u", "я": "a"}
CONSONANT = {
    "б": "b", "в": "v", "г": "g", "д": "d", "ж": "zh", "з": "z", "й": "j",
    "к": "k", "л": "l", "м": "m", "н": "n", "п": "p", "р": "r", "с": "s",
    "т": "t", "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch",
}
# Consonants with a palatalized counterpart in this phone set.
SOFTENABLE = {"b", "v", "g", "d", "f", "h", "k", "l", "m", "n", "p", "r", "s", "t", "z"}
ALWAYS_HARD = {"ж", "ш", "ц"}
ALWAYS_SOFT = {"ч", "щ"}
SOFT_SIGNS = {"ь"}
HARD_SIGNS = {"ъ"}
CYRILLIC = set(VOWEL) | set(IOTATED) | set(CONSONANT) | SOFT_SIGNS | HARD_SIGNS


def _soften(phone: str) -> str:
    return phone + "j" if phone in SOFTENABLE else phone


def transcribe(word: str) -> list[str]:
    """Return base phones for a Russian word, or [] for unsupported scripts."""
    text = word.casefold().replace("ё", "ё")
    if not text or any(ch not in CYRILLIC for ch in text):
        return []
    phones: list[str] = []
    prev_letter = ""
    prev_phone = ""
    for index, ch in enumerate(text):
        nxt = text[index + 1] if index + 1 < len(text) else ""
        if ch in HARD_SIGNS:
            prev_letter = ch
            continue
        if ch in SOFT_SIGNS:
            if phones and prev_letter in CONSONANT and phones[-1] in SOFTENABLE:
                phones[-1] = _soften(phones[-1])
            prev_letter = ch
            continue
        if ch in CONSONANT:
            phone = CONSONANT[ch]
            if ch in ALWAYS_SOFT:
                phones.append(phone)
            elif ch in ALWAYS_HARD:
                phones.append(phone)
            elif nxt in SOFT_SIGNS or nxt in {"е", "ё", "и", "ю", "я"}:
                phones.append(_soften(phone))
            else:
                phones.append(phone)
            prev_phone = phones[-1]
            prev_letter = ch
            continue
        if ch in VOWEL:
            phone = VOWEL[ch]
            if ch == "и" and prev_letter in ALWAYS_HARD:
                phone = "y"
            phones.append(phone + "0")
        elif ch in IOTATED:
            phone = IOTATED[ch]
            after_vowel = prev_letter in VOWEL or prev_letter in IOTATED or prev_letter in SOFT_SIGNS or prev_letter in HARD_SIGNS
            if not phones or after_vowel:
                phones.append("j")
            phones.append(phone + "0")
        prev_letter = ch
    # Russian geminates are pronounced single.
    collapsed: list[str] = []
    for phone in phones:
        if collapsed and phone == collapsed[-1] and phone in CONSONANT.values():
            continue
        collapsed.append(phone)
    return collapsed


def validate(phones: list[str], inventory: set[str]) -> list[str]:
    return [p for p in phones if p not in inventory]
