# Zeus Control 1.4.1 · Linux setup (CLN + LND)

Zeus Control 1.4.1 supports XBT Core Lightning (CLN) and XBT Lightning Fork (LND). Each installation manages one node. See [setup and backend requirements](SETUP.md) for supported versions and differences.

Zeus Control targets Debian 13, Ubuntu 24.04 or 26.04 LTS and Fedora 44 on x86-64 or ARM64 with systemd, a normal login session and a browser. Use a dedicated, trusted Linux account. A process running as the same user as either daemon can spend wallet funds. Test with disposable nodes before committing funds. No independent audit has been performed.

## Start

Application 1.4.1 uses the 1.4.0 system installers. Choose the latest stable patch in Setup or use Updates after installation. Check `uname -m` and `/etc/os-release`. For a new installation, use the matching file from the [1.4.0 installer release](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.4.0). Existing 1.0.0 installations can use the [dashboard updater](#updates-and-trust).

| System | x86_64 | aarch64 |
|---|---|---|
| Debian 13, Ubuntu 24.04 or 26.04 | `zeus-control_1.4.0_amd64.deb` | `zeus-control_1.4.0_arm64.deb` |
| Fedora 44 | `zeus-control-1.4.0-1.x86_64.rpm` | `zeus-control-1.4.0-1.aarch64.rpm` |

1. Verify the package's detached signature against the independently trusted [release key](#verification-and-rollback). From its directory run `sudo apt install ./FILENAME.deb` on Debian or Ubuntu, or `sudo dnf install ./FILENAME.rpm` on Fedora. Substitute the exact filename above. Leave dependency and SELinux checks enabled. Installing the package alone does not create a wallet.
2. Launch **Zeus Control** from the desktop as the operator. Alternatively run `zeus-setup`. On a headless server use `zeus-setup --no-browser` and forward loopback ports 8791 and 8790 over SSH. Open the printed private URL only in a trusted browser. Never publish either port or share the URL.
3. Choose an existing or new node. The setup URL expires after 30 minutes. Reopen the launcher to resume. Set a unique dashboard password of 12–256 characters in final review. By default a password session lasts up to eight hours in the current tab. To change it, sign in with your password and open **System → Change password**. In Simple, expand **Settings** first. Enter the current password and the new one twice, then select **Save password**. This signs out all password sessions, including remembered devices. If you forgot the password, use **Overview** in the trusted local Setup launcher to reset it. The independent recovery token in `~/.local/share/zeus-control/token` still grants full access.
4. Services run under the logged-in user. For unattended startup turn on **Start user services before login** in Overview. Zeus requests lingering through systemd and polkit. An administrator may need to approve this under local policy. Check that the home and any replica disk are mounted at boot. This also keeps other user services running after logout.

### Installer and application versions

The package version identifies the system launcher, service units, dependencies, native binaries and offline application. It can stay at 1.4.0 across application patches. The dashboard and Setup share the active application version for each Linux account.

On first dashboard installation the final checkbox defaults to checking GitHub for a newer stable 1.4.x patch. This contacts GitHub and may disclose your IP address. Uncheck the update option to install the bundled application offline. New node provisioning may still require network access. Setup uses the bundled application if discovery is unreachable or no compatible patch is found. If a selected download or its verification fails, installation stops. Retry or explicitly select the offline option. Reopen Setup to see the active version under Updates.

Existing installations retain their current version until you approve an update. Use a new system package when the platform requirements change. The source installer uses the verified local archive you supply.

## Remote Access

Open **Zeus Setup → Remote Access** on the host. Both options support CLN and LND. Keep the node RPC, Setup and dashboard ports off the public internet.

**SSH** requires an existing SSH login with permission for local forwarding. Check the hostname or SSH alias and username. Set a custom SSH port if needed. Choose **Dashboard only** or **Dashboard and local Setup**. Copy the command and run it on the client computer. Verify the SSH host key. Keep the terminal open while using the link shown. For Setup, use the private link printed in the terminal. The generated Setup command keeps forwarding open when it reuses an existing session, up to that session’s original expiry. Close competing tunnels if a local port is busy. The command uses the selected account's ports. Zeus does not change sshd, install SSH keys or store SSH credentials.

**Tailscale** shares only the dashboard. It starts off. Install and sign in to Tailscale on the Linux host and on each trusted device. The host needs the standard Linux interface `tailscale0`, IPv4 and the CLI at `/usr/bin/tailscale`. Set a dashboard password in Overview. Start the dashboard. Select **Refresh devices**, check the exact device names and IP addresses, then select **Enable Tailscale access** and confirm. Copy the link once Setup reports an active listener. Open it on an approved device with Tailscale connected and sign in using the dashboard password. Each approved device with a valid session can operate the node.

- Select up to 32 untagged devices. Saving replaces the list. Use **Disable Tailscale access** to revoke this listener, even if Tailscale is offline. Other host-managed gateways are independent. If a device is lost, also sign out all devices and remove it from the tailnet.
- The link uses HTTP inside Tailscale's encrypted tunnel. Use only the exact address shown. If access fails, check that the host and client are connected, your tailnet rules allow the dashboard port, the device is still approved and the dashboard is running. Refresh after changing the host identity or IP and approve the new list. If the interface is unavailable, SSH and local access remain available.
- Setup stays on loopback. Use the host or SSH for Setup, API key administration and MCP. The integration API and recovery token do not work over the built-in Tailscale link. Application upgrades retain approvals for this installation. No node restart is required.

## Lightning Fork (LND)

Use a separate Linux account per installation. A CLN wallet, journal or backup cannot be converted into an LND wallet through Zeus. Keep the existing identity and its recovery material intact. Never run two instances of the same identity.

- For an existing unlocked XBT Lightning Fork node select **Connect CLN or LND** and its local directory, normally `~/.lnd`. Zeus checks the local TLS certificate, XBT checkpoint, version and public key. REST must listen on 127.0.0.1 port 8080. Protect `data/chain/bitcoin/mainnet/admin.macaroon` with owner-only permissions. This credential permits spending. Keep it off the network.
- **Create an LND node** uses the bundled Lightning Fork and an existing synced, unpruned local XBT Knots instance with cookie RPC and loopback ZMQ. Configure `zmqpubrawblock=tcp://127.0.0.1:28332` and `zmqpubrawtx=tcp://127.0.0.1:28333` on Knots. Leave ports 9735, 8080 and 10009 free. Tor requires a working local Tor service and controller.
- Complete wallet creation locally with `zeus-lncli create`. Keep the 24 words and optional seed passphrase offline. Unlock after restart with `zeus-lncli unlock`. Connect a trusted XBT peer using `zeus-lncli connect publickey@host:port` and wait for chain and graph sync. Verify identity with `zeus-lncli getinfo`. Check the service with `systemctl --user status zeus-lnd`.
- The encrypted kit contains the verified static channel backup. Keep the seed separately. Refresh after channel changes. Recovery requires the original seed, the passphrase if set and the current backup. Follow the fork's static channel recovery procedure with the previous daemon permanently offline. Expect peer-assisted channel closes. Extracting a kit alone does not restore a wallet.
- LND controls its own configuration and batch coin selection. A refused batch never falls back to individual transactions. Splicing requires support on both sides. Zeus does not enable experimental splice database changes automatically. Review fork migration and downgrade restrictions before enabling them. Signed dashboard updates do not upgrade a running daemon. Review bundled daemon changes before replacing the native package.

The following node provisioning and database replica instructions apply to CLN.

## CLN settings and bundled plugins

At final review, **Manage CLN settings and bundled plugins in Zeus** starts checked for a new CLN node created by Setup. When connecting an existing CLN node, opt in explicitly. Leaving it unchecked keeps settings read-only and hides bundled plugin controls. This choice affects configuration only. Dashboard operators retain transaction access.

On an eligible read-only CLN installation, open **Node Settings → Enable CLN settings**. Check the node name and public key, then confirm with the current dashboard password. This works over an existing trusted dashboard connection without SSH. A remembered browser still requires the password. Recovery tokens and API keys cannot approve this action.

The local operator can also use **System → Updates → Open local setup → Overview → Enable CLN settings** or launch **Zeus Setup** on the host. Confirm the node and refresh **Node Settings**. Local Setup retains its own host authorization and password recovery.

For a native node, Zeus verifies the local socket and writable configuration, backs up an existing configuration and adds a single empty include. No restart is required to enable the controls. Previously configured settings and plugins stay under their existing owner's control. Updates preserve your choice.

If the host has already provisioned a settings service, enabling reconnects that service with its saved values. Neither method restarts CLN or changes running plugins.

Restart control requires a separately verified service. If Zeus cannot verify a writable native configuration, keep using the host's controls. Never change wallet or socket permissions to enable editing. LND uses its own settings and has no CLN bundled plugins.

## Existing node

The wizard lists accessible standard sockets. Enter the absolute path for a custom installation. Check your public key against CLN before connecting. The wizard checks the XBT build and network, block checkpoint and synchronization. It leaves existing CLN settings unmanaged unless you opt in at final review. Existing operators may keep their own recovery arrangements. Automated kits require the native socket inside the running daemon's network directory and the same Unix owner. Never relax RPC permissions to work around that check.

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

### Dashboard System section

In Simple, open **Settings → System Settings**. In Advanced, open **System**. Select **Updates → Check GitHub** from a signed-in dashboard, including over a private tunnel. On a managed installation, choose **Review** for a newer release. Verify your recovery material and the displayed node. Resolve blockers and pause schedules when prompted. Acknowledge pending-operation risks if present. Select **Install** and confirm the restart. Checking, reviewing and pausing never install software. After 24 hours, check GitHub again before installing.

The updater runs under the same Linux account in a separate user service. It verifies the signature and checks readiness again before switching code. It restarts only the dashboard and checks its health. Reopen System after reconnecting to verify the version and node before resuming automation. If a browser loses contact, check the installed version before retrying. Use local Setup if the dashboard is unavailable.

**System → Backups** checks a configured encrypted archive against the current recovery material or creates a new encrypted copy after confirmation. A checksum check cannot replace a recovery drill. Use local Setup for initial configuration and offline recovery. **About Zeus** lists the dashboard version and node identity.

### Desktop or SSH upgrade from 1.4.0, 1.3.0, 1.2.0, 1.1.0, 1.0.0 or Beta 5 through 6.2

1. You can stay on your current version. Daily notifications start off and only check for releases. Verify your recovery kit, back up dashboard state with the dashboard stopped, disable both rebalance schedules and clear queued and pending work before updating. Keep CLN or LND and the chain backend online.
2. As the original Linux user, open **Zeus Control → Updates → Check GitHub**. Select **Install 1.4.1** and confirm. Allow the dashboard to restart. Do this separately for each operator. No package reinstall is needed for this per-account upgrade.
3. Refresh the dashboard and verify the node ID, settings, history and backup status before re-enabling schedules. If the check fails, keep automation off and inspect the error. Never erase pending work to get past a check.
4. The running setup session still serves its original code. Exit that process or wait for its 30-minute session to end. Open **Zeus Control** from the desktop again. Over SSH run `~/.local/share/zeus-control/zeus-setup --no-browser` with the same tunnel. Use this path if a custom desktop entry overrides the shortcut. Keep session links private.

The signed release changes the dashboard and setup wizard together for this login. The system command at `/usr/bin/zeus-setup`, system timers and packaged binaries stay at their installed version. Use the matching 1.4.0 system package for initial setup of additional accounts needing configurable ports, new system units or dependencies. Existing services keep their current node software. Source-only installations use the [source update](README.md#source-upgrade).

### When the dashboard cannot load the node

If the page opens, use **Open System**. Update status and recovery instructions remain available on a failed first node refresh. Native checks still require the correct node, backend and synchronization. If the service itself is unreachable, use the original operator account and check the dashboard independently.

```sh
systemctl --user status zeus-dashboard.service
journalctl --user -u zeus-dashboard.service -n 80 --no-pager
~/.local/share/zeus-control/zeus-setup --no-browser --port 8891
```

Use `/usr/bin/zeus-setup` if the per-user launcher has not been installed. Forward the Setup port over SSH if needed. Keep the existing dashboard port. For a host-managed deployment use its own service and update procedure. Keep logs private.

Check the node identity and the connection to the chain backend. Open **Updates** in Setup and review a newer verified version. If the installed version cannot recognize the operation, use a newer signed migration kit that explicitly supports your version. It runs the incoming review code outside the dashboard. Unverified payments or funding can still block installation. Keep the original data directory, journal and recovery material intact and seek an evidence-based repair. Never start a second copy of the node.

### Review an update with unresolved operations

1.4.0 lists pending operations, disconnected channels and running schedules. An offline peer alone does not block installation. **Pause active schedules** stops future runs and refreshes the review. This also cancels queued one-time rebalances and remaining manual fee changes. Cancel unsent splice groups separately. You can pause while reviewing a blocker. Submitted work still needs verification. Installation requires separate confirmation. Schedules stay off even if you cancel. Wait for active commands and cancel unsent groups from the dashboard. Unverified work and incompatible journal formats cannot be overridden.

For an expired self-payment with a matching outgoing HTLC or a confirmed splice awaiting lock-in, Zeus may offer **Install anyway**. Check the node ID and operations, acknowledge the risk and confirm the restart. The dashboard briefly stops monitoring. Payments can still settle or fail and channels can go on chain. Keep the node and chain backend online. The journal and existing transaction guards remain in place. Check **Problems** after the restart. Never retry a pending payment. A changed operation requires a fresh review. Manual rollback still requires all work to clear.

**Local force closes.** Setup can offer **Install anyway** for a submitted rebalance when CLN or LND verifies the expired self-payment and local commitment, and the chain backend sees that exact transaction spending the funding output in its mempool. After confirmation, CLN can also verify the previously recorded local commitment against its channel close record, funding input and block height. Review the transaction ID. An unconfirmed transaction can disappear. Setup repeats verification during installation. A changed transaction, unavailable evidence or an active submission blocks this exception. Updating preserves the pending operation and its existing transaction restrictions. It neither recovers funds nor restarts the node.

Managed nodes use the bundled chain client. For external nodes, the dashboard account needs a local `bitcoin-cli` in `/usr/local/bin` or `/usr/bin` with access to `gettxspendingprevout` on the same chain backend. Setup uses loopback and the client's default configuration unless you supply a private `~/.local/share/zeus-system/update-chain.conf` (mode 0600, absolute paths). Use a dedicated RPC account restricted to that read-only method. Never copy wallet keys. Without this access, wait for the pending operation to resolve. Older setup versions need the new signed migration utility to use this exception.


### Optional migration utility

The 1.4.0 migration utility supports 1.3.0, 1.2.0, 1.1.0, 1.0.0 and Beta 5 through 6.2. Beta 5 and 6 block pending jobs. Later versions support review for some pending operations. To use the new review directly, close setup, verify recovery material and download the four release files into a private directory on the dashboard machine. Get `migrate-1.4.0.sh`, `zeus-control-1.4.0.tar.gz` and their two matching `.sig` files. Use the existing dashboard account. Verify the utility with your previously trusted release key before running it.

```sh
key=/usr/lib/zeus-control/release.pem
if [ -e /etc/zeus-control/release.pem ]; then key=/etc/zeus-control/release.pem; fi
openssl pkeyutl -verify -pubin -inkey "$key" -rawin -in migrate-1.4.0.sh -sigfile migrate-1.4.0.sh.sig &&
sh ./migrate-1.4.0.sh
```

For SSH append `--no-browser --port 8891` to the final command and forward that loopback port to your PC. Keep the current dashboard port unchanged. The utility checks the signed archive before opening a temporary update-only wizard. Review the correct node and choose whether to install. Close the temporary setup when done. After 30 minutes reopen setup with a fresh private link. Never share that link. This does not upgrade the system package or node software.

### Verification and rollback

GitHub checks query the public EarthSkyman/zeus-control release list. Daily checks are opt-in. Applying an update requires confirmation. The updater accepts newer dashboard versions only and checks the journal, native evidence and schedules. It verifies a detached signature before unpacking, tests the release version, switches code and checks the local server. A failed startup triggers a code rollback. Keep the previous release and never downgrade a database manually. CLN, Knots, the system manager and native packages have separate lifecycles.

The package includes the maintainer's Ed25519 public key. Verify its DER SHA-256 fingerprint independently before trusting a package. Expected fingerprint `c7852ac08842c4b5ef802d623a4347f2463ca43969a68e61086b269b838d9033`. An administrator can override the bundled key with a root-owned /etc/zeus-control/release.pem, mode 0644. The updater first requests release assets. When missing, it checks downloads/beta-N for 0.N.0-beta releases or downloads/vVERSION otherwise. Both paths require a valid signature over the source archive. Use **Check GitHub**, then **Install** and confirm the restart.

For maintainers, sign the exact tested source, migration utility and all four system packages with `packaging/sign-release.sh` on a trusted signing machine. Verify all detached signatures before publishing. Rebuilding the archive after testing changes its bytes. GitHub's automatic archives are unsuitable for in-app updates.

## Operations

Use `systemctl --user status zeus-knots zeus-tunnel zeus-cln zeus-tor zeus-dashboard zeus-backup.timer` for the managed services. Inspect local logs with `journalctl --user -u zeus-cln`. Never post raw logs or wallet material. Before uninstalling, settle pending work and stop managed services in reverse dependency order. Keep the binaries and data until recovery and any migration are complete.

### Package builds

Use a clean Linux checkout with Git, make, the pinned fork's Go toolchain, Python 3, dpkg, curl and rpmbuild. Run `TARGET_ARCH=amd64 packaging/build-lnd.sh /path/bin/amd64`, then repeat with arm64 and its own empty directory. Run `MATRIX_BIN=/path/bin packaging/candidate.sh ../candidate` for one source archive, a migration utility, four unsigned packages and SHA256SUMS. For one target use TARGET_ARCH and optionally LND_BIN with the reviewed lnd, lncli and LICENSE. The installer selects pinned CLN and Knots downloads at setup. Ubuntu 26.04 uses its own CLN build. Other supported systems use the 24.04 build.

The RPM stages a checksum-pinned copy of libsodium ABI 23 and its license for the managed CLN service and version check only. The system library remains untouched. For offline packaging set SODIUM_CACHE to the directory containing the pinned Ubuntu packages renamed amd64.deb and arm64.deb. Review these pins for security updates on each release. Test each [platform and backend](tests/vm/README.md) before signing. Dashboard updates use a single signed archive across CPUs. They do not replace packages, native binaries or service units. Moving a wallet to a different machine requires a separate recovery plan. Never start a second copy of a live node.

## Multiple dashboards on one machine

Install the system package once. Use **one dedicated Linux login per node**. Each login owns one pinned node, password, recovery token, journal, backup plan and set of systemd user services. Use distinct backup folders. The package and bundled binaries are shared across accounts. Never run two copies of one Lightning identity.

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

## Remember this device

For a password login, **Remember this device for 30 days** is off by default. It applies to this browser profile and dashboard address, including the port. It survives ordinary browser and dashboard restarts. Private windows may clear it sooner. The 30 days start at sign-in and do not renew with use. The oldest remembered login expires when you add a seventeenth.

Only select it on a trusted device with a private browser profile. Zeus saves a random access token in browser local storage. Anyone who can use the profile or copy that token can operate the dashboard. Use loopback or a trusted encrypted connection. The server stores a keyed digest and expiry. Neither the password nor the recovery token is saved by this option.

In Simple, expand **Settings** first. In **Node Settings → Dashboard access**, choose **Sign out** to forget the current session. If a device is lost, sign in with your password elsewhere and choose **Sign out all devices**. Changing the password also invalidates all password sessions. The independent recovery token remains valid. Clearing site data removes the local copy only. Signing out leaves node services and scheduled work running.

### Advertised market conditions

In Advanced → Statistics, variable fees use ppm and base fees use msat. In covers active public policies into your peers. Out covers their policies toward other nodes. Both exclude your own directions. Effective fees combine both charges for each eligible policy before taking the median. Advertised limits do not guarantee liquidity. Your percentile compares your price with offers into the same peer, counting half of ties. The summary uses the median of channel percentiles.

Expand Effective market fees to save up to 20 additional payment sizes per node in whole sats. The 10k, 100k and 1M benchmarks stay fixed. Saving changes only dashboard statistics. The live comparison updates immediately. Hourly snapshots retain each amount separately for 180 days. Removing a custom size stops future sampling for that size. Fee history shows hourly observations for up to seven days and the last observation per UTC day for longer periods. A dash means unavailable or unrecorded.

### Auto Fees and competition history

In Advanced → Automations → Auto Fees, edit the target percentile (0–100, default 50), variable limits (default 10–100 ppm) and base limits (default 200–500 msat). Preview fees recalculates the proposals. Discard edits reloads the saved policy. Save changes commits the settings for this node. When automation is on, saving changes requires confirmation. The saved policy continues to apply during previews.

**Limit adjustment speed** defaults off for new profiles. Existing policies retain gradual adjustment. Turn it off to fit both fees directly within your saved limits. Saving this switch while automation is active schedules an immediate review. With automation off, save and select **Force fees now** to apply once. When limiting speed, set the percentage and minimum movement allowances in msat and ppm. The larger value applies to each fee. New allowances take effect at the next window.

Review interval and adjustment window each accept positive whole hours and default to 24. A review can change both fees. With **Limit adjustment speed** enabled, reviews share the remaining movement allowance until the window expires, measured from the first adjustment per channel. Changing the window recalculates expiry from that adjustment. Unused allowances do not accumulate.

Base and proportional fees each use Lightning’s unsigned 32-bit range of 0 through 4,294,967,295. The percentage used for adjustment speed can exceed 100. A zero minimum allowance lets the percentage determine the whole allowance, which can leave a zero component at zero.

P0 uses both minimums. To target zero fees, set both minimums to zero. A zero policy stays protected until changed manually. P100 targets one ppm above the highest competing effective rate at each qualifying size. Adjustment windows, rounding, saved limits and fitting one policy across sizes can restrict the result. Fees outside the configured ranges may move directly to a boundary.

**Exclude peer** preserves all current and future channels to the same node. **Exclude channel** applies only to that channel ID. Exclusions save immediately and leave rates unchanged. Channels already at zero base and zero ppm stay untouched. Switch Simple Fees on and confirm once for automatic changes, including newly eligible channels. The dashboard service must keep running. Pause before editing managed rates manually.

Statistics → Market liquidity and competition shows incoming effective fee quartiles by advertised capacity and by estimated probability of carrying the selected size. Fee history → Effective ppm includes both sets alongside the unweighted series. For payment A and channel capacity C, an eligible direction gets probability weight 1 − A/C under a uniform directional balance assumption. Estimated liquidity sums (C² − A²)/(2C) over those directions, the expected balance on directions able to carry A. Advertised capacity may count both directions of links between peers. These are modeled competing offers, not observed balances or unique network capital. Percentile ties count half. Summary ranks use the median across comparable local channels. Earlier observations without weighted fields show a dash.


Statistics groups Effective market fees and Market liquidity and competition under Derived from advertised market conditions. Network-wide benchmark covers the full active public graph visible to this node, independently of your peers. Expand Network-wide pricing to choose a payment size and see history. The median uses all eligible policies. Weighted quartiles use the same capacity and availability model as Simple Fees. Each direction counts separately. Network history starts at the next hourly observation and uses the same 180-day retention as peer history.

## Data in Zeus Advanced

Open **Data** to browse the last 24 hours, 7, 30, 90 or 180 days. Timestamps use the browser’s local time. Counts and fees cover the selected period across all pages. Refresh to include new records.

- **Routed transactions** lists settled forwarding parts and earned fees. Show hops follows the incoming peer → your node → outgoing peer. It cannot reveal the sender, recipient or other hops.
- **Successful rebalance history** lists individual successful manual, Simple and Advanced payments, including successes within partial runs. Show route follows logged channels. An approximate timestamp uses the run start when the attempt time is unavailable.
- **Failures** keeps failed forwards and failed rebalance attempts separate from settled amounts.
- **Snapshots** includes peer and channel pricing, the weighted network benchmark, Advanced liquidity samples and forecasts, and historical network maps. Advanced samples require prior evaluations.

History depends on retained node and local records. The seven-day Simple execution logs remain available under Auto Rebalance. Data does not start automation.

### Data charts and sorting

Select a period above the table or enter 1–180 days below it. Choose an interval from 1 hour to 1 week and a metric. The network benchmark chart uses one payment size at a time. Hover, tap or focus the chart and use the arrow keys to inspect intervals. Click a data heading twice to reverse sorting across the full period. Map and channel detail buttons stay with their records.

The browser remembers the period and interval for each node and the metric for each history type. Select a bar in **Routed transactions** or **Successful rebalance history** to see its matching transactions and fees. With the chart focused, use the arrow keys and press Enter to open the list.

Hours begin on the local clock hour. Longer hourly intervals start at multiples of the selected interval from midnight. Weeks begin on Monday. These views keep the selected elapsed period, so the first and last columns can be partial. **1 day** uses local calendar dates from midnight to midnight, including today through the last refresh. Each view uses the same period for the chart, table and totals.

Events are counted or summed in each interval. Effective ppm uses total fees and total volume. Empty intervals mean no matching records and have no effective rate. Snapshot charts use the latest observation per interval and leave gaps when data is missing. The map chart counts saved snapshots.

### Data exclusions

In Zeus Advanced, open **Data → Routed transactions**, scroll below the chart and search by alias or public key. Tick the peer and select **Save exclusions**. Use **Selected only** to review selections. Untick a peer and save to restore its records. The same list applies to successful rebalances and failures on this local node across devices.

Forwards show adjacent peers only. Rebalances can also match recorded intermediate hops. Closed channels can be recognized when saved maps identify them. A transaction that cannot be linked to an excluded peer stays visible. Data exclusions leave original records, snapshots, Statistics, accounting and automation unchanged.

## Plugin worker prerequisites

The system package includes the probe and depends on libseccomp2 (Fedora libseccomp). Existing installations get plugin_runner.py in the regular dashboard update alongside plugins.py. No extra service, socket, system account, or node restart is needed. The updater does not change APT dependencies.

On Linux x86-64 or ARM64, open System → Plugins to check isolation. If the seccomp library is missing, install that distribution package and refresh the plugin list. If the check still fails, keep executable support disabled and inspect host policy. Do not relax systemd or kernel restrictions. Declarative panels remain available. No executable plugin can run in this version.
