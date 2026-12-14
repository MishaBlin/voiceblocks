"""Stage 1C live smoke: plain + grammar Vosk recognizers on same stdin PCM chunks.

Reads s16le 16kHz mono from stdin. Prints [CUR ]/[GRM ] partial (immediate) and final lines.
"""
from __future__ import annotations
import argparse, json, os, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # script dir is benchmark/, voiceblocks/ is repo root (/app in image)

GREEN, RESET = "\x1b[1;32m", "\x1b[0m"

def highlight(text: str, matcher) -> str:
    if not text or matcher is None or os.environ.get("NO_COLOR"):
        return text
    out = text
    for m in sorted(matcher.match_all(text), key=lambda m: m.start, reverse=True):
        out = out[:m.start] + GREEN + out[m.start:m.end] + RESET + out[m.end:]
    return out

def _similar(a: str, b: str, threshold: float) -> bool:
    from difflib import SequenceMatcher
    return a == b or SequenceMatcher(None, a, b).ratio() >= threshold

def agreed(word: str, text: str, threshold: float) -> bool:
    """Grammar mode is a free word bag: it snaps noise onto allowed words. Require the
    unconstrained decoder to have heard something similar in the same stream."""
    return any(_similar(word, tok, threshold) for tok in text.split())

def suffix(text: str, matcher, aliases: dict[str, str] | None = None) -> str:
    if not text: return ""
    cans = []
    padded = f" {text} "
    for split_name, canonical in (aliases or {}).items():  # "бед рок" spoken for a word the model lacks
        if f" {split_name} " in padded and canonical not in cans: cans.append(canonical)
    for m in (matcher.match_all(text) if matcher else []):
        if m.canonical not in cans: cans.append(m.canonical)
    return f" (canonical: {', '.join(cans)})" if cans else ""

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="/models/ru-large")
    ap.add_argument("--grammar", default="/app/benchmark/grammar.json")
    ap.add_argument("--chunk-ms", type=int, default=125)
    ap.add_argument("--no-grm", action="store_true", help="plain decoder only: compiled-HCLG models reject runtime grammars")
    ap.add_argument("--gate-cur", action="store_true", help="keep a GRM final only if the plain decoder heard something similar")
    ap.add_argument("--gate-threshold", type=float, default=0.7)
    ap.add_argument("--gate-window", type=float, default=2.5, help="seconds of recent plain-decoder words a GRM word may match")
    args = ap.parse_args()

    if not Path(args.model).is_dir():
        print(f"error: model dir {args.model} missing - run Step 0 extraction", file=sys.stderr); return 2
    if not args.no_grm and not Path(args.grammar).is_file():
        print(f"error: grammar file {args.grammar} missing - run Step 1: python benchmark/build_grammar.py", file=sys.stderr); return 2

    commands_file = os.environ.get("COMMANDS_FILE", "/config/commands.json")
    matching_file = os.environ.get("MATCHING_FILE", "/config/matching.json")
    try:
        from vosk import KaldiRecognizer, Model, SetLogLevel
    except ImportError as e:
        print(f"error: vosk unavailable: {e}", file=sys.stderr); return 2
    SetLogLevel(-1)
    phrases = [] if args.no_grm else json.loads(Path(args.grammar).read_text(encoding="utf-8"))
    aliases_path = Path(args.grammar).with_name("aliases.json")
    aliases = json.loads(aliases_path.read_text(encoding="utf-8")) if aliases_path.exists() else {}
    matcher = None
    if Path(commands_file).exists():
        from voiceblocks.matching import CommandMatcher
        settings = json.loads(Path(matching_file).read_text(encoding="utf-8")) if Path(matching_file).exists() else {}
        matcher = CommandMatcher(json.loads(Path(commands_file).read_text(encoding="utf-8-sig")), settings)
    note = "ru-small fallback: ru-large rejected runtime grammar (Step0 spike WARNING Runtime graphs are not supported)" if "ru-small" in args.model else "ru-large selected"
    print(f"bench1c model={args.model} note={note!r} grammar_phrases={len(phrases)} aliases={len(aliases)} matcher_groups={len(matcher.groups) if matcher else 0} commands={commands_file}", file=sys.stderr, flush=True)

    model = Model(args.model)
    recs = {"CUR": KaldiRecognizer(model, 16000)}
    if not args.no_grm:
        recs["GRM"] = KaldiRecognizer(model, 16000, json.dumps(phrases, ensure_ascii=False))
    chunk_bytes = int(16000 * 2 * args.chunk_ms / 1000)
    last_partial: dict[str, tuple] = {}
    cur_recent: list[tuple[float, str]] = []  # (time, word) from the plain decoder, for --gate-cur
    pending: list[tuple[float, str]] = []  # GRM finals awaiting their CUR window

    def flush_pending(now: float, force: bool = False):
        while pending and (force or pending[0][0] + args.gate_window <= now):
            t, text = pending.pop(0)
            window = " ".join(w for tw, w in cur_recent if abs(tw - t) <= args.gate_window)
            kept = " ".join(w for w in text.split() if agreed(w, window, args.gate_threshold))
            gated = len(text.split()) - len(kept.split())
            emit("GRM", "final", kept, t)
            if gated: print(f"[GRM ] {t:7.3f}s gated {gated} word(s) not heard by CUR", flush=True)
    start = None
    buf_in = sys.stdin.buffer

    def emit(mode: str, kind: str, text: str, elapsed: float):
        print(f"[{mode} ] {elapsed:7.3f}s {kind}: {highlight(text, matcher)}{suffix(text, matcher, aliases)}" if text else f"[{mode} ] {elapsed:7.3f}s {kind}:", flush=True)

    try:
        while True:
            data = b""
            while len(data) < chunk_bytes:
                part = buf_in.read(chunk_bytes - len(data))
                if not part: break
                data += part
            if not data: break
            if start is None: start = time.monotonic()
            elapsed = time.monotonic() - start
            for mode, rec in recs.items():
                if rec.AcceptWaveform(data):
                    text = json.loads(rec.Result()).get("text", "")
                    if mode == "CUR":
                        cur_recent = [(t, w) for t, w in cur_recent if t >= elapsed - 2 * args.gate_window]
                        cur_recent.extend((elapsed, w) for w in text.split())
                    if mode == "GRM" and args.gate_cur and text:
                        pending.append((elapsed, text))  # decide once the window around it is complete: GRM can finalize before CUR
                    else:
                        emit(mode, "final", text, elapsed)
                    last_partial.pop(mode, None)
                else:
                    text = json.loads(rec.PartialResult()).get("partial", "")
                    key = (text, suffix(text, matcher, aliases))
                    if text and key != last_partial.get(mode):
                        emit(mode, "partial", text, elapsed); last_partial[mode] = key
            if args.gate_cur: flush_pending(elapsed)
    except KeyboardInterrupt:
        pass
    elapsed = (time.monotonic() - start) if start else 0.0
    for mode, rec in recs.items():
        text = json.loads(rec.FinalResult()).get("text", "")
        if args.gate_cur and mode == "CUR":
            cur_recent.extend((elapsed, w) for w in text.split())
        if args.gate_cur and mode == "GRM":
            pending.append((elapsed, text))
        else:
            emit(mode, "final", text, elapsed)
    flush_pending(elapsed, force=True)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
