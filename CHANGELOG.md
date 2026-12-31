# Zeus Control changelog

[Latest stable downloads](https://github.com/EarthSkyman/zeus-control/releases/latest) · [How to verify](TRUST.md) · [Test evidence](docs/validation/README.md)

## [v1.4.1](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.4.1)

- Fixed missing records in large combined history imports. Recovery now compresses temporary data and stops if it cannot stage the full import.
- Repeating a partial-day import skips previously imported daily peer counters. Completed-day updates stay linked to the same history.
- If you imported with 1.4.0, preview the same period and sources again to recover missing records. The 1.4.0 Linux installers remain current.

## [v1.4.0](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.4.0)

- Advanced Fees adds pricing curves, independent liquidity thresholds and final base and ppm adjustments. Compare original and adjusted fees by channel and payment size. Fee review intervals now support minutes.
- Exclude peers in Simple Rebalance and sort channel balances by percentage.
- Review storage use by data type, adjust the observation limit and inspect recorded forwarding fees and liquidity samples.
- Optional Full Auto requires a separate CLBOSS installation on compatible local CLN nodes. Enabling it stops other automations. Review spending permissions before activation. Automatic channel opening defaults to off.

[Validation and coverage limits](docs/validation/v1.4.0.md)

## [v1.3.0](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.3.0) · 2026-12-27 UTC

- Auto Rebalance allows larger payments, fee rates, budgets and timing values. Advanced payments can exceed 1 million sat.
- Auto Fees can fit rates above 5,000 ppm. Custom formulas can still specify ceilings. Node, protocol and exact numeric limits apply.
- Your password, saved settings and defaults stay in place. Review spending limits before enabling a schedule. [Upgrade instructions](SETUP.md#updates-and-trust) · [Test record](docs/validation/README.md)

## [v1.2.0](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.2.0) · 2026-12-26 UTC

- Change your dashboard password under **System → Change password**. A password change signs out every device. Updating preserves your existing password.
- Set up SSH forwarding or approve individual Tailscale devices under **Setup → Remote Access**. Sharing defaults to off. Setup and API key management stay local.
- Enable supported CLN settings from **Node Settings** with your password or from local Setup. Bundled plugins and restart controls depend on host permissions. LND daemon settings remain host-managed.
- New installations include the 1.2.0 offline application. Existing managed installations can use the dashboard updater. [Upgrade guide](SETUP.md#updates-and-trust) · [Test record](docs/validation/README.md) · [Pre-release report](docs/validation/v1.2.0-unreleased.md)

## [v1.1.0](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.1.0) · 2026-12-26 UTC

### Application and installers

- Added ARM64 and packages for Ubuntu 26.04 LTS and Fedora 44.
- Separated compatible application patches from Linux installer rebuilds. First installation offers signed patch discovery and an offline application option.
- Fixed a Setup startup hang and a lock after CLN rejected a channel opening while an unrelated channel was awaiting confirmation.
- Improved mobile headers, bundled plugin layout, route inspection and replay. Replay supports fixed speed and follows the selected 2D or 3D view.

### Public repository

- Added public GitHub Actions for source tests, signed release checks, a fresh build and isolated CLN and LND regtests.
- Added a verification guide, test record and feature gallery with simulated data.
- Corrected three updater test assumptions and a browser test that read the review before rendering finished. [Test-only changes](https://github.com/EarthSkyman/zeus-control/compare/v1.0.0...a075ec30cedb8db9314bfebd291443a63b73534c) leave the signed v1.0.0 files unchanged.

[Platform validation](docs/validation/README.md#v110-platform-validation) · [Upgrade instructions](SETUP.md#updates-and-trust)

## [v1.0.0](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.0.0) · 2026-12-25 UTC

First stable release for CLN and LND on Debian 13 and Ubuntu 24.04 LTS, amd64.

- Added server-side fee batches, on-demand rebalance and formula previews.
- Added traffic replay and channel selection on Network Map.
- Added reusable BOLT12 offers on CLN and clearer operation recovery in Problems.
- Added signed dashboard panels and API and MCP integration. Features labeled Beta remain experimental.

[Earlier releases](https://github.com/EarthSkyman/zeus-control/releases)
