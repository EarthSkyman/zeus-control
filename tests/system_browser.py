"""Both layouts use the authenticated dashboard endpoint. No live installs."""
import shutil
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import test_install

t = test_install.Install()
t.setUp()
try:
    t.start()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        for advanced, width in [(False,390),(True,1440),(False,1440)]:
            p = browser.new_page(viewport={"width":width,"height":920})
            p.set_default_timeout(5000)
            operations = []
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.on("dialog", lambda d: d.accept())
            p.add_init_script("sessionStorage.setItem('zc.token',"+repr(t.token)+")")
            def respond(route):
                req=route.request.post_data_json
                if req["action"] != "system":
                    return route.continue_()
                op=req["operation"]
                operations.append(op)
                latest=dict(checked=1000,version="1.0.0")
                report=dict(target="1.0.0",node="fixture",warnings=["Held payment <b>"],offline=["peer"],
                            blocks=["Unverified funding"] if op=="review" and advanced else [],digest="a"*64,schedules=["Advanced"] if op=="review" else [])
                reply=dict(status=dict(latest={},progress={},managed=True,trusted=True,backup=True,version="0.6.2-beta"),
                           check=latest,review=report,pause=report,install=dict(started=True),
                           verifyBackup=dict(saved=1000,current=True))[op]
                if op=="install":
                    assert req["confirm"] and req["acceptRisk"] and req["digest"]==report["digest"]
                return route.fulfill(json=reply)
            p.route("**/api",respond)
            p.goto("http://"+t.host)
            p.locator("body").filter(has_text="Fixture").wait_for()
            if advanced:
                p.click("#mode")
                assert not p.is_visible("#settingsToggle")
            else:
                assert not p.is_visible("#settingsLinks")
                p.press("#settingsToggle","ArrowDown")
                assert p.is_visible("#settingsLinks")
                p.keyboard.press("Escape")
                assert not p.is_visible("#settingsLinks")
                p.click("#settingsToggle")
                p.click("#title")
                assert not p.is_visible("#settingsLinks")
                p.click("#settingsToggle")
                assert p.get_by_role("button",name="System Settings",exact=True).is_visible()
                assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
            p.click('[data-tab="system"]')
            p.click('#sysBossSetup summary')
            assert 'current/install_clboss.py' in p.inner_text('#sysBossSetupCommand')
            assert 'xrebalance' in p.inner_text('#sysBossSetup')
            assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
            p.click('#sysBossSetup summary')
            if not advanced:assert not p.is_visible("#settingsLinks")
            p.click('[data-system="api"]')
            p.locator("#apiList").filter(has_text="No active keys").wait_for()
            assert p.input_value("#apiMode")=="read"
            p.fill("#apiLabel","Test <b>name</b>")
            p.click("#apiCreate")
            p.wait_for_selector("#apiOnce")
            assert p.text_content("#apiSecret").startswith("zc1_")
            assert not p.locator("#apiList b").count()
            assert not p.evaluate("JSON.stringify([localStorage,sessionStorage]).includes('zc1_')")
            p.click("#sysApi summary")
            assert t.host.split(":")[1] in p.text_content("#apiConfig")
            assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
            with p.expect_download() as downloaded:
                p.click("#apiSchema")
            assert downloaded.value.suggested_filename=="zeus-openapi.json"
            with p.expect_download() as downloaded:
                p.click("#sysApi a")
            assert downloaded.value.suggested_filename=="zeus_mcp.py"
            p.click('[data-system="about"]')
            assert not p.text_content("#apiSecret")
            p.click('[data-system="api"]')
            p.click("#apiList button")
            p.locator("#apiList").filter(has_text="No active keys").wait_for()
            p.click('[data-system="about"]')
            p.locator("#sysBuild").filter(has_text="CLN").wait_for()
            p.click('[data-system="recovery"]')
            assert p.is_visible("#sysRecoveryText")
            p.click('[data-system="backups"]')
            p.click("#sysVerify")
            p.locator("#sysBackupStatus").filter(has_text="verified").wait_for()
            p.click('[data-system="updates"]')
            p.click("#sysCheck")
            p.click("#sysReview")
            p.wait_for_selector("#sysPause")
            assert not p.is_visible("#sysInstall")
            if advanced:
                assert "Unverified funding" in p.inner_text("#sysIssues")
            p.click("#sysPause")
            p.wait_for_selector("#sysInstall")
            assert p.is_disabled("#sysInstall") and not p.locator("#sysIssues b").count()
            assert "install" not in operations
            assert p.evaluate("document.documentElement.scrollWidth<=innerWidth"),width
            p.check("#sysRisk")
            p.click("#sysInstall")
            p.locator("#sysMessage").filter(has_text="Waiting").wait_for()
            assert operations.count("install")==1 and not errors,errors
            print("System passed",advanced,width)
            p.close()
        browser.close()
finally:
    t.doCleanups()
