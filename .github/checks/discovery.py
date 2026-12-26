"""One-off verification while 1.2.0 is the latest public release. No node access."""
import contextlib
import hashlib
import io
from pathlib import Path
import sys
import tempfile

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root / "prior/usr/lib/zeus-control"))
import updater

assert root.name in ("1.0.0", "1.1.0")
assert updater.control.VERSION == root.name and updater.installed() is None
updater.KEY = root.parent / "trusted.pem"
assert updater.trusted()
# signed_source() checks the version through the per-account launcher.
# Populate an empty disposable account with the original package installer.
assert Path.home() == root / "empty-home"
updater.HOME.mkdir(mode=0o700, parents=True)
with contextlib.redirect_stdout(io.StringIO()):
    updater.control.install({})
assert updater.installed() == root.name
updater.ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
release = updater.latest()["version"]
print(root.name, "discovered", release, flush=True)
assert release == "1.2.0"
with tempfile.TemporaryDirectory() as work:
    source = updater.signed_source(Path(work), release)
    assert hashlib.sha256((Path(work) / "package").read_bytes()).hexdigest() == (
        "8a6a575e5a6fc9309b31b4ac0c8b119ac93a5ad38e5937c07de33c8f72ae82d2")
    assert updater.invoke(source, "--version").strip() == release
    print(f"Verified and extracted 1.2.0 with the {root.name} updater")
