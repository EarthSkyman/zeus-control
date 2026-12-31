"""Authenticated fixture. No node calls, signing or external network."""
from pathlib import Path
from shutil import which

from playwright.sync_api import sync_playwright


def exercise(browser, lnd, width):
    root = Path(__file__).resolve().parents[1] / "static"
    page = browser.new_page(viewport={"width":width, "height":840})
    page.set_default_timeout(8000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    job = dict(kind="open", phase="uncertain", id="a"*32, created=1730000000,
               status="pending", message="Unknown funding <script>", details=[], done=0, count=1)
    view = dict(node="fixture", alias="Test", version="fixture", height=1, sync=True, safe=True,
                caps=dict(lnd=lnd),channels=[], peers=[], wallet=[], invoices=[], forwards={},
                history=[job], address="wallet", pending=True, excluded=[], hold=job["message"],
                operation_issues=[dict(job,scope="blocking",references=["<peer>", "b"*66],
                                       next_step="Check funding. Do not resubmit.")])
    offline = True
    def fixture(route):
        name = route.request.url.split("/")[-1] or "index.html"
        if name in ("app.js", "app.css", "index.html"):
            return route.fulfill(path=root/name)
        if name == "api":
            req = route.request.post_data_json
            if req["action"] == "view":
                return route.fulfill(json={"error":"Node unreachable"} if offline else view)
            if req["action"] == "decision_history" and req["operation"] == "status":
                return route.fulfill(json=dict(decisions=dict(enabled=False, running=False)))
            if req["action"] == "system" and req["operation"] == "status":
                return route.fulfill(json=dict(version="review", managed=True, trusted=True,
                                               backup=True, latest={}, progress={}))
            errors.append(req["action"])
        return route.fulfill(status=503, json={"error":"Unavailable"})

    page.route("**/*", fixture)
    page.add_init_script("sessionStorage.setItem('zc.token','fixture')")
    page.goto("http://localhost:8790/")
    f = page.locator
    f("#alert button").click()
    f("#sysInstalled").filter(has_text="review").wait_for()
    f('[data-system="recovery"]').click()
    assert "Verify the backend" in f("#sysRecoveryText").inner_text()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    offline = False
    page.evaluate("refresh()")
    page.wait_for_function("document.getElementById('sysRecoveryText').textContent.includes('"+("LND" if lnd else "CLN")+"')")
    f("#alert button").filter(has_text="View problems").click()
    f("#problems .problem").wait_for()
    assert "Do not resubmit" in f("#problems").inner_text()
    assert job["id"] in f("#problems").inner_text()
    assert f("#problems script, #problems peer").count()==0 and "<peer>" in f("#problems").inner_text()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    f("[data-inspect]").click()
    assert f("#treasury [data-receipt][open]").count()==1
    assert "Equity unavailable" in f("#treasury").inner_text()
    assert f("#createInvoice").is_disabled()
    page.evaluate("refresh()")
    assert f("#treasury [data-receipt][open]").count()==1
    view.update(history=[], pending=False, operation_issues=[], hold=None)
    page.evaluate("refresh()")
    assert f("#alert").is_hidden() and f("#createInvoice").is_enabled()
    offline = True
    page.evaluate("refresh()")
    assert f("#createInvoice").is_disabled()
    assert not errors,errors
    page.close()


with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=which("chromium"))
    for backend in [False, True]:
        for width in [390,1440]:
            exercise(browser,backend,width)
    print("CLN and LND recovery, receipt navigation, refresh and resolution passed")
