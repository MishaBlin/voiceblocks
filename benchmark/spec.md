# Russian Keyword Detection Benchmark

## 1. Objective

Find a way to detect Russian Minecraft keywords **in real time, as soon as
they are spoken**, instead of waiting for a finished phrase, converting it
to text, and only then searching for the keyword.

This is a refactor benchmark. The question is not "which model has the best
transcription?" Full-sentence transcription quality (WER) is not a goal.

The benchmark runs in two stages:

1. **Stage 1:** Keep the current model. Test new detection approaches:
   partial results, grammar constraints, dictionary strategies, and
   keyword-spotting style decoding.
2. **Stage 2:** Compare the Stage 1 winner against other models that could
   improve speed or quality.

### Current production path (baseline)

- Discord audio (48 kHz Opus) is converted to mono 16 kHz and decoded by
  Vosk, one speaker at a time, in a single worker thread.
- Detection uses only finished results: a Vosk endpoint, or a forced final
  result after 0.45 s of silence. This waiting time is the latency floor
  that Stage 1 must try to remove.
- After recognition, `CommandMatcher` searches the finished text using
  exact match, Russian lemmas, phonetic folding, and fuzzy matching.

### Fixed rules for all tests

- **False activations:** at most **1 per hour** of evaluated audio.
- **Missed detections:** at most **1 miss per trigger per 10-minute
  block**. The denominator is trigger opportunities in the block: a
  10-minute block only counts for a trigger that is spoken at least
  10 times in that block, and then at most 1 of those 10+ opportunities
  may be missed (see Section 4 for dataset sizing). Report, per trigger:
  opportunities, misses, and blocks covered — not only the normalized
  number.
- **Immediate detection:** emit on the **first** partial-result or
  dictionary/grammar match — no stability or confirmation window, no
  waiting for the end of the phrase, a VAD endpoint, or a silence pause.
  Later duplicates of the same spoken keyword are suppressed. The
  false-activation budget above is the gate that controls the risk of
  emitting early; a stability/confidence sweep is run only as an ablation
  (Section 5), never as the headline configuration. The current
  final-only pipeline is the exception: it is the baseline we compare
  against.
- A configuration that breaks the false-activation or miss budget does not
  pass, even if it is very fast.

## 2. Baseline model (pin before any test)

The repo is currently ambiguous: the code default is `ru-small`
(`voiceblocks/model_config.py`), the deployment docs say `ru-large`, and
only unextracted model archives are present on this machine.

Before Stage 1:

- Extract `vosk-model-ru-0.42` to `models/ru-large` and select it in
  `config/config.json`. This is the Stage 1 model.
- Record: exact model archive/version, folder name, and all decoder
  settings. Use the same pinned model for every Stage 1 variant.
- If the small model is ever chosen instead, change it here first, then
  rerun the baseline. Do not mix models inside Stage 1.

Source: https://alphacephei.com/vosk/models

## 3. Test conditions

All results that decide the winner use the production-shaped setup:

- Mac Docker host, CPU only, limited to 4 CPUs (as in `compose.yaml`).
- Python with `vosk==0.3.45`.
- Audio replayed through the real chain: Discord-quality Opus at 48 kHz,
  converted to mono, resampled to 16 kHz.
- Audio is fed at **1x real-time pace** with original timestamps preserved.
  Decoding a file as fast as possible is not a valid latency test.
- One shared model, separate decoder state per speaker, as in production.

GPU, CUDA, CoreML, Metal, and other computers are out of scope unless the
team first decides to move the production host. Numbers from GPU hardware
must never be used to pick the winner for the CPU deployment.

## 4. Test dataset

Create one fixed dataset. Every pipeline is tested on the same audio.

### Speakers

- Several speakers with different accents, speed, pitch, and articulation.
- Different microphones and distances from the microphone.
- Speaker identity stored in metadata (needed to spot a weak speaker).
- Speakers are recorded with explicit consent. Production stores no audio
  or transcripts; the dataset must not silently change that rule.

### Vocabulary coverage

The full production vocabulary: **261 trigger groups, 594 triggers**
(including multiword triggers) from `config/commands.json`.

- Every trigger is spoken clean by at least two different speakers.
- Include common blocks, uncommon/new blocks, entities, English-origin
  names spoken in Russian, slang/abbreviations, and known aliases.
- Include phonetically similar names from the vocabulary.

### Dataset sizing for the miss budget

One clean utterance per trigger cannot validate the miss budget: with a
single opportunity, "at most 1 miss" passes even at 0% recall. To make
the budget observable:

- Evaluated audio is divided into consecutive **10-minute blocks**
  (utterances concatenated with normal pauses; the clock is the audio
  timeline).
