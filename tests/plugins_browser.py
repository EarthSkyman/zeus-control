"""Run with PYTHONPATH=. against local CLN and LND test servers."""
from shutil import which
import plugins
from playwright.sync_api import sync_playwright, expect
from test_operator_api import Operator


def exercise(browser, backend):
    fixture=Operator()
    try:
        fixture.start(backend)
        page=browser.new_page(viewport={"width":1450,"height":920})
        page.set_default_timeout(6000)
        page.on("dialog",lambda d:d.accept())
        page.on("pageerror",lambda e:print(e))
        page.add_init_script(f"sessionStorage.setItem('zc.token','{fixture.token}');localStorage.setItem('zeus.layout','advanced')")
        page.goto("http://"+fixture.host+"/")
        find=page.locator
        find("[data-tab=system]").first.click()
        find("[data-system=plugins]").click()
        page.route("https://raw.githubusercontent.com/EarthSkyman/zeus-control-plugins/main/catalog.json",
                   lambda r:r.fulfill(body=plugins.SEED,headers={"Access-Control-Allow-Origin":"*"}))
        find("#pluginRows [data-op=install]").wait_for()
        expect(find("#pluginRunner")).to_have_text("Executable plugins disabled · Isolation check passed")
        find("#pluginCheck").click()
        expect(find("#pluginNotice")).to_contain_text("Catalog already current")
        find("#pluginRows [data-op=install]").click()
        find("#pluginRows input").fill("20")
        find("#pluginRows [data-op=configure]").click()
        expect(find("#pluginRows input")).to_have_attribute("value","20")
        find("#pluginRows [data-op=enable]").click()
        find("#pluginRows [data-op=disable]").wait_for()
        page.reload()
        find("[data-tab=automation]").first.click()
        find("#pluginPanels").wait_for()
        assert "20–80%" in find("#pluginPanels").inner_text()
        find("[data-tab=system]").first.click()
        find("[data-system=plugins]").click()
        find("#pluginRows [data-op=remove]").click()
        find("#pluginRows [data-op=install]").wait_for()
        print(backend,"plugin lifecycle passed")
        page.close()
    finally:
        fixture.doCleanups()


if __name__=="__main__":
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=which("chromium"))
        for backend in ("cln","lnd"):
            exercise(browser,backend)
        browser.close()
