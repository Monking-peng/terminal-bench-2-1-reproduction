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

output_root="/opt/tb21/datasets"
dataset_dir="${output_root}/terminal-bench-2-1"
dataset_spec="terminal-bench/terminal-bench-2-1@${TERMINAL_BENCH_2_1_REF}"
downloader="${project_root}/tools/download_official_dataset.py"
manifest_builder="${project_root}/tools/build_task_manifest.py"
manifest_json="${project_root}/manifests/terminal-bench-2-1-runtime-tasks.json"
manifest_csv="${project_root}/manifests/terminal-bench-2-1-runtime-tasks.csv"
python_bin="/opt/tb21/venvs/harbor-v0.20.0/bin/python"

install -o root -g root -m 0755 -d "$output_root"

if [[ ! -e "$dataset_dir" ]]; then
  "$python_bin" "$downloader" \
    "$dataset_spec" \
    "$dataset_dir" \
    --concurrency 4
elif [[ ! -d "$dataset_dir" ]]; then
  echo "Refusing to replace non-directory path: $dataset_dir" >&2
  exit 1
fi

task_count="$(find "$dataset_dir" -mindepth 2 -maxdepth 2 -name task.toml | wc -l)"
if [[ "$task_count" -ne 89 ]]; then
  echo "Published dataset must contain 89 tasks, found $task_count" >&2
  exit 1
fi

registry_resolution="${dataset_dir}/registry-resolution.json"
if [[ ! -f "$registry_resolution" ]]; then
  echo "Missing runtime registry resolution: $registry_resolution" >&2
  exit 1
fi
printf '%s  %s\n' \
  "$TERMINAL_BENCH_2_1_REGISTRY_RESOLUTION_SHA256" \
  "$registry_resolution" \
  | sha256sum --check --status

"$python_bin" "$manifest_builder" \
  --tasks-dir "$dataset_dir" \
  --registry-resolution "$registry_resolution" \
  --output-json "$manifest_json" \
  --output-csv "$manifest_csv"
printf '%s  %s\n' \
  "$TERMINAL_BENCH_2_1_RUNTIME_MANIFEST_SHA256" \
  "$manifest_json" \
  | sha256sum --check --status

echo "Downloaded $task_count tasks from $dataset_spec"
du -sh "$dataset_dir"
find "$dataset_dir" -mindepth 2 -maxdepth 2 -name task.toml -printf '%h\n' \
  | sed 's#^.*/##' \
  | LC_ALL=C sort
