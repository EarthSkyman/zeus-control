# Zeus Control Beta 3 verification

Source commit `ccc2b0a`. Debian package `0.3.0~beta3`, amd64. No live nodes, credentials or funds were used. No release was pushed.

## Passed

- Fresh Debian 13.8 systemd guest in QEMU, without a network adapter. Installed the supplied .deb with dependencies already present. The VM used a clean account, verified cached upstream binaries and an offline regtest configuration. The package rebuilt from the attached source had identical extracted files.
- Separately started the unmodified managed mainnet configuration in a disconnected Debian container after the VM released storage. Knots and CLN responded locally, created emergency recovery data and correctly reported pending synchronization at genesis.
- Started Knots, Tor and XBT CLN. Rebooted and verified all three services, the same CLN identity and onion address, and a nonempty SQLite replica.
- Created an encrypted kit and ran the timer service. Decrypted into a fresh directory and compared both recovery files byte for byte with the running regtest node before and after reboot.
- Upgraded Beta 2 to Beta 3 with a synthetic synchronized RPC endpoint. Verified token preservation and rollback on injected health-check failure. Tested release verification with temporary signing keys and rejected tampered or unsafe archives. Checked public GitHub release metadata.
- All 206 Python tests passed on Debian. Five Chromium browser scripts passed in the cloud lab, including setup with a local RPC fixture.
- The guest logged an unrelated binfmt_misc setup failure. Python reported unclosed SQLite connections in test fixtures. Both guest boots completed the Zeus checks successfully.

## Boundaries

The automated test substitutes regtest for the public network and uses fixtures for synchronization checks. It does not establish full chain sync, public address reachability, Tor routing, channel recovery with real peers or a production signed release. A recovery kit is an emergency export. Never start a second copy of a live node. No independent security audit has been performed.

The source includes tests/vm/run.sh for use in a clone with the v0.2.0-beta tag and the two pinned release archives. The run used separately built Docker stages and the same guest scripts. Never run the guest shutdown script directly.
