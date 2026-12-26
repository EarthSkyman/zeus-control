#!/bin/bash
# Export the reviewed app from either the private monorepo or the portable repo.
set -euo pipefail
out=$(realpath -m "${1:?Pass a new output directory outside this checkout}")
cd "$(dirname "$0")/.."
test -z "$(git status --porcelain)" || { echo "Commit or stash changes first." >&2; exit 1; }
root=$(git rev-parse --show-toplevel)
prefix=$(git rev-parse --show-prefix)
tree=$(git rev-parse "HEAD:${prefix%/}")
version=$(python3 -IBS control.py --version)
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
name="zeus-control-$version"
mkdir "$out"
git -C "$root" archive --prefix="$name/" "$tree" | gzip -n >"$out/$name.tar.gz"
cd "$out"
sha256sum "$name.tar.gz" >SHA256SUMS
sha256sum --check SHA256SUMS
