#!/bin/sh
# Verify this file's detached signature before running as the existing dashboard user.
set -eu
umask 077
[ "$(id -u)" != 0 ] || { echo "Run as the dashboard operator." >&2; exit 1; }
key=/usr/lib/zeus-control/release.pem
if [ -e /etc/zeus-control/release.pem ]; then key=/etc/zeus-control/release.pem; fi
cd "$(dirname "$0")"
name=zeus-control-0.6.2-beta
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cp "$name.tar.gz" "$tmp/archive"
/usr/bin/openssl pkeyutl -verify -pubin -inkey "$key" -rawin -in "$tmp/archive" -sigfile "$name.tar.gz.sig"
tar -xzf "$tmp/archive" -C "$tmp" --no-same-owner
/usr/bin/python3 -IBS "$tmp/$name/wizard.py" --migration "$@"
