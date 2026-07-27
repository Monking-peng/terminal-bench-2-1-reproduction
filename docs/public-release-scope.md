# Public release scope

## Status and claims

This project reproduces the public Terminal-Bench 2.1 evaluation stack and its
critical end-to-end execution loop. It is an independent local reproduction,
not an official leaderboard submission or certification.

The current public state is a reviewed pre-release. No GitHub Release or final
release tag has been published yet.

A result may be called a benchmark score only when it uses the locked official
dataset, the declared system configuration, all 89 tasks, and at least five
trials per task. Oracle and Nop runs are health controls, not model scores.
This project's diagnostic control summary keeps incomplete trials and
infrastructure exceptions explicitly unscored so the cause stays visible.
That is deliberately different from the
[official leaderboard rule](https://github.com/harbor-framework/terminal-bench-2-1/blob/5c8eadf1f393183288fa08b8f73ca9a469cc5e00/leaderboard/SUBMIT.md),
where an errored model trial counts as reward 0.

## Evidence layers

The private evidence layer retains complete local runtime material needed for
forensic debugging. It may include raw agent sessions, internal execution
metadata, and large generated artifacts. It is never published.

The public evidence layer is generated deterministically from reviewed inputs.
It includes configuration locks, result files, verifier output, artifact
hashes, a redacted agent trajectory, a redaction record, and a SHA-256
manifest. It excludes system instructions, environment context, internal
session or call identifiers, credentials, host-specific paths, and regenerated
binary artifacts.

Large evidence archives are GitHub Release assets rather than Git objects.

## Planned final release asset contract

A future final GitHub Release is designed to contain three independent,
content-addressed evidence archives under the same version:

1. `tb21-public-evidence-<label>.zip` will contain the reviewed, redacted public
   demo evidence that supports the claims shown on GitHub Pages.
2. `tb21-full-control-results-<label>.zip` will contain the sealed full Oracle and
   Nop control results and their reports. These are system health controls, not
   model scores.
3. `tb21-control-remediation-<label>.zip` will contain only the isolated,
   targeted remediation evidence for anomalies preserved in the first-run
   control results.

When published, each archive will be independently downloadable and
verifiable. The accompanying `release-manifest.json` and `SHA256SUMS` will
record its exact filename and SHA-256 digest.

The final README, research report, site JSON, and no-JavaScript HTML fallbacks
are generated from the sealed control summary and remediation attestation in
one deterministic pass. CI runs the same generator in `--check` mode, so a
manually edited display value cannot drift from the evidence unnoticed.

Remediation is additive evidence. It must never overwrite, replace, delete, or
silently reclassify any first-run result. The full-control archive remains the
record of the original run, including its exceptions; the remediation archive
answers only whether the explicitly targeted cases recovered in a separate
run. Final reporting must cite both records side by side.

## Publication roles

GitHub Pages is the single link sent to interviewers and the guided reading
entry point. The GitHub repository is the source of truth for source code,
version locks, reports, validated JSON, and the links to the matching Release
assets. A personal website may only refer visitors to GitHub Pages; it does not
host a second copy of the results or evidence.

## Publication gates

Before a public release:

1. All declared control jobs must reach a terminal state and be exported
   immutably.
2. Reports must be regenerated from sealed evidence; a live checkpoint cannot
   be presented as a final baseline.
3. Unit tests, static checks, JSON parsing, evidence hash verification, secret
   scanning, and link checks must pass without external service calls.
4. The public branch must have clean history that never contained excluded raw
   sessions or system-prompt trajectories. The gate scans the current index,
   every reachable tree, and unreachable objects; deleting a sensitive file in
   a later commit is not sufficient.
5. The release page must display the independent-reproduction disclaimer and
   link to this scope statement.

The clean public repository excludes the entire `runs/` tree, generated
runtime screenshots, temporary release archives, `.env` files, host paths,
system steps, and internal session identifiers. CI fetches the complete Git
history before applying the same checks.
