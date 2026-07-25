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

uv_bin="/opt/tb21/bin/uv"
source_dir="/opt/tb21/sources/harbor-v${HARBOR_VERSION}"
venv_dir="/opt/tb21/venvs/harbor-v${HARBOR_VERSION}"
wrapper_source="${project_root}/infra/bin/harbor"

if [[ ! -x "$uv_bin" ]]; then
  echo "uv is missing: $uv_bin" >&2
  exit 1
fi
if [[ "$(git -C "$source_dir" rev-parse HEAD)" != "$HARBOR_COMMIT" ]]; then
  echo "Harbor checkout is not at locked commit $HARBOR_COMMIT" >&2
  exit 1
fi

install -o root -g root -m 0755 -d /opt/tb21/venvs /opt/tb21/bin

UV_PROJECT_ENVIRONMENT="$venv_dir" \
  "$uv_bin" sync \
    --directory "$source_dir" \
    --python "$PYTHON_VERSION" \
    --frozen \
    --no-dev

install -o root -g root -m 0755 "$wrapper_source" /opt/tb21/bin/harbor
ln -sfn /opt/tb21/bin/harbor /opt/tb21/bin/hr
ln -sfn /opt/tb21/bin/harbor /opt/tb21/bin/hb

"/opt/tb21/bin/harbor" --help >/dev/null
"${venv_dir}/bin/python" -c \
  'import harbor, importlib.metadata; print(importlib.metadata.version("harbor")); print(harbor.__file__)'
