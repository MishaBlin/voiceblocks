#!/usr/bin/env bash
# Build the static HCLG decoding graph with the original acoustic model and a
# new lexicon + language model. Runs inside voiceblocks-domain-tools.
set -euo pipefail

model=${1:?usage: build_graph.sh <baseline-model> <build-dir> <output-model> [domain-boost]}
build=${2:?}
out=${3:?}
boost=${4:-1.5}
kaldi=${KALDI_ROOT:-/opt/kaldi}
wsj="$kaldi/egs/wsj/s5"
here=$(cd "$(dirname "$0")" && pwd)
model=$(realpath "$model")
build=$(realpath -m "$build")
out=$(realpath -m "$out")

dict="$build/dict"
lang="$build/lang"
exp="$build/exp"
graph="$build/graph"

test -f "$dict/lexicon.txt"
test -f "$build/lm.arpa"
rm -rf "$lang" "$exp" "$graph" "$out" "$build/local"
rm -f "$dict/lexiconp.txt"  # prepare_lang writes this into the dict dir
mkdir -p "$exp"

# Lock phone ids to the acoustic model: prepare_lang must not renumber phones.
cd "$wsj"
utils/prepare_lang.sh --position-dependent-phones true \
  --phone-symbol-table "$model/graph/phones.txt" \
  "$dict" "[unk]" "$build/local" "$lang"

if [ -f "$model/rescore/G.fst" ]; then
  # General LM kept from the original model and adapted to this symbol table.
  python "$here/extend_base_lm.py" --base-g "$model/rescore/G.fst" --model "$model" \
    --words "$lang/words.txt" --arpa "$build/lm.arpa" --boost "$boost" --out "$build/G.fst"
  # mkgraph composes with fsttablecompose, which requires an ilabel-sorted G.
  fstarcsort --sort_type=ilabel "$build/G.fst" > "$lang/G.fst"
else
  arpa2fst --disambig-symbol='#0' --read-symbol-table="$lang/words.txt" \
    "$build/lm.arpa" "$lang/G.fst"
fi

ln -sfn "$model/am/final.mdl" "$exp/final.mdl"
ln -sfn "$model/am/tree" "$exp/tree"
# chain models train with self-loops inside the HMM, so decode graphs use 1.0.
utils/mkgraph.sh --self-loop-scale 1.0 --transition-scale 1.0 \
  "$lang" "$exp" "$graph"

mkdir -p "$out/graph/phones"
cp -r "$model/am" "$model/conf" "$model/ivector" "$out/"
cp "$graph/HCLG.fst" "$graph/words.txt" "$graph/phones.txt" \
   "$graph/disambig_tid.int" "$graph/num_pdfs" "$out/graph/"
cp "$lang/phones/word_boundary.int" "$lang/phones/word_boundary.txt" \
   "$lang/phones/disambig.int" "$lang/phones/disambig.txt" \
   "$lang/phones/optional_silence.int" "$lang/phones/optional_silence.txt" \
   "$lang/phones/optional_silence.csl" "$lang/phones/silence.csl" \
   "$lang/phones/align_lexicon.int" "$lang/phones/align_lexicon.txt" \
   "$out/graph/phones/"

python "$here/check_output.py" "$model" "$out" "$build" > "$out/build-info.txt"
echo "graph built: $out"
