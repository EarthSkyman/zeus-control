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
    setup="""() => {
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
      const text=CanvasRenderingContext2D.prototype.fillText;
      window.labels=[];
      CanvasRenderingContext2D.prototype.fillText=function(label,...args){
        if(this.canvas.id==='mapCanvas')window.labels.push(label);
        return text.call(this,label,...args);
      };
      const line=CanvasRenderingContext2D.prototype.lineTo;
      CanvasRenderingContext2D.prototype.lineTo=function(...args){
        if(this.canvas.id==='mapCanvas')window.frameLines++;
        return line.apply(this,args);
      };
      const stroke=CanvasRenderingContext2D.prototype.stroke;
      CanvasRenderingContext2D.prototype.stroke=function(...args){
        if(this.canvas.id==='mapCanvas'&&this.lineWidth===2&&this.strokeStyle===getComputedStyle(this.canvas).getPropertyValue('--mapOk').trim())window.batchRings++;
        return stroke.apply(this,args);
      };
      const clear=CanvasRenderingContext2D.prototype.clearRect;
      CanvasRenderingContext2D.prototype.clearRect=function(...args){
        if(this.canvas.id==='mapCanvas'){window.frameNodes=[];window.frameLines=0;window.batchRings=0;}
        return clear.apply(this,args);
      };
      const arc=CanvasRenderingContext2D.prototype.arc;
      CanvasRenderingContext2D.prototype.arc=function(x,y,r,...args){
        if(this.canvas.id==='mapCanvas'&&r>0){
          window.mapPoints.push([x,y]);
          window.frameNodes.push([x-this.canvas.clientWidth/2,y-this.canvas.clientHeight/2,r]);
        }
        return arc.call(this,x,y,r,...args);
      };
      window.mapPoints=[];
      window.prefs={minutes:60,threshold:6};
      let exclusions={peers:[],revision:0};
      const peerKey='03'+'b'.repeat(64);
      window.liveRows=[{ref:'old',at:10,forward:true,path:['mine0','mine3'],amount:1000}];
      window.liveReads=0;
      call=async (action,r)=>{
        if(action==='view'){
          if(r.liveTraffic)window.liveReads++;
          return {...data,liveTraffic:r.liveTraffic?{revision:0,rows:liveRows.slice()}:undefined};
        }
        if(action==='save_data_exclusions')return exclusions={peers:r.peers,revision:r.revision+1};
        const chart=action==='transaction_history'?{start:1799900000-r.days*86400,step:r.hours*3600,payment:10000,sizes:[10000],
          points:Array.from({length:Math.ceil(r.days*24/r.hours)},(_,i)=>({fee:i+1,events:1,amount:5000,p50:222}))}:null;
        if(action==='transaction_history'&&['prices','balances','network','forecasts','maps'].includes(r.kind))
          return {chart,count:1,pages:1,until:1799900000,scopes:[],rows:[{at:1799896400,values:({
            prices:{offers:4,inbound:33},balances:{mine0:[1000,2000,900,80,2]},network:{10000:{p50:222}},
            forecasts:{volume:1234000,count:3,cost:3000,net:1000}})[r.kind]||{}}]};
        if(action==='transaction_history'&&r.replay){
          const forward=r.kind==='forward';
          const rows=forward?[{at:r.page===1?1799896000:1799897000,path:['mine0','mine3']}]:
            [{at:1799896500,path:['mine0','0x2','mine4']},{at:1799896800,path:['mine0','missing','mine4']}];
          return {rows:rows.map(row=>({...row,amount:123000,fee:12})),pages:forward?2:1,until:1799900000,exclusions};
        }
        if(action==='transaction_history')return {chart,exclusions,hidden:exclusions.peers.length,knownPeers:{[peerKey]:'Test peer'},fields:r.kind==='forward'?['at','incoming','outgoing','amount','fee','ppm']:['at'],count:1,volume:100000,fees:24,pages:1,until:1799900000,
          rows:[{at:1799896500,fee:24,amount:100000,source:'simple',path:r.kind==='forward'?['mine0','mine3']:['mine0','0x1','1x1','2x1','mine3']}]};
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
    }"""
    page.evaluate(setup)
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
    three=f('#map3D')
    assert not three.is_checked()
    # Replay across two history pages. The missing route must never be invented.
    assert f('#trafficSpeed').input_value()=='3'
    # Equal travel per frame on unequal screen paths, including a zero-length hop.
    assert page.evaluate("""() => {
      const advance=points=>{
        const track={previous:0,hop:0,fraction:0,rate:100,arrivals:[0]};
        const position=advanceTraffic(track,points,500);
        return [position,track.arrivals];
      };
      const a={px:0,py:0}, b={px:12,py:16}, c={px:12,py:76};
      return [advance([a,{px:200,py:0}]),advance([a,b,b,c]),advance([a,a,b])];
    }""")==[[0.25,[0]],[2.5,[0,200,200]],[2,[0,0,200]]]
    f('#trafficSpeed').select_option('1')
    f('#trafficFrom').fill('2026-01-01')
    f('#trafficTo').fill('2027-02-01')
    f('#trafficAll').click()
    hud=f('#trafficHud')
    def playing(text):
        page.wait_for_function("s=>document.querySelector('#trafficHud span').textContent.includes(s)",arg=text)
    playing('1 / 3 · Routed')
    assert f('#trafficLists').is_hidden() and three.is_enabled() and not three.is_checked()
    def light():
        return page.evaluate("document.querySelector('#trafficLight').toDataURL()")
    first_light=light()
    page.wait_for_timeout(120)
    assert first_light!=light()
    playing('2 / 3 · Rebalance')
    playing('3 / 3 · Routed')
    hud.wait_for(state='hidden')
    assert 'Replayed 3 · 1 unavailable' in f('#trafficStatus').inner_text()
    assert not three.is_disabled() and not three.is_checked()
    f('#trafficToggle').click()
    f('[data-show-all=rebalance]').click()
    assert '1 highlighted · 1 unavailable' in hud.inner_text()
    assert not three.is_checked() and three.is_enabled() and f('#trafficLight').is_hidden()
    page.wait_for_function('window.frameLines===1537')
    assert f('[data-play=rebalance]').bounding_box()['x']==f('#trafficRebalances [data-row]').first.bounding_box()['x']
    f('#trafficRebalances [data-show]').first.click()
    assert hud.is_hidden() and 'No complete paths' in f('#trafficStatus').inner_text()
    f('#trafficForwards [data-show]').last.click()
    page.wait_for_function('window.frameLines===1536')
    f('[data-show-all=forward]').click()
    assert '2 highlighted' in hud.inner_text()
    f('#trafficStop').click()
    assert not three.is_checked()
    f('#trafficSpeed').select_option('px400')
    f('#trafficRebalances [data-row]').last.click()
    playing('1 / 1 · Rebalance')
    f('#trafficStop').click()
    assert not three.is_checked()
    three.check()
    f('[data-play=forward]').click()
    playing('1 / 2 · Routed')
    assert three.is_checked() and three.is_enabled()
    three.uncheck()
    assert hud.is_visible() and f('#trafficLight').is_visible()
    f('#trafficStop').click()
    f('[data-play=rebalance]').click()
    playing('1 / 1 · Rebalance')
    f('#trafficStop').click()
    f('#trafficTo').fill('2026-01-01')
    page.wait_for_function("document.querySelector('#trafficStatus').textContent.startsWith('0 records')")
    f('#trafficToggle').click()
    live=f('#trafficLive')
    assert not live.is_checked() and page.evaluate('liveReads')==0
    live.check()
    page.wait_for_function('liveReads===1')
    assert hud.is_hidden()
    page.evaluate('''async()=>{liveRows.push({...liveRows[0],ref:"new"}, {ref:"reb",at:12,amount:5000,forward:false,path:["mine0","0x2","mine4"]});await refresh()}''')
    playing('Live · 1 / 2 · Routed')
    assert not three.is_checked()
    page.evaluate('refresh()')
    playing('Live · 2 / 2 · Rebalance')
    hud.wait_for(state='hidden')
    page.evaluate('refresh()')
    assert hud.is_hidden()
    live.uncheck()
    page.evaluate('liveRows.push({...liveRows[0],ref:"away"})')
    live.check()
    page.wait_for_function('liveReads>=5')
    assert hud.is_hidden()
    live.uncheck()
    # Real pointer events on the canvas. Only inspect the review payload, never execute.
    page.evaluate("""()=>{
      data.peers=[96,97,98].map(i=>({peer:'n'+i,alias:'Station '+i,addresses:[],capacity:100000,count:3,central:1}));
      data.excluded=['n98'];
      data.opening_minimums={n96:{minimum_sat:1000000,expires:1800000000}};
      const previous=call;
      window.reviews=[];
      call=async(action,args)=>{
        if(action==='review'){reviews.push(args.args);throw Error('Offline review')}
        return previous(action,args);
      };
      render();
    }""")
    canvas=f('#mapCanvas')
    def select_peer(peer):
        f('#mapSearch input').fill(peer)
        f('#mapSearch button').click()
        canvas.dblclick()
    def rings(count):
        page.wait_for_function('n=>window.batchRings===n',arg=count)
        assert f('#mapLegend .batchKey').is_visible()==bool(count)
    rings(0)
    assert f('#mapOpenBody').is_hidden()
    select_peer('fixture')
    select_peer('n98')
    assert f('#mapOpenBody').is_hidden()
    select_peer('n96')
    select_peer('n96')
    ticks=f('#mapOpenBody tbody input:checked')
    assert ticks.count()==1 and f('#mapOpenBody').is_visible()
    rings(1)
    three.check()
    select_peer('n97')
    assert ticks.count()==2 and f('#connectionLimits').is_visible()
    rings(2)
    assert page.evaluate('reviews.length')==0
    f('#grid [data-row=n96] input').uncheck()
    rings(1)
    f('[data-tab=nodes]').click()
    assert f('#tablePage #grid tbody tr').count()==3
    assert f('#grid tbody input:checked').count()==0
    f('[data-tab=map]').click()
    assert ticks.count()==1 and f('#grid tbody tr').count()==2
    rings(1)
    f('#grid .all').check()
    rings(2)
    f('#overrideMinimum').check()
    f('#batch').click()
    page.wait_for_function('reviews.length===1')
    args=page.evaluate('reviews[0]')
    assert args['kind']=='open' and args['override_minimum']
    assert {leg['peer'] for leg in args['legs']}=={'n96','n97'}
    assert all(leg['sat']==500000 for leg in args['legs'])
    f('#mapOpenClear').click()
    rings(0)
    assert f('#grid tbody tr').count()==0 and f('#batch').is_disabled()
    f('#mapOpenToggle').click()
    f('#mapInfo [data-clear]').click()
    three.uncheck()
    lines=f('#mapChannels')
    assert lines.is_checked()
    def expect_lines(count):
        page.wait_for_function(f'window.frameLines==={count}')
    expect_lines(1534)
    lines.uncheck()
    expect_lines(0)
    f('#mapHome').click()
    expect_lines(96)
    f('#mapSearch input').fill("Meridian")
    f('#mapSearch button').click()
    expect_lines(17)
    three.check()
    expect_lines(17)
    f('#mapInfo [data-clear]').click()
    expect_lines(0)
    three.uncheck()
    lines.check()
    expect_lines(1534)
    hide=f('#mapHide')
    assert hide.is_checked()
    def labels():
        return page.evaluate("""async()=>{
          await new Promise(requestAnimationFrame);
          window.labels=[];
          document.querySelector('#mapFit').click();
          await new Promise(requestAnimationFrame);
          return window.labels;
        }""")
    assert labels()==[]
    hide.uncheck()
    assert len(labels())>1
    hide.check()
    full=f('#mapFull')
    before=f('#mapCanvas').bounding_box()['height']
    full.click()
    page.wait_for_function("document.fullscreenElement && document.querySelector('#mapCanvas').clientHeight>"+str(before))
    full.click()
    page.wait_for_function("!document.fullscreenElement")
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
    page.mouse.move(x,y)
    assert labels()==['My node']
    page.mouse.move(10,10)
    assert labels()==[]
    spacing=f('#mapSpacing')
    assert spacing.input_value()=='1'
    def frame():
        return page.evaluate("async()=>{await new Promise(requestAnimationFrame);return window.frameNodes}")
    emphasis=f('#mapEmphasize')
    effects=f('#mapEffects')
    perspective,fade,background=[f('#map'+key) for key in ('Perspective','Fade','Backdrop')]
    assert emphasis.is_checked() and effects.is_hidden()
    page.mouse.move(10,10)
    original=frame()
    emphasis.uncheck()
    normal=frame()
    # Our fixture has the largest capacity. Both frames include the outer ring.
    assert original[2:]==normal[2:]
    assert abs(normal[0][2]-normal[1][2]-3)<.001
    assert abs(normal[1][2]/original[1][2]-10.6/11)<.001
    emphasis.check()
    assert frame()==original
    def test_spacing():
        page.mouse.move(10,10)
        before=frame()
        spacing.fill('2.5')
        enlarged=frame()
        assert len(enlarged)==len(before)>=161
        for (a,b,r),(c,d,s) in zip(before,enlarged):
            assert abs(c-a*2.5)<.01 and abs(d-b*2.5)<.01 and r==s
        page.mouse.move(x,y)
        page.mouse.down(button='middle')
        page.mouse.move(x+55,y+44,steps=4)
        page.mouse.up(button='middle')
        moved=frame()
        assert len(moved)==len(enlarged)
        for (a,b,r),(c,d,s) in zip(enlarged,moved):
            assert abs(c-a-55)<1 and abs(d-b-44)<1 and r==s
        assert not f('#mapInfo [data-clear]').count()
        spacing.fill('99')
        spacing.press('Enter')
        assert spacing.input_value()=='2.5'
        fitted=points()
        spacing.fill('1')
        assert points()==fitted
    test_spacing()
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
    manual=points()
    three.check()
    effects.click()
    assert all(not control.is_checked() for control in (perspective,fade,background))
    baseline=frame()
    perspective.check()
    strong=frame()
    assert min(r for _,_,r in strong)<min(r for _,_,r in baseline)
    assert any(a[2]>b[2] for a,b in zip(strong,baseline))
    pixels="document.querySelector('#mapCanvas').toDataURL()"
    bright=page.evaluate(pixels)
    fade.check()
    assert frame()==strong and page.evaluate(pixels)!=bright
    background.check()
    assert f('#mapStage.shaded').count()==1
    for control in (background,fade,perspective):
        control.uncheck()
    assert frame()==baseline
    effects.click()
    initial=points()
    assert initial!=manual
    move_owner()
    rotated=points()
    assert rotated!=initial
    f('#mapCanvas').press('ArrowRight')
    assert points()!=rotated
    f('#mapReset').click()
    assert points()==initial
    three.uncheck()
    assert points()==manual
    f('#mapReset').click()
    assert points()[0]==[0,0]
    pin.check()
    layout.select_option('capacity')
    three.check()
    assert [0,0] in points()
    test_spacing()
    page.mouse.move(x,y)
    assert len(labels())==1
    page.mouse.click(x,y)
    assert f('#mapInfo [data-clear]').is_visible()
    f('#mapSearch input').fill("Meridian")
    f('#mapSearch button').click()
    assert 'Disconnected' in f('#mapInfo').inner_text()
    f('#mapFit').click()
    f('#mapHistoric').click()
    f('#mapTime').select_option(index=1)
    page.wait_for_function("document.querySelector('#mapStamp').innerText.includes('Historic')")
    assert three.is_checked() and len(points())>=161
    f('#mapLive').click()
    page.set_viewport_size(dict(width=375,height=760))
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    assert len(points())>=161
    three.uncheck()
    assert points()[0]==[0,0]
    three.check()
    page.set_viewport_size(dict(width=1520,height=860))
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
        assert three.is_disabled()
        assert state in f('[data-hop="2"]').inner_text()
        assert 'Lighthouse' in f('#mapInfo').inner_text()
        assert 'Unknown' not in f('#mapInfo').inner_text()
        f('[data-hop="2"]').click()
        assert f('[data-hop="2"].active').count()==1
        if outcome=='failed':
            f('[data-tab=nodes]').click()
            f('[data-tab=map]').click()
            assert three.is_enabled()
            assert not f('[data-hop]').count()
        elif outcome=='unresolved':
            f('#mapLive').click()
            assert three.is_enabled()
            assert not f('[data-hop]').count()
    f('[data-on-map]').click()
    assert three.is_enabled() and three.is_checked()
    assert '1 highlighted' in hud.inner_text()
    assert f('#trafficLight').is_hidden()
    f('#trafficStop').click()
    page.evaluate("""() => {
        const original=call;
        let busyOnce=true;
        call=async (action,r)=>{
          if(action==='transaction_history'&&r.replay&&busyOnce){
            busyOnce=false;throw Error('Another request is running.');
          }
          return original(action,r);
        };
        networkMap.open({outcome:'settled',run:'fixture',path:['mine0','0x2','mine4'],at:1799896500,amount:123000,fee:12});
    }""")
    page.set_viewport_size(dict(width=375,height=760))
    f('#trafficTo').fill('2027-02-01')
    f('#trafficToggle').click()
    f('[data-clear]').click()
    f('#trafficForwards [data-row]').first.wait_for()
    assert three.is_enabled()
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    f('#trafficTo').fill('2026-01-01')
    f('#trafficToggle').click()
    hide.uncheck()
    pin.uncheck()
    layout.select_option('centrality')
    emphasis.uncheck()
    effects.click()
    for control in (background,fade,perspective):
        control.check()
    spacing.fill('3.5')
    lines.uncheck()
    page.reload()
    page.evaluate(setup)
    page.evaluate("render()")
    page.set_viewport_size(dict(width=1520,height=860))
    f('[data-tab=map]').click()
    f('#mapInfo h2').wait_for()
    assert f('#trafficSpeed').input_value()=='px400'
    assert f('#trafficFrom').input_value()==f('#trafficTo').input_value()=='2026-01-01'
    assert not emphasis.is_checked()
    assert all(control.is_checked() for control in (perspective,fade,background))
    assert f('#mapStage.shaded').count()==1
    assert spacing.input_value()=='3.5'
    assert not lines.is_checked()
    expect_lines(0)
    assert three.is_checked() and not hide.is_checked()
    assert not pin.is_checked() and layout.input_value()=='centrality'
    assert len(labels())>1
    page.evaluate("Object.defineProperty(document,'fullscreenEnabled',{value:false})")
    full.click()
    assert full.get_attribute('aria-pressed')=='true'
    page.keyboard.press('Escape')
    assert full.get_attribute('aria-pressed')=='false'
    page.evaluate("switchTab('records')")
    f('#exclusionSearch').fill("Test peer")
    f('#exclusionPeers input').check()
    f('#saveExclusions').click()
    assert 'Records hidden in this period · 1' in f('#exclusionSummary').inner_text()
    f('#onlyExcluded').check()
    assert f('#exclusionPeers input').is_checked()
    f('#exclusionPeers input').uncheck()
    f('#saveExclusions').click()
    assert f('#exclusionSummary').is_hidden()
    f('#recordDays').select_option("7")
    f('#historyHours').select_option("1")
    assert f('#historyPlot rect').count()==168
    f('#historyPlot').press('Home')
    assert f('#historyPlot').get_attribute('aria-valuenow')=='0'
    f('#historyMetric').select_option('amount')
    for direction in ('descending','ascending'):
        f('#recordHead button').nth(4).click()
        assert f('#recordHead th').nth(4).get_attribute('aria-sort')==direction
    f('#historyDays').fill('5')
    f('#historyDays').press('Enter')
    assert f('#historyPlot rect').count()==120
    page.evaluate("""() => {
        recordNode='';
        document.querySelector('#historyHours').value='24';
        document.querySelector('#recordDays').value='180';
        historyMetrics={};
        render();
    }""")
    assert f('#recordDays').input_value() == f('#historyDays').input_value() == '5'
    assert f('#historyMetric').input_value() == 'amount'
    assert f('#historyHours').input_value() == '1'
    f('#recordRows button').click()
    f('#mapInfo [data-return]').wait_for()
    info=f('#mapInfo').inner_text()
    assert 'Lighthouse → My node' in info and 'My node → Summit' in info and 'Fees earned' in info,info
    f('#mapInfo [data-return]').click()
    f('#failureTab').click()
    assert 'Failed' in f('#recordRows').inner_text()
    f('#failureKind').select_option('failed_rebalance')
    assert 'Show route' in f('#recordRows').inner_text()
    f('#archiveTab').click()
    assert '33' in f('#recordRows').inner_text()
    for series,text in [('balances','View channels'),('network','222'),('forecasts','1,234'),('maps','Open snapshot')]:
        f('#recordSeries').select_option(series)
        assert text in f('#recordRows').inner_text()
    f('#recordRows button').click()
    assert f('#mapHistoric').get_attribute('aria-pressed')=='true'
    page.evaluate("switchTab('records')")
    f('#rebalanceTab').click()
    assert 'simple' in f('#recordRows').inner_text()
    f('#recordRows button').click()
    assert 'Fees paid' in f('#mapInfo').inner_text()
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
