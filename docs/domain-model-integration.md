# Plugging the rebuilt domain model into the mod (`main` / `v2`)

The rebuilt model is a drop-in Vosk model: the bot code needs **no change**. The
only integration points are the model folder, `config/config.json`, and the
alias settings the matcher already supports.

## What already lines up

| Piece | Status |
|---|---|
| `voiceblocks/model_config.py` | `resolve_model()` accepts any folder name matching `[A-Za-z0-9][A-Za-z0-9_-]*` and only requires `am/final.mdl` + `conf/model.conf`. The rebuilt model has both. |
| `compose.yaml` | mounts `./models` read-only at `/models` (`MODEL_ROOT`), so a new folder appears with no compose edit. |
| `docker/Dockerfile` | Vosk is pinned to `vosk==0.3.45`, the same runtime the model was validated with. |
| `config/matching.json` | both branches already read `settings["aliases"]` (group id or canonical trigger → alias list), so alias canonicalization needs no code. |
| `minecraft-mod` | speaks the WebSocket protocol only; it never sees the model. No mod rebuild is needed for a model change. |

## Steps

### 1. Install the model next to the others

Copy the folder (584 MB, `am/` + `graph/HCLG.fst` + `conf/` + `ivector/`) into
`models/` on the bot host:

```sh
cp -r output/vosk-model-ru-0.42-domain models/ru-large-domain
```

The folder name is the model name; it is mounted at `/models/ru-large-domain`. It must match `[A-Za-z0-9][A-Za-z0-9_-]*` (no dots), so `ru-0.42-domain` would be rejected by `resolve_model()` with a ValueError.

### 2. Select it in `config/config.json`

```json
{"guild_id": 123, "model": "ru-large-domain"}
```

`resolve_model()` fails loudly if the folder is missing or incomplete; there is
no silent fallback to another model.

### 3. Merge the aliases (optional but recommended)

`data/domain/aliases.json` maps split-word spellings to the canonical trigger
(`"бед рок" → "бедрок"`). The matcher applies aliases **after** recognition, so
the lexicon never contains the split form. It reads
`settings["aliases"].get(group_or_canonical, [])`, so the settings need
`{canonical: [split, ...]}`. Merge only the entries that are safe for the
branch's vocabulary: drop an alias when it is already a trigger, or when its
canonical form is not a trigger on that branch.

```python
import json, subprocess
aliases = json.load(open("data/domain/aliases.json", encoding="utf-8"))
commands = json.loads(subprocess.check_output(["git", "show", "v2:config/commands.json"]))
triggers = {t for e in commands["voiceCommands"] for t in e["triggers"]}
canonical = {e["triggers"][0] for e in commands["voiceCommands"]}
merged = {}
for alias, target in aliases.items():
    if alias not in triggers and target in canonical:
        merged.setdefault(target, []).append(alias)
settings = json.load(open("config/matching.json", encoding="utf-8"))
settings["aliases"] = merged
json.dump(settings, open("config/matching.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
```

That keeps 31 aliases under 24 canonical keys on `main` and 30 under 22 on `v2`.
Verified with `CommandMatcher(commands, {"aliases": merged}).match("дио рит")`
returning `диорит` (without aliases it returns `None`), and `камне рез`
returning `камнерез` instead of `камень`.

### 4. Rebuild the mod only if `config/commands.json` changed

The Fabric mod embeds `config/commands.json` as `voiceblocks-groups.json` at
build time (`minecraft-mod/build.gradle`). A model change alone needs no mod
rebuild; a vocabulary change does:

```sh
docker build -f minecraft-mod/Dockerfile --output type=local,dest=dist .
```

## Fastest path

1. Copy the model, set `"model": "ru-large-domain"`, restart the bot
   (`./scripts/voiceblocks.sh stop && ./scripts/voiceblocks.sh start`).
2. Optionally merge aliases and restart.
3. Nothing else: the mod JAR, the WebSocket bridge and the Discord commands are
   untouched.

## Branch notes

- `main` and `v2` share `model_config.py`, `compose.yaml` and the matcher's
  alias support, so all steps are identical.
