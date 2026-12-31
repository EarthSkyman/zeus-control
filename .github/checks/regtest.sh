#!/bin/bash
# Run only in a disposable, disconnected container as root, using synthetic funds.
set -euo pipefail
test -f /.dockerenv && test "$(ls /sys/class/net)" = lo || exit 78
umask 077
cd /tmp
tar xf -
chmod 644 cln.tar.xz knots.tar.gz lnd-regtest
install -Dm644 lab.py /usr/lib/zeus-control/tests/lab.py
install -d -m700 -o tester /run/zc-check-lab
cd /run/zc-check-lab
runuser -u tester -- env HOME="$PWD" python3 -IBS - <<'PY'
import os
import shutil
import sys

sys.path.insert(0, "/usr/lib/zeus-control")
import provision as p

os.umask(0o077)
p.private(p.CACHE)
archives = p.sources() if hasattr(p, "sources") else p.SOURCES
for name in archives:
    path = "/tmp/cln.tar.xz" if name.startswith("clightning-") else "/tmp/knots.tar.gz"
    shutil.copyfile(path, p.CACHE / name)
p.binaries(p.ROOT)
PY
bin=$PWD/.local/share/zeus-system/bin
install -m755 "$bin"/bitcoin{d,-cli} /usr/local/bin/
runuser -u tester -- env HOME="$PWD" LAB_CLN="$bin/lightningd" LAB_DAEMON="$bin/bitcoind" \
    LAB_CLI="$bin/bitcoin-cli" python3 -IBSu /usr/lib/zeus-control/tests/lab.py receive
cd /tmp
runuser -u tester -- env ZEUS_LAB_ONLY=1 ZEUS_LAB_PEERS=1 ZEUS_LAB_TRIANGLE=1 bash lnd-regtest
