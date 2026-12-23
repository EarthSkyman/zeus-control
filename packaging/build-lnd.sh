#!/bin/bash
set -euo pipefail
out=$(realpath -m "${1:?Pass an empty build output directory}")
mkdir -p "$out"
test -z "$(ls -A "$out")"
src=$(mktemp -d)
trap 'rm -rf "$src"' EXIT
git clone --depth=1 --branch v0.21.8-beta-blake2b.24.9 https://github.com/paulscode/lightning-fork.git "$src"
cd "$src"
test "$(git rev-parse HEAD)" = 0cfc4dec443909f198f6f4cc776bd0148e31a904
GOWORK=off GOBIN="$out" make release-install
cp LICENSE "$out/"
