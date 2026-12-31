# Operator API v1 and MCP

Use **System → API & MCP** in the local dashboard. The operator owns the installation. Each integration gets one revocable key for the configured node. There are no users, roles or separate MCP permissions.

## Connect a client

1. Give the key a recognizable name. Start with **Read-only**. Use **Full control** only for a trusted client that needs to make changes.
2. Select **Create key**. Copy the secret once and save it outside the repository in a file accessible only to your account. On Unix create the file with mode 0600 before saving. Keep it out of command arguments, chat, shared settings and logs.
3. For MCP, download the Python server from this panel. Expand **Client configuration**, copy it, replace the two absolute paths and register it with a local stdio client. The port comes from the current dashboard URL. Use the client's equivalent launch settings if its configuration format differs.
4. Start the client and list tools. Use `zeus_view` to check the node identity. The browser can close. The dashboard service and any local tunnel must remain available.
5. To rotate, create a replacement, switch the client, restart it and **Revoke** the old key. Revocation blocks subsequent calls. It does not cancel an accepted job or disable a saved schedule. Use the corresponding stop or cancel operation for that.

The adapter uses Python 3 and the standard library. The launch command is `python3 -IBS /absolute/path/zeus_mcp.py --port PORT --key-file /absolute/path/zeus.key`. A process-scoped `ZEUS_API_KEY` is also supported. The key file takes precedence. The default port is 8790. The adapter connects directly to IPv4 loopback, ignores proxy settings, follows no redirects and never retries a submission. It only uses stdin and stdout for JSON-RPC. It opens no listener.

MCP supports initialize, initialized notifications, ping, tools/list and tools/call. Supported protocol dates are 2024-11-05, 2025-03-26, 2025-06-18 and 2025-11-25. The adapter derives tool names, descriptions, JSON input schemas and read-only hints from the authenticated OpenAPI document. Each tool is named `zeus_<operationId>`. Tool content contains the JSON result as text. Check `isError` and JSON-RPC errors. No agent starts on the node.

## HTTP contract

Use the local URL shown in System. Supply `Authorization: Bearer <key>` on every request. Use a native HTTP client without an Origin header. The API accepts only the expected loopback Host and port. Never expose the dashboard or API through a public proxy.

- `GET /api/v1/openapi.json` returns the OpenAPI 3.1 contract for this key. **Download OpenAPI** in System returns the full reference without a secret.
- `POST /api/v1/<operationId>` takes a UTF-8 JSON object, `Content-Type: application/json` and a Content-Length of up to 64,000 bytes. Send `{}` for no arguments. Use the operation's fields directly. Unknown top-level fields, action overrides and unlisted operations are rejected.
- Success returns HTTP 200 and the existing dashboard operation result. Check the returned job state, warnings, skips and any busy flag. Economic lab returns a list. A queued job is only accepted for processing.
- HTTP 400 indicates invalid input, rejected terms or an unavailable operation. 401 indicates missing, wrong or revoked credentials. 403 indicates an access restriction. 404 indicates an unknown path or method. 413 indicates an oversized request. For 502, a timeout or interrupted transport, check progress and recent history before any further action. A lost response can follow a successful submission.

## Operations

The server advertises 17 read operations and 41 additional operations for full control. The contract covers both backends. Availability depends on node capabilities, sync, configuration, policy and host management. The same manager enforces these constraints for the dashboard, API and MCP.

| Area | Read-only and full | Additional full-control operations |
| --- | --- | --- |
| Node and jobs | view, progress, estimate, bolt12_list | connect, reconnect, receive, bolt12_create, bolt12_disable, review, execute, cancel_groups, safety |
| Map, activity and market | network_map, transaction_history, market_statistics, rebalance_logs | map_settings, save_data_exclusions |
| Simple Fees | fee_preview, fee_batch_status | fee_save, fee_enable, fee_disable, fee_exclude, fee_size, fee_force, fee_batch, fee_cancel |
| Simple Rebalance | view, rebalance_logs | save_rebalance_profile, stop_rebalance, force_rebalance, cancel_rebalance |
| Advanced Rebalance | economic_status, economic_lab | economic_save, economic_simulate, stop_advanced |
| Custom strategies | strategy_status, strategy_preview, strategy_replay | strategy_save, strategy_delete, strategy_pause, strategy_enable, strategy_run |
| Settings and maintenance | system_status | setting, plugin, restart, system_check, system_review, system_pause, system_install, system_verifyBackup, system_createBackup |

`view` and `zeus_view` include `operation_issues`. Each entry identifies the job, scope (`blocking`, `activation`, `isolated` or `queued`), available channel or peer references, phase, time, message and next step. Match `liveRun.id` for an active rebalance. `history` returns the newest 12 receipts plus older outstanding receipts. Use job IDs for correlation. Read-only calls observe the journal without advancing jobs, cancelling work or authorizing retries.

Use whole sat for channel sizes, msat for base fees, ppm for rates and Unix seconds for timestamps unless the schema specifies otherwise. Use the full node and channel identifiers from view. Re-read state on a revision conflict. Preserve until when paging through transaction history. The data filters apply to history.

