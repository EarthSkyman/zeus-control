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
      data.rebalanceProfile={revision:1,profile:null};
      const nodes={fixture:{alias:'My node',central:0.1,profit:-900}},edges={};
      const aliases=['Lighthouse','Meridian','Atlas','Summit','River','Horizon','Northstar','Relay','Aster'];
      for(let i=0;i<160;i++){
        nodes['n'+i]={alias:aliases[i]||'Station '+i,outgoing:i,incoming:10,central:1.04,base:1000};
        if(i<96){nodes['n'+i].missed=i===1?7:0;edges['mine'+i]=['fixture','n'+i,120000000]}
        for(let j=1;j<=9;j++)edges[i+'x'+j]=['n'+i,'n'+((i+j*j)%160),170000000+j*1000000];
      }
      nodes.n0.profit=1200;
      nodes.n3.profit=-2100;
      const arc=CanvasRenderingContext2D.prototype.arc;
      CanvasRenderingContext2D.prototype.arc=function(x,y,r,...args){
        if(this.canvas.id==='mapCanvas'&&this.lineWidth===1.5&&r>0){
          window.mapPoints.push([x,y]);
        }
        return arc.call(this,x,y,r,...args);
      };
      window.mapPoints=[];
      window.prefs={minutes:60,threshold:6};
      call=async (action,r)=>{
        if(action==='map_settings')window.prefs={minutes:r.minutes,threshold:r.threshold};
        if(['network_map','map_settings'].includes(action)){
          const times=[1799900000,1799896400],at=r.at||times[0];
          const mapped={...edges};
          if(at===times[0]){delete mapped['0x1'];delete mapped['1x1']}
          return {...window.prefs,at,times,nodes,edges:mapped,latest:times[0]};
        }
        if(action==='rebalance_logs'&&r.outcome==='statistics')return {settled:1,failed:1,unresolved:1,moved:100000,fees:150,channels:2,restored:1,untracked:0,planned:100000,delivered:100000};
        if(action==='rebalance_logs')return {page:1,total:1,rows:[{at:1799896500,run:'abcdef1234',pair:1,cycle:1,fee:24,amount:100000,
           path:['mine0','0x1','1x1','2x1','mine3'],channel:r.outcome==='failed'?'1x1':null}]};
        throw Error('Unexpected request');
      };
    }""")
    page.evaluate("render()")
    f = find
    assert f('[data-tab=map]').is_hidden()
    f('#mode').click()
    f('#theme').click()
    f('[data-tab=map]').click()
    f('#mapInfo h2').wait_for()
    assert f('#mapInfo .mapPeer').count()==96
    layout=f('#mapLayoutMode')
    pin=f('#mapCenter')
    assert layout.input_value()=='capacity' and pin.is_checked()
    def points():
        return page.evaluate("""async()=>{
          await new Promise(requestAnimationFrame);
          window.mapPoints=[];
          document.querySelector('#mapFit').click();
          await new Promise(requestAnimationFrame);
          const canvas=document.querySelector('#mapCanvas');
          return mapPoints.map(([x,y])=>[Math.round(x-canvas.clientWidth/2),Math.round(y-canvas.clientHeight/2)]);
        }""")
    seen=set()
    for mode in ('capacity','connectivity','centrality','profit','force'):
        layout.select_option(mode)
        coords=points()
        assert len(coords)>=161 and coords[0]==[0,0], (mode,coords[:2])
        seen.add(str(coords))
        if mode=='profit':
            assert '30-day margin' in f('#mapInfo').inner_text()
        pin.uncheck()
        free=points()
        assert free!=coords
        if mode in ('profit','centrality'):
            assert free[0]!=[0,0]
        pin.check()
        assert points()==coords
    assert len(seen)>=4
    box=f('#mapCanvas').bounding_box()
    x,y=box['x']+box['width']/2,box['y']+box['height']/2
    def move_owner():
        page.mouse.move(x,y)
        page.mouse.down()
        page.mouse.move(x+55,y+44,steps=4)
        page.mouse.up()
        page.mouse.move(10,10)
    move_owner()
    assert points()[0]==[0,0]
    pin.uncheck()
    layout.select_option('capacity')
    assert points()[0]==[0,0]
    move_owner()
    assert points()[0]!=[0,0]
    pin.check()
    assert points()[0]==[0,0]
    pin.uncheck()
    assert points()[0]!=[0,0]
    f('#mapReset').click()
    assert points()[0]==[0,0]
    pin.check()
    layout.select_option('capacity')
    f('#mapSearch input').fill("Meridian")
    f('#mapSearch button').click()
    assert 'Disconnected' in f('#mapInfo').inner_text()
    f('#mapFit').click()
    f('#mapHistoric').click()
    f('#mapTime').select_option(index=1)
    page.wait_for_function("document.querySelector('#mapStamp').innerText.includes('Historic')")
    f('#mapLive').click()
    f('#mapPrefs').click()
    f('#mapMinutes').fill('30')
    f('#mapThreshold').fill('9')
    f('#mapOptions button').click()
    page.wait_for_function("window.prefs.minutes===30 && window.prefs.threshold===9")
    for outcome in ['failed','unresolved','settled']:
        f('[data-tab=automation]').click()
        panel=f('[data-outcome='+outcome+']')
        panel.locator('summary').click(position={'x':9,'y':12})
        panel.locator('.traceButton').click()
        f('[data-hop="4"]').wait_for()
        page.wait_for_function("document.querySelector('#mapStamp').innerText.includes('Historic')")
        state={'failed':'Reported failure','unresolved':'Unconfirmed','settled':'Settled'}[outcome]
        assert state in f('[data-hop="2"]').inner_text()
        assert 'Lighthouse' in f('#mapInfo').inner_text()
        assert 'Unknown' not in f('#mapInfo').inner_text()
        f('[data-hop="2"]').click()
        assert f('[data-hop="2"].active').count()==1
    f('#mapLive').click()
    page.wait_for_function("document.querySelector('#mapInfo').innerText.includes('Unknown')")
    page.set_viewport_size(dict(width=375,height=760))
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    f('#mode').click()
    assert f('#networkMap').is_hidden() and f('[data-tab=map]').is_hidden()
    assert not errors, errors
    page.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=which("chromium"))
        for folder in ("static",):
            exercise(browser, Path(__file__).resolve().parents[1] / folder)
            print(folder, "Map passed")
        browser.close()
