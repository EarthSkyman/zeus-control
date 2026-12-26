import os
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import provision as p
import updater
import vault


class Setup(unittest.TestCase):
    def setUp(self):
        # Match the operator process even in containers with a permissive umask.
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for mod in (vault, updater, p):
            self.patch(mod, "ROOT", self.root)
        self.patch(vault, "POLICY", self.root / "plan")
        self.patch(updater, "HOME", self.root / "dashboard")

    def patch(self, mod, key, value):
        handle = patch.object(mod, key, value)
        handle.start()
        self.addCleanup(handle.stop)

    def test_network(self):
        direct = p.config(dict(alias="Node", ipv4="8.8.8.8", ipv6="2606:4700:4700::1111", tor=True))
        self.assertIn("announce-addr=[2606:4700:4700::1111]:9735", direct)
        self.assertIn("addr=statictor:", direct)
        self.assertNotIn("always-use-proxy", direct)
        tor = p.config(dict(alias="Node", tor=True))
        self.assertIn("always-use-proxy", tor)
        self.assertNotIn("0.0.0.0", tor)
        for values in [
            dict(alias="x\nplugin=bad"),
            dict(alias="node", ipv4="127.0.0.1"),
            dict(alias="node", ipv6="::"),
        ]:
            with self.assertRaises(ValueError):
                p.config(values)

    def test_download_tamper(self):
        self.patch(p, "CACHE", self.root)
        with patch.object(p, "download", return_value=b"wrong"):
            with self.assertRaisesRegex(ValueError, "checksum"):
                p.binaries(self.root)
        self.assertFalse(any((self.root / name).exists() for name in p.sources()))

    def test_update_metadata(self):
        data = [
            dict(tag_name=t, draft=d)
            for t, d in [
                ("v0.2.0-beta", False),
                ("v2.0.0", True),
                ("v1.10.0-beta", False),
                ("v1.9.0-beta", False),
                ("bad", False),
            ]
        ]
        with patch.object(updater, "download", return_value=json.dumps(data)):
            self.assertEqual(updater.latest()["version"], "1.10.0-beta")
        with self.assertRaises(ValueError):
            updater.version("0.4.0/../../bin")

    def test_patch_line(self):
        rows = [dict(tag_name="v"+v, draft=False, prerelease=False)
                for v in ("1.1.0", "1.1.10", "1.1.2", "1.2.0", "1.1.11-beta",
                          "0.9.9", "2.0.0", "1.1.12", "1.1.13")]
        rows[-1]["draft"] = True
        rows[-2]["prerelease"] = True
        self.patch(updater.control, "VERSION", "1.1.0")
        with patch.object(updater, "download", return_value=json.dumps(rows)):
            self.assertEqual(updater.latest_patch(), "1.1.10")
        with patch.object(updater, "download", return_value=json.dumps(rows[:1])):
            self.assertIsNone(updater.latest_patch())

    def test_fresh_bundle(self):
        self.patch(updater, "trusted", lambda: True)
        with patch.object(updater, "download", side_effect=OSError) as get, patch.object(updater, "invoke") as call:
            updater.install_fresh(False, "--read-only")
            get.assert_not_called()
            call.assert_called_once_with(updater.control.BASE, "install", "--read-only")
            self.assertIn("unavailable", updater.install_fresh(True))
            self.assertEqual(get.call_count, 1)
            updater.HOME.mkdir()
            (updater.HOME / "config.json").touch()
            with self.assertRaisesRegex(ValueError, "already configured"):
                updater.install_fresh(True)
            self.assertEqual(call.call_count, 2)

    def test_fresh_failure_never_retries(self):
        self.patch(updater, "trusted", lambda: True)
        self.patch(updater, "latest_patch", lambda: "1.1.3")
        self.patch(updater.control, "VERSION", "1.1.0")
        with patch.object(updater, "signed_source", side_effect=ValueError("signature")), patch.object(updater, "invoke") as call:
            with self.assertRaisesRegex(ValueError, "verify"):
                updater.install_fresh(True)
            call.assert_not_called()
        self.patch(updater, "signed_source", lambda *_: self.root)
        (self.root / "control.py").write_text("UPDATE_FORMAT = 2")
        for actual in ("1.1.2", "1.1.3"):
            with patch.object(updater, "invoke", return_value=actual) as call:
                with self.assertRaisesRegex(ValueError, "verify"):
                    updater.install_fresh(True)
                call.assert_called_once_with(self.root, "--version")
        (self.root / "control.py").write_text("UPDATE_FORMAT = 1")
        with patch.object(updater, "invoke", side_effect=["1.1.3", ValueError("install failed")]) as call:
            with self.assertRaisesRegex(ValueError, "install failed"):
                updater.install_fresh(True)
            self.assertEqual(call.call_count, 2)

    def test_verification(self):
        # Ephemeral test key only. No signing material is shipped with Zeus.
        priv = self.root / "sk"
        pub = self.root / "pk"
        p.run("openssl", "genpkey", "-algorithm", "ED25519", "-out", priv)
        p.run("openssl", "pkey", "-in", priv, "-pubout", "-out", pub)
        self.patch(updater, "KEY", pub)
        self.patch(updater, "installed", lambda: "0.3.0-beta")
        with patch.object(updater, "trusted", return_value=True):
            for mode in ("valid", "bad", "unsafe"):
                dest = self.root / mode
                dest.mkdir()
                archive = self.root / "release"
                with tarfile.open(archive, "w:gz") as f:
                    member = tarfile.TarInfo(
                        "zeus-control-0.4.0-beta/" + ("../unsafe" if mode == "unsafe" else "control.py")
                    )
                    member.size = 3
                    f.addfile(member, io.BytesIO(b"abc"))
                sig = p.run("openssl", "pkeyutl", "-sign", "-inkey", priv, "-rawin", "-in", archive)
                with patch.object(
                    updater,
                    "download",
                    side_effect=[sig, archive.read_bytes() + (b"x" if mode == "bad" else b"")],
                ):
                    if mode == "valid":
                        result = updater.signed_source(dest, "0.4.0-beta")
                        self.assertEqual((result / "control.py").read_bytes(), b"abc")
                    else:
                        with self.assertRaises(ValueError):
                            updater.signed_source(dest, "0.4.0-beta")

    @unittest.skipUnless(Path("/usr/bin/age").exists(), "Debian age dependency")
    def test_recovery(self):
        src = self.root / "source"
        dest = self.root / "backups"
        keys = self.root / "keys"
        out = self.root / "export"
        for directory in (src, dest, keys, out):
            p.private(directory)
        for name in vault.FILES:
            p.save(src / name, os.urandom(96))
        pin = "02" + "d" * 64
        with (
            patch.object(p.bridge, "credentials", return_value=(os.getpid(), os.getuid())),
            patch.object(p.bridge, "bounded_request", return_value={}),
            patch.object(p.bridge, "check_node"),
            patch.object(Path, "samefile", return_value=True),
        ):
            with self.assertRaises(ValueError):
                vault.configure(src / "lightning-rpc", pin, dest, dest)
            plan = vault.configure(src / "lightning-rpc", pin, dest, keys)
        self.assertTrue(vault.check()["current"])
        p.save(src / "emergency.recover", os.urandom(104))
        self.assertFalse(vault.check()["current"])
        updated = vault.check(refresh=True)
        self.assertNotEqual(updated["filename"], plan["filename"])
        archive = dest / updated["filename"]
        recovered = vault.recover(archive, keys, out)
        for name in vault.FILES:
            self.assertEqual(
                (Path(recovered["directory"]) / name).read_bytes(), (src / name).read_bytes()
            )
        archive.write_bytes(archive.read_bytes()[:-2])
        with self.assertRaises(ValueError):
            vault.check(refresh=True)
        with self.assertRaises(ValueError):
            vault.recover(archive, keys, out)
