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
installer_path="${install_root}/downloads/nvm-${NVM_VERSION}-install.sh"
nvm_root="${install_root}/nvm"
viewer_dir="${install_root}/sources/harbor-v${HARBOR_VERSION}/apps/viewer"
static_dir="${install_root}/sources/harbor-v${HARBOR_VERSION}/src/harbor/viewer/static"

curl --fail --silent --show-error --location \
  "https://raw.githubusercontent.com/nvm-sh/nvm/v${NVM_VERSION}/install.sh" \
  --output "$installer_path"

printf '%s  %s\n' "$NVM_INSTALLER_SHA256" "$installer_path" | sha256sum --check -

install -o root -g root -m 0755 -d "$nvm_root"
PROFILE=/dev/null NVM_DIR="$nvm_root" bash "$installer_path"

# shellcheck source=/dev/null
source "${nvm_root}/nvm.sh"
nvm install "$NODE_VERSION"
nvm alias default "$NODE_VERSION"
nvm use "$NODE_VERSION"

for executable in node npm npx corepack; do
  executable_path="$(command -v "$executable")"
  ln -sfn "$executable_path" "/usr/local/bin/${executable}"
done

node --version
npm --version

cd "$viewer_dir"
npm ci
npm install \
  --no-save \
  --package-lock=false \
  "@rollup/rollup-linux-x64-gnu@${ROLLUP_NATIVE_VERSION}"
npm run build

if [[ ! -d "${viewer_dir}/build/client" ]]; then
  echo "Viewer build output is missing: ${viewer_dir}/build/client" >&2
  exit 1
fi
if [[ -e "$static_dir" ]] && find "$static_dir" -mindepth 1 -print -quit | grep -q .; then
  echo "Refusing to overwrite non-empty static directory: $static_dir" >&2
  exit 1
fi

install -o root -g root -m 0755 -d "$static_dir"
cp -a "${viewer_dir}/build/client/." "$static_dir/"

echo "== viewer files =="
find "$static_dir" -type f -printf '%P %s bytes\n' | LC_ALL=C sort
