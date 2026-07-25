#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
project_root_input="${TB21_PROJECT_ROOT:-${script_dir}/..}"
project_root="$(cd -- "$project_root_input" && pwd -P)"

service_source="${project_root}/infra/tb21-docker-proxy-relay.service"
config_source="${project_root}/infra/docker-client-config.json"

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends socat

install -o root -g root -m 0644 \
  "$service_source" \
  /etc/systemd/system/tb21-docker-proxy-relay.service
install -o root -g root -m 0755 -d /root/.docker
install -o root -g root -m 0600 \
  "$config_source" \
  /root/.docker/config.json

systemctl daemon-reload
systemctl enable --now tb21-docker-proxy-relay.service
systemctl is-active tb21-docker-proxy-relay.service

docker run --rm curlimages/curl:8.16.0 \
  --fail \
  --silent \
  --show-error \
  --max-time 30 \
  --output /dev/null \
  https://github.com

docker run --rm alpine:3.22 env \
  | grep -E '^(HTTP_PROXY|HTTPS_PROXY|NO_PROXY|http_proxy|https_proxy|no_proxy)=' \
  | sort
