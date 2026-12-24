# Zeus Control Beta 6.2 · isolated verification

- 278 tests passed on each of Debian 13 and Ubuntu 24.04.5 LTS amd64. Eight Chromium suites passed.
- On both systems, offline virtual machines passed fresh installation, two boots, CLN regtest, dashboard password, backup and recovery drills, upgrade and rollback.
- The three-node Lightning Fork regtest passed on both systems, including funding, circular routing, fee updates, splice and closure. Lab fixtures simulated network identification, graph readiness and fee estimates.
- Beta 5, 6 and 6.1 upgrade and migration tests passed with simulated CLN and LND endpoints and disposable signing keys on both systems. Tests rejected tampered archives and blocked active submissions. Injected startup failure on Debian restored the previous code, retained pending work and left schedules paused.
- Tests covered uptime history, sorting and map channel visibility. Public policy observations cannot guarantee peer reachability.

Verify your recovery material before updating. These isolated tests cannot guarantee mainnet outcomes.
