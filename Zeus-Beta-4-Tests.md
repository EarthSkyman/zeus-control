# Zeus Control Beta 4 verification

Candidate commit `b538068c0cdb4a23f20ba051fee8f8a6d2fa1a12`. Package `0.4.0~beta4`, amd64. Built and tested in OpenAI's isolated environment. No live node access or production signing operation. The maintainer signed the installer and source archive after testing. Both detached signatures were verified before publication.

## Test environments

Fresh Debian GNU/Linux 13 (kernel 6.12.122+deb13-cloud-amd64) and Ubuntu 24.04.5 LTS (kernel 6.8.0-163-generic) root filesystems booted in QEMU with systemd. The VMs had no network adapters. The test installed the local .deb with dependencies already present and used cached upstream archives checked against pinned digests. Both systems also ran separate network-isolated container tests. Browser checks ran in Chromium in the cloud workspace.

## Results

- All 215 Python tests passed on Debian and again on Ubuntu. All six browser scripts passed. The browser checks include mobile setup, password sign-in, storage, backend controls, startup and update confirmation. Some controls use fixture responses.
- Both platforms ran the supported Knots and CLN binaries using a local RPC cookie and an SSH tunnel to a separate test listener. Remote testing used a temporary SSH identity and a loopback SSH server in each disconnected test container. RPC worked, and the installer refused the unsynchronized genesis chain before creating a managed wallet. The successful synchronized checkpoint response was simulated.
- Both guests detected a writable temporary mount and created the selected private backup directory. Enabling startup before login succeeded after adding polkitd to the package dependencies. The managed regtest services started, the SQLite replica was nonempty, and encrypted emergency files decrypted to the original bytes.
- The GitHub updater downloaded the actual public Beta 3 archive and verified its detached signature in a cloud check. On each distribution an offline integration replay used the bundled public key and signed Beta 3 bytes to upgrade a disposable Beta 2 instance. Verification rejects a damaged archive or an unsafe member. No future signed upgrade from Beta 4 was available.
- Both guests upgraded Beta 3 to Beta 4 using a synthetic synchronized RPC endpoint and real systemd services. An injected health failure rolled back to Beta 3. Successful installation preserved the dashboard token and accepted a password login. Both guests rebooted, kept the same CLN identity and onion address, and successfully repeated the encrypted recovery drill.
- The package rebuilt from the delivered Git archive contained identical files to the tested .deb.

## Limits

The cloud lab used temporary disks and service accounts. Physical USB handling, customized desktop policies, a remote Internet SSH server, external inbound connections, full mainnet synchronization, funded channel recovery and production signing are outside this run. The bootstrap wizard and node daemons require separate package updates. An in-app update replaces dashboard code only.

The minimal VM images reported unrelated binary-format registration warnings and Ubuntu reported a static device node warning. Python 3.13 reported unclosed SQLite connections in existing test fixtures. These warnings did not block the Zeus checks.
