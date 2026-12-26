"""Optional offline UI regression check. Run with Playwright and Chromium installed."""
import hashlib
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
    page.wait_for_function("!reading")
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    for width in (320, 384, 600, 601, 768, 1240, 1520):
        page.set_viewport_size({"width":width,"height":860})
        page.evaluate("setLayout(true)")
        assert find(".donateSuffix").is_visible() == (width > 600)
        if width <= 1240:
            menu, mode, donate = [find(selector).bounding_box() for selector in ("#menuOpen", "#mode", "#donate")]
            assert menu["x"] + menu["width"] <= mode["x"]
            assert mode["x"] + mode["width"] <= donate["x"]
            assert donate["x"] + donate["width"] <= width
            centers = [box["y"] + box["height"]/2 for box in (menu, mode, donate)]
            assert max(centers) - min(centers) < 1
    for width, advanced in [(390, True), (390, False), (1520, True), (1520, False)]:
        page.set_viewport_size({"width":width,"height":860})
        page.evaluate("advanced => setLayout(advanced)",advanced)
        assert find(".donateSuffix").is_visible() == (not advanced or width > 600)
        find("#donate").click()
        assert find("#donation").is_visible()
        assert "BOLT12 offer" in find("#donation strong").first.text_content()
        for summary in find("#donation summary").all():
            summary.click()
            assert find("#donation details[open] canvas").is_visible()
            summary.click()
        assert page.evaluate("document.getElementById('donation').scrollWidth <= document.getElementById('donation').clientWidth")
        for field, digest in [("Offer","6d754859ad13bcb4723d551d67922e0e3275dd5ea07a4d5d3343f85c2f0befcf"), ("Address","3a82930b48c401cba695be1d2ef7516e060c4e37c9053e5b16e234c1a1d3f10a")]:
            button=find("#copyDonation"+field)
            button.click()
            page.wait_for_function("id => document.getElementById(id).textContent==='Copied'",arg="copyDonation"+field)
            copied=page.evaluate("navigator.clipboard.readText()")
            assert hashlib.sha256(copied.encode()).hexdigest()==digest
        page.keyboard.press("Escape")
        assert not find("#donation").is_visible()
    page.evaluate("""() => {
      refresh=async()=>receive();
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
    assert "Donation offers" not in find("#treasury").text_content()
    assert find("#treasury").get_by_text("SQL unavailable", exact=False).count()==1
    assert "Estimated net" in find("#treasury").text_content()
    assert not find("#restart").is_disabled()
    page.evaluate("""async() => {
      const original=call;
      call=async()=>({id:'review',terms:{changes:['offers'],channel_warnings:[
        {name:'Peer <b>',state:'CLOSINGD_SIGEXCHANGE',htlcs:1,funding:false}]}});
      await configure('restart',{});
      call=original;
    }""")
    assert "CLOSINGD_SIGEXCHANGE" in find("#body [role=alert]").text_content()
    assert find("#confirmRestart").is_visible()
    find("#cancel").click()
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
    page.evaluate("() => {data.pending=false;data.sync=true;last=Date.now();receive()}")
    find("#createInvoice").click()
    find("#receiveType").select_option("12")
    assert "LND adapter" in find("#body").text_content()
    find("#receiveType").select_option("11")
    assert find("#invoiceSat").is_visible()
    find("#cancel").click()
    page.evaluate("""() => {
      refresh=async()=>receive();
      data.pending=false;data.sync=true;data.caps={bolt12:true};data.bolt12=[];
      call=async(action,args)=>{
        if(action==='bolt12_create'){
          const row={...args,id:'offer',active:true,offer:'lno1abc',sat:args.sat||0,payments:[]};
          data.bolt12.push(row);return row;
        }
        if(action==='bolt12_disable'){data.bolt12[0].active=false;return {disabled:true}}
        throw Error('Unexpected request');
      };
      last=Date.now();receive();
    }""")
    find("#createInvoice").click()
    assert find("#invoiceSat").is_visible()
    find("#receiveType").select_option("12")
    find("#accept").click()
    find("#copyOffer").wait_for()
    assert find("#invoiceQR").is_visible()
    assert find("#bolt11").text_content()=="lno1abc"
    page.on("dialog",lambda d:d.accept())
    find("#disableOffer").click()
    find("[data-bolt12]").filter(has_text="Disabled").wait_for()
    find("#createInvoice").click()
    assert find("#invoiceSat").is_visible()
    find("#receiveType").select_option("12")
    find("#bolt12Sat").fill("500")
    find("#accept").click()
    find("#copyOffer").wait_for()
    assert "500 sat" in find("#body").text_content()
    page.keyboard.press("Escape")
    page.evaluate("""() => {
      data.invoices=[{description:'Lightning payment',status:'paid',paid:100,amount:500000}];
      receive();
    }""")
    for width in (1520, 390, 320):
        page.set_viewport_size({"width":width,"height":860})
        for row in ("[data-invoice]", "[data-bolt12]"):
            assert find(row).first.evaluate("""el => {
              const box=el.getBoundingClientRect();
              const left=el.firstElementChild.getBoundingClientRect().left-box.left;
              const right=box.right-el.lastElementChild.getBoundingClientRect().right;
              return left>=12 && Math.abs(left-right)<1 && el.scrollWidth<=el.clientWidth;
            }""")
    assert not errors, errors
    page.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=which("chromium"))
        for folder in ("static",):
            exercise(browser, Path(__file__).resolve().parents[1] / folder)
            print(folder, "Treasury passed")
        browser.close()
