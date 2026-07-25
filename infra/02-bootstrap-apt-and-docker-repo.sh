#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
project_root_input="${TB21_PROJECT_ROOT:-${script_dir}/..}"
project_root="$(cd -- "$project_root_input" && pwd -P)"
docker_sources="${project_root}/infra/docker.sources"

export DEBIAN_FRONTEND=noninteractive

apt-get update
apt-get install -y --no-install-recommends \
  bash-completion \
  build-essential \
  ca-certificates \
  curl \
  file \
  git \
  git-lfs \
  gnupg \
  jq \
  make \
  openssh-client \
  pkg-config \
  rsync \
  shellcheck \
  systemd \
  systemd-sysv \
  unzip \
  xz-utils \
  zstd

install -o root -g root -m 0755 -d /etc/apt/keyrings
curl --fail --silent --show-error --location \
  https://download.docker.com/linux/ubuntu/gpg \
  --output /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc

install -o root -g root -m 0644 \
  "$docker_sources" \
  /etc/apt/sources.list.d/docker.sources

apt-get update

echo "== available docker-ce versions =="
apt-cache madison docker-ce | sed -n '1,20p'
echo "== available compose-plugin versions =="
apt-cache madison docker-compose-plugin | sed -n '1,20p'
echo "== available buildx-plugin versions =="
apt-cache madison docker-buildx-plugin | sed -n '1,20p'
echo "== available containerd.io versions =="
apt-cache madison containerd.io | sed -n '1,20p'
echo "== docker apt signing key sha256 =="
sha256sum /etc/apt/keyrings/docker.asc
