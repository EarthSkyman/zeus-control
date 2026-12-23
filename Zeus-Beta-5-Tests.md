# Zeus Control Beta 5 (CLN + LND) · validation

Release source `c21a97ddda09e8a749d46866dfff7111630121b6`. Base `20683fa`. One Linux amd64 package supports one XBT node per installation. The release labeling update reran the Python and browser suites. Three-node tests used build 4029740 before the labeling changes.

| Check | Debian 13 | Ubuntu 24.04.5 |
|---|---|---|
| Automated Python tests in fresh containers | 225 passed | 225 passed |
| Offline systemd VM installation, password, recovery, upgrade, rollback and second boot | Passed | Passed |
| Candidate package installation in fresh containers with dependencies | Passed | Passed |
| CLN and Knots local RPC, isolated SSH tunnel, rejection of unsynced chain | Passed | Passed |
| Three Lightning Fork nodes and Knots on isolated regtest | Passed | Passed |
| Offline replay of signed Beta 2 to Beta 3 dashboard upgrade | Passed | Passed |

All six browser scripts passed against local fixtures. Systemd tests used disposable images with dependencies preinstalled, no network interface and a synthetic synchronized RPC for the dashboard upgrade. They ran on commit `22c2292` before the LND timelock change. Minimal VM kernels logged binfmt and module setup warnings. Both guests completed both boots. Candidate package checks used network-disabled containers. Installing with dpkg alone on base images missing polkitd failed. Install through APT with dependencies available.

## Real daemon checks

The pinned XBT Lightning Fork build was compiled from commit `0cfc4dec443909f198f6f4cc776bd0148e31a904`. Production enrollment rejected regtest. The lab then substituted the regtest checkpoint, network label, graph readiness flag and deterministic fee estimate. Both three-node tests opened two channels in one transaction, observed lock-in, settled a circular payment, changed a fee policy, spliced in, closed cooperatively and verified encrypted backup extraction. The missing intermediate policy came from another test peer's graph. Automatic gossip discovery of that route remains unverified. The test used the payment adapter directly. Recurring schedules were covered by automated tests, without a long-running live trial.

The lab exposed a minimum final invoice delta of 24 blocks on Lightning Fork. The adapter now preserves the three-block payment margin and hop differences. Splice completion required waiting for the peer after local lock-in.

## Release limits

- CLN supports batch splicing. The pinned Lightning Fork exposes single splices and atomic batch openings. It manages its own configuration. Only locally observed forwarding failures are available. Costs lacking evidence are marked incomplete.
- New LND setup requires synchronized local XBT Knots and ZMQ. Wallet creation and unlocking use zeus-lncli. Static channel backup extraction cannot demonstrate recovery of real funds.
- No mainnet spending, public connectivity, external update download, production signature or independent audit was tested. Keep this candidate off live nodes.

## Maintaining the build

Use one repository. Run `packaging/candidate.sh ../beta5-build` from a clean checkout. See SETUP.md and tests/vm/README.md for prerequisites and repeatable tests. Keep signing keys separate. SHA256SUMS covers the source and Debian package and is not a signature.
