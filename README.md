# Zeus Control

A self-hosted dashboard for operators running **XBT Core Lightning `v26.06.10-blake2b.4`** on Linux. Version **0.1.0-beta** supports this build on XBT mainnet only.

Manage channels individually or in batches, change routing fees, rebalance, splice and request cooperative closes. Treasury shows wallet outputs, liquidity and earnings, and creates Lightning invoices with local QR codes. The dashboard supports mobile layouts, dark mode and sat/XBT display units.

**This beta controls real funds.** Review [security and recovery](SECURITY.md) before installation. Safe Mode starts enabled. It still permits reviewed transactions. Run one manager per node. Pause competing writers and resolve pending commands first.

[Download v0.1.0-beta and checksums](https://github.com/EarthSkyman/zeus-control/releases/tag/v0.1.0-beta) · [Report a bug](https://github.com/EarthSkyman/zeus-control/issues)

## Dashboard preview

Both screenshots use synthetic data.

![Channel balances and routing statistics](docs/channels.png)

![Treasury in dark mode](docs/treasury.png)

## Requirements

- A synchronized node with its XBT backend, access to the block at height 961640 and the current block, and at least one CLN bech32 receiving address.
- Linux with Python 3.10+ including SQLite. Use an unprivileged account that already has access to the native Unix RPC socket. Keep the installation on a private local filesystem.
- A modern browser. All runtime assets ship locally. There are no pip, Node.js or container requirements.

The installer leaves CLN, its wallet, system services and networking in your hands. Other CLN builds, other networks and LND are outside this beta.

## Quick start

Verify the downloaded release against a trusted checksum, extract it, and enter the directory. For a standard socket at `~/.lightning/bitcoin/lightning-rpc`, run

```sh
./install.sh
```

For a custom socket, use `./install.sh --socket /absolute/path/to/lightning-rpc` instead. For multiple nodes, add `--node PUBLIC_KEY` to check the intended node before installation. The same flags with `./install.sh check` perform a read-only preflight. Compare the printed public key with `lightning-cli getinfo`.

Installation pins the node public key, socket path, RPC owner and a CLN-owned receiving address. The default reuses the first eligible bech32 address, which can link deposits. To use a fresh one, generate it yourself with `lightning-cli newaddr` and supply `--address ADDRESS` at install time. Verify the address before sending funds.

Start Zeus Control in the foreground

```sh
~/.local/share/zeus-control/zeus-control
```

Open **http://127.0.0.1:8790/**. Read the token from `~/.local/share/zeus-control/token` in a private terminal and enter it in the sign-in dialog. For another port run `~/.local/share/zeus-control/zeus-control serve --port 8890`. Remote operators can forward the same loopback port over an authenticated SSH tunnel. Keep the dashboard off public networks.

Check the node identity, synchronization, wallet and channels before making changes. Native capabilities determine which actions are available. See [operation details](OPERATIONS.md) for fee limits, routing, partial results and reconciliation.

## Optional settings management

Settings are read-only by default. To enable writes, install with `--manage-options` only if CLN can read the operator's private files. Before changing settings, add an `include` line in CLN's configuration pointing to the absolute path of `~/.local/share/zeus-control/options.conf`. Resolve conflicting settings elsewhere. Verify the include at your next planned CLN restart. The installer cannot verify that CLN loaded the include. A saved value is the intended configuration, and the current value comes from CLN.

Live edits use transient CLN settings and write that include. Startup edits apply on a later restart. Reset removes the override. Other configuration files can still override defaults. Keep restart under manual control or opt in at installation with `--manage-options --service lightningd.service` using your actual system unit. The unit's MainPID must match the socket process and existing permissions must allow a noninteractive restart. No privilege rules are installed.

## Maintenance

Wait for operations to finish, stop the dashboard with Ctrl+C, and back up the private installation directory. Run these commands from a verified source release as the original operator.

| Command | Effect |
| --- | --- |
| `./install.sh update` | Check the pinned node and activate the local release. |
| `./install.sh rollback` | Switch to the previous installed code. Check journal compatibility first. |
| `./install.sh rotate-token` | Replace the browser credential. |
| `./install.sh uninstall` | Remove the launcher and installed code. Keep configuration, token, include and journal. |

Start the launcher again after maintenance. Reinstall with `./install.sh` to reuse retained state. Rollback never reverses transactions. If retiring the installation, remove the CLN include reference before removing the file. Preserve the journal.

## Development

Run `python3 -B -m unittest discover -s tests` as a non-root user. The offline suite uses synthetic data and a temporary Unix socket. Optional integration tests require a disposable Linux systemd host with matching XBT bitcoind, bitcoin-cli and lightningd on PATH. The source must be readable by a temporary user outside protected home directories. Run `tests/lab.sh` with systemd privileges. Repeat with `receive`, `splice` and `close` separately. Each run creates a private network namespace, a temporary regtest chain and four fresh nodes.

MIT licensed. The bundled qrcode-generator 1.4.4 by Kazuhiko Arase retains its MIT notice in static/app.js.
