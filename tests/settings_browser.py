"""Exercise enabling settings in a real browser with disposable CLN fixtures."""
from pathlib import Path
import shutil
import sys
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import access
import test_install


def exercise(browser, host_for, advanced):
    t = test_install.Install()
    t.setUp()
    try:
        t.start()
        target = Path(t.env["HOME"])/".lightning/bitcoin/config"
        t.server.configs = {"lightning-dir": dict(value_str=str(target.parent.parent))}
        password = "temporary dashboard password"
        (t.base/"password").write_bytes(access.record(password, password))
        page = browser.new_page(viewport={"width": 1440 if advanced else 360, "height": 850})
        page.set_default_timeout(7000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto("http://" + host_for(t.host))
        page.fill("#access", password)
        if advanced:
            page.check("#remember")
        page.click("#auth button")
        page.locator("body").filter(has_text="Fixture").wait_for()
        page.click("#mode" if advanced else "#settingsToggle")
        page.click('[data-tab="settings"]')
        page.click("#enableClnSettings")
        assert test_install.PIN in page.inner_text("#settingsNode")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert page.evaluate("settingsDialog.scrollWidth <= settingsDialog.clientWidth")
        page.fill("#settingsPassword", password)
        page.click("#settingsCancel")
        page.click("#enableClnSettings")
        assert not page.input_value("#settingsPassword")
        page.fill("#settingsPassword", password+"x")
        page.click("#settingsConfirm")
        page.locator("#settingsError").filter(has_text="Check your dashboard password").wait_for()
        assert not page.input_value("#settingsPassword") and not target.exists()
        page.wait_for_timeout(1200)
        page.fill("#settingsPassword", password)
        page.click("#settingsConfirm")
        page.locator("#bundleList").filter(has_text="Bundled plugins").wait_for()
        assert page.is_hidden("#enableClnSettings") and page.is_hidden("#settingsDialog")
        assert page.is_disabled("#restart") and target.read_text().count("include ") == 1
        assert not errors, errors
        page.context.close()
        print("Desktop Advanced" if advanced else "Mobile Simple", "passed")
    finally:
        t.doCleanups()


def run(host_for):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        for advanced in (False, True):
            exercise(browser, host_for, advanced)
        browser.close()


if __name__ == "__main__":
    run(lambda host: host)
