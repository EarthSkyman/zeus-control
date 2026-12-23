# Zeus Control Beta 3 · Debian guide

This candidate targets Debian 13 amd64 with systemd, a normal login session and a browser. Use a dedicated, trusted Linux account. A process running as the same user as CLN can spend wallet funds. Test with disposable nodes before committing funds. No independent audit has been performed.

## Start

1. Verify the origin and digest of the package before installation. Open it with a Debian package manager or run `sudo apt install ./zeus-control_0.3.0-beta3_amd64.deb` in the download folder. APT resolves dependencies including Tor and age. Installing the package alone does not create a wallet.
2. Launch **Zeus Control** from the desktop as the operator. Alternatively run `zeus-setup`. On a headless server use `zeus-setup --no-browser` and forward loopback ports 8791 and 8790 over SSH. Open the printed private URL only in a trusted browser. Never publish either port or share the URL.
3. Choose an existing or new node. The setup URL expires after 30 minutes. Reopen the launcher to resume. The dashboard uses its own token from `~/.local/share/zeus-control/token`.
4. Services run under the logged-in user. For unattended startup after a reboot, explicitly enable lingering for the operator via `sudo loginctl enable-linger "$USER"` on the Debian machine. Check that the home and any replica disk are mounted at boot. This also keeps other user services running after logout.

## Existing node

The wizard lists accessible standard sockets. Enter the absolute path for a custom installation. Check your public key against CLN before connecting. The wizard checks the XBT build and network, block checkpoint and synchronization. It leaves CLN settings unmanaged unless you select the include option. Existing operators may keep their own recovery arrangements. Automated kits require the native socket inside the running daemon's network directory and the same Unix owner. Never relax RPC permissions to work around that check.

If you already installed Beta 2, stop its standalone launcher, disable both rebalance schedules and finish all pending work first. Back up the private installation. Open **Updates** and install the local package version. If you have an external supervisor, keep using the dashboard-only installation method to avoid two managers.

## New node

The wizard downloads checksummed archives of privkeyio/lightning v26.06.10-blake2b.4 and bitcoinknots/bitcoin v29.5.1.knots20260508. It installs them privately under `~/.local/share/zeus-system/node`. It never uses the standard CLN or Knots data directory. You may pre-stage the archives with the exact filenames in provision.py in the private directory `~/.cache/zeus-control` (mode 0700). The download uses HTTPS and fixed SHA-256 digests. Check upstream signatures independently when auditing a build.

Choose a public alias. Tor alone uses an onion service and a local proxy for Lightning. Knots still uses direct networking. For direct IPv4 or IPv6, enter your own public address and allow inbound TCP 9735 to the node. Advertising an address exposes it to the network. The local wizard cannot verify reachability from outside your router. With no choices, CLN binds locally and can connect out. Inbound port tests must be made from an independent network. Avoid conflicting listeners on 9735, 18441, 19050 and 19051.

Check the full chain's current storage requirement separately. The wizard checks startup space only. Allow time for initial synchronization. Monitor blocks in **Overview**. Reopen **Continue setup** once synced. Check your new node ID, verify the backup and complete the final review. Never deposit funds before verifying recovery. The gate controls dashboard enrollment only. It cannot stop someone using CLN directly.

## Backups and recovery

- Prepare two private directories on separate devices. Use a local disk, mounted USB drive or trusted mounted NAS for encrypted copies. Use a separate offline drive with Unix permissions for the recovery key. Both paths must already exist and belong to the operator. The wizard checks paths but cannot prove physical separation.
- **Create and verify recovery kit** generates an age key in the key folder. The initial archive is decrypted and compared with both CLN files. Disconnect the key drive and store it offline. Make a separate protected copy of the key and any HSM passphrase. Zeus does not retain the private key in its configuration.
- The timer checks for changes every minute while user services are active. It archives the CLN HSM secret and static channel recovery file together. It verifies ciphertext readback and subsequent checksums. The timer never needs the offline key. Reconnect the original backup volume if an alert appears. Keep adequate free space. Old archives are never deleted automatically. A missing or corrupt last archive stops rotation. Preserve evidence and keep independent copies.
- Optional live CLN SQLite replication is available only at new node creation. Use an empty 0700 directory on a second encrypted local disk that is always mounted. It contains sensitive live state. Do not copy a running database for later restoration. A stale database can cause permanent loss of funds.
- On a trusted offline machine, **Recovery** validates an age archive and exports the two files into a new private directory. Compare the displayed ID with your separately recorded node ID. It deliberately stops here. Keep the original node offline. Follow the exact fork's recovery instructions with an experienced operator before importing anything. Static channel recovery can require peer cooperation and channel closures. It cannot recreate a live database. Never run two copies of the node or restore a stale journal.
- Back up the stopped dashboard directory and CLN configuration separately. Preserve the running node's current state when rolling back dashboard code. Do not delete the managed node directory when removing the package.

## Updates and trust

GitHub checks query the public EarthSkyman/zeus-control release list. Daily checks are opt-in. Applying an update requires confirmation. The updater accepts newer dashboard versions only and checks that pending jobs, queued groups and both schedules are clear. It verifies a detached signature before unpacking, tests the release version, switches code and checks the local server. A failed startup triggers a code rollback. Keep the previous release and never downgrade a database manually. CLN, Knots, the system manager and Debian packages have separate lifecycles.

For maintainers, keep an Ed25519 signing key offline. Distribute its public PEM through a separately verified channel. Install only that public key as root-owned `/etc/zeus-control/release.pem`, mode 0644. The test build has no production key. GitHub installation stays disabled until trust is configured. To prepare release assets for a tagged version, substitute the actual tag and sign on the trusted machine.

```sh
v=0.3.0-beta
git archive --prefix="zeus-control-$v/" "v$v" | gzip -n > "zeus-control-$v.tar.gz"
packaging/sign-release.sh /secure/release-key.pem "zeus-control-$v.tar.gz"
```

Upload the archive and its .sig to that GitHub release. GitHub's automatic source archives are not signed update packages. Keep private keys outside Git and build environments.

## Operations

Use `systemctl --user status zeus-knots zeus-cln zeus-tor zeus-dashboard zeus-backup.timer` for the managed services. Inspect local logs with `journalctl --user -u zeus-cln`. Never post raw logs or wallet material. Before uninstalling, settle pending work and stop managed services in reverse dependency order. Keep the binaries and data until recovery and any migration are complete.

Build from a reviewed checkout with `packaging/build.sh /tmp/zeus-control_0.3.0-beta3_amd64.deb`. The build does not download keys or binaries.
