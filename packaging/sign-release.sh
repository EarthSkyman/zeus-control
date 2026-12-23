#!/bin/sh
# Run only on a trusted signing machine. Keep the private key outside this checkout.
set -eu
[ "$#" = 2 ] || { echo "Usage: $0 /secure/release-key.pem /path/to/zeus-control-VERSION.tar.gz" >&2; exit 1; }
[ -f "$1" ] && [ -f "$2" ] && [ ! -e "$2.sig" ] || exit 1
openssl pkeyutl -sign -inkey "$1" -rawin -in "$2" -out "$2.sig"
