# Trust and verification

Zeus Control manages a funded Lightning node. Treat the dashboard, Setup, the installer and their Linux account as trusted software with access to funds. Test on a disposable node first. No independent security audit or byte-for-byte reproduction of the installer has been established.

[Signed release](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.2.0) · [Public checks](https://github.com/EarthSkyman/zeus-control/actions/workflows/verify.yml) · [Test record](docs/validation/README.md) · [Changes](CHANGELOG.md)

## Before installing v1.2.0

1. Confirm the repository is `EarthSkyman/zeus-control`. Choose the signed installer or application archive linked in the release notes. The original 1.2.0 downloads are pinned to a [specific public download commit](https://github.com/EarthSkyman/zeus-control/tree/5cfb6521fd9bb1d947f9214e59403738baba0654). GitHub's generated source ZIP and tarball have different bytes.
2. Get the [release public key](https://raw.githubusercontent.com/EarthSkyman/zeus-control/v1.2.0/packaging/release.pem). Compare its fingerprint with a copy you already trust or confirm it through an independent maintainer channel. The key, checksums and instructions here share a GitHub origin. They cannot establish the maintainer's identity on their own.
3. Put the key, chosen file and its matching `.sig` in a clean directory. On Linux, run these checks as an ordinary user before opening the installer. Replace the filename for the archive or migration tool. Stop on any mismatch.

| v1.2.0 file | SHA-256 |
| --- | --- |
| Public key in DER format | `c7852ac08842c4b5ef802d623a4347f2463ca43969a68e61086b269b838d9033` |
| `zeus-control_1.2.0_amd64.deb` | `6bb310bdc4f72c63fa1be2d22d7c28e2965bd488931c356bf68e4e3a00224122` |
| `zeus-control_1.2.0_arm64.deb` | `cca4426a90f84252382927e148ba8e9b660ab3b213fca3e88981f6f4c7e0248b` |
| `zeus-control-1.2.0-1.aarch64.rpm` | `55da98fb42d40fe0c3d8162e3552a095d23a5e7e961866d20cbfe67e90f84d0f` |
| `zeus-control-1.2.0-1.x86_64.rpm` | `70942913b4ebb984329154b016d0dd69a7d5c5f25a62e8734d4c20c04d071438` |
| `zeus-control-1.2.0.tar.gz` | `8a6a575e5a6fc9309b31b4ac0c8b119ac93a5ad38e5937c07de33c8f72ae82d2` |
| `migrate-1.2.0.sh` | `6310843d9e3831779e174d9755ec111e4a30b8b10ad117cae48f35cc8595cd54` |
| `release.pem` | `105b3ad388856fcfe12e409d6f105cc69259f806d075e5a562ddd6527c964d0b` |

```sh
file=zeus-control_1.2.0_amd64.deb
openssl pkey -pubin -in release.pem -outform DER | sha256sum
sha256sum "$file"
openssl pkeyutl -verify -pubin -inkey release.pem -rawin -in "$file" -sigfile "$file.sig"
```

A matching digest identifies the bytes. A valid Ed25519 signature ties them to the signing key. Neither check proves the code is safe. For installation and rollback follow [Setup](SETUP.md#updates-and-trust).

## What the software can do

| Boundary | What an operator should know |
| --- | --- |
| Node access | CLN uses the local RPC socket. LND uses its administrative macaroon and TLS. Both can grant the process more authority than its interface exposes. |
| Payments | The v1.2.0 adapters restrict rebalancing to self-payments. Opening channels, splicing and paying fees still commit or spend funds. A compromised process with native credentials could perform operations outside the interface. |
| Integrations | Start with a revocable [read-only API or MCP key](API.md). It can expose financial data. Full control can change settings and initiate spending. These restrictions apply to clients of Zeus. Safe Mode and the installer’s configuration-only `--read-only` flag do not isolate Zeus from the node. |
| Recovery | CLN backup creation reads sensitive files including `hsm_secret`. LND recovery needs the operator’s original seed and channel backup. Keep recovery keys separate from encrypted copies. Verify recovery before funding. |
| Network | Keep Setup and node interfaces local. Use SSH forwarding or the optional Tailscale dashboard link. Tailscale encrypts traffic between devices. The dashboard still requires a password. Revoking a device in Setup leaves separate gateways and SSH tunnels unchanged. Never expose the dashboard to the public internet. Setup downloads node software when needed. Update and plugin catalog checks can contact GitHub and reveal your IP. Lightning and chain software have their own peer connections. |
| Updates and plugins | Existing accounts approve application updates. Fresh Setup checks for signed stable 1.2.x patches by default. You can opt out and install the bundled dashboard. Daily checks are optional. The plugin catalog uses a separate signing key. Dashboard plugin packages are limited to defined data panels. Executable dashboard plugins are disabled. |

## Check the evidence yourself

The [workflow](.github/workflows/verify.yml) runs synthetic tests, compares every signed v1.2.0 source file against its tag, and tests both the released DEBs on amd64 and ARM64 and a fresh amd64 build with CLN and LND. The two builds can differ. The checks do not prove that the released native binaries were built from the published sources.

To repeat the signature and source checks, use a clone with the v1.2.0 tag, Python 3.11 or newer, Git and OpenSSL. Place all six signed files and signatures in a separate directory. Review the [verification script](.github/checks/release.py) before running it.

```sh
git rev-parse refs/tags/v1.2.0
python3 -IBS .github/checks/release.py /path/to/downloads
```

Expected tag commit `282f6e78c1a98bd786f268905c5b1e6dec1f294e`. To inspect later changes use the [public comparison](https://github.com/EarthSkyman/zeus-control/compare/v1.2.0...main). Main can contain newer tests and documentation. A commit or a passing test does not trigger an installed update.

For 1.1.0, use the [archived verification guide](https://github.com/EarthSkyman/zeus-control/blob/2ba6298b83a9f1c4ae0741164c4d7c3e8c102ed1/TRUST.md) and pass `v1.1.0` after the download directory. For 1.0.0, use the [v1.0.0 hashes and guide](https://github.com/EarthSkyman/zeus-control/blob/dee48c5fcb0dcdaa29898c2019e571e514cef40d/TRUST.md) and pass `v1.0.0` after the download directory to the current script.

Follow [SECURITY.md](SECURITY.md) for private reporting. Never post seeds, macaroons, credentials, invoices, recovery material, wallet files, journals or unredacted logs in a public issue.
