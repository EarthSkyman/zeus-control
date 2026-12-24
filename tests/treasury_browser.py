"""Optional offline UI regression check. Run with Playwright and Chromium installed."""
from pathlib import Path
from shutil import which

from playwright.sync_api import sync_playwright


def exercise(browser, root):
    page = browser.new_page(viewport={"width": 1520, "height": 860})
    page.set_default_timeout(4000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def fixture(route):
        name = route.request.url.split("/")[-1] or "index.html"
        if name in ("app.js", "app.css", "index.html"):
            return route.fulfill(path=root / name)
        return route.fulfill(status=503, json={"error": "Offline fixture"})

    page.route("**/*", fixture)
    page.add_init_script("sessionStorage.setItem('zc.token','fixture')")
    page.goto("http://localhost:8790/")
    find = page.locator
    page.evaluate("""() => {
      data={sync:false,safe:false,node:'fixture',channels:[],wallet:[],pending:true,activating:1,
        peers:[],history:[],excluded:[],invoices:[],forwards:{},address:'fixture',caps:{},
        manage_options:true,can_restart:true,settings:[],bundled:[],earnings:{
          revenue:12000,known:[[10,12000,3000,9000]],history:[[10,12000,null,null]],
          uncertain:true,bookkeeperUnavailable:true,missing:['SQL'],partial:['opening']}};
      last=Date.now();
      receive();
      preferences();
      buttons();
    }""")
    assert find("#treasury").get_by_text("SQL unavailable", exact=False).count()==1
    assert "Estimated net" in find("#treasury").text_content()
    assert not find("#restart").is_disabled()
    page.evaluate("() => {data.safe=true;buttons()}")
    assert find("#restart").is_disabled()
    page.evaluate("() => {data.safe=false;data.caps.lnd=true;preferences();buttons()}")
    assert find("#restart").text_content()=="Restart LND" and not find("#restart").is_disabled()
    page.evaluate("() => {data.can_restart=false;buttons()}")
    assert find("#restart").is_disabled()
    page.evaluate("() => {document.getElementById('earningsPeriod').click()}")
    find("#earningsStart").fill("2025-01-02")
    find("#accept").click()
    assert page.evaluate("earningsSince")==1735776000
    assert not errors, errors
    page.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=which("chromium"))
        for folder in ("static",):
            exercise(browser, Path(__file__).resolve().parents[1] / folder)
            print(folder, "Treasury passed")
        browser.close()
