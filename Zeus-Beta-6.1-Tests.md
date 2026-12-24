# Zeus Control Beta 6.1 (CLN + LND) · isolated verification

- Debian 13 and Ubuntu 24.04.5 LTS amd64 each passed 265 tests. Eight Chromium suites passed.
- Fresh installation, two boots per system, CLN regtest identity, backups, recovery, dashboard login and code rollback passed in offline virtual machines.
- Three-node Lightning Fork regtest passed on both systems, covering circular routing, channel funding, fee changes, splice, close and recovery export. The lab substituted chain identification, graph readiness and a deterministic fee.
- Existing Beta 5 and 6 updaters and the migration utility passed on each system with simulated CLN and LND endpoints and disposable signing keys. Migration rejected tampered archives, blocked active submissions and preserved verified pending records after explicit acknowledgement. A forced service startup failure on Debian restored the previous code and kept schedules paused.

These checks used no live nodes. Verify your recovery material before updating.
