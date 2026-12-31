# Trust and verification

Zeus Control manages a funded Lightning node. Treat the dashboard, Setup, the installer and their Linux account as trusted software with access to funds. Test on a disposable node first. No independent security audit or byte-for-byte reproduction of the installer has been established.

[Application patch](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.4.1) · [System installers](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.4.0) · [Public checks](https://github.com/EarthSkyman/zeus-control/actions/workflows/verify.yml) · [Test record](docs/validation/README.md) · [Changes](CHANGELOG.md)

## Verify the 1.4.1 application update

The 1.4.0 installers and key remain current. Setup and the dashboard verify updates automatically. For manual checks, download the three assets from [v1.4.1](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.4.1) into a separate directory. Use an independently trusted release key as described below.

```sh
sha256sum --check SHA256SUMS
openssl pkeyutl -verify -rawin -pubin -inkey release.pem -in zeus-control-1.4.1.tar.gz -sigfile zeus-control-1.4.1.tar.gz.sig
```

The expected archive SHA-256 is `d34ca4b69bb953d3217e4d7764c898c9a3e06d3c04a3bf9ca45e27b906a78702`. The [application snapshot](https://github.com/EarthSkyman/zeus-control/tree/49e545c383c7ef0539d72d681cd5c64d60b3765f) matches the signed archive. The [download mirror](https://github.com/EarthSkyman/zeus-control/tree/eb66934806553907c2589d9f25f0919dc98a1012) contains the same files.

## Before installing v1.4.0

1. Confirm the repository is `EarthSkyman/zeus-control`. Choose the signed installer or application archive linked in the release notes. Use the [release assets](https://github.com/EarthSkyman/zeus-control/releases/tag/v1.4.0) and check the digests below. GitHub's generated source ZIP and tarball have different bytes.
2. Get the [release public key](https://raw.githubusercontent.com/EarthSkyman/zeus-control/v1.4.0/packaging/release.pem). Compare its fingerprint with a copy you already trust or confirm it through an independent maintainer channel. The key, checksums and instructions here share a GitHub origin. They cannot establish the maintainer's identity on their own.
3. Put the key, chosen file and its matching `.sig` in a clean directory. On Linux, run these checks as an ordinary user before opening the installer. Replace the filename for the archive or migration tool. Stop on any mismatch.

| v1.4.0 file | SHA-256 |
| --- | --- |
| Public key in DER format | `c7852ac08842c4b5ef802d623a4347f2463ca43969a68e61086b269b838d9033` |
| `zeus-control_1.4.0_amd64.deb` | `25ca4491477fffef6af0a720998e267d3642858d8128ddc01ca07203d1be3da9` |
| `zeus-control_1.4.0_arm64.deb` | `5a638de35bff397973cb3fd089739bc25253a35bea073af8a4651dd3a14a61d2` |
| `zeus-control-1.4.0-1.aarch64.rpm` | `eb0fb28ae35da993a1636aec044d1e3cbb88dae1888230b8043e792d00f74f6b` |
| `zeus-control-1.4.0-1.x86_64.rpm` | `c6a8872402ead752f6e220966307c5cde366c6f95c21267b4f47bcc86effdf4c` |
| `zeus-control-1.4.0.tar.gz` | `19d694044fa73dbe1a93175af9db7aa991b134f798dcc005efa8907d96a5b7b4` |
| `migrate-1.4.0.sh` | `c245499939a76d2af1927af000700ea9efcc7f5367ea3a2a99f719e8f12ff572` |
| `release.pem` | `105b3ad388856fcfe12e409d6f105cc69259f806d075e5a562ddd6527c964d0b` |

```sh
file=zeus-control_1.4.0_amd64.deb
openssl pkey -pubin -in release.pem -outform DER | sha256sum
sha256sum "$file"
openssl pkeyutl -verify -pubin -inkey release.pem -rawin -in "$file" -sigfile "$file.sig"
```

A matching digest identifies the bytes. A valid Ed25519 signature ties them to the signing key. Neither check proves the code is safe. For installation and rollback follow [Setup](SETUP.md#updates-and-trust).

## What the software can do

| Boundary | What an operator should know |
| --- | --- |
| Node access | CLN uses the local RPC socket. LND uses its administrative macaroon and TLS. Both can grant the process more authority than its interface exposes. |
| Payments | The v1.4.0 adapters restrict rebalancing to self-payments. Review payment size, fee rate and total budget before enabling automation. Older input ceilings no longer apply. Opening channels, splicing and paying fees still commit or spend funds. A compromised process with native credentials could perform operations outside the interface. |
| Full Auto | CLBOSS is a separate CLN installation. It can spend funds independently of the dashboard, even in Safe Mode. Opening channels requires explicit permission and can consume nearly all available funds. Review swap, closure and peer settings before activation. |
| Integrations | Start with a revocable [read-only API or MCP key](API.md). It can expose financial data. Full control can change settings and initiate spending. These restrictions apply to clients of Zeus. Safe Mode and the installer’s configuration-only `--read-only` flag do not isolate Zeus from the node. |
| Recovery | CLN backup creation reads sensitive files including `hsm_secret`. LND recovery needs the operator’s original seed and channel backup. Keep recovery keys separate from encrypted copies. Verify recovery before funding. |
| Network | Keep Setup and node interfaces local. Use SSH forwarding or the optional Tailscale dashboard link. Tailscale encrypts traffic between devices. The dashboard still requires a password. Revoking a device in Setup leaves separate gateways and SSH tunnels unchanged. Never expose the dashboard to the public internet. Setup downloads node software when needed. Update and plugin catalog checks can contact GitHub and reveal your IP. Lightning and chain software have their own peer connections. |
| Updates and plugins | Existing accounts approve application updates. Fresh Setup checks for signed stable 1.4.x patches by default. You can opt out and install the bundled dashboard. Daily checks are optional. The plugin catalog uses a separate signing key. Dashboard plugin packages are limited to defined data panels. Executable dashboard plugins are disabled. |

## Check the evidence yourself

The [workflow](.github/workflows/verify.yml) runs synthetic tests, compares every signed v1.4.0 source file against its tag, and tests both the released DEBs on amd64 and ARM64 and a fresh amd64 build with CLN and LND. The two builds can differ. The checks do not prove that the released native binaries were built from the published sources.

To repeat the signature and source checks, use a clone with the v1.4.0 tag, Python 3.11 or newer, Git and OpenSSL. Place all six signed files and signatures in a separate directory. Review the [verification script](.github/checks/release.py) before running it.

```sh
git rev-parse refs/tags/v1.4.0
python3 -IBS .github/checks/release.py /path/to/downloads v1.4.0
```

Expected tag commit `3ffb11cc2b73183dc51eca0e2143161ab94627b5`. To inspect later changes use the [public comparison](https://github.com/EarthSkyman/zeus-control/compare/v1.4.0...main). Main can contain newer tests and documentation. A commit or a passing test does not trigger an installed update.

For 1.3.0, use the [archived verification guide](https://github.com/EarthSkyman/zeus-control/blob/093d8b7fe8359077d1b9e197d498b1c6ca31ff5a/TRUST.md) and pass `v1.3.0` after the download directory. For 1.2.0, use the [archived verification guide](https://github.com/EarthSkyman/zeus-control/blob/03a1b191829f6862e8506f6647f2b205bf66e4d6/TRUST.md) and pass `v1.2.0` after the download directory. For 1.1.0, use the [archived verification guide](https://github.com/EarthSkyman/zeus-control/blob/2ba6298b83a9f1c4ae0741164c4d7c3e8c102ed1/TRUST.md) and pass `v1.1.0` after the download directory. For 1.0.0, use the [v1.0.0 hashes and guide](https://github.com/EarthSkyman/zeus-control/blob/dee48c5fcb0dcdaa29898c2019e571e514cef40d/TRUST.md) and pass `v1.0.0` after the download directory to the current script.

Follow [SECURITY.md](SECURITY.md) for private reporting. Never post seeds, macaroons, credentials, invoices, recovery material, wallet files, journals or unredacted logs in a public issue.
