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

install_root="/opt/tb21"
installer_path="${install_root}/downloads/bun-${BUN_VERSION}-install.sh"
bun_root="${install_root}/bun"

curl --fail --silent --show-error --location \
  https://bun.com/install \
  --output "$installer_path"

printf '%s  %s\n' "$BUN_INSTALLER_SHA256" "$installer_path" | sha256sum --check -

BUN_INSTALL="$bun_root" bash "$installer_path" "bun-v${BUN_VERSION}"
ln -sfn "${bun_root}/bin/bun" /usr/local/bin/bun

bun --version
bun --revision
