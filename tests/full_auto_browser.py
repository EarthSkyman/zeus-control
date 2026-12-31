"""Full Auto at desktop and mobile widths, intercepted CLN inventory and writes."""

from pathlib import Path
from shutil import which
import sys
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_full_auto import FullAuto, PEER


def exercise(browser, width):
    t = FullAuto()
    t.setUp()
    t.db.execute("UPDATE safety SET enabled=1")
    t.db.commit()
    page = browser.new_page(viewport={"width": width, "height": 920})
    page.set_default_timeout(4500)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("dialog", lambda d: d.accept())

    def respond(route):
        name = route.request.url.split("/")[-1] or "index.html"
        if name in ("app.js", "app.css", "index.html"):
            return route.fulfill(path=ROOT / "static" / name)
        if name == "api":
            q = route.request.post_data_json
            if q.get("action") == "full_auto":
                try:
                    return route.fulfill(json=t.m.handle(q))
                except Exception as e:
                    errors.append(str(e))
                    return route.fulfill(json={"error": str(e)})
            if q.get("action") == "view":
                return route.fulfill(
                    json=dict(
                        node="Z",
                        alias="Test",
                        safe=True,
                        sync=True,
                        channels=list(t.s.channels.values()),
                        peers=[],
                        wallet=[],
                        history=[],
                        excluded=[],
                        invoices=[],
                        forwards={},
                        address="test",
                    )
                )
        return route.fulfill(status=503, json={"error": "Offline fixture"})

    page.route("**/*", respond)
    page.add_init_script("""sessionStorage.setItem('zc.token','fixture');
        localStorage.setItem('zeus.layout','advanced');""")
    try:
        page.goto("http://localhost:8790/")
        f = page.locator
        page.wait_for_function("Boolean(data)")
        page.evaluate("document.querySelector('[data-tab=fullAuto]').click()")
        expect(f("#bossMode")).to_have_text("Off")
        expect(f("#bossBody")).to_be_hidden()
        panel = f("#fullAuto > .panel")
        assert panel.evaluate("""panel => {
            const fees = document.getElementById('advancedFees');
            const css = el => getComputedStyle(el);
            return css(panel.parentElement).maxWidth === css(fees.parentElement).maxWidth
                && css(panel).padding === css(fees).padding
                && panel.offsetHeight >= 64 && panel.offsetWidth <= 1180;
        }""")
        def toggle_guide():
            f("#guide").evaluate("el => el.click()")

        expect(f("#fullAuto .guideHint:visible")).to_have_count(0)
        toggle_guide()
        bubble = f("#guideBubble")
        f("#fullAuto .autoHead .guideHint").click()
        expect(bubble).to_contain_text("Safe Mode")
        expect(f("#bossBody")).to_be_hidden()
        f("#bossFold").click()
        expect(f("#bossBody")).to_be_visible()
        assert f("#bossBody").bounding_box()["x"] == f("#bossFold").bounding_box()["x"]
        expect(f("#bossFields input,#bossFields select")).to_have_count(25)
        expect(f("#bossPeers>div")).to_have_count(1)
        expect(f("#bossPeers small")).to_contain_text("10x0x1 · 10x1x1")
        expect(f("#boss-min-onchain")).to_have_value("30000")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        hints = f("#bossFields label .guideHint:visible")
        expect(hints).to_have_count(25)
        expect(f("#bossPeers .guideHint:visible")).to_have_count(4)
        assert f("#bossFields label").evaluate_all("""labels => labels.every(label => {
            const text = label.querySelector('.guideHint')?.dataset.guide;
            return text && text.includes('Default · ') && !text.includes('undefined');
        })""")
        f("#boss-xrebalance-per-hour").locator("..").locator(".guideHint").focus()
        expect(bubble).to_contain_text("demand-triggered")
        page.keyboard.press("Escape")
        expect(bubble).to_be_hidden()
        f("#boss-auto-close").locator("..").locator(".guideHint").click()
        expect(bubble).to_contain_text("mining fees")
        expect(f("#boss-auto-close")).not_to_be_checked()
        expect(f("#boss-auto-open")).not_to_be_checked()
        f("#bossPeers [value=balance]").locator("..").locator(".guideHint").click()
        expect(bubble).to_contain_text("future channels")
        expect(f("#bossPeers [value=balance]")).not_to_be_checked()
        expect(f("#bossSave")).to_be_disabled()
        assert not t.writes
        toggle_guide()
        expect(f("#fullAuto .guideHint:visible")).to_have_count(0)
        expect(bubble).to_be_hidden()
        f("#boss-min-onchain").fill("45000")
        f("#bossPeers [value=balance]").check()
        expect(f("#bossSwitch")).to_be_disabled()
        f("#bossSave").click()
        expect(f("#bossMessage")).to_contain_text("Saved.")
        f("#bossSwitch").click()
        expect(f("#bossReview")).to_be_visible()
        expect(f("#bossReview")).to_contain_text("even with Safe Mode on")
        expect(f("#bossOpeningState")).to_contain_text("opening OFF")
        expect(f("#bossAllowOpen")).to_be_hidden()
        assert not t.writes
        f("#bossStart").click()
        expect(f("#bossMode")).to_have_text("On")
        assert t.writes[0]["clboss-zeus-exclude"] == PEER + ":balance"
        assert t.writes[0]["clboss-min-onchain"] == "45000"
        expect(f("#boss-min-onchain")).to_be_disabled()
        toggle_guide()
        expect(hints).to_have_count(25)
        hints.first.click()
        expect(bubble).to_contain_text("on-chain wallet")
        f("#bossSwitch").click()
        expect(f("#bossMode")).to_have_text("Off")
        assert not t.running and not errors, errors
        f("#boss-auto-open").check()
        f("#bossSave").click()
        expect(f("#bossSwitch")).to_be_enabled()
        f("#bossSwitch").click()
        expect(f("#bossOpeningState")).to_contain_text("opening ON")
        expect(f("#bossStart")).to_be_disabled()
        f("#bossAllowOpen").check()
        expect(f("#bossStart")).to_be_enabled()
        f("#bossCancel").click()
        f("#bossSwitch").click()
        expect(f("#bossStart")).to_be_disabled()
        f("#bossAllowOpen").check()
        f("#bossStart").click()
        expect(f("#bossMode")).to_have_text("On")
        assert t.writes[-1]["clboss-auto-open"] == "true"
        assert not errors, errors
        print("Full Auto passed", width)
    finally:
        if errors:
            print(errors)
        page.close()
        t.doCleanups()


with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=which("chromium"))
    for width in (1440, 360):
        exercise(browser, width)
    browser.close()
