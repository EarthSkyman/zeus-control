#!/bin/bash
# Native guest. Network only for package installation, never for regtest.
set -euo pipefail
image=${1:?Pass a distribution image}
pkg=$(realpath "${2:?Pass a verified DEB or RPM}")
cln=$(realpath "${3:?Pass the target CLN archive}")
knots=$(realpath "${4:?Pass the target Knots archive}")
cd "$(dirname "$0")"
tmp=$(mktemp -d)
tag="zeus-test-$$"
trap 'rm -rf "$tmp"; docker image rm "$tag" >/dev/null 2>&1 || true' EXIT
case "$pkg" in
    *.deb) install='apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends /tmp/test.deb python3-cryptography' ;;
    *.rpm) install='dnf -y install /tmp/test.rpm python3-cryptography shadow-utils util-linux' ;;
    *) exit 2 ;;
esac
cp "$pkg" "$tmp/test.${pkg##*.}"
cat >"$tmp/Dockerfile" <<DOCKER
ARG OS
FROM \$OS
COPY test.* /tmp/
RUN $install && useradd -m tester
DOCKER
docker build --build-arg OS="$image" -t "$tag" "$tmp"
cp "$cln" "$tmp/cln.tar.xz"
cp "$knots" "$tmp/knots.tar.gz"
tar cf - lnd-regtest -C .. lab.py -C "$tmp" cln.tar.xz knots.tar.gz |
docker run --network none --rm -i "$tag" bash -ec '
cd /tmp
tar xf -
chmod 644 *.tar.* lnd-regtest
install -Dm644 lab.py /usr/lib/zeus-control/tests/lab.py
install -d -m700 -o tester /run/zc-check-lab
cd /run/zc-check-lab
umask 077
runuser -u tester -- env HOME=$PWD python3 -IBS -c "
import os, sys, shutil
os.umask(0o077)
sys.path.insert(0, \"/usr/lib/zeus-control\")
import provision as p, plugin_runner
assert plugin_runner.status()[\"isolated\"]
p.private(p.CACHE)
for name, path in zip(p.sources(), (\"/tmp/cln.tar.xz\", \"/tmp/knots.tar.gz\"), strict=True):
    shutil.copyfile(path, p.CACHE / name)
p.binaries(p.ROOT)
"
bin=$PWD/.local/share/zeus-system/bin
install -m755 "$bin"/bitcoin{d,-cli} /usr/local/bin/
runuser -u tester -- env HOME=$PWD LAB_CLN=$bin/lightningd LAB_DAEMON=$bin/bitcoind LAB_CLI=$bin/bitcoin-cli LD_LIBRARY_PATH=/usr/lib/zeus-control/compat python3 -IBSu /usr/lib/zeus-control/tests/lab.py receive
cd /tmp
runuser -u tester -- env ZEUS_LAB_ONLY=1 ZEUS_LAB_PEERS=1 ZEUS_LAB_TRIANGLE=1 bash lnd-regtest'
