#!/usr/bin/env bash
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends build-essential git ca-certificates

rm -rf /app/fastText
git clone --depth 1 --branch v0.9.2 \
  https://github.com/facebookresearch/fastText.git /app/fastText
make -C /app/fastText
install -m 0755 /app/fastText/fasttext /usr/local/bin/fasttext

python /solution/convert_training_data.py

fasttext supervised \
  -input /app/data/train.txt \
  -output /app/model \
  -loss softmax \
  -epoch 15 \
  -lr 0.5 \
  -wordNgrams 2 \
  -dim 8 \
  -bucket 5000 \
  -minCount 1 \
  -thread 1

test -f /app/model.bin
