"""Loopback sign-in and wizard flows with local fixtures."""

from pathlib import Path
import shutil
import sys
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import access
import test_install

t = test_install.Install()
t.setUp()
try:
    t.start()
    pwd = "local-test-password"
    (t.base / "password").write_bytes(access.record(pwd, pwd))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        page = browser.new_page(viewport={"width": 360, "height": 800})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto("http://" + t.host)
        page.fill("#access", pwd)
        page.click("#auth button")
        page.locator("#login").wait_for(state="hidden")
        page.wait_for_timeout(800)
        assert page.evaluate("sessionStorage.getItem('zc.token')?.length") == 43
        assert page.evaluate("sessionStorage.getItem('zc.token')") not in [pwd, t.token]
        assert not page.locator("#login").is_visible()
        page.close()
        page = browser.new_page(viewport={"width": 360, "height": 800})
        page.on("pageerror", lambda e: errors.append(str(e)))
        state = dict(
            installed=None,
            managed=False,
            choices=[],
            backends=[dict(path="/tmp/Knots", port=28332)],
            drives=["/mnt/a", "/mnt/b"],
            linger=False,
            version="0.4.0-beta",
            latest={},
            trusted=True,
            free=32,
        )
        requests = []

        def fixture(route):
            name = route.request.url.split("/")[-1] or "wizard.html"
            if name in ("wizard.html", "wizard.js", "wizard.css"):
                return route.fulfill(path=test_install.ROOT / "static" / name)
            req = route.request.post_data_json
            requests.append(req)
            if req["action"] == "review":
                return route.fulfill(json=dict(node="fixture",target=req["version"],digest="a"*64,
                                               warnings=[],offline=[],blocks=[],schedules=[]))
            if req["action"] == "startup":
                state.update(linger=req["enabled"])
            if req["action"] == "probe":
                return route.fulfill(
                    json=dict(backend="lnd", node="fixture", version="lab", synced=True, addresses=[])
                )
            return route.fulfill(json=state)

        page.route("**/*", fixture)
        approve = True
        page.on("dialog", lambda dialog: dialog.accept() if approve else dialog.dismiss())
        page.goto("http://127.0.0.1:8791/#fixture")
        page.click("#linger")
        page.wait_for_selector("text=Enabled services start at boot.")
        page.click("#choices [data-page=lndSetup]")
        assert page.input_value("#lndForm select") == "local"
        assert page.evaluate("document.documentElement.scrollWidth<=360")
        page.click("nav [data-page=home]")
        page.click("#new")
        assert page.input_value("#backend") == "local"
        assert page.input_value("#rpcport") == "28332"
        page.select_option("#backend", "remote")
        assert page.locator("#remoteHost").is_visible()
        assert page.evaluate("document.documentElement.scrollWidth<=360")
        page.select_option("#backend", "new")
        assert not page.locator("#existing").is_visible()
        page.click("nav [data-page=home]")
        page.click("#choices [data-page=connect]")
        page.fill("#socket", "/test")
        page.click("#checkForm button")
        page.click("#identity [data-page=backup]")
        assert page.locator("#lndRecovery").is_visible()
        assert not page.locator("#clnRecovery").is_visible()
        page.select_option("#targetDrive", "/mnt/a")
        page.select_option("#keysDrive", "/mnt/b")
        assert not page.locator("#targetPath").is_visible()
        assert page.evaluate("document.documentElement.scrollWidth<=360")
        state.update(
            installed="0.4.0-beta", latest=dict(version="0.5.0-beta", checked=123)
        )
        page.click("nav [data-page=updates]")
        page.click("[data-action=latest]")
        assert not page.is_checked("#automatic")
        approve = False
        page.click("#apply")
        page.click("#installUpdate")
        assert requests[-1]["action"] == "review"
        approve = True
        page.click("#installUpdate")
        page.wait_for_function("!document.getElementById('apply').disabled")
        assert requests[-1] == dict(action="update", version="0.5.0-beta", confirm=True, digest="a"*64, acceptRisk=False)
        assert not errors, errors
        browser.close()
        print("Password, backend picker, storage, startup and update controls passed")
finally:
    t.doCleanups()
