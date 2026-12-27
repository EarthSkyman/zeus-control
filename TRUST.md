# Trust and verification

Zeus Control manages a funded Lightning node. Treat the dashboard, Setup, the installer and their Linux account as trusted software with access to funds. Test on a disposable node first. No independent security audit or byte-for-byte reproduction of the installer has been established.

[Signed release](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.3.0) · [Public checks](https://github.com/EarthSkyman/zeus-control/actions/workflows/verify.yml) · [Test record](docs/validation/README.md) · [Changes](CHANGELOG.md)

## Before installing v1.3.0

1. Confirm the repository is `EarthSkyman/zeus-control`. Choose the signed installer or application archive linked in the release notes. The original 1.3.0 downloads are pinned to a [specific public download commit](https://github.com/EarthSkyman/zeus-control/tree/96d4888203703d704e72d08c1a912b3a9760fa74). GitHub's generated source ZIP and tarball have different bytes.
2. Get the [release public key](https://raw.githubusercontent.com/EarthSkyman/zeus-control/v1.3.0/packaging/release.pem). Compare its fingerprint with a copy you already trust or confirm it through an independent maintainer channel. The key, checksums and instructions here share a GitHub origin. They cannot establish the maintainer's identity on their own.
3. Put the key, chosen file and its matching `.sig` in a clean directory. On Linux, run these checks as an ordinary user before opening the installer. Replace the filename for the archive or migration tool. Stop on any mismatch.

| v1.3.0 file | SHA-256 |
| --- | --- |
| Public key in DER format | `c7852ac08842c4b5ef802d623a4347f2463ca43969a68e61086b269b838d9033` |
| `zeus-control_1.3.0_amd64.deb` | `b1fa79c269ac9690ec6f44050fce8792fedda9263070d183cba0085b7229ef3b` |
| `zeus-control_1.3.0_arm64.deb` | `5a16e454c656c017d364de345246632ca1bddc1e9b452d8b4f4d7a558f1a053c` |
| `zeus-control-1.3.0-1.aarch64.rpm` | `b2cb18e7f4a3c101e01973381efc809ce7b66b6e8c8320895af406f85db21770` |
| `zeus-control-1.3.0-1.x86_64.rpm` | `47e1f2fd7f8c9e8fea1e0280947615d7d8304f24e23ae12a880ca395a080a513` |
| `zeus-control-1.3.0.tar.gz` | `6ed53cabecd055bd2e91074fcbf77607357ecd9caab777cf9ab7ab2fa3e7c231` |
| `migrate-1.3.0.sh` | `995faafa25c04f7aec95051a0a96aa409d64172a1b9f3d728f21fa9af6f1df8c` |
| `release.pem` | `105b3ad388856fcfe12e409d6f105cc69259f806d075e5a562ddd6527c964d0b` |

```sh
file=zeus-control_1.3.0_amd64.deb
openssl pkey -pubin -in release.pem -outform DER | sha256sum
sha256sum "$file"
openssl pkeyutl -verify -pubin -inkey release.pem -rawin -in "$file" -sigfile "$file.sig"
```

A matching digest identifies the bytes. A valid Ed25519 signature ties them to the signing key. Neither check proves the code is safe. For installation and rollback follow [Setup](SETUP.md#updates-and-trust).

## What the software can do

| Boundary | What an operator should know |
| --- | --- |
| Node access | CLN uses the local RPC socket. LND uses its administrative macaroon and TLS. Both can grant the process more authority than its interface exposes. |
| Payments | The v1.3.0 adapters restrict rebalancing to self-payments. Review payment size, fee rate and total budget before enabling automation. Older input ceilings no longer apply. Opening channels, splicing and paying fees still commit or spend funds. A compromised process with native credentials could perform operations outside the interface. |
| Integrations | Start with a revocable [read-only API or MCP key](API.md). It can expose financial data. Full control can change settings and initiate spending. These restrictions apply to clients of Zeus. Safe Mode and the installer’s configuration-only `--read-only` flag do not isolate Zeus from the node. |
| Recovery | CLN backup creation reads sensitive files including `hsm_secret`. LND recovery needs the operator’s original seed and channel backup. Keep recovery keys separate from encrypted copies. Verify recovery before funding. |
| Network | Keep Setup and node interfaces local. Use SSH forwarding or the optional Tailscale dashboard link. Tailscale encrypts traffic between devices. The dashboard still requires a password. Revoking a device in Setup leaves separate gateways and SSH tunnels unchanged. Never expose the dashboard to the public internet. Setup downloads node software when needed. Update and plugin catalog checks can contact GitHub and reveal your IP. Lightning and chain software have their own peer connections. |
| Updates and plugins | Existing accounts approve application updates. Fresh Setup checks for signed stable 1.3.x patches by default. You can opt out and install the bundled dashboard. Daily checks are optional. The plugin catalog uses a separate signing key. Dashboard plugin packages are limited to defined data panels. Executable dashboard plugins are disabled. |

## Check the evidence yourself

The [workflow](.github/workflows/verify.yml) runs synthetic tests, compares every signed v1.3.0 source file against its tag, and tests both the released DEBs on amd64 and ARM64 and a fresh amd64 build with CLN and LND. The two builds can differ. The checks do not prove that the released native binaries were built from the published sources.

To repeat the signature and source checks, use a clone with the v1.3.0 tag, Python 3.11 or newer, Git and OpenSSL. Place all six signed files and signatures in a separate directory. Review the [verification script](.github/checks/release.py) before running it.

```sh
git rev-parse refs/tags/v1.3.0
python3 -IBS .github/checks/release.py /path/to/downloads
```

Expected tag commit `b49ba6a1ebcbfa6b4fbefb958100da01cbb2e173`. To inspect later changes use the [public comparison](https://github.com/EarthSkyman/zeus-control/compare/v1.3.0...main). Main can contain newer tests and documentation. A commit or a passing test does not trigger an installed update.

For 1.2.0, use the [archived verification guide](https://github.com/EarthSkyman/zeus-control/blob/03a1b191829f6862e8506f6647f2b205bf66e4d6/TRUST.md) and pass `v1.2.0` after the download directory. For 1.1.0, use the [archived verification guide](https://github.com/EarthSkyman/zeus-control/blob/2ba6298b83a9f1c4ae0741164c4d7c3e8c102ed1/TRUST.md) and pass `v1.1.0` after the download directory. For 1.0.0, use the [v1.0.0 hashes and guide](https://github.com/EarthSkyman/zeus-control/blob/dee48c5fcb0dcdaa29898c2019e571e514cef40d/TRUST.md) and pass `v1.0.0` after the download directory to the current script.

Follow [SECURITY.md](SECURITY.md) for private reporting. Never post seeds, macaroons, credentials, invoices, recovery material, wallet files, journals or unredacted logs in a public issue.
