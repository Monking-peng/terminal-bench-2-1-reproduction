#!/usr/bin/env bash
set -uo pipefail

mkdir -p /logs/verifier

if python /tests/make_private_test.py /tests/private_test.txt \
  && python /tests/verify.py; then
  echo 1 > /logs/verifier/reward.txt
  exit 0
fi

echo 0 > /logs/verifier/reward.txt
exit 0
