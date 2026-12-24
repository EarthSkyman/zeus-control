# Zeus Control Beta 6.2 · Linux setup (CLN + LND)

Zeus Control Beta 6.2 supports XBT Core Lightning (CLN) and XBT Lightning Fork (LND). Each installation manages one node. See [setup and backend requirements](SETUP.md) for supported versions and differences.

This beta targets Debian 13 or Ubuntu 24.04 LTS on amd64 with systemd, a normal login session and a browser. Use a dedicated, trusted Linux account. A process running as the same user as either daemon can spend wallet funds. Test with disposable nodes before committing funds. No independent audit has been performed.

## Start

1. Verify the origin and digest of the package before installation. Open it with a Debian package manager or run `sudo apt install ./zeus-control_0.6.2-beta6.2_amd64.deb` in the download folder. APT resolves dependencies including Tor and age. Installing the package alone does not create a wallet.
2. Launch **Zeus Control** from the desktop as the operator. Alternatively run `zeus-setup`. On a headless server use `zeus-setup --no-browser` and forward loopback ports 8791 and 8790 over SSH. Open the printed private URL only in a trusted browser. Never publish either port or share the URL.
3. Choose an existing or new node. The setup URL expires after 30 minutes. Reopen the launcher to resume. Set a unique dashboard password of 12–256 characters in final review. Password sessions expire after eight hours. Change or reset it under **Overview** with the trusted local launcher. This invalidates password sessions. The independent recovery token in `~/.local/share/zeus-control/token` still grants full access.
4. Services run under the logged-in user. For unattended startup turn on **Start user services before login** in Overview. Zeus requests lingering through systemd and polkit. An administrator may need to approve this under local policy. Check that the home and any replica disk are mounted at boot. This also keeps other user services running after logout.

## Lightning Fork (LND)

Use a separate Linux account per installation. A CLN wallet, journal or backup cannot be converted into an LND wallet through Zeus. Keep the existing identity and its recovery material intact. Never run two instances of the same identity.

- For an existing unlocked XBT Lightning Fork node select **Connect CLN or LND** and its local directory, normally `~/.lnd`. Zeus checks the local TLS certificate, XBT checkpoint, version and public key. REST must listen on 127.0.0.1 port 8080. Protect `data/chain/bitcoin/mainnet/admin.macaroon` with owner-only permissions. This credential permits spending. Keep it off the network.
- **Create an LND node** uses the bundled Lightning Fork and an existing synced, unpruned local XBT Knots instance with cookie RPC and loopback ZMQ. Configure `zmqpubrawblock=tcp://127.0.0.1:28332` and `zmqpubrawtx=tcp://127.0.0.1:28333` on Knots. Leave ports 9735, 8080 and 10009 free. Tor requires a working local Tor service and controller.
- Complete wallet creation locally with `zeus-lncli create`. Keep the 24 words and optional seed passphrase offline. Unlock after restart with `zeus-lncli unlock`. Connect a trusted XBT peer using `zeus-lncli connect publickey@host:port` and wait for chain and graph sync. Verify identity with `zeus-lncli getinfo`. Check the service with `systemctl --user status zeus-lnd`.
- The encrypted kit contains the verified static channel backup. Keep the seed separately. Refresh after channel changes. Recovery requires the original seed, the passphrase if set and the current backup. Follow the fork's static channel recovery procedure with the previous daemon permanently offline. Expect peer-assisted channel closes. Extracting a kit alone does not restore a wallet.
- LND controls its own configuration and batch coin selection. A refused batch never falls back to individual transactions. Splicing requires support on both sides. Zeus does not enable experimental splice database changes automatically. Review fork migration and downgrade restrictions before enabling them. Signed dashboard updates do not upgrade a running daemon. Review bundled daemon changes before replacing the native package.

The following node provisioning and database replica instructions apply to CLN.

## Existing node

The wizard lists accessible standard sockets. Enter the absolute path for a custom installation. Check your public key against CLN before connecting. The wizard checks the XBT build and network, block checkpoint and synchronization. It leaves CLN settings unmanaged unless you select the include option. Existing operators may keep their own recovery arrangements. Automated kits require the native socket inside the running daemon's network directory and the same Unix owner. Never relax RPC permissions to work around that check.

