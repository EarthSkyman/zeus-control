'use strict';
const $=id=>document.getElementById(id);
function applyTheme(dark){
 document.documentElement.dataset.theme=dark?'dark':'light';
 $('theme')?.setAttribute('aria-checked',String(dark));
}
try{applyTheme(localStorage.getItem('zeus.theme')==='dark')}catch{applyTheme(false)}
$('theme')?.addEventListener('click',()=>{
 applyTheme(document.documentElement.dataset.theme!=='dark');
 try{localStorage.setItem('zeus.theme',document.documentElement.dataset.theme)}catch{}
});
let token=sessionStorage.getItem('zc.token')||'';
$('login').oncancel=e=>e.preventDefault();
$('auth').onsubmit=e=>{
 e.preventDefault();
 token=$('access').value;
 $('access').value='';
 $('login').close();
 refresh();
};
if(!token)$('login').showModal();
const esc=s=>String(s??'').replace(/[<>"'&]/g,k=>({'<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;','&':'&amp;'}[k]));
const num=v=>v==null?'—':Number(v).toLocaleString('en-US',{maximumFractionDigits:3});
let denomination='sat';
const xbt=()=>denomination==='XBT';
const decimal=(v,places)=>{
 if(v==null)return '—';
 const [whole,fraction='']=String(Math.abs(v)).split('.');
 const raw=whole.padStart(places+1,'0'),cut=raw.length-places;
 const tail=(raw.slice(cut)+fraction).replace(/0+$/,'');
 return (v<0?'-':'')+raw.slice(0,cut)+(tail?'.'+tail:'');
};
const sat=v=>xbt()?decimal(v,11):v==null?'—':num(v/1000);
const amount=v=>v==null?'—':sat(v)+' '+denomination;
const principal=v=>xbt()?decimal(v,8)+' XBT':num(v)+' sat';
const feeAmount=v=>xbt()?amount(v):num(v)+' msat';
const baseFee=v=>xbt()?decimal(v,11):num(v);
const compact=v=>v==null?'—':xbt()?sat(v):Number(v/1000).toLocaleString('en-US',{notation:'compact',maximumFractionDigits:2});
const short=k=>k?k.slice(0,9)+'…'+k.slice(-6):'—';
const alias=c=>c.alias||short(c.peer);
const line=(a,b)=>`<div class="line"><span>${a}</span><b>${b}</b></div>`;
const dot=(color,text)=>`<i class="${color}"></i>${text}`;
const fixed=v=>Number(v).toFixed(1)+'%';
const add=(rows,key)=>rows.some(c=>c[key]==null)?null:rows.reduce((n,c)=>n+c[key],0);
const bars=(pct,big=false)=>`<div class="bar ${big?'big':''}"><span style="width:${pct}%">${big&&pct>=12?fixed(pct):''}</span><span style="width:${100-pct}%">${big&&pct<=88?fixed(100-pct):''}</span></div>`;
let data,tab='treasury',busy=false,reading=null,last=0,page=0,expanded=new Set(),picked=new Map(),key='',descending=true,review=null;
const selected=()=>picked.size;
const channels=()=>tab==='channels';
const error=(msg='')=>{$('alert').hidden=!msg;$('alert').textContent=msg};
const block=()=>busy||!data||Date.now()-last>45000||data.pending;
const walletIcon='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M5 6 16 3a2 2 0 0 1 2 2v2M5 6h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2Z"/><path d="M21 11h-5a2 2 0 0 0 0 4h5"/></svg>';
async function call(action,args={}){
 const r=await fetch('/api',{method:'POST',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:JSON.stringify({action,...args}),cache:'no-store'});
 if(r.status===403){
  sessionStorage.removeItem('zc.token');
  token='';
  $('authHint').textContent='Access denied. Check the server token and local URL.';
  if(!$('login').open)$('login').showModal();
 }
 if(r.ok)sessionStorage.setItem('zc.token',token);
 if(!r.ok)throw Error(r.status===403?'Session changed. Reload this private page.':'Connection interrupted. Check recent operations before another request.');
 const out=await r.json();if(out.error)throw Error(out.error);return out;
}
async function refresh(){
 if(!token||busy||reading||quoting)return;
 $('refresh').disabled=true;
 reading=call('view');
 try{
  data=await reading;last=Date.now();
  $('updated').textContent='Updated '+new Date().toLocaleTimeString();
  $('name').textContent=data.alias;
  $('network').textContent='XBT mainnet · '+num(data.height);
  $('dot').className='green';
  if(!data.sync&&!data.pending)error('Chain sync unverified. Funding, splicing and rebalancing paused. Fee edits remain available.');else if(data.pending)error(data.hold||"Pending native confirmation");else if(data.activating)error(num(data.activating)+' funded channels awaiting lock-in. Independent operations available.');else error();
  render();scheduleEstimate();
 }catch(e){last=0;$('dot').className='amber';error(e.message);buttons()}
 finally{reading=null;$('refresh').disabled=false}
}
function receive(){
 const c=data.channels.filter(x=>!x.closure),w=data.wallet,confirmed=add(w.filter(x=>x.status==='confirmed'),'amount');
 const available=add(w.filter(x=>x.status==='confirmed'&&!x.reserved),'amount');
 const pending=add(w.filter(x=>x.status!=='confirmed'),'amount');
 const owned=add(c,'owned'),remote=add(c,'remote'),total=add(c,'capacity');
 const sending=add(c.filter(x=>x.usable),'spend'),receiving=add(c.filter(x=>x.usable),'receive');
 const resolving=data.channels.some(x=>x.closure==="unresolved");
 const uncertain=resolving||data.splicing||data.history.some(x=>x.kind==='open'&&x.status==='pending'&&x.change==null);
 const equity=uncertain||owned==null?null:owned+confirmed+pending;
 $('treasury').innerHTML=`<div class="stats">
 <div class="panel asset"><div class="kicker"><span class="icon">Σ</span> Owned equity</div>
 <strong>${sat(equity)} <em>${denomination}</em></strong>${line('Local channel balance',amount(owned))}${line('Wallet incl. pending',amount(confirmed+pending))}${data.splicing?'<small>Equity pending splice confirmation.</small>':resolving?'<small>Closure settlement pending. Equity unavailable.</small>':c.length<data.channels.length?'<small>Closed channels excluded. Wallet proceeds counted once.</small>':''}</div>
 <div class="panel asset"><div class="kicker"><span class="icon">${walletIcon}</span> Confirmed wallet</div>
 <strong>${sat(confirmed)} <em>${denomination}</em></strong>${line('Unreserved',amount(available))}${line('Unconfirmed',amount(pending))}</div>
 <div class="panel capacity"><div class="kicker">Total Capacity <small>${c.length} channels</small></div>
 <strong>${sat(total)} <em>${denomination}</em></strong>${total&&owned!=null?bars(owned*100/total,true):''}
 <div class="sides"><div>${dot('green','Outbound')}<b>${amount(owned)}</b><small>Spendable · ${amount(sending)}</small></div>
 <div>${dot('blue','Inbound')}<b>${amount(remote)}</b><small>Receivable · ${amount(receiving)}</small></div></div></div>
 </div>
 <div class="panel receive"><div class="kicker"><span class="icon">↙</span><h2>Receive XBT on-chain</h2><small>Native CLN wallet</small></div>
 <div class="address"><code id="address">${esc(data.address)}</code><button id="copy">Copy address</button></div>
 <div class="outputs"><h3>Wallet outputs</h3>${w.map(x=>`<div class="output"><code title="${esc(x.output)}">${short(x.output)}</code><span>${x.reserved?'Reserved':esc(x.status)} · ${num(x.depth)} confirmations</span><b>${amount(x.amount)}</b></div>`).join('')||'No wallet outputs'}</div></div>
 ${lightningPanel(receiving)}
 ${earningsHtml()}${historyHtml()}`;
 $('copy').onclick=()=>copyText('address','copy');
 $('createInvoice').onclick=newInvoice;
 for(const b of document.querySelectorAll('[data-invoice]'))b.onclick=()=>showInvoice(data.invoices[b.dataset.invoice]);
 const detail=$('invoiceDetail');
 if(detail&&$('dialog').open){
  const i=data.invoices?.find(i=>i.id===detail.dataset.id);
  if(!i)modal('Lightning invoice','<p>Invoice status unavailable. Check recent invoices.</p>',null);
  else if(invoiceState(i)!==detail.dataset.state)showInvoice(i);
 }
}
const invoiceState=i=>i.status==='paid'?'Paid':i.status==='expired'||i.expires*1000<=Date.now()?'Expired':'Unpaid';
const invoiceTime=i=>(i.paid?'Paid ':invoiceState(i)==='Expired'?'Expired ':'Expires ')+new Date((i.paid||i.expires)*1000).toLocaleString();
function lightningPanel(receivable){
 const invoices=data.invoices;
 return `<div class="panel receive lightning">
 <div class="kicker"><span class="icon">ϟ</span><h2>Receive Lightning</h2><button class="solid" id="createInvoice" ${block()||!data.sync||!invoices?'disabled':''}>Create invoice</button></div>
 <p>XBT Lightning · BOLT11 · ${amount(receivable)} receivable</p>
 ${!invoices?'<p role="status">Invoice history unavailable. Refresh to check CLN.</p>':invoices.length?
 '<h3>Recent invoices</h3>'+invoices.map((i,n)=>`<button class="invoiceRow" data-invoice="${n}">
 <span>${esc(i.description)}<small>${invoiceTime(i)}</small></span><b>${amount(i.received??i.amount)}</b>
 <span class="invoiceState ${invoiceState(i)}">${invoiceState(i)}</span></button>`).join(''):''}</div>`;
}
function newInvoice(){
 if(block()||!data.sync)return;
 const id=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
 modal('Receive Lightning',field('invoiceSat','Amount (sat)','',1)+
  '<label class="field">Description (optional)<input id="invoiceNote" maxlength="120" placeholder="Zeus Lightning payment"></label>'+
  '<p>Share only with an XBT Lightning wallet. The invoice expires in one hour. The payer can see the description.</p>',()=>{},'Create invoice');
 configAction=async()=>{
  if(busy)return;
  const sat=val('invoiceSat'),description=$('invoiceNote').value.trim();
  if(!Number.isSafeInteger(sat)||sat<1){$('error').textContent='Enter at least one whole sat.';return}
  busy=true;$('accept').disabled=$('cancel').disabled=true;
  $('invoiceSat').disabled=$('invoiceNote').disabled=true;
  try{
   if(reading)await reading;
   const i=await call('receive',{id,sat,description});
   showInvoice(i);
  }catch(e){
   modal('Check recent invoices','<p>'+esc(e.message)+'</p><p>Check Treasury before creating another invoice.</p>',null);
  }finally{
   busy=false;$('accept').disabled=$('cancel').disabled=false;
   await refresh();
  }
 };
}
function showInvoice(i){
 const state=invoiceState(i),active=state==='Unpaid';
 modal('Lightning invoice',`<div id="invoiceDetail" data-id="${i.id}" data-state="${state}">
 ${line('Status','<span class="invoiceState '+state+'">'+state+'</span>')}
 ${line('Requested',amount(i.amount))}${i.received!=null?line('Received',amount(i.received)):''}
 <p>${esc(i.description)}</p><small>${invoiceTime(i)}</small>
 ${active?'<canvas id="invoiceQR" aria-label="XBT Lightning invoice QR code"></canvas><code id="bolt11">'+esc(i.bolt11)+'</code><button type="button" id="copyInvoice">Copy invoice</button>':''}</div>`,null);
 if(!active)return;
 $('copyInvoice').onclick=()=>copyText('bolt11','copyInvoice');
 try{
  const qr=qrcode(0,'M');
  qr.addData(i.bolt11.toUpperCase(),'Alphanumeric');qr.make();
  const canvas=$('invoiceQR'),ctx=canvas.getContext('2d'),n=qr.getModuleCount();
  canvas.width=canvas.height=(n+8)*6;
  ctx.fillStyle='white';ctx.fillRect(0,0,canvas.width,canvas.height);ctx.fillStyle='black';
  for(let y=0;y<n;y++)for(let x=0;x<n;x++)if(qr.isDark(y,x))ctx.fillRect((x+4)*6,(y+4)*6,6,6);
 }catch{ $('invoiceQR').hidden=true;$('error').textContent='QR unavailable. Copy the invoice instead.' }
}
async function copyText(id,button){
 const el=$(id),btn=$(button);
 try{
  if(navigator.clipboard)await navigator.clipboard.writeText(el.textContent);
  else{const r=document.createRange();r.selectNodeContents(el);const s=getSelection();s.removeAllRanges();s.addRange(r);if(!document.execCommand('copy'))throw Error()}
  btn.textContent='Copied';
 }catch{btn.textContent='Select text to copy'}
}
function report(r){
 if(r.kind==='close'&&r.status==='settled')return line('Wallet proceeds',amount(r.proceeds))+line('Total transaction fee',amount(r.mining_fee));
 if(r.kind==='open'){
  const batch=r.count>1&&r.partial_allowed!=null;
  const summary=batch?line('Partial funding',r.partial_allowed?'Allowed':'Off')+line('Offered to CLN',num(r.offered_count)+' / '+num(r.count)):'';
  const diagnostics=(r.rejections||[]).map(d=>
   '<p><b>'+ (d.peer?detailText(d.peer):'Funding request')+'</b>'+
   (d.reason?'<br>CLN reported “'+esc(d.reason)+'”':'')+'</p>'+
   (d.minimum_sat!=null?line(d.usable?'Minimum usable capacity':'Minimum channel size',principal(d.minimum_sat)):'')+
   (d.usable?'<p>Funding must also cover reserves and applicable fees.</p>':'')
  ).join('');
  return summary+(diagnostics||(r.reported_peer?'<p>Refusal reported for '+detailText(r.reported_peer)+'</p>':''));
 }
 if(r.maxfee==null)return '';
 if(r.status==='pending')return line('Approved fee ceiling',amount(r.maxfee))+'<p>Waiting for native payment reconciliation.</p>';
 return (r.target?line('Balance target',esc(r.target)):'')+
  line('Reviewed liquidity remaining',amount(r.remaining))+
  line('Routing fees paid',amount(r.fee||0))+
  line('Fee allowance remaining',amount(r.maxfee-(r.fee||0)));
}
function historyHtml(){
 if(!data.history.length)return '';
 return '<div class="panel activity"><h3>Recent operations</h3>'+data.history.map(x=>`<details><summary>${esc(new Date(x.created*1000).toLocaleString())} · ${esc({shift:'Rebalance',balance:'Batch rebalance',fees:'Fee update',open:'Opening',splice:'Splice',close:'Channel close'}[x.kind])} · <b>${esc(x.status)}</b> ${x.funded_count?num(x.funded_count)+'/'+num(x.count)+' funded':x.count?num(x.done)+'/'+num(x.count):''} ${x.status==='pending'&&(x.kind==='close'||x.kind==='splice'||x.kind==='open'&&x.change==null)?'· fee pending':x.fee!=null?'· '+amount(x.fee)+' paid':''}</summary><p>${esc(x.message)}</p>
 ${funded(x)}${report(x)}${x.txid?'<code>'+esc(x.txid)+'</code>':''}${x.change!=null?line('Wallet change',amount(x.change)):''}${x.moved?line('Moved',amount(x.moved)):''}
 ${(x.details||[]).map(d=>'<p>'+detailText(d)+'</p>').join('')}</details>`).join('')+'</div>';
}
const ours={alias:'Channel',state:'State',online:'Link',capacity:'Capacity',owned:'Our side',remote:'Theirs',spend:'Spendable',receive:'Receivable',base:'Base',ppm:'PPM',attempts:'Attempts',settled:'Settled',volume:'Forwarded',earned:'Earned',cost:'Spent'};
const others={alias:'Node',online:'Link',count:'Channels',capacity:'Total capacity',central:'Centrality %',outgoing:'Out ppm',incoming:'In ppm',base:'Out base'};
const head=keys=>keys.split(' ').map(k=>`<button data-sort="${k}">${(channels()?ours:others)[k]}${k===key?(descending?' ↓':' ↑'):''}</button>`).join('');
const td=(title,body,cls='')=>`<td class="${cls}" data-label="${title}">${body}</td>`;
let selectable=[];
const idOf=x=>channels()?x.id:x.peer;
const cost=x=>x.mining_sat==null?null:x.mining_sat*1000+x.paid+(x.splice_paid||0);
function channelState(c,raw=false){
 const normal=c.state==='CHANNELD_NORMAL'&&!c.closure;
 let label=c.state||'Unknown';
 if(!raw){
  if(c.closure)label=c.closure==='settled'?'Closed · on-chain':'Settlement pending';
  else if(normal)label='Normal';
  else if(c.state==='CHANNELD_AWAITING_LOCKIN')label='Awaiting lock-in';
  else label=label.replace(/^CHANNELD_/,'').replaceAll('_',' ').toLowerCase().replace(/^./,x=>x.toUpperCase());
 }
 return `<span class="${normal?'':'channel-warning'}">${esc(label)}</span>`;
}
function table(){
 const rows=channels()?data.channels:data.peers;
 const query=$('search').value.trim().toLowerCase();
 const value=x=>key==='cost'?cost(x):key==='alias'?alias(x):x[key];
 const list=rows.filter(x=>[x.alias,x.peer,x.scid].join(' ').toLowerCase().includes(query)).sort((a,b)=>{
  const x=value(a),y=value(b);
  return x==null||y==null?Number(x==null)-Number(y==null):(descending?-1:1)*(typeof x==='string'?x.localeCompare(y):x-y);
 });
 const per=18,pages=Math.max(1,Math.ceil(list.length/per));
 page=Math.max(0,Math.min(pages-1,page));
 $('results').textContent=list.length+' '+(channels()?'channels':'nodes')+' · '+selected()+' selected';
 $('page').textContent=(page+1)+' / '+pages;
 $('prev').disabled=page===0;$('next').disabled=page===pages-1;
 $('sort').value=key;$('order').textContent=descending?'↓':'↑';
 $('legend').textContent=(channels()?'Green = local · Blue = remote':'Public capacity · Directional fee medians')+
  (xbt()?' · Amounts in XBT':' · Base in msat · Other amounts in sat');
 const columns=channels()?['alias','state online','capacity','owned remote','spend receive','base ppm','settled attempts','volume','earned cost']:['alias','online','count','capacity','central','outgoing','incoming','base'];
 const max=Math.max(1,...rows.map(x=>x.capacity||0));
 const out=list.slice(page*per,(page+1)*per).map(c=>{
  const id=idOf(c),open=expanded.has(id),protectedPeer=c.closure||[c.peer,id,c.scid,c.output].some(k=>data.excluded.includes(k));
  const status=`<span class="status ${c.online?'':'off'}">${dot(c.online?'green':'amber',c.online?'Online':'Offline')}</span>`;
  const name=td('Name',`<button class="alias" data-do="expand" aria-expanded="${open}" title="${esc(c.peer)}">${open?'▾':'▸'} ${esc(alias(c))}</button>`,'peer');
  const controls=td('Manage',`<div class="manage">
  ${!c.online?'<button data-do="connect" title="Connect">Connect</button>':''}
  <button data-do="open" ${protectedPeer?'disabled':''}>Open</button>
  ${channels()?`<button data-do="splice" title="${esc(c.splice_block||'Add or withdraw channel funds')}">Splice</button>
  <button data-do="close" title="${esc(c.close_block||'Request a cooperative close')}">Close</button>`:''}
  <input type="checkbox" ${protectedPeer?'disabled':''} aria-label="Select ${esc(alias(c))}" ${picked.has(id)?'checked':''}></div>`,'manageCell');
  const split=(a,b)=>`<b>${a}</b><small>${b}</small>`;
  const row=channels()?
    td('State / link',channelState(c)+status)+td('Capacity',sat(c.capacity)+(c.capacity&&c.owned!=null?bars(c.owned*100/c.capacity):''))+
    td('Our side / theirs',c.closure?'—':split(sat(c.owned),sat(c.remote)))+td('Spend / receive',c.closure?'—':split(sat(c.spend),sat(c.receive)))+
    td('Base / ppm',split(baseFee(c.base),num(c.ppm)))+td('Settled / attempts',num(c.settled)+' / '+num(c.attempts))+
    td('Forwarded',sat(c.volume))+td('Earned / spent',split(sat(c.earned),sat(cost(c)))):
    td('Link',status)+td('Channels',num(c.count))+td('Capacity',`<span title="${amount(c.capacity)}">${compact(c.capacity)}</span><div class="gauge"><i style="width:${Math.sqrt(c.capacity/max)*100}%"></i></div>`)+
    td('Centrality %',num(c.central)+'%')+td('Out ppm',num(c.outgoing))+td('In ppm',num(c.incoming))+td('Out base',baseFee(c.base));
  const attrs=`data-row="${esc(id)}" ${protectedPeer?'data-protected':''}`;
  return `<tr ${attrs}>${name+row+controls}</tr>${open?`<tr class="more" ${attrs}><td colspan="${columns.length+1}">${detail(c)}</td></tr>`:''}`;
 }).join('');
 $('grid').innerHTML=`<table class="${channels()?'local':'public'}"><thead><tr>${columns.map(x=>'<th>'+head(x)+'</th>').join('')}<th>Manage <input type="checkbox" class="all" aria-label="Select all matching rows" title="All matching rows across pages"></th></tr></thead><tbody>${out}</tbody></table>`+(out?'':'<p class="empty">No matches</p>');
 selectable=list.filter(c=>!c.closure&&![c.peer,idOf(c),c.scid,c.output].some(k=>data.excluded.includes(k)));
 $('mobileAll')?.remove();
 $('results').insertAdjacentHTML('beforeend','<label id="mobileAll"><input type="checkbox" class="all"> Select all</label>');
 const n=selectable.filter(x=>picked.has(idOf(x))).length;
 for(const el of document.querySelectorAll('.all')){
  el.checked=n>0&&n===selectable.length;el.indeterminate=n>0&&!el.checked;
  el.onchange=()=>{for(const c of selectable)if(el.checked)picked.set(idOf(c),c.peer);else picked.delete(idOf(c));table()};
 }
 buttons();
}
function detail(c){
 const peer=`<div><small>Public key</small><code>${esc(c.peer)}</code></div>`;
 const field=(k,v)=>`<div><small>${k}</small><span>${esc(v??'Unknown')}</span></div>`;
 return `<div class="detail">${peer}${channels()?field('Channel ID',c.id)+field('Funding outpoint',c.output)+field('Short channel ID',c.scid)+
  `<div><small>State</small>${channelState(c,true)}</div>`+field('Funding',c.origin)+field('Visibility',c.private?'Private':'Public')+
  field('In-flight HTLCs',c.htlcs)+field('Maximum outgoing HTLC',amount(c.maxhtlc))+field('Local reserve',amount(c.reserve))+
  field('Mining share',c.mining_sat==null?'Unknown':principal(c.mining_sat))+field('Rebalance fees',amount(c.paid))+field('Recorded splice fees',amount(c.splice_paid||0))+field('Splice',c.splice_block||(!data.sync?'Waiting for synchronization':'Available'))+field('Latest failure',c.last_failure||'None'):
  field('Advertised addresses',c.addresses.join(' · ')||'None advertised')+field('Public capacity',amount(c.capacity))} </div>
  ${channels()?'<div class="actions"><button data-do="fees">Edit fees</button><button data-do="shift">Rebalance</button></div>':''}`;
}
function modeButton(){
 const button=$('safety');
 button.disabled=busy||!data||Date.now()-last>45000;
 if(!data)return;
 button.textContent=data.safe?'Safe Mode ON':'Safe Mode OFF';
 button.classList.toggle('off',!data.safe);
 button.setAttribute('aria-pressed',String(data.safe));
}
function buttons(){
 modeButton();
 for(const b of document.querySelectorAll('[data-do]:not([data-do=expand]),#grid input'))b.disabled=!!block()||b.closest('tr').hasAttribute('data-protected')||(['open','shift','splice','close'].includes(b.dataset.do))&&!data.sync;
 const chosen=data?.channels.filter(c=>picked.has(c.id))||[];
 if(channels())for(const b of document.querySelectorAll('[data-do=fees],[data-do=shift],[data-do=open],[data-do=splice],[data-do=close]')){
  const c=data.channels.find(c=>c.id===b.closest('tr').dataset.row);
  if(!c|| (b.dataset.do==='close'?c.close_block!==null:b.dataset.do==='splice'?c.splice_block!==null:b.dataset.do==='fees'?!c.fee_eligible:b.dataset.do==='shift'?!c.usable:c.state==='CHANNELD_AWAITING_LOCKIN'))b.disabled=true;
 }
 $('batch').textContent=selected()?'Review batch ('+selected()+')':'Review batch';
 $('partialOption').hidden=$('connectionLimits').hidden=selected()<2;
 $('batch').disabled=!!block()||!selected()||!data.sync||chosen.some(c=>c.state==='CHANNELD_AWAITING_LOCKIN');
 for(const el of document.querySelectorAll('.all'))el.disabled=!!block()||!selectable.length;
 $('subset').disabled=!!block()||!data.sync||chosen.filter(c=>c.route_eligible).length<2;
 $('restart').disabled=!data.can_restart||!!block()||!data.sync||!!data.activating;
 $('policy').disabled=!!block()||!chosen.some(c=>c.fee_eligible);$('balance').disabled=!!block()||!data.sync;
}
function forwardSummary(){
 const panel=$('forwarding');
 panel.hidden=!channels();
 if(panel.hidden)return;
 const attempts=Object.values(data.forwards).reduce((a,b)=>a+b,0),settled=data.forwards.settled||0;
 const {volume,revenue}=data.routing||{};
 const realFee=volume>0?(100*revenue/volume).toLocaleString('en-US',{maximumSignificantDigits:6})+'%':'—';
 const metrics=[['Routing revenue',amount(data.routing?.revenue)],['Forwarded volume',amount(data.routing?.volume)],
  ['Real fee',realFee],['Settled',num(settled)],['Attempts',num(attempts)],['Success rate',attempts?(100*settled/attempts).toFixed(2)+'%':'—']];
 panel.innerHTML='<div class="kicker"><h3>Aggregate Statistics</h3><small>All channels · Retained CLN history</small></div>'+
  '<div class="forwardMetrics">'+metrics.map(([label,value])=>`<div><small>${label}</small><b>${value}</b></div>`).join('')+'</div>';
}
function render(){
 modeButton();
 if(!data)return;
 const items=channels()?data.channels:data.peers;
 $('title').textContent={treasury:'Treasury',channels:'Our channels',nodes:'Available nodes',settings:'Node Settings'}[tab];
 forwardSummary();
 $('subtitle').textContent=tab==='treasury'?'Wallet balances and directional liquidity':channels()?
   items.filter(c=>!c.closure).length+' channels · '+(items.some(c=>c.closure)?items.filter(c=>c.closure).length+' on-chain · ':'')+items.filter(c=>c.usable).length+' operational':
   items.length+' peers without a channel · '+items.filter(p=>p.online).length+' connected';
 $('version').textContent='Core Lightning · '+data.version;$('identity').textContent=short(data.node);$('identity').title=data.node;
 const treasury=tab==='treasury',prefs=tab==='settings';
 $('settings').hidden=!prefs;
 $('treasury').hidden=!treasury;$('tablePage').hidden=treasury||prefs;
 if(prefs){preferences();buttons();return}
 if(treasury){receive();return}
 for(const id of ['balance','policy','subset'])$(id).hidden=!channels();
 for(const k of picked.keys())if(!items.some(x=>idOf(x)===k))picked.delete(k);
 table();
 $('activity').innerHTML=historyHtml();
}
function switchTab(name){
 tab=name;page=0;expanded.clear();picked.clear();$('search').value='';$('toolsError').textContent='';
 key='capacity';descending=true;
 $('sort').innerHTML=Object.entries(channels()?ours:others).map(([v,n])=>`<option value="${v}">${n}</option>`).join('');
 document.querySelectorAll('[data-tab]').forEach(b=>b.classList.toggle('selected',b.dataset.tab===name));
 render();
}

const detailText=d=>{
 const peer=d.split(' · ')[0],name=data.peers.find(c=>c.peer===peer)?.alias||data.channels.find(c=>c.peer===peer||c.id===peer)?.alias;
 if(xbt())d=d.replace(/\b(\d+) \/ (\d+) sat\b/g,(_,a,b)=>decimal(a,8)+' / '+principal(b))
  .replace(/\b(\d+) (m?sat)\b/g,(_,n,u)=>decimal(n,u==='msat'?11:8)+' XBT');
 return esc(name?name+' · '+d:d);
};
const funded=r=>r.funded_sat==null?'':line('Funded principal',principal(r.funded_sat))+(r.status==='pending'?line('Normal / funded',num(r.done)+' / '+num(r.funded_count)):'');
let build=null,quoteTimer,quoting=null,generation=0;
function scheduleEstimate(){
 const panel=$('estimate');
 if(!panel||!$('dialog').open||busy)return;
 const auto=$('auto').checked;
 $('max').disabled=auto;
 $('max').parentElement.hidden=auto;
 $('margin').disabled=!auto;
 $('margin').parentElement.hidden=!auto;
 const seq=++generation;
 clearTimeout(quoteTimer);
 const current=()=>seq===generation&&panel.isConnected&&$('dialog').open&&!busy;
 if(!$('form').querySelector(':invalid')){
  panel.textContent='Estimating from current routes…';
 }else{panel.textContent='Enter valid routing limits.';return}
 quoteTimer=setTimeout(async()=>{
  try{
   if(reading)await reading;
   if(quoting)await quoting.catch(()=>{});
   if(!current())return;
   const args=build();
   const pending=quoting=call('estimate',{args});
   let q;
   try{q=await pending}finally{if(quoting===pending)quoting=null}
   if(!current())return;
   panel.innerHTML=line('Estimated move',principal(q.total_sat))+
    line('Routing fee',feeAmount(q.fee)+' · '+num(q.fee*1000/q.total_sat)+' ppm')+
    line(auto?'Auto limit':'Manual limit',feeAmount(q.maxfee))+
    (q.requested_sat?line('Request covered',fixed(100*q.total_sat/q.requested_sat)):line('Remaining surplus / deficit',amount(q.surplus)+' / '+amount(q.shortfall)))+
    '<small>Current routes only. Remote liquidity can change.</small>';
  }catch(e){if(current())panel.textContent=e.message}
 },350);
}
$('body').addEventListener('input',scheduleEstimate);
$('dialog').addEventListener('close',()=>{generation++;clearTimeout(quoteTimer)});

function modal(title,html,make,label='Review'){
 review=null;configAction=null;build=make;
 $('modalTitle').textContent=title;$('body').innerHTML=html;$('error').textContent='';
 $('accept').textContent=label;$('accept').hidden=!make;$('cancel').textContent=make?'Cancel':'Done';
 if(!$('dialog').open)$('dialog').showModal();
 scheduleEstimate()
}
// Keep RPC amounts in integer sat or msat. Parse the decimal digits without floating-point multiplication.
const placesFor=id=>({invoiceSat:8,size:8,move:8,spliceAmount:8,minimum:8,base:11,max:11})[id];
function val(id){
 const input=$(id),places=placesFor(id);
 if(!places)return input.valueAsNumber;
 const digits=xbt()?places:0;
 const [whole,fraction='']=input.value.split('.');
 if(!/^(?:\d+\.?\d*|\.\d+)$/.test(input.value)||fraction.slice(digits).replace(/0/g,''))return NaN;
 const n=Number(whole+fraction.slice(0,digits).padEnd(digits,'0'));
 return Number.isSafeInteger(n)?n:NaN;
}
document.addEventListener('input',e=>{
 const id=e.target.id;
 if(placesFor(id))e.target.setCustomValidity(Number.isFinite(val(id))?'':'Enter a whole number of '+(placesFor(id)===8?'sat':'msat')+' in decimal notation.');
});
function field(id,label,v,min=0,max=null){
 const places=xbt()&&placesFor(id);
 const format=n=>places&&n!==''?decimal(n,places):n;
 if(places)label=label.replace(/\(m?sat\)/,'(XBT)');
 return `<label class="field">${label}<input type="number" step="${format(1)}" min="${format(min)}" ${max==null?'':'max="'+format(max)+'"'} id="${id}" required value="${format(v)}"></label>`;
}
function setUnit(next){
 if(busy||$('dialog').open)return;
 const size=$('size'),n=val('size');
 denomination=next;
 size.min=size.step=xbt()?'0.00000001':'1';
 size.value=Number.isFinite(n)?(xbt()?decimal(n,8):String(n)):'';
 size.setCustomValidity('');
 size.setAttribute('aria-label','Channel size in '+next);
 $('sizeUnit').textContent=next+' / channel';
 document.documentElement.dataset.unit=next;
 for(const b of document.querySelectorAll('#units button'))b.setAttribute('aria-pressed',String(b.dataset.unit===next));
 try{localStorage.setItem('zeus.unit',next)}catch{}
 if(data)render();
}
for(const b of document.querySelectorAll('#units button'))b.onclick=()=>setUnit(b.dataset.unit);
const ids=()=>Array.from(picked.keys());
function splice(c){
 const wallet=add(data.wallet.filter(x=>x.status==='confirmed'&&!x.reserved),'amount');
 modal('Splice · '+alias(c),line('Channel',esc(c.scid))+line('Capacity',amount(c.capacity))+
  line('Wallet available',amount(wallet))+line('Channel spendable',amount(c.spend))+
  '<label class="field">Direction<select id="spliceDirection">'+
  (data.caps.splicein?'<option value="in">Splice in · Wallet to channel</option>':'')+
  (data.caps.spliceout?'<option value="out">Splice out · Channel to wallet</option>':'')+
  '</select></label>'+field('spliceAmount','Amount (sat)','',1)+
  '<p>CLN sets the mining fee. Leave enough funds on the sending side to cover it.</p>',
  ()=>({kind:'splice',id:c.id,direction:$('spliceDirection').value,sat:val('spliceAmount')}));
}
function editFees(keys){
 const c=data.channels.find(c=>c.fee_eligible&&keys.includes(c.id));
 modal('Edit fees · '+keys.length+' selected',field('base','Base fee (msat)',c.base??0)+field('ppm','Proportional fee (ppm)',c.ppm??0),
  ()=>({kind:'fees',ids:keys,base:val('base'),ppm:val('ppm')}));
}
function tuning(){
 return '<label class="choice"><input id="auto" type="checkbox"> Auto fee limit</label>'+
 field('margin','Margin above estimate (%) · 0–100',25,0,100)+
 '<div id="estimate" role="status"></div><details class="tuning"><summary>Advanced routing</summary>'+
 field('seconds','Execution time limit (10–900 seconds)',300,10,900)+
 field('rounds','Maximum rounds per pair (1–10)',5,1)+
 field('minimum','Minimum part (sat)',10000,1)+
 field('memory','Remember failed paths (minutes, 0–1440)',30,0)+
 '<p>Zero disables memory between runs. Within a run, confirmed failures still guide the next attempt.</p></details>'
}
const tuningArgs=()=>({adaptive:true,seconds:val('seconds'),...($('auto').checked?{auto:true,margin:val('margin')}:{maxfee:val('max')}),rounds:val('rounds'),minimum:val('minimum'),memory:val('memory')});
function shift(c){
 const select=(id,label,selected)=>`<label class="field">${label}<select id="${id}">${data.channels.map(x=>`<option value="${esc(x.id)}" ${x.id===selected?'selected':''}>${esc(alias(x))} · ${esc(x.scid)} · ${amount(id==='src'?x.spend:x.receive)}</option>`).join('')}</select></label>`;
 const other=data.channels.find(x=>x.id!==c.id&&(c.spend?x.receive:x.spend));
 modal('Circular rebalance',select('src','Send through · spendable',c.spend?c.id:other?.id)+select('dst','Return through · receivable',c.spend?other?.id:c.id)+
 field('move','Amount (sat)',10000,1)+field('max','Maximum fee (msat)',5000)+tuning(),
 ()=>({kind:'shift',source:$('src').value,dest:$('dst').value,sat:val('move'),...tuningArgs()}));
}
function balance(keys){
 modal(keys?'Rebalance selected · '+keys.length:'Rebalance all','<p>Channels outside the band trigger a move toward the target. Other channels can help without crossing the target.</p>'+
 field('low','Lower threshold (%)',25)+field('high','Upper threshold (%)',75)+field('target','Target local balance (%)',50)+field('max','Maximum total fee (msat)',10000)+tuning(),
 ()=>({kind:'balance',ids:keys,low:val('low'),high:val('high'),target:val('target'),...tuningArgs()}));
}
function showReview(q){
 const p=q.plan;
 const title={close:'Review channel close',splice:'Review splice '+p.direction,fees:'Review fee changes',shift:'Review rebalance',balance:'Review batch rebalance',open:p.legs?.length===1?'Open channel':'Review batch'}[p.kind];
 let html='';
 if(p.kind==='open'){
  if(p.legs.length===1)html=line('Peer',esc(alias([...data.channels,...data.peers].find(c=>c.peer===p.legs[0].peer))))+'<code>'+esc(p.legs[0].peer)+'</code>';
  if(p.legs.length>1){
   html+=line('Connection limits',p.connect_seconds+' s per peer · '+p.window+' s total')+line('Funding rule',p.partial?'Any 1–'+p.legs.length+' accepting peers':'All '+p.legs.length+' required')+
    (p.partial?'<p>Skip unreachable or refusing peers. One transaction, no substitutions. Final costs depend on the accepted set.</p>':'')+
    '<details><summary>Reviewed destinations</summary>'+p.legs.map(l=>line(esc(data.peers.find(c=>c.peer===l.peer)?.alias||short(l.peer)),principal(l.sat))+'<code>'+esc(l.peer)+'</code>').join('')+'</details>';
  }
  html+=line(p.partial?'Maximum principal':'Total principal',principal(p.total_sat))+line(p.partial?'Estimated fee · full selection':'Estimated mining fee',amount(p.fee));
 }else if(p.kind==='close'){
  const c=data.channels.find(c=>c.id===p.ids[0]);
  html=line('Peer',esc(c?alias(c):p.peer))+line('Channel',esc(p.scid))+
   line('Capacity',amount(p.capacity))+line('Your balance before fees',amount(p.owned))+
   '<details><summary>Channel and wallet details</summary><small>Channel ID</small><code>'+esc(p.ids[0])+
   '</code><small>Funding output</small><code>'+esc(p.output)+'</code><small>CLN wallet</small><code>'+esc(p.address)+'</code></details>'+
   '<p>This permanently closes only this channel. CLN negotiates the mining fee with the peer. Fees and dust limits can reduce your payout.</p>'+
   '<p>There is no automatic force-close timeout. Other operations will wait for confirmation. An unresponsive peer can delay closure indefinitely.</p>'+
   '<label class="field">Type CLOSE to confirm<input id="closeConfirm" pattern="CLOSE" required autocomplete="off" spellcheck="false"></label>';
 }else if(p.kind==='splice'){
  const incoming=p.direction==='in',c=data.channels.find(c=>c.id===p.ids[0]);
  html=line('Peer',esc(c?alias(c):p.peer))+line('Channel',esc(p.scid))+'<code>'+esc(p.ids[0])+'</code>'+
    line('Direction',incoming?'Wallet to channel':'Channel to wallet')+
    line('Amount',principal(p.sat))+line('Current capacity',amount(p.capacity))+
    line(incoming?'New capacity':'Capacity before mining fee',amount(p.capacity+(incoming?1:-1)*p.sat*1000))+
    '<p>CLN chooses the mining fee at execution. It is paid from '+(incoming?'your wallet':'the channel')+
    ' in addition to the amount. This action has no user-set fee ceiling.</p>'+
    '<p>Other operations will wait for confirmation. A lost response may require manual verification.</p>';
 }else if(p.kind==='fees'){
  html=line('Base fee',feeAmount(p.base))+line('Proportional fee',num(p.ppm)+' ppm');
 }else{
  html=line('Maximum to move',principal(p.total_sat))+line('Estimated fees',feeAmount(p.fee))+line(p.auto?'Auto maximum (+'+p.margin+'%)':'Maximum total',feeAmount(p.maxfee))+
  line('Execution time limit',p.seconds+' s')+line('Rounds per pair',p.rounds)+line('Minimum part',amount(p.minimum))+line('Failure memory',p.memory+' min')+
  '<p>Approve up to the amounts below. Intermediate routes may change and amounts may split. Only confirmed unpaid failures can be retried. The total fee limit applies across all parts.</p>';
  const peerName=id=>{const c=data.channels.find(c=>c.id===id);return c?alias(c)+' ('+c.scid+')':short(id)};
  for(const m of p.moves)html+=line(esc(peerName(m.source)+' → '+peerName(m.dest)),amount(m.amount))+
   m.parts.map(part=>'<p class="routeQuote">'+amount(part.amount)+' · '+esc(part.route.map(x=>x.channel).join(' → '))+' · '+feeAmount(part.fee)+'</p>').join('');
  if(p.kind==='shift'&&p.requested_sat>p.total_sat)html+='<p>Only part of the requested '+principal(p.requested_sat)+' fits this quote.</p>';
  if(p.surplus||p.shortfall)html+=line('Unmatched surplus / deficit',amount(p.surplus)+' / '+amount(p.shortfall));
  if(p.kind==='balance'){
   const delta=new Map();
   for(const m of p.moves){
    delta.set(m.source,(delta.get(m.source)||0)-m.amount-m.fee);
    delta.set(m.dest,(delta.get(m.dest)||0)+m.amount);
   }
   for(const c of data.channels.filter(x=>delta.has(x.id))){
    html+=line(esc(alias(c))+' · local',fixed(100*c.owned/c.capacity)+' → '+fixed(100*(c.owned+delta.get(c.id))/c.capacity));
   }
  }
  for(const reason of p.skipped)html+='<p>'+esc(reason)+'</p>';
 }
 if(p.kind==='balance'||p.kind==='fees'){
  const eligible=p.ids||p.eligible;
  const included=p.ids||[...new Set(p.moves.flatMap(m=>[m.source,m.dest]))];
  const describe=id=>{const c=data.channels.find(c=>c.id===id);return c?esc(alias(c)+' · '+(c.scid||id)):esc(id)};
  html=line('Eligible / selected',eligible.length+' / '+(eligible.length+p.omitted.length))+
   line('Included in this review',included.length)+
   (p.omitted.length?'<details><summary>Skipped · '+p.omitted.length+'</summary>'+p.omitted.map(x=>'<p>'+describe(x.id)+' · '+esc(x.reason)+'</p>').join('')+'</details>':'')+
   (p.ids?'<details><summary>Fee update recipients</summary>'+included.map(id=>'<p>'+describe(id)+'</p>').join('')+'</details>':'')+html;
 }
 modal(title,html,()=>{},p.kind==='close'?'Close channel':'Execute');review=q.id;
 if(p.kind==='close'){
  configAction=()=>{
   if($('closeConfirm').value!=='CLOSE')return;
   request('execute',{id:q.id,confirm:'CLOSE'});
  };
 }
}
function watchProgress(id,status){
 let active=true;
 async function poll(){
  try{
   const p=await call('progress',{id});
   if(!active)return;
   const parts=[p.elapsed+' s',p.message];
   if(p.phase==='connecting')parts.push(p.checked+' / '+p.count+' checked',p.connected+' connected', (p.checked-p.connected)+' unavailable');
   else if(p.cycle)parts.push('Round '+p.cycle,p.done+' / '+p.count+' pairs',p.successes+' settled',p.failures+' failed','Liquidity remaining '+amount(p.remaining),'Routing fees paid '+amount(p.fee),'Fee allowance remaining '+amount(p.maxfee-p.fee));
   else if(p.count)parts.push(p.done+' / '+p.count+' verified');
   status.textContent=parts.join(' · ');
  }catch{if(active)status.textContent='Progress unavailable. Waiting for the original request. Do not retry.'}
  if(active)setTimeout(poll,1500);
 }
 setTimeout(()=>{if(active)poll()},1000);
 return ()=>{active=false};
}
async function request(action,payload){
 if(busy)return;
 busy=true;buttons();$('accept').disabled=true;$('cancel').disabled=true;
 $('error').textContent='';$('toolsError').textContent='';
 const status=$('dialog').open?$('error'):$('toolsError');
 status.textContent=action==='execute'?'Executing once. Waiting for native evidence…':action==='review'?'Checking terms…':'Connecting…';
 try{
  if(reading)await reading;
  if(quoting)await quoting.catch(()=>{});
  const stop=action==='execute'?watchProgress(payload.id,status):()=>{};
  const r=await call(action,payload).finally(stop);
  status.textContent='';
  if(action==='review')showReview(r);
  if(action==='connect')status.textContent=r.message;
  if(action==='execute'){
   picked.clear();modal(r.status==='settled'&&r.maxfee!=null?'Execution successful':r.status.toUpperCase(),'<p>'+esc(r.message)+'</p>'+line(r.funded_count?'Funded':['shift','balance'].includes(r.kind)?'Completed pairs':'Verified steps',num(r.funded_count||r.done||0)+' / '+num(r.count))+(r.moved?line('Moved',amount(r.moved)):'')+
   funded(r)+report(r)+(r.txid?'<code>'+esc(r.txid)+'</code>':'')+(r.status==='pending'&&(r.kind==='close'||r.kind==='splice'||r.kind==='open'&&r.change==null)?line('Mining fee','Pending') : r.fee!=null&&r.maxfee==null?line('Fees recorded',amount(r.fee)):'')+(r.details||[]).map(x=>'<p>'+detailText(x)+'</p>').join(''),null);
  }
 }catch(e){
  status.textContent=e.message;
  if(action==='execute'){$('accept').hidden=true;$('cancel').textContent='Close'}
 }finally{
  busy=false;$('accept').disabled=false;$('cancel').disabled=false;
  if(action!=='review')await refresh();buttons();
 }
}
function opening(peers){
 if(!$('size').reportValidity())return;
 if(peers.length>1){
  for(const id of ['connectSeconds','windowSeconds'])if(!$(id).validity.valid){
   $('connectionLimits').open=true;$(id).reportValidity();return;
  }
 }
 request('review',{args:{kind:'open',connect_seconds:val('connectSeconds'),window:val('windowSeconds'),partial:peers.length>1&&$('partial').checked,legs:peers.map(peer=>({peer,sat:val('size')}))}});
}
$('form').addEventListener('invalid',e=>{const panel=e.target.closest('details');if(panel)panel.open=true},true);
$('form').onsubmit=e=>{
 e.preventDefault();
 if(configAction){configAction();return}
 if(review)request('execute',{id:review});else if(build)request('review',{args:build()})
};
$('dialog').oncancel=e=>{if(busy)e.preventDefault()};
$('cancel').onclick=()=>$('dialog').close();
$('policy').onclick=()=>editFees(ids());$('balance').onclick=()=>balance();$('subset').onclick=()=>balance(ids());
$('batch').onclick=()=>opening(Array.from(picked.values()));
$('refresh').onclick=refresh;
$('search').oninput=()=>{page=0;table()};
function sortBy(k){descending=k===key?!descending:!['alias','state'].includes(k);key=k;page=0;table()}
$('sort').onchange=e=>sortBy(e.target.value);$('order').onclick=()=>sortBy(key);
$('prev').onclick=()=>{page--;table()};$('next').onclick=()=>{page++;table()};
$('grid').onchange=e=>{
 if(e.target.classList.contains('all'))return;
 const id=e.target.closest('tr').dataset.row,c=(channels()?data.channels:data.peers).find(x=>idOf(x)===id);
 if(e.target.checked)picked.set(id,c.peer);else picked.delete(id);table()
};
$('grid').onclick=e=>{
 const b=e.target.closest('button');if(!b)return;
 if(b.dataset.sort)return sortBy(b.dataset.sort);
 const id=b.closest('tr').dataset.row,c=(channels()?data.channels:data.peers).find(x=>idOf(x)===id);
 switch(b.dataset.do){
 case 'expand':if(expanded.has(id))expanded.delete(id);else expanded.add(id);table();break;
 case 'connect':request('connect',{peer:c.peer});break;
 case 'close':request('review',{args:{kind:'close',id:c.id}});break;
 case 'splice':splice(c);break;
 case 'open':opening([c.peer]);break;
 case 'fees':editFees([c.id]);break;
 case 'shift':shift(c);break;
 }
};
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>switchTab(b.dataset.tab));
let configAction=null;
try{if(localStorage.getItem('zeus.unit')==='XBT')setUnit('XBT')}catch{}
refresh();setInterval(()=>{if(!document.hidden)refresh()},15000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});
function earningsHtml(){
 const e=data.earnings;
 if(!e)return '<div class="panel activity"><h3>Lightning earnings</h3><p>Native accounting data unavailable.</p></div>';
 const labels={revenue:'Routing revenue',opening:'Channel opening fees',splice:'Splice fees',closing:'Channel closing fees',rebalance:'Rebalancing fees',cost:'Total costs',net:'Net earnings',return:'Return on funded capital'};
 const stats=Object.entries(labels).map(([k,label])=>{
  const v=e.uncertain&&['net','cost','return'].includes(k)?'Incomplete':k==='return'?(e.capital?(100*e.net/e.capital).toFixed(4)+'%':'—'):amount(e[k]);
  return `<div><small>${label}</small><b>${v}</b></div>`
 }).join('');
 const rows=e.history,first=rows[0]?.[0],last=rows.at(-1)?.[0];
 const max=Math.max(1,...rows.flatMap(r=>r.slice(1).map(Math.abs)));
 const unit=Math.max(1,10**Math.floor(Math.log10(max/2)));
 const step=Math.ceil(max/(2*unit))*unit;
 const ticks=[2,1,0,-1,-2];
 const scale=ticks.map(n=>`<span>${amount(n*step)}</span>`).join('');
 const grid=ticks.map(n=>`<path d="M0 ${60-n*26}H800" stroke="${n?'var(--chart-grid,#dfebe6)':'var(--chart-zero,#b9cec6)'}"/>`).join('');
 const series=[['Revenue','var(--chart-revenue,#128362)'],['Costs','var(--chart-cost,#cc8730)'],['Net earnings','var(--chart-net,#477fc7)']];
 const legend=series.map(([label,color])=>`<span><i class="marker" style="background:${color}"></i>${label}</span>`).join('');
 const lines=series.map(([,color],j)=>{
  let d='M 0 60';
  for(const row of rows)d+=' H '+(10+780*(row[0]-first)/Math.max(1,last-first))+' V '+(60-row[j+1]*26/step);
  return `<path d="${d} H 800" fill="none" stroke="${color}" stroke-width="2" vector-effect="non-scaling-stroke"/>`
 }).join('');
 return `<div class="panel activity earnings"><h3>Lightning earnings</h3><div class="metrics">${stats}</div>
 ${e.uncertain?'<p>Some fees could not be attributed. Totals unavailable.</p>':rows.length?`<div class="earningsPlot"><div class="scale">${scale}</div><svg role="img" aria-label="Cumulative Lightning earnings" viewBox="0 0 800 120" preserveAspectRatio="none">${grid}${lines}</svg></div>
 <div class="line"><small>${new Date(first*1000).toLocaleString()}</small><small>${new Date(last*1000).toLocaleString()}</small></div>
 <p class="series">${legend}</p>`:''}
 <small>Retained CLN history · Net earnings divided by ${amount(e.capital)} locally funded at opening · Not annualized</small></div>`
}
const pendingOption=x=>['Live','Startup'].includes(x.mode)&&x.current!==x.saved;
const display=v=>esc(v??'—');
const expandedSections=new Set();
function preferences(){
 const opts=data.settings,filter=$('filter').value.toLowerCase(),group=$('group').value;
 const changes=opts.filter(pendingOption);
 $('subtitle').textContent=opts.length+' options · '+opts.filter(x=>x.mode==='Live').length+' live · '+changes.length+' different from saved';
 const list=opts.filter(x=>(x.key+' '+x.help+' '+x.section).toLowerCase().includes(filter)&&
 (group==='All settings'||group===x.mode||group==='Pending'&&pendingOption(x)||group==='Advanced'&&([4,5,9,12].includes(x.position)||x.key.startsWith('experimental-'))||group==='Read only'&&x.mode==='Build only'));
 $('settingsHint').textContent=list.length+' matches · '+(data.manage_options?'Startup changes apply after restart.':'Read-only installation. Settings management was not enabled.')+' Sensitive values are hidden.';
 const sections=new Map();
 for(const x of list.sort((a,b)=>(a.position||99)-(b.position||99))){
  const title=x.section||'Other options';
  if(!sections.has(title))sections.set(title,[]);
  sections.get(title).push(x)
 }
 const card=x=>`<article><div><b>${esc(x.key)}</b> <small>${x.mode}${pendingOption(x)?' · Saved differs':''}</small><p>${esc(x.help)}</p></div>
 <div><small>Current</small>${display(x.current)}</div><div><small>Default</small>${display(x.default)}</div><div><small>Saved</small>${display(x.saved)}</div>
 <div>${['Live','Startup'].includes(x.mode)?`<button data-edit="${esc(x.key)}" ${block()||data.activating?'disabled':''}>Edit</button>`:''}</div></article>`;
 const filtered=filter||group!=='All settings';
 $('options').innerHTML=[...sections].map(([title,items])=>{
  const count=mode=>items.filter(x=>x.mode===mode).length;
  const live=count('Live'),startup=count('Startup'),pending=items.filter(pendingOption).length;
  const badges=[live&&live+' live',startup&&startup+' startup',pending&&pending+' pending'].filter(Boolean).join(' · ');
  const sorted=items.slice().sort((a,b)=>['Live','Startup','Read only','Build only'].indexOf(a.mode)-['Live','Startup','Read only','Build only'].indexOf(b.mode));
  return `<details class="settingSection" ${filtered||expandedSections.has(title)?'open':''}>
   <summary><b>${esc(title)}</b><span>${badges||'Read only'}</span><small>${items.length} options</small></summary>
   ${sorted.map(card).join('')}</details>`;
 }).join('')||'<p class="empty">No matching settings</p>';
 if(!filtered)for(const d of $('options').querySelectorAll('details')){
  d.ontoggle=()=>{const title=d.querySelector('summary b').textContent;if(d.open)expandedSections.add(title);else expandedSections.delete(title)}
 }
}
$('filter').oninput=preferences;
$('group').onchange=preferences;
$('options').onclick=e=>{
 const x=data.settings.find(row=>row.key===e.target.dataset.edit);
 if(!x||block()||data.activating)return;
 const control=x.bounds?field('settingValue','New value ('+x.bounds.join('–')+')',x.saved,x.bounds[0]):
 `<label class="field">New value<select id="settingValue"><option>true</option><option>false</option></select></label>`;
 modal(x.key,'<p>'+esc(x.help)+'</p>'+line('Current',display(x.current))+control+'<button type="button" id="resetOption">Reset to default</button>',()=>{});
 if(!x.bounds)$('settingValue').value=String(x.saved);
 const edit=reset=>configure('setting',{key:x.key,reset,value:reset?x.default:x.bounds?val('settingValue'):$('settingValue').value==='true'});
 $('resetOption').onclick=()=>edit(true);
 configAction=()=>edit(false);
};
$('safety').onclick=()=>changeSafety(!data.safe);
async function changeSafety(enabled,id){
 if(busy)return;
 busy=true;buttons();$('accept').disabled=true;$('cancel').disabled=true;
 try{
  if(reading)await reading;
  if(quoting)await quoting.catch(()=>{});
  const result=await call('safety',{enabled,id});
  if(result.id){
   modal('Turn Safe Mode off?', '<p>This affects every dashboard session on this node until switched back on.</p>'+
    '<p>After funding is confirmed and verified, you can open independent channels, edit eligible fees before lock-in and rebalance operational channels.</p>'+
    '<p>Uncertain transactions still block operations. Reviews, wallet checks and restart safeguards remain in effect. Switching modes cancels outstanding reviews.</p>',()=>{},'Turn off');
   configAction=()=>changeSafety(false,result.id);
   return;
  }
  data.safe=result.safe;last=0;picked.clear();$('dialog').close();
 }catch(e){modal('Safe Mode','<p>'+esc(e.message)+'</p>',null);last=0}
 finally{
  busy=false;$('accept').disabled=false;$('cancel').disabled=false;
  buttons();if(!last)await refresh();
 }
}
$('restart').onclick=()=>configure('restart',{});
async function configure(action,args){
 if(busy)return;
 busy=true;buttons();$('accept').disabled=true;$('cancel').disabled=true;
 const restart=action==='restart';
 try{
  if(reading)await reading;
  if($('dialog').open)$('error').textContent=args.id?'Applying…':'Checking…';
  const r=await call(action,args);
  if(args.id){modal('Node Settings','<p>'+esc(r.message)+'</p>',null);return}
  const t=r.terms;
  const alert=t.key?.startsWith('experimental-')?'Experimental protocol change. Dual funding disables Control unilateral openings. ':t.key?.startsWith('autoclean-')?'Cleanup can permanently remove history. ':'';
  modal(restart?'Restart CLN?':'Review setting',restart?
  '<p>All channels will disconnect temporarily. Pending startup settings will take effect.</p>'+line('Changes',esc(t.changes.join(', ')||'None'))+
  '<label class="field">Type RESTART<input id="confirmRestart" required pattern="RESTART" autocomplete="off"></label>':
  line('Setting',esc(t.key))+line('Current',display(t.current))+line('New',display(t.value))+'<p>'+alert+(t.mode==='Live'?'Apply immediately and save.':'Save for next restart.')+'</p>',
  ()=>{},restart?'Restart CLN':'Save');
  configAction=()=>configure(action,{...args,id:r.id,confirm:restart?$('confirmRestart').value:undefined});
 }catch(e){
  if(!$('dialog').open||args.id)modal('Node Settings','<p>'+esc(e.message)+'</p>',null);
  else $('error').textContent=e.message;
 }finally{
  busy=false;$('accept').disabled=false;$('cancel').disabled=false;
  if(args.id)await refresh();buttons();
 }
}