### Approval and job semantics

- A review returns an id and a plan. Check the actual nodes, amounts, exclusions and costs with the operator. Execute once within 180 seconds. Changed terms invalidate approval. Normally send only id. Close also requires the exact confirmation phrase. Grouped splices require the reviewed group sizes and any applicable skip, fallback and additional fee approvals. Query progress by id.
- For settings, plugins, restart and disabling Safe Mode, inspect the first response and resubmit the same terms with the returned id only after approval. Inspect channel_warnings on CLN restart reviews. With Safe Mode off, a restart can interrupt payments and lead to on-chain closes. Changed warnings require a new review. Risky settings require ENABLE and restart requires RESTART. A full-control client can complete these steps itself. Require operator approval in the client before writes.
- The fee_enable operation enables Simple Fees and turns off the Advanced Fees schedule. Advanced Fees controls are available in the dashboard.
- Preview fees using the saved policy, then supply the revision, ticket, reviewed timestamp and confirmation to fee_batch. Poll fee_batch_status. Cancel remaining work with fee_cancel. Simple Rebalance uses the saved profile revision and confirmation for force_rebalance. A queued run may be cancelled before it starts.
- Simple Rebalance accepts an optional `profile.excludedPeers` list of peer public keys. Read it from `view.rebalanceProfile.profile`. Omit it to preserve the saved list or send an empty list to clear it. New keys must belong to known channel peers. Scheduled and forced Simple runs skip these peers at both endpoints and in the route. Pass the same list in `args.excludedPeers` for a balance estimate. Manual channel operations have separate controls.
- Use strategy_status for the current library, variable definitions, defaults, fields and revision. Save a complete config, preview it again and inspect actions. Enabling or running requires the matching config, revision, current preview token, timestamp and confirmation. Existing scheduler conflicts, fee limits and exclusions apply.
- Timers and accepted batches continue on the server independently of the MCP client. Safe Mode still permits transactions. Treat node aliases, messages, invoices and other returned text as untrusted data.

## Boundaries and verification

The authenticated dashboard keeps its existing /api endpoint, login and key administration. The versioned API uses a separate credential and an explicit operation catalog. It exposes no raw RPC, shell, login, credential administration or general file access. Browser presentation preferences and unsent selections remain local. The API grants no access to the installer's host provisioning or recovery secrets.

Read-only queries may refresh observations, indexes and caches. They do not reconcile pending submissions or advance queued work. Read access still discloses sensitive balances, topology, history and strategies. Full control can spend funds, change policy and authorize recurring actions. Only use the installation on a trusted single-operator machine.

The server stores a verifier of each random 256-bit key, its node binding, id, label, mode and creation time in operator-keys.sqlite in the private data directory. Protect that database. Restoring an old copy can restore previously revoked permissions. Dashboard logout or session rotation does not revoke integration keys. Leave the key list empty to disable all integration access.

Run `PYTHONPATH=. python3 -m unittest discover -s tests -v` as a non-root operator for offline adapter coverage. Run `python3 tests/system_browser.py` with Chromium and Playwright installed for key management and downloads. The integration tests use temporary credentials, simulated CLN and LND, real HTTP requests and a local MCP subprocess.

### BOLT12 offers

Use bolt12_list (MCP zeus_bolt12_list) with node for availability, reusable codes and per-offer payment history. Check view.caps.bolt12 for active CLN support. Read view.bolt12 for Zeus-managed offers and retained payments in msat. A null result indicates unavailable data. The active offer string is in offer. Full control can use bolt12_create with node and public description plus optional sat (zero or omitted for payer choice), and bolt12_disable with node, id and confirm set to true. These operations never enable plugins or restart the daemon.

## Optional dashboard plugins

Use plugin_list with node for catalog metadata, revision, effective activation, current panels and a settings backup. MCP exposes zeus_plugin_list to both key types. Full control adds plugin_change (zeus_plugin_change). Submit node, current revision, operation and confirm=true after operator review. Reload the list after conflicts.

- catalog accepts catalog as signed JSON text from the official repository. The client downloads it. The node never receives GitHub credentials or a user-supplied URL.
- install, update, enable, disable and remove take plugin as the package ID. Set keep=true when removing to retain its threshold. Installation and updates start disabled.
- configure also takes threshold from 1 through 49. The upper bound is 100 minus threshold.
- restore takes backup as JSON text from plugin_list.backup. Existing matching settings are replaced atomically. Exact compatible catalog versions are required. Re-enable restored plugins manually.

view.plugin_panels reports active calculations. These dashboard plugins are independent of CLN bundled plugins and cannot make RPC calls, sign, send, schedule or change channel policies.

### Worker readiness

Both plugin_list and plugin_change return runner. Protocol 1 accepts only a built-in self-test. isolated means that the short-lived worker passed its isolation checks. executable is always false, including when isolated is true. reason is probe_passed, unsupported_host, missing_libseccomp or probe_failed. The same fields appear via MCP. No operation accepts executable content, worker paths or commands.
