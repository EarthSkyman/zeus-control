#!/bin/bash
# Run in a clean reviewed checkout. Produces unsigned local artifacts only.
set -euo pipefail
out=$(realpath -m "${1:?Pass a new output directory outside this checkout}")
cd "$(dirname "$0")/.."
packaging/application.sh "$out"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
tar -xzf "$out/zeus-control-1.2.0.tar.gz" -C "$tmp"
src="$tmp/zeus-control-1.2.0"
test "$(python3 -IBS "$src/control.py" --version)" = 1.2.0
test -f "$src/packaging/release.pem"
test ! -e "$src/AGENTS.md"
# MATRIX_BIN contains one reviewed Lightning Fork directory per architecture.
build_target() (
    . ./packaging/arch.sh
    if test -n "${MATRIX_BIN:-}"; then
        export LND_BIN="$MATRIX_BIN/$TARGET_ARCH"
    elif test -z "${LND_BIN:-}"; then
        export LND_BIN="$tmp/bin"
        packaging/build-lnd.sh "$LND_BIN"
    fi
    if test -n "${SODIUM_CACHE:-}"; then
        export SODIUM_DEB="$SODIUM_CACHE/$TARGET_ARCH.deb"
    fi
    FORMAT=deb "$src/packaging/build.sh" "$out/zeus-control_1.2.0_$TARGET_ARCH.deb"
    FORMAT=rpm "$src/packaging/build.sh" "$out/zeus-control-1.2.0-1.$RPM_ARCH.rpm"
)
if test -n "${MATRIX_BIN:-}"; then
    for TARGET_ARCH in amd64 arm64; do build_target; done
else
    build_target
fi
cp "$src/packaging/migrate-1.2.0.sh" "$out/"
cd "$out"
sha256sum *.deb *.rpm *.tar.gz migrate-1.2.0.sh >SHA256SUMS
sha256sum --check SHA256SUMS
