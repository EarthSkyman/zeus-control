"""Verify the immutable 1.0.0 baseline. Never execute files from the download."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tarfile

TAG = "v1.0.0"
COMMIT = "ebd0bd44d714da59f900fc0354ecee79c82969ab"
KEY = Path("packaging/release.pem")
FINGERPRINT = "c7852ac08842c4b5ef802d623a4347f2463ca43969a68e61086b269b838d9033"
DEB = "zeus-control_1.0.0_amd64.deb"
SOURCE = "zeus-control-1.0.0.tar.gz"
DIGESTS = {
    DEB: "9843adff8e439701b2f987e862c855e304837a8b4a81835e3392603d79d3ae86",
    SOURCE: "67e527a0605739f5880c5c1e148253a97dd33e32ecfdbdb32c271705c6b379da",
    "migrate-1.0.0.sh": "ae7888dfd756033fa8d2bb325249befdf81cd23728eac2e4b926739a30db66fe",
}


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
            require(prefix == "zeus-control-1.0.0" and member.isfile() and name in expected,
                    "Unexpected or duplicate entry")
            require(archive.extractfile(member).read() == run("git", "show", COMMIT + ":" + name),
                    "Source mismatch for " + name)
            expected.remove(name)
    require(not expected, "Missing source files")
    print("Every source file matches", TAG)


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