/*! qrcode-generator 1.4.4 | Copyright (c) 2009 Kazuhiko Arase | MIT
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE. Minified from qrcode.js with terser 5.39.0 -c -m.
 */
var qrcode=function(){var t=function(t,r){var e=t,n=g[r],o=null,i=0,a=null,u=[],f={},c=function(t,r){o=function(t){for(var r=new Array(t),e=0;e<t;e+=1){r[e]=new Array(t);for(var n=0;n<t;n+=1)r[e][n]=null}return r}(i=4*e+17),l(0,0),l(i-7,0),l(0,i-7),s(),h(),d(t,r),e>=7&&v(t),null==a&&(a=p(e,n,u)),w(a,r)},l=function(t,r){for(var e=-1;e<=7;e+=1)if(!(t+e<=-1||i<=t+e))for(var n=-1;n<=7;n+=1)r+n<=-1||i<=r+n||(o[t+e][r+n]=0<=e&&e<=6&&(0==n||6==n)||0<=n&&n<=6&&(0==e||6==e)||2<=e&&e<=4&&2<=n&&n<=4)},h=function(){for(var t=8;t<i-8;t+=1)null==o[t][6]&&(o[t][6]=t%2==0);for(var r=8;r<i-8;r+=1)null==o[6][r]&&(o[6][r]=r%2==0)},s=function(){for(var t=B.getPatternPosition(e),r=0;r<t.length;r+=1)for(var n=0;n<t.length;n+=1){var i=t[r],a=t[n];if(null==o[i][a])for(var u=-2;u<=2;u+=1)for(var f=-2;f<=2;f+=1)o[i+u][a+f]=-2==u||2==u||-2==f||2==f||0==u&&0==f}},v=function(t){for(var r=B.getBCHTypeNumber(e),n=0;n<18;n+=1){var a=!t&&1==(r>>n&1);o[Math.floor(n/3)][n%3+i-8-3]=a}for(n=0;n<18;n+=1){a=!t&&1==(r>>n&1);o[n%3+i-8-3][Math.floor(n/3)]=a}},d=function(t,r){for(var e=n<<3|r,a=B.getBCHTypeInfo(e),u=0;u<15;u+=1){var f=!t&&1==(a>>u&1);u<6?o[u][8]=f:u<8?o[u+1][8]=f:o[i-15+u][8]=f}for(u=0;u<15;u+=1){f=!t&&1==(a>>u&1);u<8?o[8][i-u-1]=f:u<9?o[8][15-u-1+1]=f:o[8][15-u-1]=f}o[i-8][8]=!t},w=function(t,r){for(var e=-1,n=i-1,a=7,u=0,f=B.getMaskFunction(r),c=i-1;c>0;c-=2)for(6==c&&(c-=1);;){for(var g=0;g<2;g+=1)if(null==o[n][c-g]){var l=!1;u<t.length&&(l=1==(t[u]>>>a&1)),f(n,c-g)&&(l=!l),o[n][c-g]=l,-1==(a-=1)&&(u+=1,a=7)}if((n+=e)<0||i<=n){n-=e,e=-e;break}}},p=function(t,r,e){for(var n=A.getRSBlocks(t,r),o=b(),i=0;i<e.length;i+=1){var a=e[i];o.put(a.getMode(),4),o.put(a.getLength(),B.getLengthInBits(a.getMode(),t)),a.write(o)}var u=0;for(i=0;i<n.length;i+=1)u+=n[i].dataCount;if(o.getLengthInBits()>8*u)throw"code length overflow. ("+o.getLengthInBits()+">"+8*u+")";for(o.getLengthInBits()+4<=8*u&&o.put(0,4);o.getLengthInBits()%8!=0;)o.putBit(!1);for(;!(o.getLengthInBits()>=8*u||(o.put(236,8),o.getLengthInBits()>=8*u));)o.put(17,8);return function(t,r){for(var e=0,n=0,o=0,i=new Array(r.length),a=new Array(r.length),u=0;u<r.length;u+=1){var f=r[u].dataCount,c=r[u].totalCount-f;n=Math.max(n,f),o=Math.max(o,c),i[u]=new Array(f);for(var g=0;g<i[u].length;g+=1)i[u][g]=255&t.getBuffer()[g+e];e+=f;var l=B.getErrorCorrectPolynomial(c),h=k(i[u],l.getLength()-1).mod(l);for(a[u]=new Array(l.getLength()-1),g=0;g<a[u].length;g+=1){var s=g+h.getLength()-a[u].length;a[u][g]=s>=0?h.getAt(s):0}}var v=0;for(g=0;g<r.length;g+=1)v+=r[g].totalCount;var d=new Array(v),w=0;for(g=0;g<n;g+=1)for(u=0;u<r.length;u+=1)g<i[u].length&&(d[w]=i[u][g],w+=1);for(g=0;g<o;g+=1)for(u=0;u<r.length;u+=1)g<a[u].length&&(d[w]=a[u][g],w+=1);return d}(o,n)};f.addData=function(t,r){var e=null;switch(r=r||"Byte"){case"Numeric":e=M(t);break;case"Alphanumeric":e=x(t);break;case"Byte":e=m(t);break;case"Kanji":e=L(t);break;default:throw"mode:"+r}u.push(e),a=null},f.isDark=function(t,r){if(t<0||i<=t||r<0||i<=r)throw t+","+r;return o[t][r]},f.getModuleCount=function(){return i},f.make=function(){if(e<1){for(var t=1;t<40;t++){for(var r=A.getRSBlocks(t,n),o=b(),i=0;i<u.length;i++){var a=u[i];o.put(a.getMode(),4),o.put(a.getLength(),B.getLengthInBits(a.getMode(),t)),a.write(o)}var g=0;for(i=0;i<r.length;i++)g+=r[i].dataCount;if(o.getLengthInBits()<=8*g)break}e=t}c(!1,function(){for(var t=0,r=0,e=0;e<8;e+=1){c(!0,e);var n=B.getLostPoint(f);(0==e||t>n)&&(t=n,r=e)}return r}())},f.createTableTag=function(t,r){t=t||2;var e="";e+='<table style="',e+=" border-width: 0px; border-style: none;",e+=" border-collapse: collapse;",e+=" padding: 0px; margin: "+(r=void 0===r?4*t:r)+"px;",e+='">',e+="<tbody>";for(var n=0;n<f.getModuleCount();n+=1){e+="<tr>";for(var o=0;o<f.getModuleCount();o+=1)e+='<td style="',e+=" border-width: 0px; border-style: none;",e+=" border-collapse: collapse;",e+=" padding: 0px; margin: 0px;",e+=" width: "+t+"px;",e+=" height: "+t+"px;",e+=" background-color: ",e+=f.isDark(n,o)?"#000000":"#ffffff",e+=";",e+='"/>';e+="</tr>"}return e+="</tbody>",e+="</table>"},f.createSvgTag=function(t,r,e,n){var o={};"object"==typeof arguments[0]&&(t=(o=arguments[0]).cellSize,r=o.margin,e=o.alt,n=o.title),t=t||2,r=void 0===r?4*t:r,(e="string"==typeof e?{text:e}:e||{}).text=e.text||null,e.id=e.text?e.id||"qrcode-description":null,(n="string"==typeof n?{text:n}:n||{}).text=n.text||null,n.id=n.text?n.id||"qrcode-title":null;var i,a,u,c,g=f.getModuleCount()*t+2*r,l="";for(c="l"+t+",0 0,"+t+" -"+t+",0 0,-"+t+"z ",l+='<svg version="1.1" xmlns="http://www.w3.org/2000/svg"',l+=o.scalable?"":' width="'+g+'px" height="'+g+'px"',l+=' viewBox="0 0 '+g+" "+g+'" ',l+=' preserveAspectRatio="xMinYMin meet"',l+=n.text||e.text?' role="img" aria-labelledby="'+y([n.id,e.id].join(" ").trim())+'"':"",l+=">",l+=n.text?'<title id="'+y(n.id)+'">'+y(n.text)+"</title>":"",l+=e.text?'<description id="'+y(e.id)+'">'+y(e.text)+"</description>":"",l+='<rect width="100%" height="100%" fill="white" cx="0" cy="0"/>',l+='<path d="',a=0;a<f.getModuleCount();a+=1)for(u=a*t+r,i=0;i<f.getModuleCount();i+=1)f.isDark(a,i)&&(l+="M"+(i*t+r)+","+u+c);return l+='" stroke="transparent" fill="black"/>',l+="</svg>"},f.createDataURL=function(t,r){t=t||2,r=void 0===r?4*t:r;var e=f.getModuleCount()*t+2*r,n=r,o=e-r;return I(e,e,(function(r,e){if(n<=r&&r<o&&n<=e&&e<o){var i=Math.floor((r-n)/t),a=Math.floor((e-n)/t);return f.isDark(a,i)?0:1}return 1}))},f.createImgTag=function(t,r,e){t=t||2,r=void 0===r?4*t:r;var n=f.getModuleCount()*t+2*r,o="";return o+="<img",o+=' src="',o+=f.createDataURL(t,r),o+='"',o+=' width="',o+=n,o+='"',o+=' height="',o+=n,o+='"',e&&(o+=' alt="',o+=y(e),o+='"'),o+="/>"};var y=function(t){for(var r="",e=0;e<t.length;e+=1){var n=t.charAt(e);switch(n){case"<":r+="&lt;";break;case">":r+="&gt;";break;case"&":r+="&amp;";break;case'"':r+="&quot;";break;default:r+=n}}return r};return f.createASCII=function(t,r){if((t=t||1)<2)return function(t){t=void 0===t?2:t;var r,e,n,o,i,a=1*f.getModuleCount()+2*t,u=t,c=a-t,g={"██":"█","█ ":"▀"," █":"▄","  ":" "},l={"██":"▀","█ ":"▀"," █":" ","  ":" "},h="";for(r=0;r<a;r+=2){for(n=Math.floor((r-u)/1),o=Math.floor((r+1-u)/1),e=0;e<a;e+=1)i="█",u<=e&&e<c&&u<=r&&r<c&&f.isDark(n,Math.floor((e-u)/1))&&(i=" "),u<=e&&e<c&&u<=r+1&&r+1<c&&f.isDark(o,Math.floor((e-u)/1))?i+=" ":i+="█",h+=t<1&&r+1>=c?l[i]:g[i];h+="\n"}return a%2&&t>0?h.substring(0,h.length-a-1)+Array(a+1).join("▀"):h.substring(0,h.length-1)}(r);t-=1,r=void 0===r?2*t:r;var e,n,o,i,a=f.getModuleCount()*t+2*r,u=r,c=a-r,g=Array(t+1).join("██"),l=Array(t+1).join("  "),h="",s="";for(e=0;e<a;e+=1){for(o=Math.floor((e-u)/t),s="",n=0;n<a;n+=1)i=1,u<=n&&n<c&&u<=e&&e<c&&f.isDark(o,Math.floor((n-u)/t))&&(i=0),s+=i?g:l;for(o=0;o<t;o+=1)h+=s+"\n"}return h.substring(0,h.length-1)},f.renderTo2dContext=function(t,r){r=r||2;for(var e=f.getModuleCount(),n=0;n<e;n++)for(var o=0;o<e;o++)t.fillStyle=f.isDark(n,o)?"black":"white",t.fillRect(n*r,o*r,r,r)},f};t.stringToBytes=(t.stringToBytesFuncs={default:function(t){for(var r=[],e=0;e<t.length;e+=1){var n=t.charCodeAt(e);r.push(255&n)}return r}}).default,t.createStringToBytes=function(t,r){var e=function(){for(var e=S(t),n=function(){var t=e.read();if(-1==t)throw"eof";return t},o=0,i={};;){var a=e.read();if(-1==a)break;var u=n(),f=n()<<8|n();i[String.fromCharCode(a<<8|u)]=f,o+=1}if(o!=r)throw o+" != "+r;return i}(),n="?".charCodeAt(0);return function(t){for(var r=[],o=0;o<t.length;o+=1){var i=t.charCodeAt(o);if(i<128)r.push(i);else{var a=e[t.charAt(o)];"number"==typeof a?(255&a)==a?r.push(a):(r.push(a>>>8),r.push(255&a)):r.push(n)}}return r}};var r,e,n,o,i,a=1,u=2,f=4,c=8,g={L:1,M:0,Q:3,H:2},l=0,h=1,s=2,v=3,d=4,w=5,p=6,y=7,B=(r=[[],[6,18],[6,22],[6,26],[6,30],[6,34],[6,22,38],[6,24,42],[6,26,46],[6,28,50],[6,30,54],[6,32,58],[6,34,62],[6,26,46,66],[6,26,48,70],[6,26,50,74],[6,30,54,78],[6,30,56,82],[6,30,58,86],[6,34,62,90],[6,28,50,72,94],[6,26,50,74,98],[6,30,54,78,102],[6,28,54,80,106],[6,32,58,84,110],[6,30,58,86,114],[6,34,62,90,118],[6,26,50,74,98,122],[6,30,54,78,102,126],[6,26,52,78,104,130],[6,30,56,82,108,134],[6,34,60,86,112,138],[6,30,58,86,114,142],[6,34,62,90,118,146],[6,30,54,78,102,126,150],[6,24,50,76,102,128,154],[6,28,54,80,106,132,158],[6,32,58,84,110,136,162],[6,26,54,82,110,138,166],[6,30,58,86,114,142,170]],e=1335,n=7973,i=function(t){for(var r=0;0!=t;)r+=1,t>>>=1;return r},(o={}).getBCHTypeInfo=function(t){for(var r=t<<10;i(r)-i(e)>=0;)r^=e<<i(r)-i(e);return 21522^(t<<10|r)},o.getBCHTypeNumber=function(t){for(var r=t<<12;i(r)-i(n)>=0;)r^=n<<i(r)-i(n);return t<<12|r},o.getPatternPosition=function(t){return r[t-1]},o.getMaskFunction=function(t){switch(t){case l:return function(t,r){return(t+r)%2==0};case h:return function(t,r){return t%2==0};case s:return function(t,r){return r%3==0};case v:return function(t,r){return(t+r)%3==0};case d:return function(t,r){return(Math.floor(t/2)+Math.floor(r/3))%2==0};case w:return function(t,r){return t*r%2+t*r%3==0};case p:return function(t,r){return(t*r%2+t*r%3)%2==0};case y:return function(t,r){return(t*r%3+(t+r)%2)%2==0};default:throw"bad maskPattern:"+t}},o.getErrorCorrectPolynomial=function(t){for(var r=k([1],0),e=0;e<t;e+=1)r=r.multiply(k([1,C.gexp(e)],0));return r},o.getLengthInBits=function(t,r){if(1<=r&&r<10)switch(t){case a:return 10;case u:return 9;case f:case c:return 8;default:throw"mode:"+t}else if(r<27)switch(t){case a:return 12;case u:return 11;case f:return 16;case c:return 10;default:throw"mode:"+t}else{if(!(r<41))throw"type:"+r;switch(t){case a:return 14;case u:return 13;case f:return 16;case c:return 12;default:throw"mode:"+t}}},o.getLostPoint=function(t){for(var r=t.getModuleCount(),e=0,n=0;n<r;n+=1)for(var o=0;o<r;o+=1){for(var i=0,a=t.isDark(n,o),u=-1;u<=1;u+=1)if(!(n+u<0||r<=n+u))for(var f=-1;f<=1;f+=1)o+f<0||r<=o+f||0==u&&0==f||a==t.isDark(n+u,o+f)&&(i+=1);i>5&&(e+=3+i-5)}for(n=0;n<r-1;n+=1)for(o=0;o<r-1;o+=1){var c=0;t.isDark(n,o)&&(c+=1),t.isDark(n+1,o)&&(c+=1),t.isDark(n,o+1)&&(c+=1),t.isDark(n+1,o+1)&&(c+=1),0!=c&&4!=c||(e+=3)}for(n=0;n<r;n+=1)for(o=0;o<r-6;o+=1)t.isDark(n,o)&&!t.isDark(n,o+1)&&t.isDark(n,o+2)&&t.isDark(n,o+3)&&t.isDark(n,o+4)&&!t.isDark(n,o+5)&&t.isDark(n,o+6)&&(e+=40);for(o=0;o<r;o+=1)for(n=0;n<r-6;n+=1)t.isDark(n,o)&&!t.isDark(n+1,o)&&t.isDark(n+2,o)&&t.isDark(n+3,o)&&t.isDark(n+4,o)&&!t.isDark(n+5,o)&&t.isDark(n+6,o)&&(e+=40);var g=0;for(o=0;o<r;o+=1)for(n=0;n<r;n+=1)t.isDark(n,o)&&(g+=1);return e+=Math.abs(100*g/r/r-50)/5*10},o),C=function(){for(var t=new Array(256),r=new Array(256),e=0;e<8;e+=1)t[e]=1<<e;for(e=8;e<256;e+=1)t[e]=t[e-4]^t[e-5]^t[e-6]^t[e-8];for(e=0;e<255;e+=1)r[t[e]]=e;var n={glog:function(t){if(t<1)throw"glog("+t+")";return r[t]},gexp:function(r){for(;r<0;)r+=255;for(;r>=256;)r-=255;return t[r]}};return n}();function k(t,r){if(void 0===t.length)throw t.length+"/"+r;var e=function(){for(var e=0;e<t.length&&0==t[e];)e+=1;for(var n=new Array(t.length-e+r),o=0;o<t.length-e;o+=1)n[o]=t[o+e];return n}(),n={getAt:function(t){return e[t]},getLength:function(){return e.length},multiply:function(t){for(var r=new Array(n.getLength()+t.getLength()-1),e=0;e<n.getLength();e+=1)for(var o=0;o<t.getLength();o+=1)r[e+o]^=C.gexp(C.glog(n.getAt(e))+C.glog(t.getAt(o)));return k(r,0)},mod:function(t){if(n.getLength()-t.getLength()<0)return n;for(var r=C.glog(n.getAt(0))-C.glog(t.getAt(0)),e=new Array(n.getLength()),o=0;o<n.getLength();o+=1)e[o]=n.getAt(o);for(o=0;o<t.getLength();o+=1)e[o]^=C.gexp(C.glog(t.getAt(o))+r);return k(e,0).mod(t)}};return n}var A=function(){var t=[[1,26,19],[1,26,16],[1,26,13],[1,26,9],[1,44,34],[1,44,28],[1,44,22],[1,44,16],[1,70,55],[1,70,44],[2,35,17],[2,35,13],[1,100,80],[2,50,32],[2,50,24],[4,25,9],[1,134,108],[2,67,43],[2,33,15,2,34,16],[2,33,11,2,34,12],[2,86,68],[4,43,27],[4,43,19],[4,43,15],[2,98,78],[4,49,31],[2,32,14,4,33,15],[4,39,13,1,40,14],[2,121,97],[2,60,38,2,61,39],[4,40,18,2,41,19],[4,40,14,2,41,15],[2,146,116],[3,58,36,2,59,37],[4,36,16,4,37,17],[4,36,12,4,37,13],[2,86,68,2,87,69],[4,69,43,1,70,44],[6,43,19,2,44,20],[6,43,15,2,44,16],[4,101,81],[1,80,50,4,81,51],[4,50,22,4,51,23],[3,36,12,8,37,13],[2,116,92,2,117,93],[6,58,36,2,59,37],[4,46,20,6,47,21],[7,42,14,4,43,15],[4,133,107],[8,59,37,1,60,38],[8,44,20,4,45,21],[12,33,11,4,34,12],[3,145,115,1,146,116],[4,64,40,5,65,41],[11,36,16,5,37,17],[11,36,12,5,37,13],[5,109,87,1,110,88],[5,65,41,5,66,42],[5,54,24,7,55,25],[11,36,12,7,37,13],[5,122,98,1,123,99],[7,73,45,3,74,46],[15,43,19,2,44,20],[3,45,15,13,46,16],[1,135,107,5,136,108],[10,74,46,1,75,47],[1,50,22,15,51,23],[2,42,14,17,43,15],[5,150,120,1,151,121],[9,69,43,4,70,44],[17,50,22,1,51,23],[2,42,14,19,43,15],[3,141,113,4,142,114],[3,70,44,11,71,45],[17,47,21,4,48,22],[9,39,13,16,40,14],[3,135,107,5,136,108],[3,67,41,13,68,42],[15,54,24,5,55,25],[15,43,15,10,44,16],[4,144,116,4,145,117],[17,68,42],[17,50,22,6,51,23],[19,46,16,6,47,17],[2,139,111,7,140,112],[17,74,46],[7,54,24,16,55,25],[34,37,13],[4,151,121,5,152,122],[4,75,47,14,76,48],[11,54,24,14,55,25],[16,45,15,14,46,16],[6,147,117,4,148,118],[6,73,45,14,74,46],[11,54,24,16,55,25],[30,46,16,2,47,17],[8,132,106,4,133,107],[8,75,47,13,76,48],[7,54,24,22,55,25],[22,45,15,13,46,16],[10,142,114,2,143,115],[19,74,46,4,75,47],[28,50,22,6,51,23],[33,46,16,4,47,17],[8,152,122,4,153,123],[22,73,45,3,74,46],[8,53,23,26,54,24],[12,45,15,28,46,16],[3,147,117,10,148,118],[3,73,45,23,74,46],[4,54,24,31,55,25],[11,45,15,31,46,16],[7,146,116,7,147,117],[21,73,45,7,74,46],[1,53,23,37,54,24],[19,45,15,26,46,16],[5,145,115,10,146,116],[19,75,47,10,76,48],[15,54,24,25,55,25],[23,45,15,25,46,16],[13,145,115,3,146,116],[2,74,46,29,75,47],[42,54,24,1,55,25],[23,45,15,28,46,16],[17,145,115],[10,74,46,23,75,47],[10,54,24,35,55,25],[19,45,15,35,46,16],[17,145,115,1,146,116],[14,74,46,21,75,47],[29,54,24,19,55,25],[11,45,15,46,46,16],[13,145,115,6,146,116],[14,74,46,23,75,47],[44,54,24,7,55,25],[59,46,16,1,47,17],[12,151,121,7,152,122],[12,75,47,26,76,48],[39,54,24,14,55,25],[22,45,15,41,46,16],[6,151,121,14,152,122],[6,75,47,34,76,48],[46,54,24,10,55,25],[2,45,15,64,46,16],[17,152,122,4,153,123],[29,74,46,14,75,47],[49,54,24,10,55,25],[24,45,15,46,46,16],[4,152,122,18,153,123],[13,74,46,32,75,47],[48,54,24,14,55,25],[42,45,15,32,46,16],[20,147,117,4,148,118],[40,75,47,7,76,48],[43,54,24,22,55,25],[10,45,15,67,46,16],[19,148,118,6,149,119],[18,75,47,31,76,48],[34,54,24,34,55,25],[20,45,15,61,46,16]],r=function(t,r){var e={};return e.totalCount=t,e.dataCount=r,e},e={};return e.getRSBlocks=function(e,n){var o=function(r,e){switch(e){case g.L:return t[4*(r-1)+0];case g.M:return t[4*(r-1)+1];case g.Q:return t[4*(r-1)+2];case g.H:return t[4*(r-1)+3];default:return}}(e,n);if(void 0===o)throw"bad rs block @ typeNumber:"+e+"/errorCorrectionLevel:"+n;for(var i=o.length/3,a=[],u=0;u<i;u+=1)for(var f=o[3*u+0],c=o[3*u+1],l=o[3*u+2],h=0;h<f;h+=1)a.push(r(c,l));return a},e}(),b=function(){var t=[],r=0,e={getBuffer:function(){return t},getAt:function(r){var e=Math.floor(r/8);return 1==(t[e]>>>7-r%8&1)},put:function(t,r){for(var n=0;n<r;n+=1)e.putBit(1==(t>>>r-n-1&1))},getLengthInBits:function(){return r},putBit:function(e){var n=Math.floor(r/8);t.length<=n&&t.push(0),e&&(t[n]|=128>>>r%8),r+=1}};return e},M=function(t){var r=a,e=t,n={getMode:function(){return r},getLength:function(t){return e.length},write:function(t){for(var r=e,n=0;n+2<r.length;)t.put(o(r.substring(n,n+3)),10),n+=3;n<r.length&&(r.length-n==1?t.put(o(r.substring(n,n+1)),4):r.length-n==2&&t.put(o(r.substring(n,n+2)),7))}},o=function(t){for(var r=0,e=0;e<t.length;e+=1)r=10*r+i(t.charAt(e));return r},i=function(t){if("0"<=t&&t<="9")return t.charCodeAt(0)-"0".charCodeAt(0);throw"illegal char :"+t};return n},x=function(t){var r=u,e=t,n={getMode:function(){return r},getLength:function(t){return e.length},write:function(t){for(var r=e,n=0;n+1<r.length;)t.put(45*o(r.charAt(n))+o(r.charAt(n+1)),11),n+=2;n<r.length&&t.put(o(r.charAt(n)),6)}},o=function(t){if("0"<=t&&t<="9")return t.charCodeAt(0)-"0".charCodeAt(0);if("A"<=t&&t<="Z")return t.charCodeAt(0)-"A".charCodeAt(0)+10;switch(t){case" ":return 36;case"$":return 37;case"%":return 38;case"*":return 39;case"+":return 40;case"-":return 41;case".":return 42;case"/":return 43;case":":return 44;default:throw"illegal char :"+t}};return n},m=function(r){var e=f,n=t.stringToBytes(r),o={getMode:function(){return e},getLength:function(t){return n.length},write:function(t){for(var r=0;r<n.length;r+=1)t.put(n[r],8)}};return o},L=function(r){var e=c,n=t.stringToBytesFuncs.SJIS;if(!n)throw"sjis not supported.";!function(){var t=n("友");if(2!=t.length||38726!=(t[0]<<8|t[1]))throw"sjis not supported."}();var o=n(r),i={getMode:function(){return e},getLength:function(t){return~~(o.length/2)},write:function(t){for(var r=o,e=0;e+1<r.length;){var n=(255&r[e])<<8|255&r[e+1];if(33088<=n&&n<=40956)n-=33088;else{if(!(57408<=n&&n<=60351))throw"illegal char at "+(e+1)+"/"+n;n-=49472}n=192*(n>>>8&255)+(255&n),t.put(n,13),e+=2}if(e<r.length)throw"illegal char at "+(e+1)}};return i},D=function(){var t=[],r={writeByte:function(r){t.push(255&r)},writeShort:function(t){r.writeByte(t),r.writeByte(t>>>8)},writeBytes:function(t,e,n){e=e||0,n=n||t.length;for(var o=0;o<n;o+=1)r.writeByte(t[o+e])},writeString:function(t){for(var e=0;e<t.length;e+=1)r.writeByte(t.charCodeAt(e))},toByteArray:function(){return t},toString:function(){var r="";r+="[";for(var e=0;e<t.length;e+=1)e>0&&(r+=","),r+=t[e];return r+="]"}};return r},S=function(t){var r=t,e=0,n=0,o=0,i={read:function(){for(;o<8;){if(e>=r.length){if(0==o)return-1;throw"unexpected end of file./"+o}var t=r.charAt(e);if(e+=1,"="==t)return o=0,-1;t.match(/^\s$/)||(n=n<<6|a(t.charCodeAt(0)),o+=6)}var i=n>>>o-8&255;return o-=8,i}},a=function(t){if(65<=t&&t<=90)return t-65;if(97<=t&&t<=122)return t-97+26;if(48<=t&&t<=57)return t-48+52;if(43==t)return 62;if(47==t)return 63;throw"c:"+t};return i},I=function(t,r,e){for(var n=function(t,r){var e=t,n=r,o=new Array(t*r),i={setPixel:function(t,r,n){o[r*e+t]=n},write:function(t){t.writeString("GIF87a"),t.writeShort(e),t.writeShort(n),t.writeByte(128),t.writeByte(0),t.writeByte(0),t.writeByte(0),t.writeByte(0),t.writeByte(0),t.writeByte(255),t.writeByte(255),t.writeByte(255),t.writeString(","),t.writeShort(0),t.writeShort(0),t.writeShort(e),t.writeShort(n),t.writeByte(0);var r=a(2);t.writeByte(2);for(var o=0;r.length-o>255;)t.writeByte(255),t.writeBytes(r,o,255),o+=255;t.writeByte(r.length-o),t.writeBytes(r,o,r.length-o),t.writeByte(0),t.writeString(";")}},a=function(t){for(var r=1<<t,e=1+(1<<t),n=t+1,i=u(),a=0;a<r;a+=1)i.add(String.fromCharCode(a));i.add(String.fromCharCode(r)),i.add(String.fromCharCode(e));var f,c,g,l=D(),h=(f=l,c=0,g=0,{write:function(t,r){if(t>>>r!=0)throw"length over";for(;c+r>=8;)f.writeByte(255&(t<<c|g)),r-=8-c,t>>>=8-c,g=0,c=0;g|=t<<c,c+=r},flush:function(){c>0&&f.writeByte(g)}});h.write(r,n);var s=0,v=String.fromCharCode(o[s]);for(s+=1;s<o.length;){var d=String.fromCharCode(o[s]);s+=1,i.contains(v+d)?v+=d:(h.write(i.indexOf(v),n),i.size()<4095&&(i.size()==1<<n&&(n+=1),i.add(v+d)),v=d)}return h.write(i.indexOf(v),n),h.write(e,n),h.flush(),l.toByteArray()},u=function(){var t={},r=0,e={add:function(n){if(e.contains(n))throw"dup key:"+n;t[n]=r,r+=1},size:function(){return r},indexOf:function(r){return t[r]},contains:function(r){return void 0!==t[r]}};return e};return i}(t,r),o=0;o<r;o+=1)for(var i=0;i<t;i+=1)n.setPixel(i,o,e(i,o));var a=D();n.write(a);for(var u=function(){var t=0,r=0,e=0,n="",o={},i=function(t){n+=String.fromCharCode(a(63&t))},a=function(t){if(t<0);else{if(t<26)return 65+t;if(t<52)return t-26+97;if(t<62)return t-52+48;if(62==t)return 43;if(63==t)return 47}throw"n:"+t};return o.writeByte=function(n){for(t=t<<8|255&n,r+=8,e+=1;r>=6;)i(t>>>r-6),r-=6},o.flush=function(){if(r>0&&(i(t<<6-r),t=0,r=0),e%3!=0)for(var o=3-e%3,a=0;a<o;a+=1)n+="="},o.toString=function(){return n},o}(),f=a.toByteArray(),c=0;c<f.length;c+=1)u.writeByte(f[c]);return u.flush(),"data:image/gif;base64,"+u};return t}();qrcode.stringToBytesFuncs["UTF-8"]=function(t){return function(t){for(var r=[],e=0;e<t.length;e++){var n=t.charCodeAt(e);n<128?r.push(n):n<2048?r.push(192|n>>6,128|63&n):n<55296||n>=57344?r.push(224|n>>12,128|n>>6&63,128|63&n):(e++,n=65536+((1023&n)<<10|1023&t.charCodeAt(e)),r.push(240|n>>18,128|n>>12&63,128|n>>6&63,128|63&n))}return r}(t)},function(t){"function"==typeof define&&define.amd?define([],t):"object"==typeof exports&&(module.exports=t())}((function(){return qrcode}));
