#!/usr/bin/env bash
set -euo pipefail

mkdir -p /app/submission
cp /solution/reproduce.py /app/submission/reproduce.py
chmod +x /app/submission/reproduce.py
python /app/submission/reproduce.py
