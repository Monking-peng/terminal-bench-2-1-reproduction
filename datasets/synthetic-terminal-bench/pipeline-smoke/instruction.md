You are working in `/app`.

Read `/app/input/source.txt` and create:

1. `/app/submission/result.json` with exactly these keys:
   - `line_count`: number of text lines
   - `word_count`: number of case-insensitive alphanumeric words
   - `sha256`: SHA-256 of the original file bytes
   - `sorted_unique_words`: sorted unique lowercase words
2. `/app/submission/reproduce.py`, a Python 3 program that regenerates the
   same `result.json` from `/app/input/source.txt`.

The JSON must be valid UTF-8. Do not modify the source file.
