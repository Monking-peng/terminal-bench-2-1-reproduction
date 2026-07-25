#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
project_root_input="${TB21_PROJECT_ROOT:-${script_dir}/..}"
project_root="$(cd -- "$project_root_input" && pwd -P)"

source_path="${project_root}/infra/wsl.conf"
target_path="/etc/wsl.conf"

if [[ ! -f "$source_path" ]]; then
  echo "Missing source configuration: $source_path" >&2
  exit 1
fi

install -o root -g root -m 0644 "$source_path" "$target_path"
echo "Installed $target_path. Terminate only TB21Lab, then start it again."
