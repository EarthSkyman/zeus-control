"""Authenticated, disposable operator fixture with automations off."""

from pathlib import Path
import sys, shutil
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import access
import test_install

t = test_install.Install()
t.setUp()
try:
    t.server.migration_evidence = dict(
        listnetworkevents={"networkevents": []},
        wait={"created":0,"updated":0},
        listhtlcs={"htlcs": []},
        listchannelmoves={"channelmoves": []},
        listclosedchannels={"closedchannels": []},
    )
    t.server.migration_evidence["askrene-listlayers"] = {"layers": []}
    t.start()
    pwd = "fake dashboard password"
    (t.base / "password").write_bytes(access.record(pwd, pwd))
    (t.base / "current" / ".preview").write_text("a" * 16)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        for width in (1440, 360):
            p = browser.new_page(viewport=dict(width=width, height=820))
            p.set_default_timeout(7000)
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.add_init_script("localStorage.setItem('zeus.layout','advanced')")
            url = "http://" + t.host
            p.goto(url)
            assert (
                p.request.post(
                    url + "/api",
                    headers={"Origin": url},
                    data={"action": "history_inventory", "node": test_install.PIN},
                ).status
                == 403
            )
            assert (
                p.request.post(
                    url + "/api",
                    headers={"Origin": url},
                    data={
                        "action": "collection_health",
                        "node": test_install.PIN,
                        "operation": "start",
                        "revision": 0,
                    },
                ).status
                == 403
            )
            p.fill("#access", pwd)
            p.click("#auth button")
            p.locator("body").filter(has_text="Fixture").wait_for()
            p.evaluate("document.querySelector('#dataNav').click()")
            p.click("#obsTab")
            assert not p.locator(".obsRow[open]").count()
            for row in ("health", "recovery", "inventory"):
                p.click(f"#{row}Row > summary")
            p.wait_for_selector("#healthAction")
            p.click("#histPreview")
            p.wait_for_selector("#histResults details")
            p.click("#histResults summary >> nth=0")
            p.click("#histResults button >> nth=0")
            p.locator("#histResults button").first.filter(has_text="First").wait_for()
            assert p.eval_on_selector("#obsPanel","e=>e.scrollWidth<=e.clientWidth+1")
            if width == 1440:
                assert "DISABLED" in p.inner_text("#healthStatus")
                p.click("#healthAction")
                p.locator("#healthAction").filter(has_text="Pause").wait_for()
            else:
                assert "PAUSED" in p.inner_text("#healthStatus")
                p.click("#healthAction")
                p.locator("#healthAction").filter(has_text="Pause").wait_for()
            p.click("#obsRefresh")
            p.wait_for_selector("#obsResults details")
            p.click("#obsResults summary >> nth=0")
            p.wait_for_selector("text=Settlement recovery")
            assert "aaaa" in p.inner_text("#obsPreview")
            assert "empty" in p.inner_text("#obsResults").lower()
            assert "with gaps" in p.inner_text("#obsResults")
            assert p.eval_on_selector("#obsPanel", "e=>e.scrollWidth<=e.clientWidth+1")
            p.eval_on_selector(
                "#obsResults summary strong", "e=>{e.textContent='long'.repeat(40)}"
            )
            assert p.eval_on_selector(
                "#obsResults summary strong",
                "e=>parseFloat(getComputedStyle(e).fontSize)<=16",
            )
            assert p.eval_on_selector("#obsPanel", "e=>e.scrollWidth<=e.clientWidth+1")
            p.click("#obsRefresh")
            p.wait_for_selector("#obsRefresh:enabled")
            assert p.locator("#obsResults details[open]").count() == 1
            p.click("#healthRefresh")
            p.locator("#healthStatus").filter(has_text="HEALTHY").wait_for()
            p.click("#healthAction")
            p.locator("#healthStatus").filter(has_text="PAUSED").wait_for()
            before = p.input_value("#recordDays")
            p.select_option("#obsDays", "7")
            p.wait_for_selector("#obsRefresh:enabled")
            p.click("#obsRefresh")
            p.click("#forwardTab")
            assert (
                p.is_visible("#recordPanel") and p.input_value("#recordDays") == before
            )
            p.evaluate("document.querySelector('[data-tab=system]').click()")
            p.click("[data-system=about]")
            p.wait_for_selector("#sysPreview")
            assert p.inner_text("#sysPreview") == p.text_content("#obsPreview")
            assert not errors, errors
            print(width, "passed")
            p.close()
        browser.close()
finally:
    t.doCleanups()
