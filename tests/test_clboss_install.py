"""No downloads, sudo calls or system writes."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import control
import full_auto
import install_clboss as setup


class Setup(unittest.TestCase):
    def test_release_payload(self):
        self.assertIn("install_clboss.py", control.FILES)
        self.assertIn("clboss-xbt.patch", control.FILES)
        self.assertEqual(str(setup.PLUGIN), full_auto.PLUGIN)
        setup.verify(control.BASE / "clboss-xbt.patch", setup.PATCH_SHA)
        for distro in ("debian", "ubuntu", "fedora"):
            self.assertIn("patch", setup.dependencies(distro))
        with self.assertRaises(ValueError):
            setup.dependencies("unknown")

    def test_refuse_root_existing_file_or_bad_digest(self):
        with patch("os.geteuid", return_value=0), self.assertRaisesRegex(ValueError, "without sudo"):
            setup.main()
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "existing"
            path.write_bytes(b"test")
            with self.assertRaisesRegex(ValueError, "already exists"):
                setup.check_target(path)
            with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
                setup.verify(path, setup.SOURCE_SHA)
            setup.verify(path, hashlib.sha256(b"test").hexdigest())

    def test_cancel_before_network_or_sudo(self):
        with patch("os.geteuid", return_value=1000), patch.object(setup, "check_target"), \
             patch("platform.freedesktop_os_release", return_value={"ID":"debian"}), \
             patch("builtins.input", return_value=""), patch("builtins.print"), \
             patch("urllib.request.urlopen") as fetch, patch("subprocess.run") as run:
            setup.main()
        fetch.assert_not_called()
        run.assert_not_called()
