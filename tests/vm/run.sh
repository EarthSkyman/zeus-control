#!/bin/bash
# Run only from an amd64 disposable build machine with Docker, git and dpkg. Also supports ubuntu:24.04 and ubuntu:26.04.
# Supply a directory containing the two official release archives from provision.py.
# Never invoke testboot directly. It shuts down its disposable VM.
set -euo pipefail
cache=${1:?Pass archive directory}
cache=$(realpath "$cache")
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/clean"
abi=24.04
if [[ ${2:-} == ubuntu:26.04 ]]; then abi=26.04; fi
cp "$cache/clightning-v26.06.10-blake2b.4-Ubuntu-${abi}-amd64.tar.xz" "$work/clean/cln.tar.xz"
cp "$cache/bitcoin-29.5.1.knots20260508-x86_64-linux-gnu.tar.gz" "$work/clean/knots.tar.gz"
docker build --build-arg OS="${2:-debian:trixie-slim}" -t zeus-boot-lab -f tests/vm/Dockerfile "$work"
if [[ -n ${BETA3_TAR:-} ]]; then
 cp "$BETA3_TAR" "$work/old.tar"
else
 git archive ccc2b0a >"$work/old.tar"
fi
packaging/build.sh "$work/beta.deb"
tar cf - -C tests/vm boot testboot upgrade.py lnd-regtest -C "$work" beta.deb old.tar |
 docker run --rm --network none -i zeus-boot-lab bash -ec 'cd /tmp; tar xf -; bash boot' |
 tr -d '\r' | tee "$work/log"
test "$(grep -c '^TEST END 0$' "$work/log")" = 2
grep -q 'Upgrade OK' "$work/log"
grep -q 'Rollback OK' "$work/log"
test "$(grep '"id":' "$work/log" | sort -u | wc -l)" = 1
