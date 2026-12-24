"""Run from the dashboard root. Local assets and simulated plans only."""
from playwright.sync_api import sync_playwright
with sync_playwright() as pw:
 b=pw.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
 for width in [1400,390]:
  p=b.new_page(viewport=dict(width=width,height=900))
  errors=[]
  p.on('pageerror',lambda e: errors.append(str(e)))
  p.route('**/*',lambda route:route.fulfill(path='static/'+(route.request.url.split('/')[-1] or 'index.html')))
  p.goto('http://localhost/')
  for mode in ['v1','dual','lnd']:
   for n in [1,2]:
    p.evaluate("""([mode,n])=>{$('login').close();data={node:'node',height:100,version:'1',caps:{lnd:mode==='lnd'},sync:true,excluded:[],channels:[],peers:[{peer:'A',alias:'Example A'},{peer:'B',alias:'Example B'}],history:[],wallet:[]};last=Date.now();showReview({id:'fake',plan:{kind:'open',legs:data.peers.slice(0,n).map(x=>({peer:x.peer,sat:1500000})),dual_fund:mode==='dual',total_sat:1500000*n,fee:345000,partial:n===2,connect_seconds:5,window:100}})}""",[mode,n])
    s=p.locator('#dialog').inner_text()
    assert ('Dual funding enabled' in s)==(mode=='dual'),s
    assert p.evaluate("()=> $('dialog').scrollWidth <= $('dialog').clientWidth")
    p.locator('#cancel').click()
  assert not errors,errors
  print(width,'single and batch reviews passed')