- A block counts for a trigger only if that trigger has **at least
  10 opportunities** (spoken utterances) in the block.
- Every trigger must appear in **at least one qualifying block**;
  two qualifying blocks (different speakers/conditions) are preferred.
- Per qualifying block and trigger: **misses ≤ 1 out of ≥10
  opportunities**.
- The ≥10 opportunities per trigger must come from at least 3 distinct
  source recordings (different speakers or takes). Remaining
  opportunities may be generated variants (Section 4, recording
  conditions) or repeats of an utterance in different conditions; report
  per trigger: opportunities, distinct source recordings, misses, and
  qualifying blocks.

### Recording conditions

From the same original recordings, generate variants — do not record
separate takes per model:

- Clean speech.
- Discord/Opus-compressed speech.
- Background game audio and background conversation.
- Low volume, clipped or noisy speech, greater microphone distance.

### Negative samples

Speech with **no** valid keyword, used to measure false activations:

- Similar-sounding ordinary Russian words.
- Partial pronunciations and false starts.
- Hesitations and unrelated English words.
- Background conversation without keywords.

### Timing annotation

For every spoken keyword, store the **word onset time** and **word end
time** in the audio. Without these, onset-to-detection latency cannot be
measured honestly. Spliced/constructed audio (known timing by design)
plus real recordings (approximate timing) are both acceptable.

Keep the original recordings unchanged. Variants are generated files.

## 5. Stage 1 — same model, new detection approaches

All variants use the pinned Vosk model from Section 2, on the test
conditions from Section 3, with one active stream.

| # | Pipeline | What it tests |
|---|---|---|
| 1A | Finished result + current text matcher (control) | Today's production path; the latency floor |
| 1B | Partial results + text matcher, emitted on first match | Can early text matching beat the 0.45 s wait without false alarms? |
| 1C | Grammar-constrained Vosk (grammar built from all triggers, aliases, and dictionary variants), finished and partial results | Does limiting the decoder to our vocabulary make results earlier and cleaner? |
| 1D | Keyword-filler style decoding with the same model, if feasible (grammar that waits for a keyword and rejects everything else) | Detection without transcribing the whole phrase |

Headline configuration for 1B–1D is **immediate emission**: the first
partial, dictionary, or grammar match is emitted at once, with no
stability or confirmation window (Section 1). Duplicate emissions of the
same spoken keyword are suppressed and count once, at the first correct
emission.

A stability/confidence sweep (requiring a partial to persist, or exceed a
confidence threshold, before emitting) is an **ablation only**: run it to
quantify how much latency a confirmation window would buy back in false
alarms, but do not present a swept setting as the headline result. The
headline result must pass the false-activation budget (≤ 1/hour) with
immediate emission, or be reported as not passing.

### Dictionary strategies (tested inside Stage 1)

Apply these to the same recognition output, so their effect is isolated:

1. Exact trigger-text match.
2. Current matcher: exact + lemma + phonetic folding + fuzzy matching.
3. Pronunciation dictionary: triggers, aliases, and word-form variants
   compiled into grammars or phonetic sequences and matched during/right
   after decoding, instead of only post-hoc on finished text.

Report end-to-end results per dictionary strategy, plus the raw
recognition result without dictionary matching (diagnostic only, so weak
models are not hidden by a strong dictionary, and vice versa).

### Stage 1 exit rule

Stage 1 succeeds if a variant meets both budgets from Section 1
(false activations ≤ 1/hour; misses ≤ 1 per trigger in every qualifying
10-minute block) and beats the 1A control on p95 onset-to-detection
latency. If no variant meets the budgets, record the best tradeoff found
and proceed to Stage 2 with the control as the baseline to beat.

## 6. Stage 2 — compare against other models

Compare the Stage 1 winner against alternative streaming models that
could improve speed or quality. Add candidates **one at a time**, only
after verifying each one actually streams on CPU in our conditions.

Candidates, in order:

1. **GigaAM-v4 RNN-T** — Russian streaming model.
   https://github.com/salute-developers/GigaAM
   Verify first: how chunking works in its API, and whether chunk size is
   a real parameter we can set.
2. **sherpa-onnx Zipformer Russian** (`sherpa-onnx-zipformer-ru-2025-04-20`,
   including the INT8 variant) — streaming-capable ONNX runtime.
   https://github.com/k2-fsa/sherpa-onnx
   Note: the current spec draft describes this as an export of a Vosk
   model; verify that claim. If true, treat it as a runtime comparison,
   not a new acoustic model.
3. **Vosk small** (`vosk-model-small-ru-0.22`) — already available; include
   only as a speed/quality tradeoff reference.

For each Stage 2 model, reuse the best Stage 1 dictionary strategy where
the model supports it, with immediate emission as the headline
configuration (Section 5). Same dataset, same 1x pacing, same 4-CPU
limit, same budgets.

