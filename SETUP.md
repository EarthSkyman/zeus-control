# Zeus Control Beta 4 · Linux setup

This candidate targets Debian 13 or Ubuntu 24.04 LTS on amd64 with systemd, a normal login session and a browser. Use a dedicated, trusted Linux account. A process running as the same user as CLN can spend wallet funds. Test with disposable nodes before committing funds. No independent audit has been performed.

## Start

1. Verify the origin and digest of the package before installation. Open it with a Debian package manager or run `sudo apt install ./zeus-control_0.4.0-beta4_amd64.deb` in the download folder. APT resolves dependencies including Tor and age. Installing the package alone does not create a wallet.
2. Launch **Zeus Control** from the desktop as the operator. Alternatively run `zeus-setup`. On a headless server use `zeus-setup --no-browser` and forward loopback ports 8791 and 8790 over SSH. Open the printed private URL only in a trusted browser. Never publish either port or share the URL.
3. Choose an existing or new node. The setup URL expires after 30 minutes. Reopen the launcher to resume. Set a unique dashboard password of 12–256 characters in final review. Password sessions expire after eight hours. Change or reset it under **Overview** with the trusted local launcher. This invalidates password sessions. The independent recovery token in `~/.local/share/zeus-control/token` still grants full access.
4. Services run under the logged-in user. For unattended startup turn on **Start user services before login** in Overview. Zeus requests lingering through systemd and polkit. An administrator may need to approve this under local policy. Check that the home and any replica disk are mounted at boot. This also keeps other user services running after logout.

## Existing node

The wizard lists accessible standard sockets. Enter the absolute path for a custom installation. Check your public key against CLN before connecting. The wizard checks the XBT build and network, block checkpoint and synchronization. It leaves CLN settings unmanaged unless you select the include option. Existing operators may keep their own recovery arrangements. Automated kits require the native socket inside the running daemon's network directory and the same Unix owner. Never relax RPC permissions to work around that check.

If you already installed Beta 2 or Beta 3, stop its standalone launcher, disable both rebalance schedules and finish all pending work first. Back up the private installation. Install the new .deb first, relaunch setup, open **Updates** and install the local package version. Then set a password on Overview. If you have an external supervisor, keep using the dashboard-only installation method to avoid two managers.

## New node

The wizard downloads checksummed archives of privkeyio/lightning v26.06.10-blake2b.4 and bitcoinknots/bitcoin v29.5.1.knots20260508. It installs them privately under `~/.local/share/zeus-system/node`. It never uses the standard CLN or Knots data directory. You may pre-stage the archives with the exact filenames in provision.py in the private directory `~/.cache/zeus-control` (mode 0700). The download uses HTTPS and fixed SHA-256 digests. Check upstream signatures independently when auditing a build.

**Choose the blockchain backend** before creating a new wallet.

- **New local Knots** stores the chain in the private Zeus folder. Allow for the entire blockchain and future growth. The minimum free-space check covers startup only.
- **Existing local Knots** uses its current authentication cookie and loopback RPC port. The picker checks standard folders and visible processes owned by the operator. Confirm the folder and port or enter them manually. If cookie access is unavailable, supply a dedicated RPC account. Keep the existing backend running.
- **Remote Knots** requires a preconfigured SSH host alias with verified host key, noninteractive key access and permission for local forwarding. Restrict that account to the required forwarding destination. Enter the remote loopback RPC port and dedicated Knots RPC credentials. Zeus runs an SSH forward on local port 18442 and reconnects via systemd. The private key must be available at boot for unattended operation. Keep RPC off the public Internet. Use only a trusted remote backend.

For both existing modes Zeus checks mainnet, sync, pruning and the XBT block at height 961640. It leaves the external data directory and services under your control. Supplied RPC passwords are kept in the operator-only chain/bitcoin.conf. Any program under the same account could read them. Reserve at least 2 GiB for initial local files and allow for ongoing CLN growth.

Choose a public alias. Tor alone uses an onion service and a local proxy for Lightning. Knots still uses direct networking. For direct IPv4 or IPv6, enter your own public address and allow inbound TCP 9735 to the node. Advertising an address exposes it to the network. The local wizard cannot verify reachability from outside your router. With no choices, CLN binds locally and can connect out. Inbound port tests must be made from an independent network. Avoid conflicting listeners on 9735, 18441 (new Knots), 18442 (remote), 19050 and 19051.

