#!/bin/bash
# Pass the verified old package, candidate source archive and disposable guest image.
set -euo pipefail
old=$(realpath "$1")
archive=$(realpath "$2")
image=$3
version=$(basename "$archive" .tar.gz)
version=${version#zeus-control-}
cd "$(dirname "$0")/../.."
for backend in cln lnd; do
 tar cf - tests/test_install.py tests/test_lnd.py tests/vm/beta5_upgrade.py -C "$(dirname "$old")" "$(basename "$old")" -C "$(dirname "$archive")" "$(basename "$archive")" |
 docker run --rm --network none -i "$image" bash -ec '
 cd /tmp
 tar xf -
 dpkg -i ./*.deb
 mkdir -p /etc/zeus-control
 openssl genpkey -algorithm Ed25519 -out /tmp/lab-only
 openssl pkey -in lab-only -pubout -out /etc/zeus-control/release.pem
 openssl pkeyutl -sign -inkey lab-only -rawin -in "zeus-control-$2.tar.gz" -out "zeus-control-$2.tar.gz.sig"
 chmod 644 *.gz *.sig /etc/zeus-control/release.pem
 chmod -R a+rX tests
 runuser -u tester -- python3 -IBS tests/vm/beta5_upgrade.py "$1" "$2"' lab "$backend" "$version"
done
