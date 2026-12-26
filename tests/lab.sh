#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
for program in lightningd bitcoin-cli bitcoind; do command -v "$program" >/dev/null; done
name=zc-check-$(date +%s)-$$
systemd-run --collect --wait --pipe --unit="$name" --property=DynamicUser=yes \
 --property=PrivateNetwork=yes --property=PrivateTmp=yes --property=NoNewPrivileges=yes \
 --property=ProtectSystem=strict --property=ProtectHome=yes --property=CPUQuota=150% \
 --property=MemoryMax=1500M --property=RuntimeDirectory="$name" --property=RuntimeMaxSec=900 \
 --setenv=ZEUS_LAB_ONLY=1 --setenv="ZEUS_LAB_REMOTE=${ZEUS_LAB_REMOTE:-0}" \
 --working-directory="/run/$name" --setenv=HOME="/run/$name" \
 --setenv="LAB_CLN=$(command -v lightningd)" --setenv="LAB_CLI=$(command -v bitcoin-cli)" \
 --setenv="LAB_DAEMON=$(command -v bitcoind)" --setenv="LD_LIBRARY_PATH=${LD_LIBRARY_PATH:-}" \
 /usr/bin/python3 -IBSu "$PWD/tests/lab.py" "$@"
