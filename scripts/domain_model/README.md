# Domain rebuild of `vosk-model-ru-0.42`

Adds the Minecraft command vocabulary from `config/commands.json` to the large
Russian Vosk model by rebuilding the static decoding graph. The acoustic model
is never retrained or modified.

## Why a rebuild

`vosk-model-ru-0.42` ships a compiled `graph/HCLG.fst` (plus `rescore/` and
`rnnlm/`), so the Vosk runtime rejects grammar arguments
(`Runtime graphs are not supported by this model`). The only way to change its
vocabulary is to rebuild HCLG.

## What the model actually ships (Phase A)

| Artifact | Present | Used for |
|---|---|---|
| `am/final.mdl`, `am/tree`, `am/frame_subsampling_factor` | yes | H and C, unchanged |
| `graph/phones.txt` (211 symbols, 50 base phones) | yes | locked phone ids |
| `graph/words.txt` (2,012,591 entries) | yes | original vocabulary |
| `graph/phones/align_lexicon.txt` (2,024,203 pronunciations) | yes | original lexicon |
| `graph/HCLG.fst` | yes | baseline only |
| `rescore/G.fst`, `rescore/G.carpa` | yes | general LM source |
| `rnnlm/unigram_probs.txt` (2,012,592 values) | yes | general unigram probabilities |
| `extra/*.ref` (Russian reference transcripts) | yes | general bigram text |
| text LM corpus or ARPA | **no** | not needed; LM rebuilt from the artifacts above |

Every pronunciation in `align_lexicon.txt` uses a phone that exists in
`phones.txt`, and every word in `words.txt` (except `<s>`, `</s>`, `#0`) has a
pronunciation. The `ru-small` vocabulary heuristic is *not* used.

Of the 436 Russian domain words, 395 are already in the 0.42 lexicon
(including `бедрок`, `редстоун`, `крипер`, `аксолотль`, `шалкер`); 41 are not
(`незерит`, `скалк`, `глоустоун`, ...). English spellings such as `froglight`
are not treated as spoken words; `фроглайт`/`светильник` are.

## Pipeline

```text
config/commands.json
        |  prepare_dictionary.py
        v
domain_words.txt, aliases.json              (aliases stay out of the lexicon)
        |  generate_pronunciations.py  (G2P + manual overrides, validated)
        v
pronunciations.txt
        |  prepare_language_model.py  (unigram interpolation + Witten-Bell bigrams)
        v
lm.arpa, vocab.txt, lm_corpus.txt
        |  build_lexicon.py  (model lexicon + domain additions)
        v
lexicon.txt -> prepare_lang.sh -> L_disambig.fst
        |  build_graph.sh
        v
arpa2fst -> G.fst ; mkgraph.sh -> HCLG.fst -> output/vosk-model-ru-0.42-domain
```

Phone ids are locked with `prepare_lang.sh --phone-symbol-table` to the
acoustic model's `phones.txt`, and `check_output.py` re-verifies them plus the
acoustic-file hashes after the build.

## Language model

- General unigram probabilities come from the model's own
  `rnnlm/unigram_probs.txt`.
- Domain unigram mass is interpolated in (`--domain-mass`, default 0.3).
- Bigrams are Witten-Bell smoothed over the shipped `extra/*.ref` transcripts
  plus generated command phrases (`--domain-weight`, default 20).
- The vocabulary is the domain words plus the top `--vocab-size` general words
  (default 100000), so ordinary Russian keeps working without carrying the full
  2M-word tail into a graph that must fit in memory.

Rebuilding the RNNLM rescoring pass is out of scope. The rebuilt model contains
no `rescore/` or `rnnlm/` directory, so the incompatible optional components are
not left behind.

## Running

```sh
scripts/domain_model/run.sh                 # full rebuild
scripts/domain_model/run.sh --vocab-size 20000
```

Requires Docker only. The tool image pins conda-forge `kaldi=5.5.1172` and a
Kaldi source commit for the unpackaged `utils/*.sh` scripts.

## Validation

`validate_model.py` loads the model through the real Vosk API, decodes the
shipped Russian test WAV (and any manifest of `{file, text, expect}` entries),
checks that all domain words are in `graph/words.txt`, and writes
`validation.json`.

Known limits:
- The repo has no domain-speech benchmark recordings; only
  `models/ru-large/decoder-test.wav` is available. TTS audio (espeak) is not a
  valid acoustic test; natural recordings are needed for the recall numbers.
- The general LM is approximate: the original G is compiled into HCLG and no
  text ARPA is shipped, so only unigram probabilities plus the reference
  transcripts can be reused.
- Word error rate on ordinary Russian should be measured on a real corpus
  before replacing the production model.
