# 1.4.0 isolated compatibility checks (CLN + LND)

Zeus Control 1.4.0 supports XBT Core Lightning (CLN) and XBT Lightning Fork (LND). Each installation manages one node. See [setup and backend requirements](../../SETUP.md) for supported versions and differences.

Use a disposable amd64 Linux builder with Docker, git, dpkg and the Beta 3 commit available. Do not copy real node files into the build context. The tests use no externally reachable RPC endpoints. Building a base image requires distribution package mirrors.

## Native package and backend checks

Use a native x86-64 or ARM64 machine. Run `tests/vm/platform.sh IMAGE PACKAGE CLN_ARCHIVE KNOTS_ARCHIVE` for each matching build. Use debian:trixie-slim, ubuntu:24.04, ubuntu:26.04 and fedora:44. The guest installs through APT or DNF. Only the image build needs mirror access. The network-disabled run checks plugin isolation, selects and validates both pinned archives, exercises a real CLN receive and runs the LND triangle. Also check a full desktop login with systemd, Tor, SELinux on Fedora, a reboot and a rollback before declaring support. Regtest alone does not verify these.

## Boot and reboot

Set LND_BIN to the absolute path of the build-lnd.sh output directory. Place the two pinned upstream archives named in provision.py in the cache directory. From a Git checkout run each command separately.

```sh
tests/vm/run.sh /path/to/cache debian:trixie-slim
tests/vm/run.sh /path/to/cache ubuntu:24.04
tests/vm/run.sh /path/to/cache ubuntu:26.04
```

The runner boots a temporary root filesystem twice using QEMU, without a NIC. The guest uses systemd, a normal test account, preinstalled dependencies and a local package. It selects regtest for the managed services, compares decrypted emergency files with the original regtest files, and checks startup, mount selection, identity, upgrade and rollback. Upgrade uses a simulated synchronized local RPC socket. Never execute testboot on a host. It shuts down the disposable guest.

## Beta 5 through 6.2, 1.0.0, 1.1.0, 1.2.0 and 1.3.0 to 1.4.0

Run `tests/vm/beta5_upgrade.sh /path/to/verified-beta5.deb /path/to/zeus-control-1.4.0.tar.gz zeus-guest` for both guest images. Verify the Beta 5 package signature first. Each container runs the old updater with a temporary test key and simulated GitHub responses. It uses synthetic CLN Unix RPC or LND HTTPS data, a subprocess in place of systemd, a forced health failure, rollback and successful activation. Require both success lines. No production key or network is needed.

Repeat with the verified Beta 6 package. Run `tests/vm/migration.sh /path/to/old.deb /path/to/candidate-directory zeus-guest` for both packages and guest images. Require tampering rejection and both migration passes. The temporary supervisor inside the network-disabled test container starts the real dashboard. The RPC fixtures supply a pending CLN self-payment or a confirmed LND splice. Neither involves real funds.

## Pre-release rehearsal from Beta 6.2

Verify the installed Beta 6.2 package against the pinned public key first. Use a disposable, strictly newer candidate version in the lab. Run `beta5_upgrade.sh` with the old package, candidate source archive and guest image. For pending operations run `migration.sh` with the old package, directory containing that archive and the matching `migrate-1.4.0.sh` laboratory wrapper, guest image and candidate version as argument four. Set the wrapper’s archive name to the same candidate version. Only the disposable container creates a signing key. Require both backends to reject unverified funding and changed reviews, then preserve the exact journal after acknowledged, verified migration. Use the same immutable package for both boot tests.

## Backend and signed-update checks

Use the guest stage alone for the link and signed update checks. Build from the same temporary context as run.sh or an empty directory with the Dockerfile. The guest stage needs no cache files during build.

```sh
docker build --target guest --build-arg OS=ubuntu:24.04 -t zeus-guest -f tests/vm/Dockerfile /path/to/empty
```

For link-test, prepare a temporary folder with the new package named beta.deb, the two archives named cln.tar.xz and knots.tar.gz, and a copy of link-test. From this folder run

```sh
tar cf - beta.deb cln.tar.xz knots.tar.gz link-test | docker run --rm --network none -i zeus-guest bash -ec 'cd /tmp; tar xf -; dpkg -i beta.deb; bash link-test'
```

The test creates disposable SSH identities and forwards to a local test server inside the disconnected container. Both Knots and CLN run at genesis only. A successful RPC connection must still fail enrollment while unsynchronized.

For signed.py prepare beta.deb, the public Beta 3 tarball and detached signature, and old.tar created by running git archive v0.2.0-beta. Copy signed.py into the folder. Run

```sh
tar cf - beta.deb old.tar signed.py zeus-control-0.3.0-beta.tar.gz* | docker run --rm --network none -i zeus-guest bash -ec 'cd /tmp; tar xf -; dpkg -i beta.deb; mkdir old; tar xf old.tar -C old; chmod -R a+rX old; chmod 644 signed.py *.gz *.sig; runuser -u tester -- python3 -IBS signed.py'
```

The replay uses the packaged verification key, a recorded response for the signed archive, a local dashboard process and synthetic CLN data. No production signing key is needed.

## Three-node Lightning Fork test

Run `tests/vm/triangle.sh /path/to/candidate.deb /path/to/knots/bin zeus-guest` for each guest image. The container has loopback only. It creates disposable regtest wallets, checks production rejection of the test chain and substitutes the chain identity, graph readiness flag and fee estimate for the test. The payment test can use a policy read from the intermediate peer if gossip has not arrived. No substitutions ship in the dashboard.

Check for LND-PASS after the atomic opening, circular payment, policy change, splice, close and backup checks. The test only checks extraction of recovery material. Never start a second wallet with a live identity.