- `v2` has the slimmer `commands.json` (239 groups vs 1381) and a `mobs`-list
  schema in the mod; the model vocabulary already covers both trigger sets (the
  411 trigger strings are identical on both branches).
- Do **not** pass a runtime grammar (`KaldiRecognizer(model, rate, grammar)`):
  a compiled-HCLG model does not support one, and the bot never passes one.

## Verify after switching

```sh
docker compose run --rm --no-deps --entrypoint python voicebot -m voiceblocks.smoke_check
```

It loads the configured model, checks the bridge, and prints the vocabulary
size. Then say a few commands in Discord: a domain word that the original model
missed (`незерит`, `скалк`, `глоустоун`) should now be recognized, and ordinary
Russian should still work, with the caveat below.

## Realtime integration and false-positive control

The rebuilt graph is more eager than the original: every domain word now has a
pronunciation and a boosted LM weight, so a misheard ordinary word can land on
a command. Recognition quality alone will not keep that in check — the action
layer has to.

### Decide only on finalized segments

Use `AcceptWaveform()` → `Result()` and `FinalResult()`; never `PartialResult()`.
Partials are unstable, repeat, and would fire an event per revision.
`voiceblocks/recognition.py:165` already does this, plus a 0.45 s silence flush
(`:178`) and an 8 s utterance cap (`:169`) so a long pause still finalizes.
Keep that property: one finalized segment → at most one matching pass.

### Never pass a runtime grammar

`KaldiRecognizer(model, rate, grammar)` cannot work with a compiled HCLG: the
runtime rejects it (`Runtime graphs are not supported by this model`) because
the graph is static. The rebuilt model already contains every command trigger in
its lexicon and LM, so the grammar is redundant. Leave the bot's recognizer
construction without a grammar argument; a "fix" that adds one only produces a
warning and silently ignores it.

Scope: this applies to the compiled models (`ru-large`, `ru-large-domain`). A
dynamic-graph model (`ru-small`) does accept the grammar string — that is
stage-1 variant 1D in `benchmark/spec.md` and what `benchmark/live1c.py`
already does. The two must not be mixed: a keyword-filler graph is an offline
build for the compiled path, a grammar argument only for the dynamic one.

### Gate on match type and score, not raw text

`CommandMatcher.match()` returns only a canonical string; `match_all()` returns
`Match(group_id, canonical, matched_text, start, end, match_type, score)`
(`voiceblocks/matching.py:114`). Gate on the latter:

| `match_type` | Source | Allow |
|---|---|---|
| `exact` | literal trigger | yes |
| `alias` | `matching.json` aliases | yes |
| `morphology` | lemma overlap, same word count | yes for single-word triggers |
| `fuzzy` | Damerau-Levenshtein / phonetic | only long words, see below |

`matching.py` builds fuzzy candidates only for one-word, non-mob,
non-bedrock triggers of length ≥ 5 (`matching.py:73`) and requires a score margin over the
runner-up (`fuzzy_margin`, default 0.06, `:109`) plus `exclude_fuzzy`. Keep that
shape: fuzzy must never decide a short noun, and never decide when two groups
score within the margin.

`match_all()` returns `Match` with `score` and `start`/`end`
(`matching.py:18`), but `_result()` forwards only `CommandEvent`
(`recognition.py:20-27`), which drops the score, the span and the segment text.
So every gate above on confidence, contiguity or a carrier verb has to run inside
`_result()`, where the words are still in hand; gating after the event needs a
`score` field on `CommandEvent` first.

### Require a carrier verb or a short utterance

A bare noun ("крипер") is a legitimate command but is also the most common
false positive, because it is a single short word. Before acting on a bare
block/mob noun, require one of:

- a carrier verb in the same finalized segment (`убери`, `удали`, `поставь`,
  their variants), or
- a short utterance: 1–2 words, no other content words.

Anything longer that merely contains the noun should be ignored or treated as
low confidence, unless a carrier verb is present.

Two corrections to that rule as first written:

