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
# Export ONLY the portable tree even when building in the private monorepo.
tree=$(git rev-parse "HEAD:$(git rev-parse --show-prefix | sed 's:/$::')")
git -C "$(git rev-parse --show-toplevel)" archive --prefix=zeus-control-0.6.1-beta/ "$tree" | gzip -n >"$out/zeus-control-0.6.1-beta.tar.gz"
tar -xzf "$out/zeus-control-0.6.1-beta.tar.gz" -C "$tmp"
src="$tmp/zeus-control-0.6.1-beta"
test "$(python3 -IBS "$src/control.py" --version)" = 0.6.1-beta
test -f "$src/packaging/release.pem"
test ! -e "$src/AGENTS.md"
"$src/packaging/build.sh" "$out/zeus-control_0.6.1-beta6.1_amd64.deb"
cp "$src/packaging/migrate-beta6.1.sh" "$out/"
cd "$out"
sha256sum *.deb *.tar.gz migrate-beta6.1.sh >SHA256SUMS
sha256sum --check SHA256SUMS
