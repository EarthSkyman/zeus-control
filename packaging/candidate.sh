#!/bin/bash
# Run in a clean reviewed checkout. Produces unsigned local artifacts only.
set -euo pipefail
out=$(realpath -m "${1:?Pass a new output directory outside this checkout}")
cd "$(dirname "$0")/.."
test -z "$(git status --porcelain)" || { echo "Commit or stash changes first." >&2; exit 1; }
mkdir "$out"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
if test -z "${LND_BIN:-}"; then
    export LND_BIN="$tmp/bin"
    packaging/build-lnd.sh "$LND_BIN"
fi
git archive --prefix=zeus-control-0.5.0-beta/ HEAD | gzip -n >"$out/zeus-control-0.5.0-beta.tar.gz"
packaging/build.sh "$out/zeus-control_0.5.0-beta5_amd64.deb"
cd "$out"
sha256sum *.deb *.tar.gz >SHA256SUMS
sha256sum --check SHA256SUMS
