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

if [[ "$(git -C "$source_dir" rev-parse HEAD)" != "$HARBOR_COMMIT" ]]; then
  echo "Harbor checkout is not at locked commit $HARBOR_COMMIT" >&2
  exit 1
fi

UV_PROJECT_ENVIRONMENT="$venv_dir" \
  "$uv_bin" sync \
    --directory "$source_dir" \
    --python "$PYTHON_VERSION" \
    --frozen \
    --all-extras \
    --no-dev

"${venv_dir}/bin/python" -c \
  'import harbor, importlib.metadata; print(importlib.metadata.version("harbor")); print(harbor.__file__)'
