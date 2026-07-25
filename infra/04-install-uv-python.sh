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
installer_path="${install_root}/downloads/uv-${UV_VERSION}-install.sh"

install -o root -g root -m 0755 -d \
  "${install_root}/bin" \
  "${install_root}/downloads" \
  "${install_root}/sources" \
  "${install_root}/jobs" \
  "${install_root}/manifests"

curl --fail --silent --show-error --location \
  "https://astral.sh/uv/${UV_VERSION}/install.sh" \
  --output "$installer_path"

printf '%s  %s\n' "$UV_INSTALLER_SHA256" "$installer_path" | sha256sum --check -

UV_UNMANAGED_INSTALL="${install_root}/bin" sh "$installer_path"

"${install_root}/bin/uv" --version
"${install_root}/bin/uv" python install "$PYTHON_VERSION"
"${install_root}/bin/uv" python pin --directory "$install_root" "$PYTHON_VERSION"
"${install_root}/bin/uv" python list --only-installed
