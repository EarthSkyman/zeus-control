# Security and recovery (CLN + LND)

Zeus Control 1.4.1 supports XBT Core Lightning (CLN) and XBT Lightning Fork (LND). Each installation manages one node. See [setup and backend requirements](SETUP.md) for supported versions and differences.

This is single-operator software. It has not undergone an independent security audit. An authenticated operator can spend wallet funds on channels and fees. A process with native RPC access has broader powers than the dashboard exposes. Use a trusted host and a dedicated browser profile. Keep backups following your CLN distribution's recovery procedure.

- Install reviewed code only. A matching checksum detects corruption. Verify its source separately. Never pipe a remote download directly to a shell.
- Keep the socket and installation directory private. Never grant general access to the RPC socket. The server defaults to IPv4 loopback. The optional [Tailscale listener](SETUP.md#remote-access) binds only to the local Tailscale IPv4 address on `tailscale0`. It checks device identity and user ID via Tailscale for each request and requires password sessions for dashboard operations. Setup stays local. Treat every approved device as an operator workstation. Browser requests to /api require the expected Host, Origin and dashboard credential. The local /api/v1/ interface requires the expected Host and a separate integration key and rejects Origin headers. HTTP is plaintext. Avoid public proxies and shared machines. Check the launcher owns the port before entering the token.
- Create [API and MCP keys](API.md) only for trusted clients. Read-only exposes private financial data. Full control allows spending, Safe Mode changes and recurring payments. Revoke compromised keys separately from dashboard sessions. Keep private key files and the operator key database secure.
- The dashboard token stays in browser session storage. Close the tab after use. Rotate it after suspected exposure. Browser extensions and other software running under your account can compromise it.
- Treat the journal, configuration, invoices, operation history, screenshots and wallet records as sensitive. Do not upload them to issues. Report vulnerabilities privately to the maintainer using GitHub private vulnerability reporting when enabled. Withhold sensitive material until a private channel is established.
- The dashboard checks the XBT checkpoint and compares CLN height with the backend reported through CLN. It checks initial sync, warnings and tip freshness for funding and payments. These checks trust the local node and its plugins. Other applications can change balances independently. Avoid concurrent node management.
- A disconnect or timeout can follow successful submission. Refresh and inspect recent operations and native CLN records before acting. Never repeat an uncertain transaction or clear a journal lock by deleting state. A blocked operation may need manual investigation.
- Stop the dashboard before backing up its directory. Keep the current journal with its matching node. Never restore an old journal to bypass an unresolved operation. Zeus Control state cannot recover CLN funds or channels.

## Lightning Fork

Use a dedicated local user. Anyone with access to the admin macaroon can spend funds. Keep REST and gRPC on loopback. Zeus pins the TLS certificate and public key at enrollment. Investigate any identity or certificate change before reconnecting. Never send anyone the seed, seed passphrase, macaroon or private TLS key.

Keep the original seed and optional passphrase offline, separately from the encrypted static channel backup and its decryption key. Check backup freshness after opens, splices and closes. Follow the fork's recovery instructions only after the original instance is permanently offline. A successful archive check verifies the saved file and cannot guarantee fund recovery.

## Plugin worker boundary

The shipped runner is a diagnostic only. The signed catalog accepts fixed dashboard data fields. It cannot grant execution rights. There is no executable entry point in the dashboard, API, scheduler or MCP.

The host starts a fresh isolated Python interpreter with a fixed absolute script, empty supplied environment, closed unrelated descriptors, a separate session and a three-second timeout. The worker drops root identity when applicable, disables core dumps and new privileges, and limits CPU to one second, address space to 96 MiB and response size to 4096 bytes. A default-deny Linux seccomp filter restricts reads to stdin and writes to stdout. Only memory management, clock, futex, signal return and exit calls are additionally allowed. The worker verifies filesystem and socket denials before reading a fixed probe. The host rejects malformed or extra output and never retries without confinement.

This probe does not establish that a future runtime is safe for untrusted code. Before allowing execution, separately review the runtime, package authentication and revocation, per-plugin grants, bounded input and output schemas, scheduling limits and cross-instance separation. Load no plugin code before confinement. Keep RPC credentials, wallet material and financial execution in the host. Require renewed approval for new capabilities. Do not use the probe status as authorization.

## Full Auto and native Core Lightning plugins

Full Auto can start a separately provisioned native CLBOSS process through Core Lightning's plugin RPC. The dashboard accepts no executable path or installation URL from the browser. Zeus checks a fixed path and root ownership of the executable and its parent directories. The administrator must verify and build the pinned upstream source with the XBT changes. Filesystem ownership alone cannot attest to the binary's contents.

Native CLBOSS has the node user's privileges and unrestricted node RPC access. The dashboard plugin worker protections do not apply. CLBOSS may spend funds even when Safe Mode is on or the dashboard is closed. Stop it and verify outstanding operations before maintenance or changing control modes. If the dashboard is unavailable, inspect `lightning-cli plugin list` and use `lightning-cli plugin stop /usr/local/libexec/zeus-clboss-v0.17.4-xbt2` for the managed instance. Verify pending swaps, payments and channels before clearing the reservation. See [Full Auto setup](OPERATIONS.md#full-auto) for network restrictions and additional backup files.