- The carrier branch cannot rely on the same segment. `_flush_silence()` calls
  `FinalResult()` + `Reset()` once 0.45 s pass without audio
  (`recognition.py:173-178`), so an ordinary pause between `убери` and `камень`
  splits the utterance and the verb lands in the previous segment. Carry the
  last carrier verb per speaker for ~2 s across `Reset()` instead: `Speaker`
  outlives the recognizer, so it is one field set in `_result()` when the
  finalized segment contains a word from `CARRIERS`
  (`prepare_language_model.py:22`). Do not widen the idle window — that adds
  latency to every command, the property being optimized.
- The short-utterance branch also admits the one-word case, so with a pause the
  gate collapses to "short utterance" — the exact false positive it exists to
  stop. `убери` … (пауза) … `камень` passes; `убери` … `камень у меня в
  сундуке` does not, because the second segment is five words and carries no
  verb. That asymmetry is a false negative, not a safety property.

### Use word confidences and span contiguity

Call `recognizer.SetWords(True)` so `FinalResult()` returns per-word
`conf`/`start`/`end`. Then:

- require the matched span to be contiguous in the word list (no gap between
  matched words);
- drop a match whose minimum word confidence is below a configured floor
  (start around 0.6 and tune with the benchmark);
- keep the canonical/matched text as decoded — canonicalization stays in
  post-processing, never in the lexicon.

`SetWords(True)` is not currently enabled in `RecognitionEngine`; enabling it
changes only the JSON payload, not the decode. Do it in the recognizer factory
so every speaker's recognizer has it.

### Debounce and cap

- Debounce repeated identical canonical commands per user within a short window
  (start at 1.5–2 s). Remember `(user_id, group_id, canonical)` → last fire.
- Cap emitted events per finalized utterance (e.g. 3) so a long rambling
  sentence cannot remove the world one noun at a time.
- Keep the existing dedupe key: event IDs embed `utterance` and `start`
  (`recognition.py:131`), which already prevents replaying a segment.

### Measuring false positives

Do not tune this by ear on live voice. Record an evaluation set once, then run
both models over the identical WAVs and a fixed reference list:

- For every finalized segment log: decoded text, `match_type`, `score`,
  `group_id`, and whether the command fired (yes/no). Never log or store audio
  from live sessions, and never log transcripts from Discord in production —
  this is an offline benchmark mode over the recorded set.
- Run the same files through the original `ru-large` and the rebuilt
  `ru-large-domain`; the difference in fired-but-not-reference events is the
  false-positive delta, and the difference in reference-but-not-fired is the
  recall gain.
- Report false positives per minute of speech, not per utterance, so a chatty
  test does not look worse than a quiet one.

`scripts/domain_model/validate_model.py` already decodes a manifest of
`{file, text, expect}` entries through both models and writes
`validation.json`; extend that report with the fired flag and match metadata
rather than writing a second harness.

### Latency points

- One `Model` is loaded once and shared (`recognition.py:54`); do not construct
  a model per speaker or per command.
- One `KaldiRecognizer` per opt-in speaker, created lazily and reused across
  utterances (`:153`).
- Decoding happens on the worker thread, never in Discord's audio callback; PCM
  crosses a bounded queue of 500 packets (`:70`), which drops rather than
  growing without limit.
- Measured RTF with the rebuilt model on this host: 0.067–0.069 on short domain
  clips and 0.098 on the 15 s Russian test WAV — about 0.07–0.10, i.e. well
  under real time. Budget the same order for the gating work: it is string and
  Levenshtein work on a handful of words, not audio processing.

## Known limitations

- Ordinary-Russian accuracy is slightly lower than the original 0.42 model on
  the shipped test WAV (`вершок` → `вейр шок`) because the vocabulary is pruned
  to the top 100k general words plus the domain vocabulary. Domain words are
  never pruned.
- The rebuilt model has no `rescore/` or `rnnlm/` directory, so the RNNLM
  rescoring pass of the original model is not used.
- Domain-word recall was checked on TTS audio and the shipped WAV only; there
  are no natural Russian recordings in the repo yet.
