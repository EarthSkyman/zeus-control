#!/bin/sh
set -eu
umask 022
cd "$(dirname "$0")/.."
dest=$(mktemp -d)
trap 'rm -rf "$dest"' EXIT
base=$dest/usr/lib/zeus-control
units=$dest/usr/lib/systemd/user
mkdir -p "$base/static" "$units" "$dest/DEBIAN" "$dest/usr/bin" "$dest/usr/share/applications"
chmod 755 "$dest"
cat > "$dest/DEBIAN/control" <<'EOF'
Package: zeus-control
Version: 0.4.0~beta4
Section: net
Priority: optional
Architecture: amd64
Maintainer: Zeus Control <38808715+EarthSkyman@users.noreply.github.com>
Depends: python3 (>= 3.11), systemd, dbus-user-session, libpam-systemd, age, openssl, openssh-client, polkitd, ca-certificates, tor, xdg-utils, libpq5, libsqlite3-0, libsodium23, libgmp10, libevent-2.1-7t64, libevent-pthreads-2.1-7t64, libstdc++6, libzmq5, libssl3t64, libffi8, zlib1g, libunwind8
Description: Zeus Control local setup and node management for XBT Core Lightning
 Guided installation, recovery copies and authenticated dashboard updates.
EOF
install -m644 *.py options.json *.md LICENSE "$base/"
install -m644 packaging/release.pem "$base/release.pem"
install -m644 static/* "$base/static/"
install -m644 packaging/zeus-*.* "$units/"
cat >"$dest/usr/bin/zeus-setup" <<'EOF'
#!/bin/sh
exec /usr/bin/python3 -IBS /usr/lib/zeus-control/wizard.py "$@"
EOF
chmod 755 "$dest/usr/bin/zeus-setup"
cat >"$dest/usr/share/applications/zeus-control.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Zeus Control
Comment=Set up and manage XBT Core Lightning
Icon=network-server
Exec=/usr/bin/zeus-setup
Categories=Network;Finance;
MimeType=x-scheme-handler/zeus-control;
Terminal=false
EOF
dpkg-deb --root-owner-group -Zxz --build "$dest" "${1:-../zeus-control_0.4.0-beta4_amd64.deb}"
