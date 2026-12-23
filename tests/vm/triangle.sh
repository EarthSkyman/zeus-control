#!/bin/bash
# Inject the candidate and trusted Knots test binaries into a disposable guest.
set -euo pipefail
deb=$(realpath "${1:?Pass candidate .deb}")
bin=$(realpath "${2:?Pass pinned Knots bin directory}")
image=${3:-zeus-guest}
cd "$(dirname "$0")"
tar cf - lnd-regtest -C "$bin" bitcoind bitcoin-cli -C "$(dirname "$deb")" "$(basename "$deb")" |
docker run --rm --network none -i "$image" bash -ec '
cd /tmp
tar xf -
dpkg -i ./*.deb
install -m 755 bitcoind bitcoin-cli /usr/local/bin/
chmod 755 lnd-regtest
runuser -u tester -- env ZEUS_LAB_ONLY=1 ZEUS_LAB_PEERS=1 ZEUS_LAB_TRIANGLE=1 bash lnd-regtest'
