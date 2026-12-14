#!/usr/bin/env python3
"""Validate the rebuilt model through the real Vosk API.

Checks: the model loads, ordinary Russian still decodes, every domain word is in
the graph vocabulary, and (with a manifest of audio) expected domain words are
actually recognized. Writes a JSON report; no audio is modified or stored.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import wave
from pathlib import Path

from common import BUILT_MODEL, DEFAULT_MODEL, DOMAIN_DATA, read_words


def decode(model, path: Path) -> tuple[str, float]:
    from vosk import KaldiRecognizer
    with wave.open(str(path)) as handle:
        recognizer = KaldiRecognizer(model, handle.getframerate())
        recognizer.SetWords(True)
        started = time.perf_counter()
        while True:
            data = handle.readframes(4000)
            if not data:
                break
            recognizer.AcceptWaveform(data)
        elapsed = time.perf_counter() - started
        duration = handle.getnframes() / handle.getframerate()
    return json.loads(recognizer.FinalResult())["text"], elapsed / max(duration, 1e-9)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=Path, default=BUILT_MODEL)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--manifest", type=Path,
                        help="JSON list of {file, text, expect?} entries")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    from vosk import Model, SetLogLevel
    SetLogLevel(-1)

    report = {"model": str(args.model), "baseline": str(args.baseline), "entries": []}
    started = time.perf_counter()
    rebuilt = Model(str(args.model))
    report["load_seconds"] = round(time.perf_counter() - started, 3)
    baseline = Model(str(args.baseline)) if args.baseline.is_dir() else None

    words = read_words(args.model / "graph" / "words.txt")
    domain = [line.strip() for line in (DOMAIN_DATA / "domain_words.txt")
              .read_text(encoding="utf-8").splitlines() if line.strip()]
    report["vocabulary"] = len(words)
    report["domain_words"] = len(domain)
    report["domain_missing"] = sorted(w for w in domain if w not in words)

    entries = []
    if args.manifest:
        entries = json.loads(args.manifest.read_text(encoding="utf-8"))
    elif (args.model / "decoder-test.wav").is_file():
        entries = [{"file": str(args.model / "decoder-test.wav")}]
    if not entries and (args.baseline / "decoder-test.wav").is_file():
        entries = [{"file": str(args.baseline / "decoder-test.wav")}]

    failures = []
    for entry in entries:
        path = Path(entry["file"])
        if not path.is_file():
            failures.append(f"missing audio: {path}")
            continue
        text, rtf = decode(rebuilt, path)
        row = {"file": str(path), "rebuilt": text, "rtf": round(rtf, 3)}
        if baseline is not None:
            row["baseline"] = decode(baseline, path)[0]
        if entry.get("text"):
            row["reference"] = entry["text"]
        for expected in entry.get("expect", []):
            if expected not in text:
                failures.append(f"{path.name}: expected {expected!r} in {text!r}")
        report["entries"].append(row)

    report["failures"] = failures
    print(json.dumps(report, ensure_ascii=False, indent=1))
    out = args.out or (args.model / "validation.json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 1 if failures or report["domain_missing"] else 0


if __name__ == "__main__":
    sys.exit(main())
