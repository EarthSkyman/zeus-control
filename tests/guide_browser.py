"""Optional offline UI regression check. Run with Playwright and Chromium installed."""
import sys
from pathlib import Path
from shutil import which

from playwright.sync_api import sync_playwright

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import economics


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
        let custom=[],enabled=false,peers=[],settings={compensate:false,limitSpeed:false,stepPercent:25,baseStep:50,ppmStep:2,intervalHours:24,windowHours:24,target:50,ceiling:100,floor:10,low:200,high:500};
        call=async (action,args)=>{
            if(action==='transaction_history')return {
                until:1740500000,count:1,pages:1,volume:100000,fees:10,
                fields:['at','incoming','outgoing','amount','fee','ppm'],
                rows:[{at:1740500000,path:['a','b'],amount:100000,fee:10}],
                exclusions:{peers:[],revision:0}
            };
            if(['force_rebalance','cancel_rebalance'].includes(action)){
                window.onceRequest=args;
                return {profile:{...autoDefaults},revision:args.revision+1,
                  queuedUntil:action==='force_rebalance'?Date.now()/1000+300:null};
            }
            if(action==='fee_exclude'){peers=args.exclude?[args.key]:[];return {}}
            if(action==='fee_save'){settings={...args};return {}}
            if(action==='fee_batch')return window.feeAttempts++===0?{busy:true}:{id:'job',active:true,done:0,total:1,skipped:0,message:'Queued.'};
            if(action==='fee_batch_status')return {id:'job',active:false,done:1,total:1,skipped:0,message:'Finished.'};
            if(action==='strategy'){
             const defaults={name:'Draft',source:'base = 1\\nppm = 2',scope:[],clock:'fixed'};
             if(args.operation==='status')return {defaults,library:{},variables:{},series:{},fields:{},log:[],queue:0};
             return {rows:[{id:'a',alias:'Alice',result:[1,2]}],explain:{},actions:[],ready:true};
            }
            if(action==='fee_preview')return {ready:true,batch:window.feeAttempts===2?{id:'job',active:false,done:1,total:1,skipped:0,message:'Finished.'}:null,profile:{enabled,revision:0,checked:{},...settings,peers,channels:[]},
              quotes:[{id:'b',scid:'1x2x3',peer:'testpeer',capacity:500000000,base:100,ppm:10,nextBase:args.compensate?50:150,nextPpm:args.compensate?12:5,change:true,points:[[500,101],[5000,11]]},{id:'a',peer:'small',capacity:200000000,reason:'offline'}]};
            if(action==='fee_enable'||action==='fee_disable'){enabled=action==='fee_enable';return {}}
            if(action==='fee_size'){custom=args.remove?custom.filter(s=>s!==args.sat):[...custom,args.sat];return {}}
            if(action==='market_statistics')return {
                total:{}, networkSeries:{points:[{at:1740500000,100000:{p50:222}}]},market:{custom,network:{100000:{p50:111}},total:{fixedinbound:1000,effective10000:101,prob5010000:77},rows:[]}, archived:[], channels:[],
                series:{points:[{at:1740500000,effective35000:8}],count:1,step:3600}, at:1740500000
            };
            throw Error('Offline fixture');
        };
        render();
    }""")
    assert find("#guide").get_attribute("aria-checked") == "false"
    assert not find(".guideHint:visible").count()
    controls = page.locator("header :is(#mode,#donate,#units,#theme,#guide,#safety,.node,nav)")
    def positions():
        return controls.evaluate_all("""els => els.map(el => {
            const {x,y,width,height}=el.getBoundingClientRect();
            return [x,y,width,height];
        })""")

    for safe in (False, True):
        page.evaluate("safe => {data.safe=safe; modeButton()}", safe)
        for width in (320, 360, 384, 390, 430, 540, 541, 600, 720):
            page.set_viewport_size({"width":width,"height":860})
            before = positions()
            assert all(x >= 0 and x+w <= width and w > 0 for x,_,w,_ in before)
            for enabled in (True, False):
                find("#guide").click()
                assert find("#rail .guidedAction .guideHint").is_visible() == enabled
                assert positions() == before, (safe, width, before, positions())
    page.set_viewport_size({"width":1520,"height":860})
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
    page.evaluate("""() => {
        tab='automation';
        $('automation').hidden=false;
        data.liveRun={mode:'Simple',elapsed:184,cycle:4,rounds:5,attempts:94,
                      successes:4,failures:89,moved:735735000,fee:36290};
        displayRun();
    }""")
    for width,columns in [(1850,6),(900,3),(390,2)]:
        page.set_viewport_size({"width":width,"height":860})
        # Sample both rectangles in the same frame so mobile scroll anchoring
        # cannot change viewport coordinates between measurements.
        live, stats = page.evaluate("""() => ['liveRun','autoStats'].map(
            id=>document.getElementById(id).getBoundingClientRect().toJSON())""")
        assert live["x"] == stats["x"] and live["width"] == stats["width"]
        assert stats["y"] - live["y"] - live["height"] == 16
        assert find("#runMetrics").bounding_box()["x"] == find("#autoMetrics").bounding_box()["x"]
        assert find("#liveRun").evaluate("el=>el.scrollWidth<=el.clientWidth")
        assert find("#runMetrics").evaluate("el=>getComputedStyle(el).gridTemplateColumns.split(' ').length")==columns
        assert find("#runClock").inner_text()=="3m 04s elapsed"
    assert "Auto Rebalance in progress" in find("#liveMode").inner_text()
    assert find("#runNotice").is_hidden()
    page.evaluate("tab='treasury';displayRun()")
    assert find("#runNotice").is_visible()
    assert "Auto Rebalance in progress" in find("#runNotice").inner_text()
    assert find("#liveRun").is_hidden()
    page.evaluate("data.liveRun=null;displayRun()")
    assert find("#runNotice").is_hidden()
    assert find("#liveRun").is_hidden()
    page.set_viewport_size({"width":1520,"height":860})
    page.evaluate("""() => {
        tab='automation';
        data.rebalanceProfile={revision:1,profile:{...autoDefaults}};
        showProfile();expandSimple(true);
    }""")
    page.evaluate("() => { quoting = new Promise(resolve => window.finishQuote=resolve) }")
    once=find("#forceRebalance")
    assert once.is_enabled()
    page.once("dialog",lambda d:d.accept())
    once.click()
    assert page.evaluate("onceRequest.confirm && onceRequest.revision===1")
    assert "Cancel queued run" in once.inner_text()
    assert "close the browser" in find("#forceRebalanceNote").inner_text()
    page.once("dialog",lambda d:d.accept())
    once.click()
    assert "Force rebalance now" in once.inner_text()
    page.evaluate("() => { window.finishQuote(); quoting=null }")
    page.evaluate("""() => {
        data.channels=['Alice','Alice','Bob'].map((alias,i)=>({
          alias,peer:alias,id:String(i),scid:'1x'+i+'x0',capacity:(i+1)*1000000,
          settled:i,attempts:5,volume:23500,availability:{samples:10,enabled:8}
        }));
        showProfile();
    }""")
    boxes=find("#rbPeerRows input")
    assert boxes.count()==3
    assert "80%" in find("#rbPeerRows").inner_text() and "2 / 5" in find("#rbPeerRows").inner_text()
    find("#rbSearch").fill("alice")
    assert boxes.count()==2
    boxes.first.check()
    assert boxes.last.is_checked() and once.is_disabled()
    assert page.evaluate("profileDraft.excludedPeers") == ["Alice"]
    find("#rbOnly").check()
    find("#rbSearch").fill("")
    assert boxes.count()==2
    page.set_viewport_size({"width":360,"height":800})
    assert find("#rbPeers").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    page.set_viewport_size({"width":1520,"height":860})
    page.evaluate("data.channels=[];showProfile()")
    assert boxes.count()==1 and boxes.first.is_checked()
    boxes.first.click()
    assert page.evaluate("profileDraft.excludedPeers") == []
    find("#interval").fill("4320")
    assert page.evaluate("""() => {
        for(const [id,value] of Object.entries({rounds:30,seconds:3600,verifySeconds:120,
                 maxPpm:5000000000,margin:250,channelLimit:6000000,memory:5000})){
            const field=$(id);
            field.value=value;
            field.dispatchEvent(new Event('input',{bubbles:true}));
            if(!field.checkValidity() || profileDraft[id]!==val(id))return false;
        }
        return $('interval').checkValidity() && profileDraft.channelLimit===6000000000;
    }""")
    assert page.evaluate("""state => {
        ecoControls(state);
        $('eco-maximum').value=2500000;
        $('eco-ppm').value=5000000000;
        return Array.from($('ecoInputs').querySelectorAll('input')).every(x=>x.checkValidity());
    }""",dict(options=economics.DEFAULTS,bounds=economics.FIELDS))
    assert once.is_disabled()
    page.evaluate("expandSimple(false)")
    find("[data-tab=statistics]").click()
    find("#mc-flow .mcNumbers b").first.wait_for()
    for title in find("#market .mcHeader strong .guideHint").all():
        title.scroll_into_view_if_needed()
        box = title.bounding_box()
        title.hover()
        assert find("#guideBubble").is_visible() and title.bounding_box() == box
        title.click()
        assert not find("#market .marketCard[open]").count()
    assert find("#market .mcHeader strong .guideHint").count() == 9
    assert not find('[data-guide=""]').count()
    assert "Derived from advertised market conditions" in find("#mc-effective").evaluate("e=>e.previousElementSibling.textContent")
    find("#networkFees summary").click(position={"x":8,"y":8})
    assert find("#networkLive .guideHint").count()==8
    assert find("#networkFees th .guideHint").count()==8
    find("#networkLive .guideHint").last.click()
    assert "equally weighted" in find("#guideBubble").inner_text()
    assert find("#networkFees").evaluate("el=>el.open")
    assert "111" in find("#networkLive").inner_text()
    assert "222" in find("#networkFees tbody").inner_text()
    assert find("#mc-fixed .mcNumbers b").first.inner_text() == "1,000"
    find("#mc-competition summary").click(position={"x": 8, "y": 8})
    find("#competitionSize").select_option("10000")
    assert "77" in find("#mc-competition .mcNumbers").inner_text()
    assert not find('[data-guide="undefined"]').count()
    find("#mc-effective summary").click(position={"x": 8, "y": 8})
    find("#customSat").fill("25000")
    find("#feeForm button").first.click()
    assert find("#rateSize").input_value() == "25000"
    assert find(".rateRow").count() == 5
    find("#customSat").fill("500000")
    find("#feeForm button").first.click()
    assert find(".rateRow").count() == 6
    assert find(".rateRow strong").all_text_contents() == ["10k sat","25,000 sat","100k sat","500,000 sat","1M sat"]
    assert find("#rateSize option").all_text_contents() == find(".rateRow strong").all_text_contents()
    find("[data-remove-size='25000']").click()
    assert find("#rateSize").input_value() == "500000"
    find("[data-remove-size='500000']").click()
    assert find(".rateRow").count() == 4
    find("#mc-history summary").click(position={"x": 8, "y": 8})
    assert find("#feeMetric option").evaluate_all("options => options.slice(2).map(o=>Number(o.value))") == [10000,35000,100000,1000000]
    find("#feeMetric").select_option("35000")
    assert find("#mc-history tbody td").nth(1).inner_text() == "8"
    find("#feeMetric").select_option("fixed")
    assert find("#mc-history tbody td").nth(1).inner_text() == "—"
    page.set_viewport_size({"width":390,"height":850})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.evaluate("switchTab('autoFees')")
    assert find("#feesBody").is_hidden()
    find("#feesFold").click()
    find("#feeRows input").first.wait_for()
    assert find("#feeTable th button").count()==9
    assert find("#feeTotals .guideHint").count()==7
    def changes():
        return [" ".join(v.split()) for v in find("#feeTotals b").all_text_contents()[-3:]]
    assert changes()==["↑ 1 · ↓ 0","↑ 0 · ↓ 1","1"]
    assert find("#feeSaved .guideHint").count()==7
    assert find("#feeTable th .guideHint").count()==9
    find("#feeTable th .guideHint").nth(3).click()
    assert find("#feeTable th[aria-sort]").count()==0
    find("#feeSpeed").locator("..").locator(".guideHint").click()
    assert not find("#feeSpeed").is_checked()
    assert find("#feeControls label .guideHint").count()==12
    capacity=find("#feeTable th button").nth(3)
    for expected in ("b","a","b"):
        capacity.click()
        assert find("#feeRows [data-scope=channels]").first.input_value()==expected
    page.once("dialog", lambda dialog: dialog.accept())
    page.evaluate("window.feeAttempts=0")
    find("#feeForce").click()
    page.wait_for_function("window.feeAttempts===2")
    assert "close the browser" in find("#forceResult").inner_text()
    assert find("#feeCancel").is_visible()
    page.evaluate("pollBatch(data.node)")
    assert "Updated 1" in find("#forceResult").inner_text()
    assert find("#feeCancel").is_hidden()
    find("#feesBody").get_by_text("Expose formula",exact=True).click()
    find(".formulaDialog [data-do=copy]").first.click()
    find(".formulaDialog [data-do=use]").click()
    src=find("#customFees textarea[data-key=source]")
    assert src.input_value().startswith("base = 1")
    src.fill("base = 7\nppm = 20")
    find("#customFees [data-do=preview]").click()
    find("#customFees [data-do=trace0]").click()
    assert "Alice" in find("#customFees [data-key=analysis]").input_value()
    find("#customFees [data-do=reset]").click()
    assert src.input_value().startswith("base = 1")
    assert "Beta" in find("#customFees > summary").inner_text()
    find("#customFees > summary").click()
    find("#feeRows [data-scope=peers]").first.click()
    assert find("#feeRows [data-scope=peers]").first.is_checked()
    assert find("#feeSteps").is_hidden()
    assert not find("#feeCompensate").is_checked()
    find("#feeCompensate").click()
    find("#feePreview").click()
    assert changes()==["↑ 0 · ↓ 1","↑ 1 · ↓ 0","1"]
    assert "Compensation Off" in " ".join(find("#feeSaved").inner_text().split())
    find("#feeReset").click()
    assert not find("#feeCompensate").is_checked()
    find("#feeCompensate").click()
    find("#feeSpeed").click()
    find("#feeBaseStep").fill("75")
    find("#feePercent").fill("200")
    find("#feePpmStep").fill("10000")
    find("#feeFloor").fill("7000")
    find("#feeLimit").fill("4294967295")
    find("#feeInterval").fill("9000")
    find("#feeWindow").fill("10000")
    find("#feeTarget").fill("37.5")
    assert find("#feeSwitch").is_disabled()
    find("#feePreview").click()
    assert "P50" in find("#feeSaved").inner_text()
    assert find("#feeSwitch").is_disabled()
    find("#feeSave").click()
    assert "Compensation On" in " ".join(find("#feeSaved").inner_text().split())
    assert "P37.5" in find("#feeSaved").inner_text()
    assert all(v in find("#feeSaved").inner_text() for v in ("9000 h","10000 h","75 msat","200%","4,294,967,295 ppm"))
    page.once("dialog", lambda dialog: dialog.accept())
    find("#feeSwitch").click()
    assert find("#feeSwitch").is_checked()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    find("#feeSwitch").click()
    assert not find("#feeSwitch").is_checked()
    assert find("#feeRows [data-scope=peers]").first.is_checked()
    # Formula controls use data-do too. Channel rendering must never touch them.
    page.evaluate("last=Date.now();switchTab('channels')")
    assert find("#grid").is_visible()
    assert find("#customFees [data-do=preview]").is_enabled()
    page.evaluate("switchTab('records')")
    find("#recordRows td").first.wait_for()
    assert find("#recordTotals .guideHint").count()==4
    assert find("#recordHead .guideHint").count()==7
    find("#recordHead .guideHint").nth(1).press("Enter")
    assert "previous hop" in find("#guideBubble").inner_text()
    assert find("#recordHead th").first.get_attribute("aria-sort")=="descending"
    page.keyboard.press("Escape")
    assert find("#guideBubble").is_hidden()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.evaluate("""() => {
        Object.assign(data,{safe:false,manage_options:true,
          bundled:[{name:'funder',title:'Automatic channel funding',fields:{},warning:'Funding warning',
            active:true,available:true,enabled:true,conflict:true}],
          settings:[{key:'addr',mode:'Read only',section:'Connectivity',help:'Address'}]});
        switchTab('settings');
        document.querySelectorAll('.settingSection').forEach(el=>el.open=true);
    }""")
    for width in (1520, 960, 720, 390, 320):
        page.set_viewport_size({"width":width,"height":860})
        def columns(selector):
            return find(selector+' article>div').evaluate_all("""els=>els.map(e=>{
                const box=e.getBoundingClientRect();
                return [box.x,box.width];
            })""")
        assert columns('#bundleList') == columns('#options') and len(columns('#options'))==5
        assert find('#bundleList article').evaluate('el=>el.scrollWidth<=el.clientWidth')
        assert find('[data-bundle=funder]').is_disabled()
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
