#!/bin/sh
# The upstream CLN binaries require SONAME 23. Never symlink another ABI to it.
set -eu
dest=$1
case "$TARGET_ARCH" in
    amd64)
        mirror=archive.ubuntu.com/ubuntu
        digest=1699432ba66e904268e069d27f9737c9a0b60ee8c035d1151010f61bc5bf8d38 ;;
    arm64)
        mirror=ports.ubuntu.com/ubuntu-ports
        digest=90057655e1532f52c66ae1e7f6a2c58891f5475a347b8202b61c10c6f98b9101 ;;
    *) exit 1 ;;
esac
pkg="$dest/sodium.deb"
if [ -n "${SODIUM_DEB:-}" ]; then
    cp "$SODIUM_DEB" "$pkg"
else
    curl -fsS --proto '=https' --max-time 90 -o "$pkg" \
      "https://$mirror/pool/main/libs/libsodium/libsodium23_1.0.18-2_$TARGET_ARCH.deb"
fi
echo "$digest  $pkg" | sha256sum --check
dpkg-deb -x "$pkg" "$dest/sodium"
compat="$dest/usr/lib/zeus-control/compat"
mkdir -p "$compat"
install -m755 "$dest"/sodium/usr/lib/*/libsodium.so.23 "$compat/libsodium.so.23"
install -m644 "$dest/sodium/usr/share/doc/libsodium23/copyright" "$compat/LICENSE-libsodium"
install -Dm644 packaging/fedora-cln.conf "$dest/usr/lib/systemd/user/zeus-cln.service.d/compat.conf"
