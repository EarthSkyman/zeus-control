ARG OS=debian:trixie-slim
FROM ${OS} AS guest
RUN if id ubuntu >/dev/null 2>&1; then userdel ubuntu; fi && useradd -m tester
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3 age python3-cryptography systemd-sysv libpam-systemd dbus-user-session tor libpq5 libsqlite3-0 libsodium23 libgmp10 libevent-2.1-7t64 libevent-pthreads-2.1-7t64 libstdc++6 libzmq5 libssl3t64 libffi8 zlib1g libunwind8 ca-certificates openssl xdg-utils openssh-client openssh-server polkitd
FROM guest AS kernel
RUN if grep -q '^ID=ubuntu$' /etc/os-release; then variant=linux-image-virtual; else variant=linux-image-cloud-amd64; fi && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "$variant" initramfs-tools kmod && update-initramfs -u -k all
FROM debian:trixie-slim
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends qemu-system-x86 e2fsprogs
COPY --from=guest / /guest/
COPY --from=kernel /usr/lib/modules /guest/usr/lib/modules
COPY --from=kernel /usr/lib/x86_64-linux-gnu/libkmod.so* /guest/usr/lib/x86_64-linux-gnu/
COPY --from=kernel /boot /boot/
COPY clean/cln.tar.xz /guest/cache/cln.tar.xz
COPY clean/knots.tar.gz /guest/cache/knots.tar.gz
RUN cp -L /boot/vmlinuz-* /vm-kernel && cp -L /boot/initrd.img-* /vm-initrd && truncate -s0 /guest/etc/machine-id && chmod 644 /guest/cache/*
