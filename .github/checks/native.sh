#!/bin/bash
# Pre-fetch upstream archives before launching the network-disabled lab.
set -euo pipefail
dir=$(mktemp -d)
image="zeus-regtest-$$"
trap 'rm -rf "$dir"; docker image rm "$image" >/dev/null 2>&1 || true' EXIT
cp "$1" "$dir/test.deb"
cp .github/checks/regtest.sh "$dir"
docker build -t "$image" "$dir" -f - <<'DOCKER'
FROM ubuntu:24.04
COPY test.deb regtest.sh /opt/
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends /opt/test.deb python3-cryptography && useradd -m tester
DOCKER
python3 -IBS - "$dir" <<'PY'
import hashlib
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path.cwd()))
import provision as p

archives = p.sources() if hasattr(p, "sources") else p.SOURCES
for name, (path, digest) in archives.items():
    filename = "cln.tar.xz" if name.startswith("clightning-") else "knots.tar.gz"
    dest = Path(sys.argv[1]) / filename
    subprocess.run(["curl", "--proto", "=https", "-fsSL", "--retry", "3", "--max-time", "180",
                    "-o", dest, "https://github.com/" + path + name], check=True)
    with dest.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            sys.exit("Digest mismatch for " + name)
    print("Verified", name)
PY
# Daemon diagnostics can contain disposable payment secrets. Publish fixed markers only.
policy_progress() {
    grep -Ex 'Fee policy write returned|Waiting for fee policy visibility' "$dir/result" || true
}
if ! tar cf - -C tests/vm lnd-regtest -C .. lab.py -C "$dir" cln.tar.xz knots.tar.gz |
    docker run --rm --network none -i "$image" bash /opt/regtest.sh >"$dir/result" 2>&1; then
    policy_progress
    grep -Ex 'PASS receive, repeated request, paid and hidden invoice|LND dashboard OK|LND invoice OK|Atomic batch OK|Circular payment OK|Fee policy OK|Single splice OK|Cooperative close OK' "$dir/result" || true
    echo "Regtest failed. Reproduce in a disposable local lab to inspect diagnostics." >&2
    exit 1
fi
policy_progress
for proof in 'PASS receive, repeated request, paid and hidden invoice' 'LND dashboard OK' 'LND invoice OK' 'Atomic batch OK' 'Circular payment OK' 'Fee policy OK' 'Single splice OK' 'Cooperative close OK' 'LND recovery OK' 'LND-PASS'; do
    grep -Fx "$proof" "$dir/result"
done
