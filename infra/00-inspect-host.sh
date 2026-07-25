#!/usr/bin/env bash
set -euo pipefail

echo "== os-release =="
cat /etc/os-release
echo "== architecture =="
dpkg --print-architecture
echo "== pid 1 =="
ps -p 1 -o pid=,comm=,args=
echo "== filesystems =="
df -h /
echo "== memory =="
free -h
echo "== kernel =="
uname -a
echo "== wsl.conf =="
if [[ -f /etc/wsl.conf ]]; then
  sed -n '1,120p' /etc/wsl.conf
else
  echo "absent"
fi

