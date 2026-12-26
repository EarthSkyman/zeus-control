"""Managed platform selection and cross-package guardrails."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import provision


class Platforms(unittest.TestCase):
    def test_pins(self):
        for distro, version, abi in (
            ("debian", "13", "24.04"), ("ubuntu", "24.04", "24.04"),
            ("ubuntu", "26.04", "26.04"), ("fedora", "44", "24.04"),
        ):
            for cpu, arch in (("x86_64", "amd64"), ("aarch64", "arm64")):
                with self.subTest(distro=distro, version=version, cpu=cpu), patch.object(
                    provision.platform, "freedesktop_os_release",
                    return_value=dict(ID=distro, VERSION_ID=version)
                ), patch.object(provision.platform, "machine", return_value=cpu):
                    assets = provision.sources()
                    cln, knots = assets
                    self.assertTrue(cln.endswith(f"Ubuntu-{abi}-{arch}.tar.xz"))
                    self.assertTrue(knots.endswith(f"{cpu}-linux-gnu.tar.gz"))
                    for repo, digest in assets.values():
                        self.assertRegex(digest, "^[0-9a-f]{64}$")
                        self.assertIn("/releases/download/", repo)
        pins = list(provision.CLN_SHA256.values()) + [v[1] for v in provision.KNOTS_SHA256.values()]
        self.assertEqual(len(set(pins)), 6)

    def test_unknown_platform_fails_before_download(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(provision, "download") as fetch:
            for cpu, distro in [("i686", "debian"), ("x86_64", "unknown")]:
                with patch.object(provision.platform, "machine", return_value=cpu), patch.object(
                    provision.platform, "freedesktop_os_release",
                    return_value=dict(ID=distro, VERSION_ID="13")
                ), self.assertRaisesRegex(ValueError, "Managed setup"):
                    provision.binaries(Path(tmp))
            fetch.assert_not_called()

    def test_package_architecture(self):
        root = Path(__file__).resolve().parents[1]
        for cpu, pair in [("aarch64", "arm64 aarch64"), ("arm64", "arm64 aarch64"),
                          ("x86_64", "amd64 x86_64"), ("amd64", "amd64 x86_64"), ("armv7l", None)]:
            check = subprocess.run(["sh", "-ec", '. ./packaging/arch.sh; echo "$TARGET_ARCH $RPM_ARCH"'],
                                   cwd=root, env=dict(os.environ, TARGET_ARCH=cpu),
                                   capture_output=True, text=True)
            self.assertEqual(check.returncode == 0, bool(pair))
            if pair:
                self.assertEqual(check.stdout.strip(), pair)
