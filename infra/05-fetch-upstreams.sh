#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
project_root_input="${TB21_PROJECT_ROOT:-${script_dir}/..}"
project_root="$(cd -- "$project_root_input" && pwd -P)"
versions_file="${project_root}/infra/versions.env"
if [[ ! -f "$versions_file" ]]; then
  echo "Missing version lock: $versions_file" >&2
  exit 1
fi
# shellcheck source=/dev/null
source "$versions_file"

source_root="/opt/tb21/sources"
harbor_dir="${source_root}/harbor-v${HARBOR_VERSION}"
benchmark_dir="${source_root}/terminal-bench-2-1"

install -o root -g root -m 0755 -d "$source_root"

if [[ ! -e "$harbor_dir" ]]; then
  git clone \
    --branch "v${HARBOR_VERSION}" \
    --depth 1 \
    https://github.com/harbor-framework/harbor.git \
    "$harbor_dir"
elif [[ ! -d "${harbor_dir}/.git" ]]; then
  echo "Refusing to replace non-git path: $harbor_dir" >&2
  exit 1
fi

actual_harbor_commit="$(git -C "$harbor_dir" rev-parse HEAD)"
if [[ "$actual_harbor_commit" != "$HARBOR_COMMIT" ]]; then
  echo "Harbor commit mismatch: expected $HARBOR_COMMIT, got $actual_harbor_commit" >&2
  exit 1
fi
git -C "$harbor_dir" fsck --no-dangling

if [[ ! -e "$benchmark_dir" ]]; then
  git init "$benchmark_dir"
  git -C "$benchmark_dir" remote add origin \
    https://github.com/harbor-framework/terminal-bench-2-1.git
  git -C "$benchmark_dir" fetch --depth 1 origin "$TERMINAL_BENCH_2_1_COMMIT"
  git -C "$benchmark_dir" checkout --detach FETCH_HEAD
elif [[ ! -d "${benchmark_dir}/.git" ]]; then
  echo "Refusing to replace non-git path: $benchmark_dir" >&2
  exit 1
fi

actual_benchmark_commit="$(git -C "$benchmark_dir" rev-parse HEAD)"
if [[ "$actual_benchmark_commit" != "$TERMINAL_BENCH_2_1_COMMIT" ]]; then
  echo "Terminal-Bench commit mismatch: expected $TERMINAL_BENCH_2_1_COMMIT, got $actual_benchmark_commit" >&2
  exit 1
fi
git -C "$benchmark_dir" fsck --no-dangling
git -C "$benchmark_dir" lfs pull

echo "== Harbor =="
git -C "$harbor_dir" describe --tags --always --dirty
git -C "$harbor_dir" rev-parse HEAD
git -C "$harbor_dir" rev-parse "v${HARBOR_VERSION}"
git -C "$harbor_dir" rev-parse "v${HARBOR_VERSION}^{}"
sha256sum "${harbor_dir}/uv.lock"

echo "== Terminal-Bench 2.1 =="
git -C "$benchmark_dir" describe --tags --always --dirty
git -C "$benchmark_dir" rev-parse HEAD
find "${benchmark_dir}/tasks" -mindepth 2 -maxdepth 2 -name task.toml -printf '%h\n' \
  | sort \
  | wc -l
