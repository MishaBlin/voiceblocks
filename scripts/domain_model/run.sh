#!/usr/bin/env bash
# One-command reproducible rebuild. Everything runs inside the pinned tool image.
#
#   scripts/domain_model/run.sh [--vocab-size N] [--no-build-image]
#
# The baseline model is only read; output goes to output/.
set -euo pipefail
cd "$(dirname "$0")/../.."

VOCAB_SIZE=100000
BUILD_IMAGE=1
while [ $# -gt 0 ]; do
  case "$1" in
    --vocab-size) VOCAB_SIZE=$2; shift 2 ;;
    --no-build-image) BUILD_IMAGE=0; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [ "$BUILD_IMAGE" = 1 ]; then
  docker build -f scripts/domain_model/Dockerfile -t voiceblocks-domain-tools:local .
fi

docker run --rm -v "$PWD:/work" -w /work voiceblocks-domain-tools:local bash -c "
set -euo pipefail
MODEL=models/ru-large
BUILD=output/build
OUT=output/vosk-model-ru-0.42-domain
mkdir -p \$BUILD
python scripts/domain_model/inspect_model.py --model \$MODEL --commands config/commands.json --json \$BUILD/inspect.json
python scripts/domain_model/prepare_dictionary.py --model-words \$MODEL/graph/words.txt
python scripts/domain_model/generate_pronunciations.py --model \$MODEL
python scripts/domain_model/prepare_language_model.py --model \$MODEL --vocab-size $VOCAB_SIZE
python scripts/domain_model/build_lexicon.py --model \$MODEL --out-dir \$BUILD/dict
bash scripts/domain_model/build_graph.sh \$MODEL \$BUILD \$OUT
python scripts/domain_model/validate_model.py --model \$OUT --baseline \$MODEL
"
