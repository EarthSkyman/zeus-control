"""Exercise the installed dashboard with a real, disposable browser profile."""
from pathlib import Path
import shutil
import sys
import tempfile
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import access
import test_install

t = test_install.Install()
t.setUp()
try:
    t.start()
    pwd = "fake dashboard password"
    (t.base / "password").write_bytes(access.record(pwd, pwd))
    with tempfile.TemporaryDirectory() as profile, sync_playwright() as pw:
        for step in ("ordinary", "remember", "reopen", "forgotten"):
            browser = pw.chromium.launch_persistent_context(
                profile, executable_path=shutil.which("chromium"))
            page = browser.pages[0]
            page.set_default_timeout(20000)
            page.goto("http://" + t.host)
            if step != "reopen":
                page.wait_for_selector("#login")
                assert not page.is_checked("#remember")
                if step != "forgotten":
                    page.fill("#access", pwd)
                    if step == "remember":
                        page.check("#remember")
                    page.click("#auth button")
            if step != "forgotten":
                page.wait_for_selector("#login", state="hidden")
                page.locator('body').filter(has_text='Fixture').wait_for()
                assert pwd not in page.evaluate("JSON.stringify(localStorage)")
            if step == "reopen":
                page.click("#settingsToggle")
                page.click('[data-tab="settings"]')
                page.click("#signOut")
                page.wait_for_selector("#login")
            page.close()
            browser.close()
            print(step, "passed")
finally:
    t.doCleanups()
