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

export DEBIAN_FRONTEND=noninteractive

apt-get install -y --no-install-recommends \
  "docker-ce=${DOCKER_CE_VERSION}" \
  "docker-ce-cli=${DOCKER_CE_VERSION}" \
  "containerd.io=${CONTAINERD_IO_VERSION}" \
  "docker-buildx-plugin=${DOCKER_BUILDX_VERSION}" \
  "docker-compose-plugin=${DOCKER_COMPOSE_VERSION}"

apt-mark hold \
  docker-ce \
  docker-ce-cli \
  containerd.io \
  docker-buildx-plugin \
  docker-compose-plugin

systemctl enable --now docker.service
systemctl enable --now containerd.service

docker version
docker compose version
docker buildx version
docker info
docker run --pull=always --rm hello-world
