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
        data={sync:true, safe:true, node:'fixture', channels:[], peers:[], wallet:[],
              history:[], excluded:[], invoices:[], forwards:{}, address:'fixture'};
        last=Date.now();
        call=async action=>{
            if(action==='market_statistics')return {
                total:{}, market:{total:{},rows:[]}, archived:[], channels:[],
                series:{points:[],count:0,step:3600}, at:1740500000
            };
            throw Error('Offline fixture');
        };
        render();
    }""")
    assert find("#guide").get_attribute("aria-checked") == "false"
    assert not find(".guideHint:visible").count()
    find("#guide").click()
    find("#treasury .guideHint").first.hover()
    assert find("#guideBubble").is_visible()
    find("[data-tab=channels]").click()
    find("#balance").click()
    find("#dialog .tuning summary").click(position={"x": 8, "y": 8})
    cap = find("#capRate")
    checked = cap.is_checked()
    cap.locator("..").locator(".guideHint").click()
    assert cap.is_checked() == checked
    assert find("#dialog #guideBubble").is_visible()
    page.keyboard.press("Escape")
    assert find("#dialog").is_visible() and find("#guideBubble").is_hidden()
    find("#cancel").click()
    find("#mode").click()
    find("[data-tab=statistics]").click()
    find("#mc-flow .mcNumbers b").first.wait_for()
    for title in find(".mcHeader strong .guideHint").all():
        title.scroll_into_view_if_needed()
        box = title.bounding_box()
        title.hover()
        assert find("#guideBubble").is_visible() and title.bounding_box() == box
        title.click()
        assert not find(".marketCard[open]").count()
    assert find(".mcHeader strong .guideHint").count() == 6
    assert not find('[data-guide=""]').count()
    page.reload()
    assert find("#guide").get_attribute("aria-checked") == "true"
    assert not errors, errors
    page.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=which("chromium"))
        for folder in ("static",):
            exercise(browser, Path(__file__).resolve().parents[1] / folder)
            print(folder, "Guide passed")
        browser.close()
