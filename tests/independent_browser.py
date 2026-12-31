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
        data.independentBatch=true;
        data.safe=false;
        data.caps={batch_splice:true,splicein:true,spliceout:true};
        data.channels=['A','B','C'].map((peer,i)=>({peer,id:peer,alias:peer,
            availability:i===2?null:{enabled:i,samples:4},
            state:i===2?'CHANNELD_AWAITING_LOCKIN':'CHANNELD_NORMAL',online:i!==2,
            capacity:100000,owned:10000,remote:90000,spend:9000,receive:80000,
            htlcs:0,volume:0,earned:0,base:0,ppm:1,splice_block:'Wait for pending funding.',
            batch_in_block:i===2?'Peer belongs to an opening awaiting lock-in.':null}));
        call=async(action,r)=>{
            if(action==='review')window.received=r.args;
            throw Error('Offline fixture');
        };
    }""")
    find('#mode').click()
    find('[data-tab=channels]').click()
    page.evaluate("""() => {
        window.originalChannels=data.channels;
        data.channels=[[10000000,4000000,6000000],[1000000,900000,100000],
                       [100000,10000,90000],[0,0,0],[100000,null,null],[100000,0,100000]]
          .map(([capacity,owned,remote],i)=>({...originalChannels[0],id:String(i),
              capacity,owned,remote,closure:i===5?'settled':null}));
        table();
    }""")
    def order():
        return find('#grid tbody tr').evaluate_all("rows=>rows.map(r=>r.dataset.row).join('')")
    find('[data-sort=owned]').click()
    assert order()=="102345"
    balance=find('#grid tbody tr').first.locator('td[data-label="Our side / theirs"] b span')
    assert balance.inner_text()=="900" and balance.get_attribute("title")=="90% of capacity"
    find('[data-sort=owned]').click()
    assert order()=="201345"
    find('[data-sort=remote]').click()
    assert order()=="201345"
    find('#order').click()
    assert order()=="102345"
    find('#sort').select_option('capacity')
    assert order().startswith("01")
    page.set_viewport_size({"width":416,"height":860})
    find('#sort').select_option('owned')
    assert order()=="102345"
    find('#sort').select_option('remote')
    assert order()=="201345"
    page.set_viewport_size({"width":1520,"height":860})
    page.evaluate("() => {data.channels=originalChannels; table()}")
    find('[data-sort=uptime]').click()
    cells=find('.local td[data-label="Uptime %"]')
    assert cells.all_inner_texts()==["25%","0%","—"]
    assert '1 / 4' in cells.first.locator('span[title]').get_attribute("title")
    find('[data-sort=uptime]').click()
    assert cells.all_inner_texts()==["0%","25%","—"]
    page.set_viewport_size({"width":416,"height":860})
    assert find('#sort').input_value()=="uptime"
    assert page.evaluate("document.documentElement.scrollWidth<=416")
    find('#mobileAll input').check()
    find('#batch').click()
    find('#batchKind').select_option('in')
    assert find('#spliceBeta').is_visible()
    assert 'Beta' in find('#batchKind option[value=in]').text_content()
    assert find('#partialSplice').is_checked()
    assert 'Ineligible · 1' in find('#spliceIssues').inner_text()
    assert '2 of 3 eligible' in find('#batchHint').inner_text()
    assert find('#fallbackOption').is_hidden()
    assert find('#batchKind option[value=out]').evaluate('(el)=>el.disabled')
    if root.parent.name != 'portable':
        assert find('#adaptive').is_checked()
        assert find('#mitigation').is_checked()
        assert find('#batchMinimum').input_value() == '5'
        find('#batchMinimum').fill('2')
    find('#accept').click()
    page.wait_for_function("window.received?.partial && received.ids.length===3 && received.direction==='in' && !received.fallback")
    if root.parent.name != 'portable':
        assert page.evaluate('received.mitigation') == dict(minimum=2, proven_only=False)
    page.evaluate("""() => {
        $('dialog').close();
        data.independentBatch=false;
        for(const c of data.channels) c.splice_block=null;
        data.channels[0].splice_hold={reason:'Peer refused splice',until:2000000000};
        data.channels[2].online=true;
        data.channels[2].state='CHANNELD_NORMAL';
        table();
    }""")
    assert 'Peer refused splice' in find('body').inner_text()
    find('#batch').click()
    find('#batchKind').select_option('in')
    assert find('#partialSplice').is_checked()
    assert '2 of 3 eligible' in find('#batchHint').inner_text()
    assert 'Peer refused splice' in find('#spliceIssues').text_content()
    if root.parent.name != 'portable':
        page.evaluate("""() => {
            data.caps.connect=true;
            data.channels[1].online=false;
            data.channels[1].splice_block='offline';
            const original=call;
            call=async(action,r)=>{
                if(action==='connect'){window.connected=r.peer;return {}}
                if(action==='view'){
                    data.channels[1].online=true;
                    data.channels[1].splice_block=null;
                    return data;
                }
                return original(action,r);
            }
        }""")
        find('#batchPolicy').select_option('proven')
        assert find('#preconnect').is_hidden()
        find('#batchPolicy').select_option('discover')
        find('#preconnect').click()
        page.wait_for_function("window.connected==='B'")
        assert '1 of 1 connected' in find('#connectionResult').inner_text()
        find('#mitigation').uncheck()
        assert find('#mitigationSettings').is_hidden()
        assert find('#fallbackOption').is_visible()
        page.evaluate("window.received=null")
        find('#accept').click()
        page.wait_for_function("window.received?.partial && !received.mitigation")
    find('#cancel').click()
    page.evaluate("splice(data.channels[0])")
    assert not find('#overrideHold').is_checked()
    assert find('#overrideHold').evaluate('el=>el.required')
    assert not errors,errors
    page.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=which("chromium"))
        for folder in ("static",):
            exercise(browser, Path(__file__).resolve().parents[1] / folder)
            print(folder, "Independent batch passed")
        browser.close()
