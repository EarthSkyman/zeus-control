# Trust and verification

Zeus Control manages a funded Lightning node. Treat the dashboard, Setup, the installer and their Linux account as trusted software with access to funds. Test on a disposable node first. No independent security audit or byte-for-byte reproduction of the installer has been established.

[Signed release](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.1.0) · [Public checks](https://github.com/EarthSkyman/zeus-control/actions/workflows/verify.yml) · [Test record](docs/validation/README.md) · [Changes](CHANGELOG.md)

## Before installing v1.1.0

1. Confirm the repository is `EarthSkyman/zeus-control`. Choose the signed installer or application archive linked in the release notes. The original 1.1.0 downloads are pinned to a [specific public download commit](https://github.com/EarthSkyman/zeus-control/tree/1414827f0d86cd04215038e1975467d74496b646). GitHub's generated source ZIP and tarball have different bytes.
2. Get the [release public key](https://raw.githubusercontent.com/EarthSkyman/zeus-control/v1.1.0/packaging/release.pem). Compare its fingerprint with a copy you already trust or confirm it through an independent maintainer channel. The key, checksums and instructions here share a GitHub origin. They cannot establish the maintainer's identity on their own.
3. Put the key, chosen file and its matching `.sig` in a clean directory. On Linux, run these checks as an ordinary user before opening the installer. Replace the filename for the archive or migration tool. Stop on any mismatch.

| v1.1.0 file | SHA-256 |
| --- | --- |
| Public key in DER format | `c7852ac08842c4b5ef802d623a4347f2463ca43969a68e61086b269b838d9033` |
| `zeus-control_1.1.0_amd64.deb` | `4191a1f512a4228fdf236822515bc8f9a93b38f722a514c0ac264d3e556a097c` |
| `zeus-control_1.1.0_arm64.deb` | `1284f1f08753997967e130af4fb21e193ff3049acadba8206ed495a57e93470e` |
| `zeus-control-1.1.0-1.aarch64.rpm` | `ac1e26675589961961f6e034a68cbe33bc86988044f9569c713a0a86f3a6c054` |
| `zeus-control-1.1.0-1.x86_64.rpm` | `818750ca35625b939fc7de6d719486f9add6075274ccc3808ebecb75145d62f7` |
| `zeus-control-1.1.0.tar.gz` | `530cee8777a264d9fff96b30c5c8776d31f7fb7ea156e8ffe5dc5d59e11ec7c8` |
| `migrate-1.1.0.sh` | `09542c82d14ca5e403de858dc56aa89986c23176302722870ba72933b6453cb9` |
| `release.pem` | `105b3ad388856fcfe12e409d6f105cc69259f806d075e5a562ddd6527c964d0b` |

```sh
file=zeus-control_1.1.0_amd64.deb
openssl pkey -pubin -in release.pem -outform DER | sha256sum
sha256sum "$file"
openssl pkeyutl -verify -pubin -inkey release.pem -rawin -in "$file" -sigfile "$file.sig"
```

A matching digest identifies the bytes. A valid Ed25519 signature ties them to the signing key. Neither check proves the code is safe. For installation and rollback follow [Setup](SETUP.md#updates-and-trust).

## What the software can do

| Boundary | What an operator should know |
| --- | --- |
| Node access | CLN uses the local RPC socket. LND uses its administrative macaroon and TLS. Both can grant the process more authority than its interface exposes. |
| Payments | The v1.1.0 adapters restrict rebalancing to self-payments. Opening channels, splicing and paying fees still commit or spend funds. A compromised process with native credentials could perform operations outside the interface. |
| Integrations | Start with a revocable [read-only API or MCP key](API.md). It can expose financial data. Full control can change settings and initiate spending. These restrictions apply to clients of Zeus. Safe Mode and the installer’s configuration-only `--read-only` flag do not isolate Zeus from the node. |
| Recovery | CLN backup creation reads sensitive files including `hsm_secret`. LND recovery needs the operator’s original seed and channel backup. Keep recovery keys separate from encrypted copies. Verify recovery before funding. |
| Network | Keep the local dashboard and node interfaces on loopback. Local HTTP is plaintext. Setup downloads node software when needed. Update and plugin catalog checks can contact GitHub and reveal your IP. Lightning and chain software have their own peer connections. |
| Updates and plugins | Existing accounts approve application updates. Fresh Setup checks for signed stable 1.1.x patches by default. You can opt out and install the bundled dashboard. Daily checks are optional. The plugin catalog uses a separate signing key. Dashboard plugin packages are limited to defined data panels. Executable dashboard plugins are disabled. |

## Check the evidence yourself

The [workflow](.github/workflows/verify.yml) runs synthetic tests, compares every signed v1.1.0 source file against its tag, and tests both the released DEBs on amd64 and ARM64 and a fresh amd64 build with CLN and LND. The two builds can differ. The checks do not prove that the released native binaries were built from the published sources.

To repeat the signature and source checks, use a clone with the v1.1.0 tag, Python 3.11 or newer, Git and OpenSSL. Place all six signed files and signatures in a separate directory. Review the [verification script](.github/checks/release.py) before running it.

```sh
git rev-parse refs/tags/v1.1.0
python3 -IBS .github/checks/release.py /path/to/downloads
```

Expected tag commit `6d8ee0c3dfe97a9fadf758230b8fc83770162aec`. To inspect later changes use the [public comparison](https://github.com/EarthSkyman/zeus-control/compare/v1.1.0...main). Main can contain newer tests and documentation. A commit or a passing test does not trigger an installed update.

For the previous version, use the [v1.0.0 hashes and guide](https://github.com/EarthSkyman/zeus-control/blob/dee48c5fcb0dcdaa29898c2019e571e514cef40d/TRUST.md) and pass `v1.0.0` after the download directory to the current script.

Follow [SECURITY.md](SECURITY.md) for private reporting. Never post seeds, macaroons, credentials, invoices, recovery material, wallet files, journals or unredacted logs in a public issue.
