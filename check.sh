#!/bin/bash
set -euo pipefail
[[ "$1" =~ ^[0-9]+$ && "$2" =~ ^[0-9a-f]{64}$ ]]
[[ ! -e part && ! -L part && ! -e SHA256SUMS && ! -L SHA256SUMS ]] || exit 1
image="registry.cn-shanghai.aliyuncs.com/uzxmx/chromium-workbench:probe-$1"
docker_bin=docker
SECONDS=0
"$docker_bin" pull --platform linux/amd64 "$image"
echo "Pull seconds $SECONDS"
id=$("$docker_bin" create --platform linux/amd64 "$image" /unused)
trap '"$docker_bin" rm "$id" >/dev/null' EXIT
"$docker_bin" cp "$id:/part" part
"$docker_bin" cp "$id:/SHA256SUMS" SHA256SUMS
test "$(wc -c < part | tr -d ' ')" = 536870912
test "$(head -c 4 part)" = PACK
test "$(cat SHA256SUMS)" = "$2  part"
echo "$2  part" | shasum -a 256 -c -
