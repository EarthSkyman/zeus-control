"""Verify the selected immutable release. Never execute files from the download."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tarfile

TAG = sys.argv[2] if len(sys.argv) > 2 else "v1.4.1"
COMMIT = {
    "v1.4.1": "49e545c383c7ef0539d72d681cd5c64d60b3765f",
    "v1.4.0": "3ffb11cc2b73183dc51eca0e2143161ab94627b5",
    "v1.3.0": "b49ba6a1ebcbfa6b4fbefb958100da01cbb2e173",
    "v1.2.0": "282f6e78c1a98bd786f268905c5b1e6dec1f294e",
    "v1.0.0": "ebd0bd44d714da59f900fc0354ecee79c82969ab",
    "v1.1.0": "6d8ee0c3dfe97a9fadf758230b8fc83770162aec",
}[TAG]
KEY = Path("packaging/release.pem")
FINGERPRINT = "c7852ac08842c4b5ef802d623a4347f2463ca43969a68e61086b269b838d9033"
SOURCE = f"zeus-control-{TAG[1:]}.tar.gz"
DIGESTS = {
    "v1.4.1": {
        "zeus-control-1.4.1.tar.gz": "d34ca4b69bb953d3217e4d7764c898c9a3e06d3c04a3bf9ca45e27b906a78702",
    },
    "v1.4.0": {
        "zeus-control_1.4.0_amd64.deb": "25ca4491477fffef6af0a720998e267d3642858d8128ddc01ca07203d1be3da9",
        "zeus-control_1.4.0_arm64.deb": "5a638de35bff397973cb3fd089739bc25253a35bea073af8a4651dd3a14a61d2",
        "zeus-control-1.4.0-1.aarch64.rpm": "eb0fb28ae35da993a1636aec044d1e3cbb88dae1888230b8043e792d00f74f6b",
        "zeus-control-1.4.0-1.x86_64.rpm": "c6a8872402ead752f6e220966307c5cde366c6f95c21267b4f47bcc86effdf4c",
        "zeus-control-1.4.0.tar.gz": "19d694044fa73dbe1a93175af9db7aa991b134f798dcc005efa8907d96a5b7b4",
        "migrate-1.4.0.sh": "c245499939a76d2af1927af000700ea9efcc7f5367ea3a2a99f719e8f12ff572"
    },
    "v1.3.0": {
        "zeus-control_1.3.0_amd64.deb": "b1fa79c269ac9690ec6f44050fce8792fedda9263070d183cba0085b7229ef3b",
        "zeus-control_1.3.0_arm64.deb": "5a16e454c656c017d364de345246632ca1bddc1e9b452d8b4f4d7a558f1a053c",
        "zeus-control-1.3.0-1.aarch64.rpm": "b2cb18e7f4a3c101e01973381efc809ce7b66b6e8c8320895af406f85db21770",
        "zeus-control-1.3.0-1.x86_64.rpm": "47e1f2fd7f8c9e8fea1e0280947615d7d8304f24e23ae12a880ca395a080a513",
        "zeus-control-1.3.0.tar.gz": "6ed53cabecd055bd2e91074fcbf77607357ecd9caab777cf9ab7ab2fa3e7c231",
        "migrate-1.3.0.sh": "995faafa25c04f7aec95051a0a96aa409d64172a1b9f3d728f21fa9af6f1df8c"
    },
    "v1.0.0": {
        "zeus-control_1.0.0_amd64.deb": "9843adff8e439701b2f987e862c855e304837a8b4a81835e3392603d79d3ae86",
        "zeus-control-1.0.0.tar.gz": "67e527a0605739f5880c5c1e148253a97dd33e32ecfdbdb32c271705c6b379da",
        "migrate-1.0.0.sh": "ae7888dfd756033fa8d2bb325249befdf81cd23728eac2e4b926739a30db66fe",
    },
    "v1.1.0": {
        "zeus-control_1.1.0_amd64.deb": "4191a1f512a4228fdf236822515bc8f9a93b38f722a514c0ac264d3e556a097c",
        "zeus-control_1.1.0_arm64.deb": "1284f1f08753997967e130af4fb21e193ff3049acadba8206ed495a57e93470e",
        "zeus-control-1.1.0-1.aarch64.rpm": "ac1e26675589961961f6e034a68cbe33bc86988044f9569c713a0a86f3a6c054",
        "zeus-control-1.1.0-1.x86_64.rpm": "818750ca35625b939fc7de6d719486f9add6075274ccc3808ebecb75145d62f7",
        "zeus-control-1.1.0.tar.gz": "530cee8777a264d9fff96b30c5c8776d31f7fb7ea156e8ffe5dc5d59e11ec7c8",
        "migrate-1.1.0.sh": "09542c82d14ca5e403de858dc56aa89986c23176302722870ba72933b6453cb9"
    },
    "v1.2.0": {
        "zeus-control_1.2.0_amd64.deb": "6bb310bdc4f72c63fa1be2d22d7c28e2965bd488931c356bf68e4e3a00224122",
        "zeus-control_1.2.0_arm64.deb": "cca4426a90f84252382927e148ba8e9b660ab3b213fca3e88981f6f4c7e0248b",
        "zeus-control-1.2.0-1.aarch64.rpm": "55da98fb42d40fe0c3d8162e3552a095d23a5e7e961866d20cbfe67e90f84d0f",
        "zeus-control-1.2.0-1.x86_64.rpm": "70942913b4ebb984329154b016d0dd69a7d5c5f25a62e8734d4c20c04d071438",
        "zeus-control-1.2.0.tar.gz": "8a6a575e5a6fc9309b31b4ac0c8b119ac93a5ad38e5937c07de33c8f72ae82d2",
        "migrate-1.2.0.sh": "6310843d9e3831779e174d9755ec111e4a30b8b10ad117cae48f35cc8595cd54"
    },
}[TAG]


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def verify(folder):
    def run(*args):
        return subprocess.check_output(args)
    require(run("git", "rev-parse", "refs/tags/" + TAG).decode().strip() == COMMIT,
            "Unexpected tag revision")
    der = run("openssl", "pkey", "-pubin", "-in", KEY, "-outform", "DER")
    require(hashlib.sha256(der).hexdigest() == FINGERPRINT, "Key fingerprint mismatch")
    for name, digest in DIGESTS.items():
        path = folder / name
        with path.open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == digest,
                    "Digest mismatch for " + name)
        run("openssl", "pkeyutl", "-verify", "-rawin", "-pubin", "-inkey", KEY,
            "-in", path, "-sigfile", folder / (name + ".sig"))
        print("SHA-256 and signature verified", name)

    expected = set(run("git", "ls-tree", "-r", "--name-only", COMMIT).decode().splitlines())
    with tarfile.open(folder / SOURCE) as archive:
        for member in archive:
            if member.isdir():
                continue
            prefix, _, name = member.name.partition("/")
            require(prefix == SOURCE.removesuffix(".tar.gz") and member.isfile() and name in expected,
                    "Unexpected or duplicate entry")
            require(archive.extractfile(member).read() == run("git", "show", COMMIT + ":" + name),
                    "Source mismatch for " + name)
            expected.remove(name)
    require(not expected, "Missing source files")
    print("Every source file matches", TAG)


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
