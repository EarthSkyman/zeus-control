"""One-off verification while 1.1.0 is the latest public release. No node access."""
import contextlib
import hashlib
import io
from pathlib import Path
import sys
import tempfile

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root / "prior/usr/lib/zeus-control"))
import updater

assert updater.control.VERSION == "1.0.0" and updater.installed() is None
updater.KEY = root / "trusted.pem"
assert updater.trusted()
# signed_source() checks the version through the per-account launcher.
# Populate an empty disposable account with the original package installer.
assert Path.home() == root / "empty-home"
updater.HOME.mkdir(mode=0o700, parents=True)
with contextlib.redirect_stdout(io.StringIO()):
    updater.control.install({})
assert updater.installed() == "1.0.0"
updater.ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
release = updater.latest()["version"]
print("1.0.0 discovered", release, flush=True)
assert release == "1.1.0"
with tempfile.TemporaryDirectory() as work:
    source = updater.signed_source(Path(work), release)
    assert hashlib.sha256((Path(work) / "package").read_bytes()).hexdigest() == (
        "530cee8777a264d9fff96b30c5c8776d31f7fb7ea156e8ffe5dc5d59e11ec7c8")
    assert updater.invoke(source, "--version").strip() == release
    print("Verified and extracted 1.1.0 with the 1.0.0 updater")
