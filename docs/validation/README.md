# Zeus Control validation record

[Public Actions history](https://github.com/EarthSkyman/zeus-control/actions/workflows/verify.yml) · [Trust and verification](../../TRUST.md) · [Changelog](../../CHANGELOG.md)

## v1.4.1

[Signed application](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.4.1) · [Application snapshot](https://github.com/EarthSkyman/zeus-control/tree/49e545c383c7ef0539d72d681cd5c64d60b3765f) · [Verification guide](../../TRUST.md)

The maintainer ran 721 tests on Debian 13. The original signed 1.4.0 amd64 installer accepted the signed patch with CLN and LND test fixtures. Fresh Setup, upgrade, forced health failure, rollback, retry and state retention passed. A live CLN history recovery check preserved existing evidence and found no additions on repeat preview. The [1.4.0 platform limits](v1.4.0.md) still apply.

All three release assets matched the expected bytes after anonymous download. The signature verified and every archived file matched the tag. The original 1.0.0 through 1.4.0 amd64 updaters discovered, verified and extracted the patch in isolated accounts. The [hosted job](https://github.com/EarthSkyman/zeus-control/actions/runs/53056969401) verified and attached files only. The [manual download workflow](../../.github/workflows/downloads.yml) can repeat the public checks while 1.4.1 is latest.

## v1.4.0

[Maintainer checks and limitations](v1.4.0.md) · [Application snapshot](https://github.com/EarthSkyman/zeus-control/tree/3ffb11cc2b73183dc51eca0e2143161ab94627b5) · [Release](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.4.0)

The 1.4.0 download checks covered 14 files and discovery with the original 1.0.0 through 1.3.0 updaters. See the [workflow history](https://github.com/EarthSkyman/zeus-control/actions/workflows/downloads.yml) for completed runs.

## v1.3.0 · 2026-12-27 UTC

[Release](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.3.0) · [Source at the tag](https://github.com/EarthSkyman/zeus-control/tree/b49ba6a1ebcbfa6b4fbefb958100da01cbb2e173) · [Signed files](https://github.com/EarthSkyman/zeus-control/tree/96d4888203703d704e72d08c1a912b3a9760fa74) · [Download and updater checks](https://github.com/EarthSkyman/zeus-control/actions/workflows/downloads.yml)

The [maintainer report](v1.3.0.md) covers fresh installs, upgrades, rollback and desktop tests across four Linux distributions and two architectures. It includes the initial failures and retries. The public jobs below use isolated CLN and LND networks on Ubuntu 24.04.

The download workflow checks all 14 release files anonymously, then runs the original updaters from signed 1.0.0, 1.1.0 and 1.2.0 amd64 DEBs in disposable accounts. Each must discover 1.3.0, verify the signature, extract the archive and confirm its version. No update is activated. Run this while 1.3.0 is Latest.

### Earlier package regression check

The signed 1.3.0 packages, fresh build, 392 source tests and both architectures of 1.1.0 and 1.2.0 passed on [8b6577c](https://github.com/EarthSkyman/zeus-control/actions/runs/52123104444/attempts/1). Only the signed 1.0.0 amd64 job stopped between the LND circular payment and fee policy checks on [two attempts](https://github.com/EarthSkyman/zeus-control/actions/runs/52123104444/attempts/2). The logs did not establish the cause.

The public test now submits the fee change once and waits up to 30 seconds for the same channel to report exactly 23 ppm. The logs show when the write returns and whether the first read needed more time. The tag and signed files are unchanged.

## v1.2.0 · 2026-12-26 UTC

[Release](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.2.0) · [Source at the tag](https://github.com/EarthSkyman/zeus-control/tree/282f6e78c1a98bd786f268905c5b1e6dec1f294e) · [Signed files](https://github.com/EarthSkyman/zeus-control/tree/5cfb6521fd9bb1d947f9214e59403738baba0654) · [Download and updater checks](https://github.com/EarthSkyman/zeus-control/actions/workflows/downloads.yml)

The [pre-release report](v1.2.0-unreleased.md) records maintainer testing before the source was public, including failures and reruns. The private checks covered fresh installations, reboot, rollback and upgrades across Debian 13, Ubuntu 24.04 and 26.04, and Fedora 44 on x86-64 and ARM64. The desktop tests used virtual machines. Tailscale automation used simulated identities. The public workflow below covers the public source and signed packages on Ubuntu 24.04.

[Public verification](https://github.com/EarthSkyman/zeus-control/actions/runs/52011283933) passed all seven jobs at [1aba35e](https://github.com/EarthSkyman/zeus-control/commit/1aba35eae11b30ba500c1be9a5c2e9a814fa63ea). The 385 source tests passed. The first 1.2.0 amd64 package fetch returned HTTP 503. Retrying the same job with unchanged files passed. All 14 release downloads also matched the original files byte for byte.

The [first download workflow run](https://github.com/EarthSkyman/zeus-control/actions/runs/52012494995) verified the release files but stopped before discovery. The old installer needed a parent directory for extraction in the disposable test account. The workflow now creates the directory before extraction. No release file changed.

The separate download workflow fetches all 14 release files without credentials. It verifies the manifest, signatures and archive against the tag. It sets up disposable 1.0.0 and 1.1.0 accounts, checks the release feed and verifies the archive through each previous updater without activating the update. Run it while 1.2.0 is the latest release.

## Public checks

Open a run and confirm the commit, job names and final results. The [first public run](https://github.com/EarthSkyman/zeus-control/actions/runs/51974563856) uses [this workflow](https://github.com/EarthSkyman/zeus-control/blob/2be1b7409c119a0f8bf1f762650072bbcad76df7/.github/workflows/verify.yml). A badge follows the current main branch. For older results, use the specific run.

| Job | Evidence | Limit |
| --- | --- | --- |
| CLN and LND source tests | Runs the Python suite on the checked-out revision with synthetic data | No live node or real funds |
| Signed v1.0.0 files and installed backend tests | Checks pinned hashes and Ed25519 signatures of the DEB, update archive and migration utility. Compares every source file with the exact tag. Installs the signed DEB in Ubuntu 24.04 amd64 and runs regtests | Covers the pinned release only |
| Signed v1.3.0 on amd64 and ARM64 | Verify all six signatures and hashes, compare all 157 files against the tag and run CLN and LND regtests with the matching DEB | Ubuntu 24.04 on both CPU types. RPMs receive signature and digest checks |
| Signed v1.2.0 on amd64 and ARM64 | Verify all six signatures and hashes, compare all 157 files against the tag and run CLN and LND regtests with the matching DEB | Ubuntu 24.04 on both CPU types. RPMs receive signature and digest checks |
| Signed v1.1.0 on amd64 and ARM64 | Verify the six signatures and hashes, compare all 152 source files with the tag and run CLN and LND regtests with the matching DEB | Ubuntu 24.04 on both CPU types. The RPMs receive signature and digest checks here |
| Build from source and test CLN and LND | Compiles the pinned Lightning Fork, builds a disposable DEB from the checkout and runs the same regtests | No signing or publication. Does not establish identical binary builds |

The native jobs fetch packages and checksum-pinned node software before starting network-disabled test containers. CLN checks receiving, repeated requests and invoice visibility. The three-node LND test covers invoices, atomic batch opening, circular payment, fee changes, individual splice, cooperative close and recovery. The lab uses a temporary chain and adapts production chain checks for regtest. Only selected pass markers from native test output are published.

To repeat source tests run `python3 -B -m unittest discover -s tests -v` as a regular user with Python 3.11+, OpenSSL and age. To repeat a native check on a disposable Ubuntu 24.04 amd64 Docker host, first [verify the package](../../TRUST.md), then run `bash .github/checks/native.sh /path/to/zeus-control_1.3.0_amd64.deb` from the checkout. Use a disposable machine without wallet data or production credentials.

## v1.0.0 retrospective

These are maintainer reports from private checks. The public workflow was introduced after release.

- The original signed source recorded 358 passing tests and three failures caused by test fixtures that assumed an older installed version. After [test-only corrections](https://github.com/EarthSkyman/zeus-control/compare/v1.0.0...a075ec30cedb8db9314bfebd291443a63b73534c), 361 passed on Debian 13 and Ubuntu 24.04. A browser check was also corrected to wait for the review to render. Published binaries and tagged tests remain unchanged.
- The previous-updater and migration tests each passed 16 combinations across four beta versions, two Linux distributions and both backends. They used temporary signing keys and simulated node responses.
- One Ubuntu VM missed a dashboard startup deadline. An unchanged two-boot rerun passed. The cause was unconfirmed.

## v1.1.0 platform validation

The [public verification run](https://github.com/EarthSkyman/zeus-control/actions/runs/51978833556) passed 372 source tests, verified both releases and exercised CLN and LND on the signed 1.1.0 DEBs on amd64 and ARM64, the previous amd64 DEB and a fresh amd64 build.

The [initial download check](https://github.com/EarthSkyman/zeus-control/actions/runs/51979677514) verified the files and discovered 1.1.0. Extraction stopped because the fixture had unpacked the old DEB without installing its per-account launcher. The corrected test runs the original installer in an empty home before checking the update. [Download check history](https://github.com/EarthSkyman/zeus-control/actions/workflows/downloads.yml). Release files are unchanged.

The following maintainer-reported tests ran before signing on December 26, 2026. The four installers, application archive and migration tool were signed without rebuilding. [Source commit](https://github.com/EarthSkyman/zeus-control/commit/6d8ee0c3dfe97a9fadf758230b8fc83770162aec) · [Signed file hashes](../../TRUST.md)

The separate [download check](https://github.com/EarthSkyman/zeus-control/actions/workflows/downloads.yml) runs manually while 1.1.0 is current. It downloads the 14 release files without credentials, verifies the signatures and runs discovery and extraction with the updater from the signed 1.0.0 DEB in a disposable home. It does not activate the update or access a node.

| Platform | Native CLN and LND | Desktop, reboot and patch tests |
| --- | --- | --- |
| Debian 13 | x86-64 and ARM64 passed | Both passed |
| Ubuntu 24.04 LTS | x86-64 and ARM64 passed | Both passed |
| Ubuntu 26.04 LTS | x86-64 passed. ARM64 passed after rerun | Both passed |
| Fedora 44 | x86-64 and ARM64 passed | Both passed with SELinux enforcing |

- All eight platform combinations passed the native regtests and two-boot virtual desktop checks. Desktop checks covered Setup, both daemon identities, receiving, encrypted recovery, dashboard login and service startup before the second login. The desktop dashboard used CLN. Separate tests exercised the LND dashboard.
- The same desktop images ran 48 isolated installation cases. Each backend exercised offline installation, fresh selection of a signed synthetic patch and upgrade with a forced health failure, rollback and retry. Downloads, nodes and service control were simulated for these cases. No production signing key was used.
- Both Fedora architectures passed the additional loopback SSH and Tor service checks. No application-related SELinux denial was observed. ARM64 logged a known early system initialization event before switching to the installed system.
- One Ubuntu 26.04 ARM64 LND fee-policy request failed after about 12 seconds following a successful circular payment. The original cause and the outcome of that request remain unknown. An unchanged rerun and three independent repetitions passed. The timeout stayed unchanged.
- Separate local x86-64 checks covered 12 direct upgrade and migration cases from v1.0.0 on Debian 13 and both Ubuntu versions using both backend fixtures.

These checks do not establish security certification, production reliability or performance on physical ARM devices. Results for future releases should identify the exact tested revision, environment, failures, retries and limits.