If you already installed Beta 2, 3 or 4, stop its standalone launcher, disable both rebalance schedules and finish all pending work first. Back up the private installation. Install the new .deb first, relaunch setup, open **Updates** and install the local package version. Then set a password on Overview. If you have an external supervisor, keep using the dashboard-only installation method to avoid two managers.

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

### From the Beta 5 or 6 desktop or SSH setup

1. You can stay on your current version. Daily notifications start off and only check for releases. Verify your recovery kit, back up dashboard state with the dashboard stopped, disable both rebalance schedules and clear queued and pending work before updating. Keep CLN or LND and the chain backend online.
2. As the original Linux user, open **Zeus Control → Updates → Check GitHub**. Select **Install 0.6.2-beta** and confirm. Allow the dashboard to restart. Do this separately for each operator. No package reinstall is needed for this per-account upgrade.
3. Refresh the dashboard and verify the node ID, settings, history and backup status before re-enabling schedules. If the check fails, keep automation off and inspect the error. Never erase pending work to get past a check.
4. The running setup session still serves its original code. Exit that process or wait for its 30-minute session to end. Open **Zeus Control** from the desktop again. Over SSH run `~/.local/share/zeus-control/zeus-setup --no-browser` with the same tunnel. Use this path if a custom desktop entry overrides the shortcut. Keep session links private.

