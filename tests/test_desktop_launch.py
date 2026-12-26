"""A foreground browser can wait for the page before it exits."""
import os
import select
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


@unittest.skipIf(os.getuid() == 0, "Setup requires a non-root operator")
class DesktopLaunch(unittest.TestCase):
    def test_browser_can_load_setup_before_returning(self):
        wizard = Path(__file__).resolve().parents[1] / "wizard.py"
        with tempfile.TemporaryDirectory() as home:
            browser = Path(home) / "browser.py"
            browser.write_text("""
import sys
from urllib.request import urlopen
with urlopen(sys.argv[1].split('#')[0], timeout=6) as page:
    print('loaded' if b'Zeus Control' in page.read() else 'wrong page', flush=True)
""")
            env = dict(os.environ, HOME=home, BROWSER=f"{sys.executable} -I {browser} %s")
            with subprocess.Popen([sys.executable, "-IBS", str(wizard), "--port", "0"],
                                  env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as setup:
                try:
                    self.assertTrue(select.select([setup.stdout], [], [], 10)[0], "Browser blocked")
                    self.assertEqual(setup.stdout.readline(), b"loaded\n")
                finally:
                    setup.terminate()
