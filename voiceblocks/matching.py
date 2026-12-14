"""Russian game vocabulary: exact, aliases, morphology, conservative fuzzy matching."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import lru_cache

import pymorphy3
from rapidfuzz.distance import DamerauLevenshtein


def normalize(text: str) -> str:
    return " ".join(re.findall(r"[\w]+", text.casefold().replace("ё", "е")))


@dataclass(frozen=True)
class Match:
    group_id: str
    canonical: str
    matched_text: str
    start: int
    end: int
    match_type: str
    score: float = 1.0


class CommandMatcher:
    def __init__(self, definitions: dict, settings: dict | None = None):
        self.settings = settings or {}
        self.morph = pymorphy3.MorphAnalyzer()
        self.by_first_lemma = {}
        self.fuzzy_entries = []
        self.groups = {}
        exact_owners = {}
        for entry in definitions["voiceCommands"]:
            triggers = [normalize(t) for t in entry["triggers"] if normalize(t)]
            if not triggers:
                continue
            mobs = entry.get("mobs")
            if mobs:
                mobs = sorted(set(mobs))
                if any(m in {"minecraft:ender_dragon", "minecraft:player"} for m in mobs):
                    raise ValueError("Protected entity")
                group = entry.get("id") or ("mob_" + mobs[0] if len(mobs) == 1 else "mobs_" + hashlib.sha256("\n".join(mobs).encode()).hexdigest()[:16])
                targets = {"mobs": mobs}
            else:
                blocks = sorted(set(entry["blocks"]))
                group = entry.get("id") or "blocks_" + hashlib.sha256("\n".join(blocks).encode()).hexdigest()[:16]
                targets = {"blocks": blocks}
            canonical = triggers[0]
            if group in self.groups:
                raise ValueError("Duplicate command group ID")
            self.groups[group] = {"canonical": canonical, **targets}
            exact_only = not mobs and "minecraft:bedrock" in blocks
            aliases = []
            if "булыжник" in triggers:
                aliases += ["булыга", "булыжка"]
            aliases += self.settings.get("aliases", {}).get(group, [])
            aliases += self.settings.get("aliases", {}).get(canonical, [])
            for trigger, kind in [(t, "exact") for t in triggers] + [(normalize(t), "alias") for t in aliases]:
                if not trigger:
                    continue
                owner = exact_owners.get(trigger)
                if owner and owner != group:
                    raise ValueError(f"Ambiguous configured trigger: {trigger}")
                exact_owners[trigger] = group
                words = tuple(trigger.split())
                item = (words, group, canonical, kind, exact_only)
                for lemma in self.lemmas(words[0]):
                    self.by_first_lemma.setdefault(lemma, set()).add(item)
                if not mobs and not exact_only and len(words) == 1 and len(words[0]) >= 5:
                    self.fuzzy_entries.append((words[0], group, canonical))
        self.fuzzy_enabled = self.settings.get("fuzzy_enabled", True)

    @lru_cache(maxsize=8192)
    def lemmas(self, word: str) -> frozenset[str]:
        parses = self.morph.parse(word)
        # Preserve literal spelling and plausible dictionary analyses, not every
        # speculative parse of an unknown word.
        result = {word}
        for p in parses:
            if p.is_known and p.score >= 0.1:
                result.add(p.normal_form.replace("ё", "е"))
        return frozenset(result)

    @staticmethod
    def phonetic(word: str) -> str:
        # Mild Russian sound convergence; intentionally not a universal stemmer.
        return word.translate(str.maketrans({"ё": "е", "з": "с", "б": "п", "д": "т", "г": "к", "в": "ф"}))

    def _fuzzy(self, word: str):
        if not self.fuzzy_enabled or len(word) < 5 or word in self.settings.get("exclude_fuzzy", []):
            return None
        scores = {}
        for target, group, canonical in self.fuzzy_entries:
            if abs(len(word) - len(target)) > 2:
                continue
            raw = DamerauLevenshtein.normalized_similarity(word, target)
            phone = DamerauLevenshtein.normalized_similarity(self.phonetic(word), self.phonetic(target))
            score = max(raw, phone * 0.96)
            threshold = 0.80 if min(len(word), len(target)) >= 7 else 0.83
            if score >= threshold and score > scores.get(group, (0, ""))[0]:
                scores[group] = (score, canonical)
        ranked = sorted(scores.items(), key=lambda item: item[1][0], reverse=True)
        if not ranked:
            return None
        group, (score, canonical) = ranked[0]
        margin = float(self.settings.get("fuzzy_margin", 0.06))
        if len(ranked) > 1 and score - ranked[1][1][0] < margin:
            return None
        return group, canonical, score

    def match_all(self, text: str, *, partial: bool = False) -> list[Match]:
        tokens = list(re.finditer(r"[\w]+", text.casefold().replace("ё", "е")))
        words = [t.group() for t in tokens]
        occupied = set()
        results = []
        # Longest meaningful phrase wins, including inflected compounds. For
        # equal spans literal names/aliases beat morphology. Resolve conflicting
        # morphological groups conservatively instead of relying on list order.
        candidates = []
        # A trailing prefix may still become a longer command, even if it
        # spans several words or starts before the current match.
        unresolved = len(words)
        for start, word in enumerate(words):
            entries = set()
            for lemma in self.lemmas(word):
                entries.update(self.by_first_lemma.get(lemma, ()))
            for expected, group, canonical, kind, exact_only in entries:
                end = start + len(expected)
                if end > len(words):
                    if partial and start < unresolved and all(
                            a == b or (not exact_only and self.lemmas(a) & self.lemmas(b))
                            for a, b in zip(words[start:], expected)):
                        unresolved = start
                    continue
                actual = tuple(words[start:end])
                literal = actual == expected
                if literal or (not exact_only and all(
                        self.lemmas(a) & self.lemmas(b) for a, b in zip(actual, expected))):
                    candidates.append((-(end-start), 0 if literal else 1, start, end,
                                       group, canonical, kind if literal else "morphology"))
        for length, rank, start, end, group, canonical, kind in sorted(candidates):
            if any(i in occupied for i in range(start, end)):
                continue
            owners = {c[4] for c in candidates if c[:4] == (length, rank, start, end)}
            if len(owners) != 1:
                continue
            occupied.update(range(start, end))
            if partial and (end > unresolved or "minecraft:bedrock" in self.groups[group].get("blocks", ())):
                continue
            a, b = tokens[start].start(), tokens[end-1].end()
            results.append(Match(group, canonical, text[a:b], a, b, kind))
        if partial:
            return sorted(results, key=lambda match: match.start)
        for i, word in enumerate(words):
            if i in occupied:
                continue
            fuzzy = self._fuzzy(word)
            if fuzzy:
                group, canonical, score = fuzzy
                a, b = tokens[i].span()
                results.append(Match(group, canonical, text[a:b], a, b, "fuzzy", score))
        return sorted(results, key=lambda match: match.start)

    def match(self, text: str) -> str | None:
        matches = self.match_all(text)
        return matches[0].canonical if matches else None
