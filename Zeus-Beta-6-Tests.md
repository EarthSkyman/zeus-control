# Zeus Control Beta 6 (XBT CLN + LND) verification

- Debian 13 and Ubuntu 24.04 LTS amd64 containers each passed 257 unit tests and a package installation check.
- Eight Chromium fixtures passed, including Treasury and maintenance controls.
- Isolated CLN checks used local and SSH Knots at genesis, including SQL and Bookkeeper discovery. Three-node Lightning Fork regtest covered channel opening, Treasury, circular payments, fees, single splice, cooperative close and recovery.
- Beta 5 updater tests on both distributions used a temporary test key and simulated node, release and service responses. They covered confirmation, blocked pending operations, upgrade, state retention and rollback.
- Managed LND restart dispatch was simulated. The final candidate did not repeat the earlier VM reboot checks. These tests do not establish mainnet safety.

Both distributed files were verified against the production public key. Verify your recovery material before installing.