The signed release changes the dashboard and setup wizard together for this login. The Beta 5 system command at `/usr/bin/zeus-setup`, system timers and packaged binaries stay at their installed version. Use the Beta 6.2 Debian package for initial setup of additional accounts needing configurable ports, new system units or dependencies. Existing services keep their current node software. Source-only installations use the [source update](README.md#source-upgrade).

### Review an update with unresolved operations

Beta 6.2 lists pending operations, disconnected channels and running schedules. An offline peer alone does not block installation. **Pause both schedules to install** stops future runs and refreshes the review. Installation requires separate confirmation. Schedules stay off even if you cancel. Wait for active commands and cancel unsent groups from the dashboard. Unverified work and incompatible journal formats cannot be overridden.

For an expired self-payment with a matching outgoing HTLC or a confirmed splice awaiting lock-in, Zeus may offer **Install anyway**. Check the node ID and operations, acknowledge the risk and confirm the restart. The dashboard briefly stops monitoring. Payments can still settle or fail and channels can go on chain. Keep the node and chain backend online. The journal and existing transaction guards remain in place. Check **Problems** after the restart. Never retry a pending payment. A changed operation requires a fresh review. Manual rollback still requires all work to clear.

**Local force closes.** Setup can offer **Install anyway** for a submitted rebalance when CLN or LND verifies the expired self-payment and local commitment, and the chain backend sees that exact transaction spending the funding output in its mempool. After confirmation, CLN can also verify the previously recorded local commitment against its channel close record, funding input and block height. Review the transaction ID. An unconfirmed transaction can disappear. Setup repeats verification during installation. A changed transaction, unavailable evidence or an active submission blocks this exception. Updating preserves the pending operation and its existing transaction restrictions. It neither recovers funds nor restarts the node.

Managed nodes use the bundled chain client. For external nodes, the dashboard account needs a local `bitcoin-cli` in `/usr/local/bin` or `/usr/bin` with access to `gettxspendingprevout` on the same chain backend. Setup uses loopback and the client's default configuration unless you supply a private `~/.local/share/zeus-system/update-chain.conf` (mode 0600, absolute paths). Use a dedicated RPC account restricted to that read-only method. Never copy wallet keys. Without this access, wait for the pending operation to resolve. Older setup versions need the new signed migration utility to use this exception.


### Optional migration from Beta 5 through 6.1

Beta 5 and 6 block pending jobs. Later versions support review for some pending operations. To use the new review directly, close setup, verify recovery material and download the four release files into a private directory on the dashboard machine. Get `migrate-beta6.2.sh`, `zeus-control-0.6.2-beta.tar.gz` and their two matching `.sig` files. Use the existing dashboard account. Verify the utility with your previously trusted release key before running it.

```sh
key=/usr/lib/zeus-control/release.pem
if [ -e /etc/zeus-control/release.pem ]; then key=/etc/zeus-control/release.pem; fi
openssl pkeyutl -verify -pubin -inkey "$key" -rawin -in migrate-beta6.2.sh -sigfile migrate-beta6.2.sh.sig &&
sh ./migrate-beta6.2.sh
```

For SSH append `--no-browser --port 8891` to the final command and forward that loopback port to your PC. Keep the current dashboard port unchanged. The utility checks the signed archive before opening a temporary update-only wizard. Review the correct node and choose whether to install. Close the temporary setup when done. After 30 minutes reopen setup with a fresh private link. Never share that link. This does not upgrade the Debian package or node software.

### Verification and rollback

GitHub checks query the public EarthSkyman/zeus-control release list. Daily checks are opt-in. Applying an update requires confirmation. The updater accepts newer dashboard versions only and checks the journal, native evidence and schedules. It verifies a detached signature before unpacking, tests the release version, switches code and checks the local server. A failed startup triggers a code rollback. Keep the previous release and never downgrade a database manually. CLN, Knots, the system manager and Debian packages have separate lifecycles.

The package includes the maintainer's Ed25519 public key. Verify its DER SHA-256 fingerprint independently before trusting a package. Expected fingerprint `c7852ac08842c4b5ef802d623a4347f2463ca43969a68e61086b269b838d9033`. An administrator can override the bundled key with a root-owned /etc/zeus-control/release.pem, mode 0644. The updater first requests release assets. When missing, it checks downloads/beta-N for 0.N.0-beta releases or downloads/vVERSION otherwise. Both paths require a valid signature over the source archive. Use **Check GitHub**, then **Install** and confirm the restart.

For maintainers, sign the exact tested source and Debian package with `packaging/sign-release.sh` on a trusted signing machine. Verify both detached signatures before publishing. Rebuilding the archive after testing changes its bytes. GitHub's automatic archives are unsuitable for in-app updates.

## Operations

Use `systemctl --user status zeus-knots zeus-tunnel zeus-cln zeus-tor zeus-dashboard zeus-backup.timer` for the managed services. Inspect local logs with `journalctl --user -u zeus-cln`. Never post raw logs or wallet material. Before uninstalling, settle pending work and stop managed services in reverse dependency order. Keep the binaries and data until recovery and any migration are complete.

From a clean reviewed checkout use `packaging/candidate.sh ../beta6.2-build` on Linux amd64 with Git, make, Go matching the pinned fork and dpkg. This builds the pinned source and creates an unsigned package, source archive and checksum file. For offline rebuilds set LND_BIN to a trusted directory containing lnd, lncli and LICENSE from that build. Use the same variable for tests/vm/run.sh. Keep signing separate from the build.

## Multiple dashboards on one machine

Install the Debian package once. Use **one dedicated Linux login per node**. Each login owns one pinned node, password, recovery token, journal, backup plan and set of systemd user services. Use distinct backup folders. The package and bundled binaries are shared across accounts. Never run two copies of one Lightning identity.

Choose two unused loopback ports per login. The original pair is 8791 for setup and 8790 for the dashboard. For a second instance, open a terminal on your PC and substitute your actual SSH login and hostname.

```sh
ssh -o ExitOnForwardFailure=yes -L 127.0.0.1:8891:127.0.0.1:8891 -L 127.0.0.1:8890:127.0.0.1:8890 operator2@server
```

In that SSH session run

```sh
zeus-setup --no-browser --port 8891 --dashboard-port 8890
```

Keep SSH open and open the printed private link on your PC. Verify the account, node public key and port before completing enrollment. Use **Connect CLN or LND** for an existing node. Do not copy wallet credentials between accounts. Existing system service accounts may need separate permission and user session setup.

The launcher saves the pair in `~/.local/share/zeus-system/ports.json`. Next time run `zeus-setup --no-browser`. For a third instance choose another pair such as 8991 and 8990. To move a dashboard, first check for pending operations, stop only that account’s dashboard with `systemctl --user stop zeus-dashboard.service`, then change the dashboard port in Overview and start it again. Update the SSH forwards too.

These settings cover the web interfaces only. Check daemon listeners independently before starting another node. Existing LND requires local REST on 127.0.0.1 port 8080. Dashboard port selection does not change daemon configuration. Keep each pair reserved for its account even when a service is stopped.
