# Zeus Control — 1.4.1 (CLN + LND)

[![Zeus verification](https://github.com/EarthSkyman/zeus-control/actions/workflows/verify.yml/badge.svg?branch=main)](https://github.com/EarthSkyman/zeus-control/actions/workflows/verify.yml)

[Trust and verification](TRUST.md) · [Test results](docs/validation/README.md) · [Changelog](CHANGELOG.md)

[Latest published version](https://github.com/EarthSkyman/zeus-control/releases/latest) · [Linux installers](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.4.0) · [Installation and verification](SETUP.md#start)

Version 1.4.1 fixes large combined history imports. If you imported with 1.4.0, preview the same period and sources again. Review new evidence before importing. Zeus preserves existing records and skips previously imported evidence. The 1.4.0 system installers remain current.

Version 1.4.0 adds Advanced Fees with per-channel pricing graphs and minute-level reviews, peer exclusions in Simple Rebalance, and storage controls for local observations. Existing fee schedules retain their settings. Advanced Fees starts off.

**Full Auto is optional and CLN-only.** Open **System → Updates → Install CLBOSS** for requirements and the terminal command to install the [CLBOSS XBT2 build](OPERATIONS.md#full-auto). It can spend funds independently of the dashboard. Automatic channel opening starts off. Review the permissions and recovery guidance before enabling it.

**Zeus Control supports both XBT Core Lightning (CLN) and XBT Lightning Fork (LND).** One dashboard for Debian 13, Ubuntu 24.04 and 26.04 LTS, and Fedora 44 on x86-64 and ARM64. Bind each installation to one XBT mainnet node running Core Lightning `v26.06.10-blake2b.4` or Lightning Fork `v0.21.8-beta-blake2b.24.9`. Keep your current installation until you choose to update. [Beta 5](https://github.com/EarthSkyman/zeus-control/releases/tag/v0.5.0-beta) remains available.

Lightning Fork supports atomic batch openings and individual splices when enabled. Multi-channel splices and managed daemon configuration remain CLN-specific. LND forwarding failures are only recorded while the event listener is connected. Treat cost totals as partial when wallet evidence is incomplete. Read [setup and limitations](SETUP.md) before testing.

Manage channels individually or in batches, change routing fees, rebalance, splice and request cooperative closes. Treasury shows wallet outputs, liquidity and earnings, and creates Lightning invoices with local QR codes. The dashboard supports mobile layouts, dark mode and sat/XBT display units.

**Zeus Control controls real funds.** Review [security and recovery](SECURITY.md) before installation. Safe Mode starts enabled. It still permits reviewed transactions. Run one manager per node. Pause competing writers and resolve pending commands first.

[Screenshots](#network-map-preview) · [Features](#dashboard-features) · [Linux setup and recovery](SETUP.md) · [Source upgrade](#source-upgrade) · [Operator guide](OPERATIONS.md) · [API and MCP](API.md) · [Report a bug](https://github.com/EarthSkyman/zeus-control/issues)

## Dashboard previews (CLN + LND)

### Network Map preview

All 11 screens show **Zeus Advanced** in **dark mode** with Guide enabled and simulated CLN data. Select an image to enlarge it. [Browse features](#dashboard-features) · [Watch the walkthrough](https://www.youtube.com/watch?v=gqhg84qDA0A)

[![Network Map in 3D with the local node highlighted and its channel neighbours listed](docs/advanced-network-map.png)](docs/advanced-network-map.png)

| Auto Rebalance | Auto Fees |
| --- | --- |
| [![Rebalance success rate, channel balance and schedule](docs/advanced-auto-rebalance.png)](docs/advanced-auto-rebalance.png) | [![Proposed base and ppm changes with the saved pricing policy](docs/advanced-auto-fees.png)](docs/advanced-auto-fees.png) |
| **Our channels** | **Available nodes** |
| [![Local and remote balances, uptime and earnings by channel](docs/advanced-our-channels.png)](docs/advanced-our-channels.png) | [![Peers ranked by capacity with connection and opening controls](docs/advanced-available-nodes.png)](docs/advanced-available-nodes.png) |
| **Treasury** | **Data** |
| [![Wallet outputs, directional liquidity, invoices and offers](docs/advanced-treasury.png)](docs/advanced-treasury.png) | [![Settled forwards with incoming and outgoing peers, amounts and fees](docs/advanced-data.png)](docs/advanced-data.png) |
| **Statistics** | **Problems** |
| [![Forwarding revenue, rebalance success and liquidity costs](docs/advanced-statistics.png)](docs/advanced-statistics.png) | [![Recovery instructions for a disconnected peer and a pending channel](docs/advanced-problems.png)](docs/advanced-problems.png) |
| **Node Settings** | **System** |
| [![Searchable CLN settings grouped by function](docs/advanced-node-settings.png)](docs/advanced-node-settings.png) | [![Software updates and navigation to plugins, backups, recovery and integrations](docs/advanced-system.png)](docs/advanced-system.png) |

## Dashboard features

Switch to **Zeus Advanced** from the top of the sidebar. Use **Guide** to show contextual help, then hover over or focus a **?**. Choose light or dark mode and display amounts in sat or XBT.

### Wallet and channels

- **Treasury** tracks equity, wallet confirmations, pending funds, inbound and outbound liquidity, routing revenue, costs and returns. Copy the on-chain address or create BOLT11 invoices with local QR codes. With CLN offers enabled, create a reusable BOLT12 offer for a specified or payer-chosen amount and track receipts.
- **Our channels** shows uptime, balances, HTLCs, funding details, forwarding activity and realized fees. Edit base and proportional fees, rebalance selected channels, splice or request a cooperative close. CLN batch splicing is **Beta**. Mitigation is on by default. LND supports individual splices when enabled.
- **Available nodes** compares capacity, connectivity, estimated uptime, centrality and advertised fees. Connect to peers and review individual or batch openings. Zeus remembers minimum amounts from explicit rejections for seven days and lets you override them.
- **Network Map** explores live and historical topology in 2D or 3D. Search peers, switch layouts, inspect neighbours and double-click eligible nodes to build a channel-opening batch. Replay routed payments and successful rebalances by date, adjust playback speed or enable live traffic. Replay and stationary highlights use the selected 2D or 3D view. **Playback** sets seconds per transaction or a fixed speed in screen pixels per second for both replay and live traffic. Use **Show** or **Show all** for stationary paths in each Replay column. **Show on map** moves a logged route onto the interactive graph. **Clear route** returns to Live. Paths missing from the selected observation are skipped. Forwards show only adjacent hops.

### Automation and analysis

- **Auto Rebalance** estimates circular routes, targets a balance range and limits fees. Run once or schedule fixed or sequential runs. Follow progress, inspect successful and failed attempts and compare results across periods.
- **Auto Fees** compares competing policies into each peer, excluding your own directions. Preview changes, choose a percentile, set base and ppm limits, adjust movement speed or compensation, and exclude peers or channels. Run a batch immediately or schedule reviews.
- **Custom Rebalance and Custom Fees (Beta)** let you inspect and copy formulas, build strategies with named variables, preview results, replay history and manage recurring runs. Schedules start off. The server handles automation and queued fee batches while the dashboard service runs, even with the browser closed.
- **Statistics** compares realized forwarding rates and rebalance costs with peer prices, network-wide benchmarks and historical fees at different payment sizes.
- **Data** covers up to 180 days of retained forwards, successful rebalances, failures and snapshots. Chart activity, inspect recorded routes and save per-node peer exclusions to filter self-traffic. LND failure coverage depends on the event listener.

### Operations and integrations

- **Problems** identifies affected channels and pending operations, explains what to check next and lets you recheck the node. Review operation receipts before retrying uncertain work.
- **Node Settings** compares current, default and saved values. Review live edits, startup changes, bundled CLN plugins and restart warnings. Available controls depend on the daemon and installation.
- **System** covers signed updates, backup verification and recovery. Install optional signed dashboard panels through **Plugins (Beta)**. Executable plugins remain disabled.
- **API & MCP (Beta)** supports read-only and full-control keys for external clients. Review [operations and confirmation requirements](API.md) before granting write access.

See the [operator guide](OPERATIONS.md) for calculation details, daemon differences and troubleshooting, and [setup and recovery](SETUP.md) for installation, upgrades and rollback.

## Already running 1.4.0, 1.3.0, 1.2.0, 1.1.0, 1.0.0 or Beta 5 through 6.2?

These versions can upgrade directly to 1.4.1. If your installed updater blocks a pending operation, use the [optional signed migration utility](SETUP.md#optional-migration-utility) to review it. Only verified cases support a warning override.

Updates are optional. If you installed through the system package, verify your backups, pause fee and rebalance schedules, cancel unsent groups and let pending work finish. Open **Zeus Control → Updates → Check GitHub**, choose **Install 1.4.1** and confirm. Reload the dashboard and check the node identity before resuming automation. The same signed download includes the updated setup wizard for that account. [Desktop, SSH and rollback instructions](SETUP.md#updates-and-trust). Source installs use [source upgrade](#source-upgrade).

## Native installer (CLN + LND)

Choose the [verified package for your system and CPU](SETUP.md#start). Open **Zeus Control** as your regular user. Select the existing node or the setup option for your daemon. Use **Backups** to verify a recovery kit and **Updates** to upgrade an installed Beta 2, 3 or 4 dashboard. See [the complete guide](SETUP.md) for staging, key custody and service requirements.

Installation and recovery tests used isolated systems and disposable nodes. Verify your own backups before committing funds.

[Remote Access](SETUP.md#remote-access) provides SSH forwarding commands and opt-in Tailscale dashboard access for selected devices on CLN and LND.

The CLN wizard can reuse synchronized local Knots or reach a remote instance through a verified SSH host. It can select mounted backup drives, configure startup before login, set a dashboard password and install signed dashboard updates from GitHub. The 1.4.0 installers include an offline copy. On first installation Setup checks GitHub for newer signed stable 1.4.x application patches by default. Existing operators use Updates. The native package provides the initial launcher, dependencies, service definitions and bundled binaries. Changes to these system components require a separate package upgrade.

## Dashboard-only installation (CLN + LND)

- A synchronized node with its XBT backend and access to the block at height 961640 and the current block.
- Linux with Python 3.10+ including SQLite. Use an unprivileged account that already has access to the CLN Unix RPC socket or the local LND directory and REST API. Keep the installation on a private local filesystem.
- A modern browser. All runtime assets ship locally. There are no pip, Node.js or container requirements.

The dashboard-only installer leaves CLN, its wallet, system services and networking in your hands. For Lightning Fork supply the absolute LND directory with `--socket`. The remaining socket instructions apply to CLN.

## Source upgrade

1. Disable both rebalance schedules and finish pending operations. Stop the dashboard and back up the private installation directory, daemon configuration, and node recovery material separately.
2. Download the **zeus-control-1.4.1.tar.gz** release asset and its **.sig** into an empty directory. Use an independently verified public key at the path below. [Check its fingerprint](SETUP.md#updates-and-trust) before running the installer.
3. As the original operator, run

```sh
openssl pkeyutl -verify -pubin -inkey release.pem -rawin -in zeus-control-1.4.1.tar.gz -sigfile zeus-control-1.4.1.tar.gz.sig &&
tar -xzf zeus-control-1.4.1.tar.gz &&
cd zeus-control-1.4.1 &&
./install.sh update
```

Restart the dashboard with the installed launcher and reload your browser. The update preserves node binding, token, settings mode and journal. It leaves CLN or LND running. If you need to revert, turn off both schedulers, cancel queued work, resolve pending operations and stop Zeus Control. Run `./install.sh rollback` from the 1.4.1 directory. This switches code only. Never replace the journal with an older copy to bypass a pending operation.

## Dashboard-only quick start

For a new installation, verify the downloaded release against a trusted checksum, extract it, and enter the directory. For a standard socket at `~/.lightning/bitcoin/lightning-rpc`, run

```sh
./install.sh
```

For a custom socket, use `./install.sh --socket /absolute/path/to/lightning-rpc` instead. For multiple nodes, add `--node PUBLIC_KEY` to check the intended node before installation. The same flags with `./install.sh check` perform a read-only preflight. Compare the printed public key with `lightning-cli getinfo`.

Installation pins the node public key, socket path, RPC owner and a CLN-owned receiving address. The default reuses the first eligible bech32 address, which can link deposits. If none exists, installation requests and verifies a new bech32 receiving address. The check command never generates one. Verify the address before sending funds.

Start Zeus Control in the foreground

```sh
~/.local/share/zeus-control/zeus-control
```

Open **http://127.0.0.1:8790/**. Read the token from `~/.local/share/zeus-control/token` in a private terminal and enter it in the sign-in dialog. For another port run `~/.local/share/zeus-control/zeus-control serve --port 8890`. Remote operators can forward the same loopback port over an authenticated SSH tunnel. Keep the dashboard off public networks.

Check the node identity, synchronization, wallet and channels before making changes. Native capabilities determine which actions are available. See [operation details](OPERATIONS.md) for fee limits, routing, partial results and reconciliation.

**Configuration access** — a fresh install may create an address and add an include to a writable CLN configuration. Use `./install.sh check` for preflight only. The `--read-only` flag limits configuration editing. Authenticated operators can still spend funds.

## Automatic settings management (CLN only)

Run `./install.sh` as the local user who runs CLN. Zeus locates the active configuration via CLN and adds a single include to the explicit configuration or the network-specific config. It backs up an existing target to the private installation directory as `config.before-zeus`. The initial include leaves native plugin defaults unchanged. No plugin is enabled by installation. Use `--read-only` for read-only settings or `--manage-options` to require integration.

Zeus leaves externally supplied options and plugin profiles under their current owner's control. Shared services, symlinked configuration files and inaccessible or unverified locations can require a dedicated adapter. The dashboard reports read-only settings when automatic integration is unavailable. Restart control is optional. Pass `--service lightningd.service` only for an existing system unit you can restart. Zeus checks its process ID and never installs privilege rules.

Under **Node Settings → Bundled plugins**, turn Safe Mode off to edit a profile. Review the full profile before saving. For percentage funding, select **Automatic channel funding**, enable dual funding and choose **match**. Set the percentage, reserve, contribution limits and probability. Set **Only fund lease requests** to false for ordinary opens. Automatic contributions spend wallet funds without a separate approval for each channel. With dual funding enabled, CLN negotiates each opening with its peer. Reviewed amounts specify your contribution.

Startup settings apply on the next CLN start. Re-enabling Safe Mode does not revert them. Back up the private include and protect it like the CLN configuration. Optional plugin secrets are stored there. A failed CLN startup can require restoring files on the host. Uninstall retains the include so CLN can still start. Remove its include line before deleting the private directory.

## Maintenance

Wait for operations to finish, stop the dashboard with Ctrl+C, and back up the private installation directory. Run these commands from a verified source release as the original operator.

| Command | Effect |
| --- | --- |
| `./install.sh update` | Check the pinned node and activate the local release. |
| `./install.sh rollback` | Switch to the previous installed code. Check journal compatibility first. |
| `./install.sh rotate-token` | Replace the recovery token. A configured dashboard password remains valid. |
| `./install.sh uninstall` | Remove the launcher and installed code. Keep configuration, token, include and journal. |

Start the launcher again after maintenance. Reinstall with `./install.sh` to reuse retained state. Rollback never reverses transactions. If retiring the installation, remove the CLN include reference before removing the file. Preserve the journal.

## Development

For CLN and LND test instructions see [the isolated test guide](tests/vm/README.md).

Run `python3 -B -m unittest discover -s tests` as a non-root user. The offline suite uses synthetic data and a temporary Unix socket. For browser tests, install Playwright and Chromium in a separate test environment and run each `tests/*browser.py` with Python.

For XBT regtest, use a disposable Linux host with systemd, the supported XBT CLN build, and Knots. Place the checkout and binaries where a temporary system user can read them. Run `tests/lab.sh` through an account allowed to create transient system units. The lab uses a private network, temporary data and regtest funds. Run each additional scenario separately with one argument.

| Argument | Scope |
| --- | --- |
| None | Channel opening, fee changes, rebalancing and cooperative close |
| `fresh` | Bundled plugins and automatic funding |
| `batch` | Multi-channel splice-in and splice-out |
| `adaptive` | Simulated refusal followed by a smaller splice |
| `pipeline` | Three groups with confirmed change verified by a test adapter |

The lab exercises the manager directly. The production installer retains its XBT mainnet checks.

MIT licensed. The bundled qrcode-generator 1.4.4 by Kazuhiko Arase retains its MIT notice in static/app.js.

## Dashboard reference

### Network Map

Select **Zeus Control → Zeus Advanced**, then **Lightning → Network Map**. Live uses the last available observation. Historic shows saved observations for up to 180 days. Choose a layout, switch centering on or off, or select a node to inspect its channels. Execution logs can trace known hops. Missing channel mappings leave gaps. Disconnection reflects this node’s view of its peers.

### Rebalancing

**Automation settings** use the same defaults as before. You can raise payment amounts above 1 million sat and set fee policies above 5,000 ppm. A larger maximum only allows a larger payment when channel liquidity, route limits and your fee budgets permit it. Review a simulation or fee preview before enabling a wider range.

**Advanced rebalance** under Automations → Auto Rebalance starts Off. Simulation runs periodic forecasts without spending. Automatic requires explicit confirmation, checks immediately on the next timer tick and can make one circular payment per interval for the highest projected net gain. Only one of Simple and Advanced can spend automatically. Switching Off stops new attempts while submitted payments continue to reconcile. Check Automatic payments for outcomes. Simulate now never pays. The Scenario lab uses fictional traffic. Observations are local for up to 180 days. Sparse traffic makes forecasts uncertain. The rolling daily and weekly budgets subtract all recorded Zeus rebalance fees. Per-payment and ppm limits also apply. The model requires positive projected net earnings even at 0% minimum return.

With **Safe Mode off**, Simple and Advanced schedules can run during channel activation once Zeus verifies all pending openings against confirmed funding. They exclude peers awaiting lock-in or a splice, and skip offline, unconfirmed, protected or otherwise unusable channels. Zeus rechecks funding and the route before sending. Safe Mode on, uncertain funding, unresolved payments, queued splice groups and active reviews still block new runs during activation. An overdue schedule can resume on the next timer check without a dashboard refresh.

In Advanced, open **Automations → Auto Rebalance → Simple rebalance**. The switch defaults to Off, including after upgrading from estimate-only settings. Confirming On saves the displayed parameters and authorizes recurring circular payments for all eligible channels while the server is running, even after closing the dashboard. The first run is due after the selected interval (whole minutes, default 15). Sequential (default) waits the full interval after completion or payment reconciliation. Fixed keeps the original schedule and skips missed slots. Next scheduled execution shows the saved schedule in browser local time. Saving active changes requires renewed confirmation and restarts the interval. Limits are per run. Auto fee recalculates the total each time. There is no daily budget. The worker checks about every 30 seconds, skips overlapping jobs and never backfills missed runs. Off prevents new attempts. A submitted payment can still settle. Check Recent operations for results. Manual preferences stay separate. Three expandable logs show scheduled payment attempts, newest first, 30 per page. Settled and failed attempts remain available for seven days. Unresolved payments stay visible until reconciled. Aggregate statistics cover the last seven days, last 24 hours or a browser-local calendar day within seven-day retention. The oldest day can be partial. The channel balance bar always stays live. Each retry or split part counts separately. Success rate is settled divided by settled plus failed. Real average ppm is total fees divided by delivered volume times one million, using settled payments only. The live balance bar uses saved inclusive thresholds and counts non-closed channels with known balances, including offline channels. Average payment uses settled parts. Unique channels include both local endpoints of settled routes. Channels restored to band counts unique local endpoints moved from outside to inside the inclusive run thresholds by a settled payment, using the pre-send balance and including outgoing fees. Older payments without this information are marked untracked. Planned liquidity moved divides delivered volume by total planned volume across finished scheduled runs started in the selected period, including partial runs. New and restored profiles use automatic balance targets, automatic fees with a 25% margin and automatic execution timing. Saved profiles retain their settings. The clock for route history is independent of these logs.

Click **Zeus Control** to switch to **Zeus Advanced**. Click **Zeus Advanced** to return. The browser remembers the layout. Advanced groups Our channels and Available nodes under Lightning in the left sidebar. On smaller screens, open the menu at the top left. Switching layouts preserves selections and Safe Mode and starts no automation.

Rebalances default to a cumulative 5 sat fee limit per outgoing channel across all pairs and rounds, plus 150 ppm per part including base fees. Disable either independently in **Advanced routing**. Auto fee adjusts only the total. Payment verification defaults to 30 seconds. Zeus waits on the same payment hash and continues only after CLN confirms settlement or failure against the invoice. An unresolved payment suspends execution.

**Advanced routing** saves only routing preferences in this browser for all rebalance dialogs. Restore defaults clears those preferences. Approval, total fee limits, channel selections and target settings are separate. Manual time defaults to 600 seconds. Auto time is off by default and uses three seconds per proposed pair per round, bounded to 600–900 seconds. Review shows the final limit.

**Most likely to succeed** ranks paths by hop count and recent outcomes, then fees. This heuristic can cost more than **Cheapest**. Both obey the approved fee limit. **Exclude failed channel directions** defaults on. Zeus tries other paths first. If necessary, it allows up to 25% (adjustable from 1 to 99%) of the failed amount at that hop, including downstream fees. A new failure lowers the limit again. A retry below the minimum part is skipped. Turning exclusion off keeps exact failed-path protection and disabled-direction exclusions. Route history defaults to 30 minutes. Setting it to zero ignores prior batches.

**Auto target balance** is off by default for Rebalance all and Rebalance selected. It works independently of Auto fee limit. Zeus divides eligible local funds by eligible capacity, rounds to the nearest whole percent (ties up) and clamps the result strictly inside the thresholds. For each channel it budgets 95% of the smaller of the distance to target and the available sending or receiving liquidity. Sending fees count toward the budget. The review fixes the target and allowances. Changed terms require a new review. Unchecking restores the manual value. No transfers start until you choose Execute.

### Peer splices during opening

With Safe Mode off, unrelated operations may proceed after Zeus verifies the opening transaction even when a funded channel is awaiting a peer splice. CLN must report a transition from normal initiated by the peer and exactly one pending splice with zero local contribution. The affected channel stays unavailable and the opening stays pending until activation completes. Missing or conflicting evidence blocks independent actions again. Safe Mode on keeps the management lock.

### Automations → Statistics

The 24-hour, 7-, 30-, 90- and 180-day windows use retained CLN forwards and Zeus payment attempts. The source selector filters rebalances only. Advanced includes approved economic recommendations. Statistics includes older settled attempts using the run start or creation time if no individual timestamp exists. The remaining Advanced forecasts and spending rules are unchanged and can use fewer records. Simple logs are a second view of scheduled jobs and are never added to the journal totals.

Revenue belongs to the outgoing short channel ID. The final hop identifies the replenished channel. Historical IDs remain separate. Only settled amounts and actual routing fees enter weighted rates. Median and nearest-rank P90 use individual payment parts. Confirmed failures count toward the success denominator, including retries. Net ppm compares unit rates on different volumes. It does not measure realized profit. A dash indicates missing evidence. The page uses existing local storage and requires no additional service.

### Peer pricing and fee history

The Statistics cards show aggregate figures until expanded. Live peer pricing uses active public CLN policies into and out of local channel peers, excluding both directions of all our channels. Incoming quartiles interpolate sorted rates. The capacity-weighted median uses the first rate reaching half the announced capacity. Our percentile counts lower competing rates plus half of equal rates. Portfolio summaries pool each eligible direction once within each direction set and report the median local policy and percentile. Effective rates use the median base-inclusive fee for 10k, 100k and 1M sat, restricted to published HTLC and channel capacity limits. These are advertised prices without assurance of liquidity.

The server timer captures one observation per UTC hour per node and channel, even with both rebalance modes off. Indexed local history expires after 180 days. The selected period shows hourly observations for up to seven days, then the last available sample of each UTC day. Missing hours remain gaps. No prior market prices are inferred. This collection never sets fees or sends payments.

## CLN mitigation

In the full dashboard, choose **Our channels → Review batch → Splice in** or **Splice out**. CLN mitigation starts checked for each new multi-channel review. Every transaction must keep at least five channels by default (adjustable from 2 to 12), including after eligibility changes or retries. Review shows the estimated average mining fee per channel. Actual fees can vary.

Discovery puts proven peers first and untested peers in separate groups. Maximum compatibility uses only peers with a verified multi-channel success. A verified batch input refusal excludes that peer until a later verified batch success in the same node’s journal. Zeus cannot detect peer upgrades reliably. To retest after an upgrade, uncheck mitigation for that review. Normal cooldowns still apply. Unchecking restores the original behavior, which can include a single-channel review.

Use **Connect offline peers** to try selected disconnected peers before review. Connection attempts never initiate a splice. Review and execution check live channel eligibility. Enable partial splicing to skip ineligible channels or approve multiple groups. Within each peer category, recent attributed aborts lower priority. Over seven days, timeouts reduce the affected group size toward half of the failed batch size, subject to the selected minimum. A timed-out group can have at most one smaller retry after verified, attributed failure. Remaining channels are skipped. No extra transactions are added.

## Batch splice-in during opening lock-in

With Safe Mode off, a confirmed opening awaiting only peer lock-in permits a batch splice-in using confirmed, unreserved wallet funds. Select at least two eligible channels in Our channels, then choose Review batch → Splice in. Partial splicing defaults on during lock-in. Review the excluded channels before approving.

Zeus checks funding again at submission. Peers in the pending opening and channels that fail normal eligibility checks are excluded. Unverified funding and pending peer splices still block the batch. Individual splices, individual fallback and splice-outs must wait.

## Optional splice verification

The server processes approved groups while it runs, even with the browser closed. Each group can create a separate transaction. Unsent groups expire after 24 hours or a host reboot. Cancel them in the dashboard before maintenance.

By default, the next group waits for full confirmation and channel lock-in. To verify confirmed change earlier or recover verified aborts, start the launcher with a trusted absolute path to the local Knots CLI. This requires local read access to the matching backend. The CLI must already work for the operator on loopback.

```sh
ZEUS_BITCOIN_CLI=/usr/local/bin/bitcoin-cli ~/.local/share/zeus-control/zeus-control
```

Abort verification also needs readable systemd journal entries for the current CLN process with standard timestamped INFO output, CLN readiness checks and unspent inputs at the matching tip. Missing evidence leaves the operation pending. Investigate before retrying. Do not grant broad privileges or delete the journal to work around missing evidence.

## Splice cooldowns

Our channels shows the reason and local expiration for each recorded hold. Zeus applies a 24-hour hold after a verified refusal and seven days after an input type refusal. Two verified aborted batches involving the same peer within 24 hours also trigger a hold until the older abort leaves that window. A verified batch refusal with no identified peer pauses all its participants for 24 hours. These are local precautions. Remote counters are unknown.

Holds apply to both directions and all channels with that peer. Partial review skips held peers. The individual Splice dialog offers a one-review override, unchecked by default. It leaves all funding and channel checks in place.

### Treasury accounting

Zeus reads retained history automatically. New managed CLN nodes use the bundled SQL and Bookkeeper plugins. Existing nodes keep their settings. No external SQL server or backup replication is required. If either plugin is unavailable, Zeus skips the income call and shows available records. Missing paid invoices can also prevent fee reconciliation. Known amounts are subtotals. A dash means unavailable. LND reports retained routing revenue and known costs, with original funding limited to current, locally initiated channels with unchanged funding points.

Funded capital sums local contributions at original openings, including channels later closed. Deployed principal adds local splice changes and removes principal at closure. Average deployed weights each balance by elapsed time from the first recorded local deployment. Neither measure uses the wallet balance. Each return divides net earnings by its stated capital basis, without annualization. Missing fee evidence suppresses totals and both returns. Incomplete funding history suppresses unsupported capital estimates and returns.

**Accounting period.** In Treasury → Lightning earnings select a UTC start date for this session. Clear it for retained history. Fees and routing revenue use the selected period. The funded-at-opening denominator remains cumulative, while average deployment carries forward earlier principal and weights it over the period of exposure. A missing self-invoice can be reconciled using a matching Bookkeeper payment ID and exact rebalance fee or matching debit, credit and invoice fee. When records remain incomplete, the chart labels known costs and estimated net separately. Estimates omit unknown costs and never populate returns.

**CLN accounting plugins.** Open the accounting warning for guidance. Check that CLN exposes both sql and bkpr-listincome. If you choose to enable them, back up your active config and remove the applicable disable-plugin entries for sql and bookkeeper. Check for service-level overrides and restart CLN during a maintenance window. Refresh Treasury. Zeus does not change those plugins automatically. SQL cannot recreate missing records.

**Node Settings.** With Safe Mode off, supported settings and reviewed restarts can proceed while payments or funding are pending. A restart can interrupt routing, apply pending configuration, time out payments or trigger an on-chain close. Wait for active commands to finish. Verify the node and type RESTART only if you accept those risks. Check identity and sync afterward. Payment, funding and channel safeguards still apply.

Zeus checks the managed user services zeus-cln.service and zeus-lnd.service. A managed LND installation supports alias, minimum incoming channel size and pending incoming channels per peer. Other options remain in lnd.conf. LND may need a wallet unlock after restart. External services require host configuration and appropriate permissions. Zeus does not grant system privileges.
