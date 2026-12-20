#!/usr/bin/env bash
# Only run in a new, isolated runner directory, before ACR login.
set -euo pipefail
root=$1
revision=320e043c27115e490236803d38a3bac84239eff5
tools=c4cdaeebba9b9ed92d041997317ffdbd042158ac
mkdir "$root"
cd "$root"
root=$(pwd -P)
export DEPOT_TOOLS_UPDATE=0 GIT_TERMINAL_PROMPT=0
export PATH="$root/depot_tools:$PATH"
export PYTHONDONTWRITEBYTECODE=1
shallow_checkout() {
  git init -q "$1"
  git -C "$1" remote add origin "$2"
  git -C "$1" -c protocol.version=2 fetch --no-tags --depth=1 --no-recurse-submodules origin "$3"
  git -C "$1" checkout -q --detach "$3"
  test "$(git -C "$1" rev-parse HEAD)" = "$3"
}
shallow_checkout depot_tools https://chromium.googlesource.com/chromium/tools/depot_tools.git "$tools"
# bootstrap_python3 changes directories before reading CIPD's pinned hashes.
export DEPOT_TOOLS_DIR="$root/depot_tools"
"$DEPOT_TOOLS_DIR/ensure_bootstrap"
test -s "$DEPOT_TOOLS_DIR/python3_bin_reldir.txt"
"$DEPOT_TOOLS_DIR/python-bin/python3" --version
test -x "$DEPOT_TOOLS_DIR/.cipd_bin/vpython3"
mkdir checkout
cd checkout
cat > .gclient <<'CONFIG'
solutions = [{
    "name": "src",
    "url": "https://chromium.googlesource.com/chromium/src.git",
    "managed": False,
    "custom_vars": {"checkout_configuration": "default"},
}]
cache_dir = None
CONFIG
shallow_checkout src https://chromium.googlesource.com/chromium/src.git "$revision"
df -h .
gclient sync --jobs 2 --no-history --no-bootstrap --nohooks --output-json "$root/sync.json"
test "$(git -C src rev-parse HEAD)" = "$revision"
gclient runhooks --jobs 1
df -h .
