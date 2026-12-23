FROM debian:trixie-slim AS guest
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3 age python3-cryptography systemd-sysv libpam-systemd dbus-user-session tor libpq5 libsqlite3-0 libsodium23 libgmp10 libevent-2.1-7t64 libevent-pthreads-2.1-7t64 libstdc++6 libzmq5 libssl3t64 libffi8 zlib1g libunwind8 ca-certificates openssl xdg-utils && useradd -m tester
FROM guest
RUN DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends linux-image-cloud-amd64 initramfs-tools qemu-system-x86 e2fsprogs
COPY --from=guest / /guest/
COPY clean/cln.tar.xz /guest/cache/cln.tar.xz
COPY clean/knots.tar.gz /guest/cache/knots.tar.gz
RUN cp -a /usr/lib/modules /guest/usr/lib/ && mkdir -p /guest/var/lib/systemd/linger && touch /guest/var/lib/systemd/linger/tester && truncate -s0 /guest/etc/machine-id && chmod 644 /guest/cache/*
