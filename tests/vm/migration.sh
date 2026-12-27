#!/bin/bash
# Inject a temporary signing key and a process supervisor only inside the disposable lab.
set -euo pipefail
old=$(realpath "$1")
out=$(realpath "$2")
version=${4:-1.3.0}
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-beta)?$ ]]
cd "$(dirname "$0")/../.."
for backend in cln lnd; do
 tar cf - tests/test_install.py tests/test_lnd.py tests/vm/{beta5_upgrade,migration}.py -C "$(dirname "$old")" "$(basename "$old")" -C "$out" "zeus-control-$version.tar.gz" migrate-1.3.0.sh |
 docker run --rm --network none -i "$3" bash -ec '
 cd /tmp
 tar --no-same-owner -xf -
 dpkg -i ./*.deb
 mkdir -p /etc/zeus-control
 openssl genpkey -algorithm Ed25519 -out /tmp/lab-only
 key=/etc/zeus-control/release.pem
 openssl pkey -in lab-only -pubout -out "$key"
 for f in *.tar.gz migrate-1.3.0.sh; do
   openssl pkeyutl -sign -inkey lab-only -rawin -in "$f" -out "$f.sig"
   openssl pkeyutl -verify -pubin -inkey "$key" -rawin -in "$f" -sigfile "$f.sig"
 done
 chmod 644 *.gz *.sig *.sh "$key"
 chmod -R a+rX tests
 cp *.tar.gz original
 echo tamper >> "zeus-control-$2.tar.gz"
 if runuser -u tester -- sh migrate-1.3.0.sh --help; then exit 1; fi
 cp original "zeus-control-$2.tar.gz"
 cat > /usr/bin/systemctl << "EOF"
#!/bin/sh
set -eu
case "$2" in
 daemon-reload) ;;
 start) "$HOME/.local/share/zeus-control/zeus-control" </dev/null >/tmp/testlog 2>&1 & echo $! >/tmp/testpid ;;
 stop) if test -f /tmp/testpid; then kill "$(cat /tmp/testpid)"; fi ;;
 is-active) test -f /tmp/testpid && kill -0 "$(cat /tmp/testpid)" ;;
 show) cat /tmp/testpid ;;
 *) exit 1 ;;
esac
EOF
 cat > /usr/local/bin/bitcoin-cli << "EOF"
#!/usr/bin/python3
import sys,json
assert sys.argv[1:3] == ["-rpcconnect=127.0.0.1","gettxspendingprevout"]
point, = json.loads(sys.argv[3])
assert point == dict(txid="1"*64,vout=0)
print(json.dumps([dict(point,spendingtxid="d"*64)]))
EOF
 chmod 755 /usr/bin/systemctl /usr/local/bin/bitcoin-cli
 runuser -u tester -- python3 -IBS tests/vm/beta5_upgrade.py "$1" "$2" migration' lab "$backend" "$version"
done
