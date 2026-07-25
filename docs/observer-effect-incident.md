# Observer-effect incident: parallel WSL static checks

## Conclusion

Three Oracle trials that failed with Docker Hub `HEAD ... EOF` errors are
classified as local infrastructure interference, not task, Oracle, or model
failures. The original trial records remain unchanged and unscored.

## What happened

At approximately 2026-07-24 20:40:57 Asia/Shanghai, a release-validation pass
started many `bash -n` and ShellCheck commands concurrently through separate
Windows-to-WSL client processes. Thirty-six paired client processes remained
waiting instead of exiting promptly. During the same interval, these three
trials failed while starting their Docker environments:

- `break-filter-js-from-html`
- `reshard-c4-data`
- `make-mips-interpreter`

Their failure mode was a Docker Hub image-manifest request ending in `EOF`.
The benchmark runner itself continued to later tasks.

## Why the classification is infrastructure interference

The timing, shared network/runtime boundary, and identical Docker startup
failure make the parallel observer workload the strongest available cause.
This is a causal classification with strong operational evidence, not a claim
of mathematical certainty. It is deliberately kept separate from the earlier
`torch-tensor-parallelism` Verifier timeout, which had a different mechanism:
a cold multi-gigabyte PyTorch/CUDA dependency download exhausted the official
900-second Verifier deadline.

## Containment

Only the 36 static-check client processes and six later read-only diagnostic
clients were terminated. The Harbor Job, its monitor, the active container,
and saved trial evidence were not stopped, deleted, retried, or edited. New
Windows-side WSL checks were then suspended; monitoring continued through the
read-only WSL filesystem view.

## Reporting rule

The sealed 89-task Oracle result will retain all affected trials as explicit
exceptions. A later targeted rerun may demonstrate recovery, but it cannot
replace or erase the first-run evidence. The public report must show both the
original exception count and any remediation result.
