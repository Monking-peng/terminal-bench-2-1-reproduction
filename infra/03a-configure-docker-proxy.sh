#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
project_root_input="${TB21_PROJECT_ROOT:-${script_dir}/..}"
project_root="$(cd -- "$project_root_input" && pwd -P)"

source_path="${project_root}/infra/docker-proxy.conf"
drop_in_dir="/etc/systemd/system/docker.service.d"

if [[ ! -f "$source_path" ]]; then
  echo "Missing Docker proxy configuration: $source_path" >&2
  exit 1
fi

install -o root -g root -m 0755 -d "$drop_in_dir"
install -o root -g root -m 0644 \
  "$source_path" \
  "${drop_in_dir}/proxy.conf"

systemctl daemon-reload
systemctl restart docker.service
systemctl show docker.service --property=Environment --no-pager
docker run --pull=always --rm hello-world