Check the full chain's current storage requirement separately. The wizard checks startup space only. Allow time for initial synchronization. Monitor blocks in **Overview**. Reopen **Continue setup** once synced. Check your new node ID, verify the backup and complete the final review. Never deposit funds before verifying recovery. The gate controls dashboard enrollment only. It cannot stop someone using CLN directly.

## Backups and recovery

- Mount two different trusted devices and click **Refresh drives**. The selectors show writable mounts under /media, /mnt, /run/media and the operator home. Zeus creates private Zeus-Backups and Zeus-Recovery-Key folders. Use Unix permissions and separate devices. For manual paths choose existing operator-owned folders. The wizard cannot prove physical separation. Keep the backup disk mounted and disconnect the recovery key drive after verification.
- **Create and verify recovery kit** generates an age key in the key folder. The initial archive is decrypted and compared with both CLN files. Disconnect the key drive and store it offline. Make a separate protected copy of the key and any HSM passphrase. Zeus does not retain the private key in its configuration.
- The timer checks for changes every minute while user services are active. It archives the CLN HSM secret and static channel recovery file together. It verifies ciphertext readback and subsequent checksums. The timer never needs the offline key. Reconnect the original backup volume if an alert appears. Keep adequate free space. Old archives are never deleted automatically. A missing or corrupt last archive stops rotation. Preserve evidence and keep independent copies.
- Optional live CLN SQLite replication is available only at new node creation. Use an empty 0700 directory on a second encrypted local disk that is always mounted. It contains sensitive live state. Do not copy a running database for later restoration. A stale database can cause permanent loss of funds.
- On a trusted offline machine, **Recovery** validates an age archive and exports the two files into a new private directory. Compare the displayed ID with your separately recorded node ID. It deliberately stops here. Keep the original node offline. Follow the exact fork's recovery instructions with an experienced operator before importing anything. Static channel recovery can require peer cooperation and channel closures. It cannot recreate a live database. Never run two copies of the node or restore a stale journal.
- Back up the stopped dashboard directory and CLN configuration separately. Preserve the running node's current state when rolling back dashboard code. Do not delete the managed node directory when removing the package.

## Updates and trust

GitHub checks query the public EarthSkyman/zeus-control release list. Daily checks are opt-in. Applying an update requires confirmation. The updater accepts newer dashboard versions only and checks that pending jobs, queued groups and both schedules are clear. It verifies a detached signature before unpacking, tests the release version, switches code and checks the local server. A failed startup triggers a code rollback. Keep the previous release and never downgrade a database manually. CLN, Knots, the system manager and Debian packages have separate lifecycles.

The package includes the maintainer's Ed25519 public key. Verify its DER SHA-256 fingerprint independently before trusting a package. Expected fingerprint `c7852ac08842c4b5ef802d623a4347f2463ca43969a68e61086b269b838d9033`. An administrator can override the bundled key with a root-owned /etc/zeus-control/release.pem, mode 0644. The updater first requests release assets. When missing, it checks downloads/beta-N for 0.N.0-beta releases or downloads/vVERSION otherwise. Both paths require a valid signature over the source archive. Use **Check GitHub**, then **Install** and confirm the restart.

For maintainers, keep the signing key offline. To prepare release assets for a tagged version, substitute the actual tag and sign on the trusted machine.

```sh
v=0.4.0-beta
git archive --prefix="zeus-control-$v/" "v$v" | gzip -n > "zeus-control-$v.tar.gz"
packaging/sign-release.sh /secure/release-key.pem "zeus-control-$v.tar.gz"
```

Upload the archive and its .sig to that GitHub release. GitHub's automatic source archives are not signed update packages. Keep private keys outside Git and build environments.

## Operations

Use `systemctl --user status zeus-knots zeus-tunnel zeus-cln zeus-tor zeus-dashboard zeus-backup.timer` for the managed services. Inspect local logs with `journalctl --user -u zeus-cln`. Never post raw logs or wallet material. Before uninstalling, settle pending work and stop managed services in reverse dependency order. Keep the binaries and data until recovery and any migration are complete.

Build from a reviewed checkout with `packaging/build.sh /tmp/zeus-control_0.4.0-beta4_amd64.deb`. The build does not download keys or binaries.
