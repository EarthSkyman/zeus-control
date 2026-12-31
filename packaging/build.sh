#!/bin/sh
set -eu
umask 022
cd "$(dirname "$0")/.."
. ./packaging/arch.sh
format=${FORMAT:-deb}
dest=$(mktemp -d)
trap 'rm -rf "$dest"' EXIT
base=$dest/usr/lib/zeus-control
units=$dest/usr/lib/systemd/user
mkdir -p "$base/static" "$units" "$dest/DEBIAN" "$dest/usr/bin" "$dest/usr/share/applications"
chmod 755 "$dest"
cat > "$dest/DEBIAN/control" <<EOF
Package: zeus-control
Version: 1.4.0
Section: net
Priority: optional
Architecture: $TARGET_ARCH
Maintainer: Zeus Control <38808715+EarthSkyman@users.noreply.github.com>
Depends: python3 (>= 3.11), libseccomp2, systemd, dbus-user-session, libpam-systemd, age, openssl, openssh-client, polkitd, ca-certificates, tor, xdg-utils, libpq5, libsqlite3-0, libsodium23, libgmp10, libevent-2.1-7t64, libevent-pthreads-2.1-7t64, libstdc++6, libzmq5, libssl3t64, libffi8, zlib1g, libunwind8
Description: Zeus Control local setup and node management for XBT Core Lightning (CLN) and Lightning Fork (LND)
 Guided installation, recovery copies and authenticated dashboard updates.
EOF
install -m644 *.py clboss-xbt.patch options.json *.md LICENSE "$base/"
install -m644 packaging/release.pem "$base/release.pem"
bin=${LND_BIN:?Build Lightning Fork with packaging/build-lnd.sh and set LND_BIN}
for exe in lnd lncli; do
 # Inspect cross-built ELF files without executing them on the builder.
 python3 -IBS - "$bin/$exe" "$TARGET_ARCH" <<'PYTHON'
import mmap, sys
with open(sys.argv[1], 'rb') as src, mmap.mmap(src.fileno(), 0, access=mmap.ACCESS_READ) as binary:
    machine = {"amd64": 62, "arm64": 183}[sys.argv[2]]
    if (binary[:6] != b"\x7fELF\x02\x01" or int.from_bytes(binary[18:20], "little") != machine
            or binary.find(b"0.21.8-beta-blake2b.24.9") == -1):
        sys.exit("Unexpected architecture or fork version in " + sys.argv[1])
PYTHON
 if [ "$(uname -m)" = "$RPM_ARCH" ]; then
   "$bin/$exe" --version | grep -F '0.21.8-beta-blake2b.24.9' >/dev/null
 fi
 install -m755 "$bin/$exe" "$base/$exe"
done
install -m644 "$bin/LICENSE" "$base/LICENSE-Lightning-Fork"
ln -s ../lib/zeus-control/lncli "$dest/usr/bin/zeus-lncli"
install -m644 static/* "$base/static/"
# A packaged first launch copies the same runtime files as an application update.
python3 -IBS - "$base" <<'PYTHON'
from pathlib import Path
import sys
sys.path.insert(0, str(Path.cwd()))
import control
for name in control.FILES:
    target = Path(sys.argv[1]) / name
    if not target.is_file() or target.read_bytes() != Path(name).read_bytes():
        sys.exit("Missing or changed runtime file: " + name)
PYTHON
install -m644 packaging/zeus-*.service packaging/zeus-*.timer "$units/"
cat >"$dest/usr/bin/zeus-setup" <<'EOF'
#!/bin/sh
exec /usr/bin/python3 -IBS /usr/lib/zeus-control/setup_launcher.py "$@"
EOF
chmod 755 "$dest/usr/bin/zeus-setup"
cat >"$dest/usr/share/applications/zeus-control.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Zeus Control (CLN + LND)
Comment=Set up and manage XBT Core Lightning (CLN) and Lightning Fork (LND)
Icon=network-server
Exec=/usr/bin/zeus-setup
Categories=Network;Finance;
MimeType=x-scheme-handler/zeus-control;
Terminal=false
EOF
case "$format" in
 deb)
   dpkg-deb --root-owner-group -Zgzip -z5 --build "$dest" "${1:-../zeus-control_1.4.0_${TARGET_ARCH}.deb}" ;;
 rpm)
   sh packaging/fedora-compat.sh "$dest"
   rpmbuild -bb --define "_binary_payload w5.gzdio" --target "$RPM_ARCH" --define "_topdir $dest/rpm" --define "stage $dest" packaging/zeus-control.spec
   name="zeus-control-1.4.0-1.$RPM_ARCH.rpm"
   cp "$dest/rpm/RPMS/$RPM_ARCH/$name" "${1:-../$name}" ;;
 *) echo "Choose FORMAT=deb or rpm." >&2; exit 1 ;;
esac
