"""Build benchmark/grammar.json: (pre-cleanup b66d79a union current) triggers intersected with model vocab.

Stdlib only. Run: python benchmark/build_grammar.py [--model-dir models/ru-small]
Selected model (Step 0 spike): ru-large rejected runtime grammar, ru-small accepted -> default ru-small when present via --model-dir; auto-prefer ru-small.
"""
from __future__ import annotations
import argparse, json, re, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Inline copy of normalize() semantics from voiceblocks/matching.py:13 (host has no pymorphy3).
def normalize(text: str) -> str:
    return " ".join(re.findall(r"[\w]+", text.casefold().replace("ё", "е")))

def entries(data: dict) -> list[dict]:
    return data.get("voiceCommands") or data.get("commands") or []

def load_word_set(model_dir: Path) -> set[str]:
    words_path = model_dir / "graph" / "words.txt"
    if words_path.exists():
        ws = set()
        with words_path.open(encoding="utf-8", errors="ignore") as f:
            for line in f:
                p = line.split()
                if p: ws.add(p[0])
        return ws
    # ru-small ships no words.txt; its symbol table is embedded in graph/Gr.fst (deviation from plan, Step 0 finding).
    fst = model_dir / "graph" / "Gr.fst"
    if not fst.exists():
        raise FileNotFoundError(words_path)
    txt = fst.read_bytes().decode("utf-8", errors="ignore")
    ws = {w.strip("-") for w in re.findall(r"[а-яё]+(?:-[а-яё]+)*", txt)}
    ws.update({"[unk]", "<eps>", "</s>", "!SIL"})
    return ws

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-dir", default=None, help="default: models/ru-small if present else models/ru-large (Step0 spike selected ru-small)")
    ap.add_argument("--out", default=str(ROOT / "benchmark" / "grammar.json"))
    ap.add_argument("--min-words", type=int, default=1, help="drop phrases with fewer words (2 = fewer false triggers, loses single-word commands)")
    ap.add_argument("--max-splits", type=int, default=2, help="split aliases per unknown word (бедрок -> бед рок)")
    args = ap.parse_args()
    model_dir = Path(args.model_dir) if args.model_dir else (
        ROOT / "models" / "ru-small" if (ROOT / "models" / "ru-small").exists() else ROOT / "models" / "ru-large")
    try:
        word_set = load_word_set(model_dir)
    except FileNotFoundError as e:
        print(f"error: {e} missing - run Step 0 extraction first", file=sys.stderr); return 2
    try:
        old_raw = subprocess.run(["git", "show", "b66d79a:config/commands.json"], cwd=ROOT,
                                 capture_output=True, text=True, encoding="utf-8", check=True).stdout
    except subprocess.CalledProcessError as e:
        print(f"error: git show b66d79a:config/commands.json failed: {e.stderr.strip()}", file=sys.stderr); return 2
    groups, seen_keys = [], set()
    for data in (json.loads(old_raw),
                 json.loads((ROOT / "config" / "commands.json").read_text(encoding="utf-8-sig"))):
        for e in entries(data):
            trigs = [t for t in (normalize(x) for x in e.get("triggers", [])) if t]
            if trigs and tuple(trigs) not in seen_keys:
                seen_keys.add(tuple(trigs)); groups.append({"triggers": trigs, "label": trigs[0]})
    all_phrases = sorted({t for g in groups for t in g["triggers"]})
    kept, dropped_words, oov_singles = [], set(), []
    for p in all_phrases:
        missing = [w for w in p.split() if w not in word_set]
        if missing:
            dropped_words.update(missing)
            if len(p.split()) == 1: oov_singles.append(p)
        else: kept.append(p)

    # Model lexicon lacks compounds the user says aloud (бедрок, редстоун, крипер); Kaldi can only
    # decode their halves as separate words, so emit "бед рок" as a phrase and map it back to the word.
    aliases: dict[str, str] = {}
    for word in oov_singles:
        splits = [(i, word[:i] + " " + word[i:]) for i in range(3, len(word) - 2)
                  if word[:i] in word_set and word[i:] in word_set]
        splits.sort(key=lambda s: abs(s[0] - len(word) / 2))
        for _, phrase in splits[:args.max_splits]:
            aliases[phrase] = word
    alias_phrases = sorted(aliases)
    for p in kept + alias_phrases:
        assert all(w in word_set for w in p.split()), p

    kept_set = set(kept) | set(aliases.values())
    dropped_groups = [g["label"] for g in groups if not any(t in kept_set for t in g["triggers"])]
    out = (kept if args.min_words <= 1 else [p for p in kept if len(p.split()) >= args.min_words]) + alias_phrases + ["[unk]"]
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    Path(args.out).with_name("aliases.json").write_text(json.dumps(aliases, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"model: {model_dir} vocab_words={len(word_set)}")
    print(f"phrases before intersection: {len(all_phrases)} (groups={len(groups)})")
    print(f"phrases after intersection: {len(kept)}; split aliases: {len(alias_phrases)} -> {args.out} has {len(out)} ({args.out}, min_words={args.min_words})")
    print(f"split aliases: {'; '.join(f'{a} -> {c}' for a, c in list(aliases.items())[:20])}{' ...' if len(aliases) > 20 else ''}")
    print(f"dropped words ({len(dropped_words)}): {' '.join(sorted(dropped_words))}")
    print(f"fully dropped groups ({len(dropped_groups)}): {', '.join(dropped_groups)}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