Deferred unless Stage 2 is inconclusive: T-one, NVIDIA NeMo
FastConformer, Whisper, GigaAM-v4 CTC. Offline/full-utterance models
cannot answer the real-time question and are not needed to pick a winner.

After choosing the overall winner, run it with 1 and 4 concurrent active
streams. Note that today's single worker thread serializes speakers; a
large latency increase at 4 streams is a finding about the architecture,
not just the model, and must be reported as such.

## 7. Metrics

Primary metrics (decide the winner):

| Metric | Definition |
|---|---|
| Keyword recall (end-to-end) | Spoken keywords detected with the correct canonical trigger group, after the dictionary/matcher |
| Misses per trigger | Per qualifying 10-minute block (Section 4): misses out of ≥10 opportunities for that trigger; budget: ≤ 1 miss per trigger per qualifying block. Report opportunities, distinct sources, and raw misses per trigger |
| False activations | Detections with no matching spoken keyword, per hour of evaluated audio; budget: ≤ 1/hour |
| Onset-to-detection latency | Word onset → first correct emission (immediate emission, Section 1); report p50 and p95 |
| Detected before word end | Percentage of keywords emitted before the speaker finished the word |
| RTF at 1x pacing | Processing time / audio duration under real-time replay; must stay below 1.0 at 4 CPUs |

Secondary metrics (report, do not decide alone):

- Raw recognition accuracy without dictionary matching (diagnostic).
- Worst-speaker recall (minimum across speakers).
- End-to-detection latency and the share caused by endpoint/silence waiting.
- Peak RAM and model loading time.
- Ablation: effect of a stability/confidence window on latency and false
  activations (Section 5). Never the headline configuration.

Not used: WER as a primary metric, p99 on a small dataset, GPU/VRAM
utilization, per-category tables. Categories are already covered by the
dataset design in Section 4.

Early detection gets credit: emitting before the word ends is better than
emitting right after, provided it is correct and within the false
activation budget.

## 8. Procedure

1. Pin the baseline model (Section 2) and freeze the dataset (Section 4).
2. Warm up each model once before measuring. Load each model once per run.
3. Replay the same audio, at 1x pace, through every pipeline.
4. Record every emission with its audio timestamp: time and canonical
   trigger. Emissions are immediate by default (Section 1); duplicates
   of one spoken keyword are suppressed after the first.
5. Score emissions against ground truth (trigger + onset/end times):
   match, miss, duplicate, or false activation. Aggregate misses per
   trigger per qualifying 10-minute block (Section 4).
6. As an ablation only, rerun the best pipeline with stability/confidence
   settings to quantify their latency/false-activation tradeoff.
7. Repeat the winning configuration multiple times; report medians and
   p95, not only averages.
8. Stage 2 winners are retested at 4 concurrent streams (Section 6).

Record for every run: model name/version, pipeline variant, dictionary
strategy, chunk size (if applicable), sample rate and resampling path,
CPU limit, and dataset version.

## 9. Results format

One row per pipeline/configuration (headline, immediate-emission config).

| Stage | Pipeline | Model | Dictionary | Recall % | FP/hour | Misses / trigger / qualifying block | p50 onset ms | p95 onset ms | % before word end | RTF | RAM MB | Pass? |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|

A row passes only if it meets both Section 1 budgets and beats the
relevant baseline on p95 onset-to-detection latency (Stage 1 control in
Stage 1; Stage 1 winner in Stage 2). Per-trigger opportunities, distinct
sources, and raw miss counts are reported in a companion per-trigger
table; a trigger with no qualifying block is reported as "not validated",
never as passing.

## 10. Out of scope for this benchmark

- Programming-language and binding comparisons (Python/Rust/Go/C++).
  Binding overhead does not change which architecture detects words early.
- GPU, CUDA, CoreML, Metal, Apple Neural Engine.
- Vocabulary scaling experiments (100/500/1000 words). The production
  vocabulary is fixed; test that size, including its dictionary variants.
- 8-stream concurrency and multiple hardware targets. Test 1 stream
  first, then 4 for the winner.
- Full-sentence transcription quality and offline model leaderboards.

## 11. Decision

Choose the fastest configuration that meets both budgets:

- false activations ≤ 1 per hour;
- misses ≤ 1 per trigger in every qualifying 10-minute block
  (≥10 opportunities per trigger, Section 4);
- immediate emission on first match (no stability window) in the new
  pipelines.

If the Stage 1 winner already meets the budgets in Section 1, Stage 2
still runs, but only to check whether another model is clearly better.
If no configuration meets the budgets, the result of the benchmark is the
measured tradeoff for each pipeline — do not pick a winner by speed alone.
