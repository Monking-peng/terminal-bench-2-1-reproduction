# Third-party notices

This repository is an independent reproduction project. It is not maintained,
endorsed, or certified by the Terminal-Bench or Harbor maintainers, and its
local results are not an official leaderboard submission.

## Terminal-Bench 2.1

- Source: <https://github.com/harbor-framework/terminal-bench-2-1>
- Pinned commit: `5c8eadf1f393183288fa08b8f73ca9a469cc5e00`
- License: Apache License 2.0
- Upstream license: <https://github.com/harbor-framework/terminal-bench-2-1/blob/main/LICENSE>

The reproduction retains an unmodified copy of the upstream leaderboard
configuration at `configs/official/leaderboard.yaml`. Dataset identifiers,
task metadata, runtime digests, resource declarations, and checksums are
derived from the pinned public Terminal-Bench 2.1 release. The official task
contents are downloaded into an ignored local cache and are not redistributed
by this repository.

The tasks under `datasets/synthetic-terminal-bench/` are local smoke fixtures.
They are not official Terminal-Bench 2.1 tasks and must not be included in a
benchmark score.

The upstream `train-fasttext` task uses a Yelp review subset at runtime. Yelp
describes its Open Dataset as intended for educational use:
<https://business.yelp.com/data/resources/open-dataset/>. This repository does
not redistribute that dataset or the locally trained model. The public case
study retains only the trial outcome, artifact byte size, and an integrity
digest; the binary stays in the private evidence layer. The runtime also
compiles fastText, which is MIT-licensed:
<https://github.com/facebookresearch/fastText/blob/main/LICENSE>.

## Harbor

- Source: <https://github.com/harbor-framework/harbor>
- Release: `v0.20.0`
- Pinned commit: `459ff6ec99417589b7f679d14ddf3b3f0ae4f1dc`
- License: Apache License 2.0
- Upstream license: <https://github.com/harbor-framework/harbor/blob/main/LICENSE>

This project invokes the pinned Harbor evaluator and records its version,
configuration, outputs, and evidence hashes. Harbor source code is kept only
in the ignored local cache and is not vendored into this repository.

## Citation

The benchmark paper is:

Mike A. Merrill et al. “Terminal-Bench: Benchmarking Agents on Hard,
Realistic Tasks in Command Line Interfaces.” arXiv:2601.11868, 2026.
<https://arxiv.org/abs/2601.11868>

See `CITATION.cff` for citation metadata for this reproduction project.
