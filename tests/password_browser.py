"""Change a disposable dashboard password in both layouts."""
from pathlib import Path
import shutil
import sys
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import access
import test_install


def exercise(browser, host, advanced):
    page = browser.new_page(viewport={"width": 1440 if advanced else 390, "height": 900})
    page.set_default_timeout(20000)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto("http://" + host)
    old, new = "old fixture password", "replacement fixture password"
    page.fill("#access", old)
    if advanced:
        page.check("#remember")
    page.click("#auth button")
    page.locator("body").filter(has_text="Fixture").wait_for()
    page.click("#mode" if advanced else "#settingsToggle")
    page.click('[data-tab="system"]')
    page.click('[data-system="password"]')
    page.fill("#currentPassword", old)
    page.click('[data-system="updates"]')
    page.click('[data-system="password"]')
    assert not page.input_value("#currentPassword")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.fill("#currentPassword", old)
    page.fill("#newPassword", new)
    page.fill("#confirmPassword", new + "x")
    page.click("#sysPassword button")
    assert "do not match" in page.inner_text("#passwordError")
    # Hold two API responses from the old session across password rotation.
    page.evaluate("""() => {
        const original = window.fetch;
        window.staleAuth = [];
        try {
            for(let i=0;i<2;i++){
                let release;
                window.fetch=()=>new Promise(resolve=>{release=resolve});
                const done=call('view').then(()=>false,()=>true);
                window.staleAuth.push(()=>{release(new Response('',{status:403}));return done});
            }
        }finally{window.fetch=original}
    }""")
    page.fill("#confirmPassword", new)
    page.click("#sysPassword button")
    page.wait_for_selector("#login")
    page.locator("#authHint").filter(has_text="Password changed").wait_for()
    assert page.evaluate("window.staleAuth[0]()")
    assert "Password changed" in page.inner_text("#authHint")
    assert page.evaluate("!localStorage['zc.device'] && !sessionStorage['zc.token']")
    assert not page.input_value("#newPassword")
    page.fill("#access", new)
    page.click("#auth button")
    page.wait_for_selector("#login", state="hidden")
    assert page.evaluate("window.staleAuth[1]()")
    assert page.evaluate("Boolean(token) && !document.getElementById('login').open")
    assert not errors, errors
    page.context.close()
    print("Desktop Advanced" if advanced else "Mobile Simple", "passed")


def run(host_for):
    t = test_install.Install()
    t.setUp()
    try:
        t.start()
        host = host_for(t.host)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
            for advanced in (False, True):
                old = "old fixture password"
                (t.base / "password").write_bytes(access.record(old, old))
                exercise(browser, host, advanced)
            browser.close()
    finally:
        t.doCleanups()


if __name__ == "__main__":
    run(lambda host: host)
