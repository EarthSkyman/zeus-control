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
    page.evaluate("""() => {
        data.peers=[{peer:'A',alias:'Example',online:true,addresses:[],capacity:1000000000,central:2,count:2}];
        data.opening_minimums={A:{minimum_sat:600000,expires:Math.floor(Date.now()/1000)+3600,usable:true}};
        call=async (action,{args})=>{
          if(action!=='review')throw Error('Unexpected request');
          window.lastOverride=args.override_minimum;
          if(!args.override_minimum)throw Error('Below remembered minimum');
          return {id:'review',plan:{kind:'open',legs:args.legs,total_sat:500000,fee:20000,
              below_minimum:[{peer:'A',minimum_sat:600000}],override_minimum:true}};
        };
    }""")
    find('[data-tab=nodes]').click()
    assert '600,000 sat' in find('.public tbody').inner_text()
    assert 'Usable' in find('.public tbody').inner_text()
    assert not find('#overrideMinimum').is_checked()
    find('[data-do=open]').click()
    page.wait_for_function("window.lastOverride===false")
    find('#overrideMinimum').check()
    find('[data-do=open]').click()
    find('dialog[open]').wait_for()
    assert 'Override minimum' in find('#body').inner_text()
    assert not find('#overrideMinimum').is_checked()
    find('#cancel').click()
    find('#mode').click()
    find('[data-tab=nodes]').click()
    find('[data-do=open]').click()
    page.wait_for_function("window.lastOverride===false")
    page.evaluate("""() => {
        const a=data.peers[0];
        data.peers=[a,{...a,peer:"B",availability:{enabled:0,samples:2}},
                      {...a,peer:"C",online:false,availability:{enabled:3,samples:4}}];
        table();
    }""")
    find('[data-sort=uptime]').click()
    ids=lambda:find('.public tbody tr').evaluate_all("rows=>rows.map(r=>r.dataset.row)")
    assert ids()==["C","B","A"]
    cells=find('.public td[data-label="Est. uptime %"]').all_inner_texts()
    assert "75%" in cells[0] and "3 / 4" not in cells[0] and "0%" in cells[1] and "—" in cells[2]
    find('#order').click()
    assert ids()==["B","C","A"]
    page.set_viewport_size(dict(width=375,height=800))
    assert find('#sort').input_value()=="uptime"
    assert page.evaluate("document.documentElement.scrollWidth<=375")
    assert not errors,errors
    page.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=which("chromium"))
        for folder in ("static",):
            exercise(browser, Path(__file__).resolve().parents[1] / folder)
            print(folder, "Opening minimum passed")
        browser.close()
