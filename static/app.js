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
const deviceKey='zc.device';
function savedDevice(){
 try{return localStorage.getItem(deviceKey)||''}catch{return ''}
}
let token=savedDevice()||sessionStorage.getItem('zc.token')||'';
function clearSession(){
 $('settingsForm').reset();
 $('settingsDialog').close();
 resetPasswordForm();
 apiTools.leave();
 sessionStorage.removeItem('zc.token');
 if(token && savedDevice()===token)localStorage.removeItem(deviceKey);
 token='';
 $('remember').checked=false;
}
function sessionInfo(){
 $('sessionInfo').textContent=token.startsWith('device.')?
  'This browser is remembered for up to 30 days. Sign out to forget it.':
  'Signing out everywhere ends all password sessions. The separate recovery token stays valid.';
}
async function account(body){
 return fetch('/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),cache:'no-store'});
}
$('login').oncancel=e=>e.preventDefault();
$('auth').onsubmit=async e=>{
 e.preventDefault();
 const value=$('access').value, remember=$('remember').checked;
 $('access').value='';
 const button=$('auth').querySelector('button');
 button.disabled=true;
 try{
  const r=await account({password:value,remember});
  if(r.ok){
   const next=(await r.json()).token;
   if(remember){
    if(!next.startsWith('device.'))throw Error();
    try{localStorage.setItem(deviceKey,next)}
    catch{
     await account({logout:next});
     $('remember').checked=false;
     $('authHint').textContent='Browser storage unavailable. Sign in without remembering this device.';
     return;
    }
   }
   token=next;
  }else if(!remember && /^[A-Za-z0-9_-]{43}$/.test(value))token=value;
  else throw Error();
 }catch{$('authHint').textContent='Sign-in failed. Check your password and wait before retrying. Access tokens require the checkbox off.';return}
 finally{button.disabled=false}
 sessionInfo();
 $('login').close();
 refresh();
};
function resetPasswordForm(){
 $('sysPassword').reset();
 $('passwordError').textContent='';
}
$('sysPassword').onsubmit=async e=>{
 e.preventDefault();
 const form=e.currentTarget, button=form.querySelector('button'), message=$('passwordError');
 if(button.disabled)return;
 const current=$('currentPassword').value, next=$('newPassword').value, repeat=$('confirmPassword').value;
 if(!next.trim() || [...next].length<12 || [...next].length>256){
  message.textContent='Use a password of 12–256 characters.';$('newPassword').focus();return;
 }
 if(next===current){
  message.textContent='Choose a different password.';$('newPassword').focus();return;
 }
 if(next!==repeat){
  message.textContent='The new passwords do not match.';$('confirmPassword').focus();return;
 }
 button.disabled=true;
 message.textContent='';
 try{
  const response=await account({change_password:token,current,new:next,repeat});
  form.reset();
  if(response.status===401 || response.ok){
   clearSession();
   $('authHint').textContent=response.ok?'Password changed. Sign in with your new password.':
    'Sign in with your dashboard password to change it. For a reset, use local Setup.';
   if(!$('login').open)$('login').showModal();
   $('access').focus();
  }else if(response.status===403){
   message.textContent='Check your current password and wait a moment before trying again.';
   $('currentPassword').focus();
  }else throw Error();
 }catch{
  form.reset();
  message.textContent='Could not confirm the change. Check your connection and try signing in again.';
 }finally{button.disabled=false}
};
async function signOut(everywhere){
 if(everywhere&&!confirm('End all password sessions and forget all remembered browsers? The recovery token stays valid.'))return;
 try{
  const r=await account({logout:token,everywhere});
  if(!r.ok)throw Error();
  clearSession();
  if(everywhere && savedDevice())localStorage.removeItem(deviceKey);
  location.reload();
 }catch{$('sessionInfo').textContent='Sign-out could not be confirmed. Check your connection and try again.'}
}
$('signOut').onclick=()=>signOut(false);
$('signOutAll').onclick=()=>signOut(true);
sessionInfo();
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
const line=(a,b,help)=>`<div class="line"><span>${a}${explain(a,help)}</span><b>${b}</b></div>`;
const dot=(color,text)=>`<i class="${color}"></i>${text}`;
const fixed=v=>Number(v).toFixed(1)+'%';
const add=(rows,key)=>rows.some(c=>c[key]==null)?null:rows.reduce((n,c)=>n+c[key],0);
const bars=(pct,big=false)=>`<div class="bar ${big?'big':''}"><span style="width:${pct}%">${big&&pct>=12?fixed(pct):''}</span><span style="width:${100-pct}%">${big&&pct<=88?fixed(100-pct):''}</span></div>`;
let data,tab='treasury',busy=false,reading=null,last=0,page=0,expanded=new Set(),picked=new Map(),key='',descending=true,review=null;
const selected=()=>picked.size;
const channels=()=>tab==='channels';
const error=(msg='')=>{$('alert').hidden=!msg;$('alert').textContent=msg};
const settingsBlocked=()=>busy||!data||Date.now()-last>45000||(data.safe&&(data.pending||data.activating));
const block=()=>busy||!data||Date.now()-last>45000||data.pending;
const walletIcon='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M5 6 16 3a2 2 0 0 1 2 2v2M5 6h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2Z"/><path d="M21 11h-5a2 2 0 0 0 0 4h5"/></svg>';
async function call(action,args={},attempt=0){
 const requestToken=token;
 const r=await fetch('/api',{method:'POST',headers:{Authorization:'Bearer '+requestToken,'Content-Type':'application/json'},body:JSON.stringify({action,...args}),cache:'no-store'});
 // A delayed rejection belongs to the session that sent the request.
 if(r.status===403&&requestToken&&requestToken===token){
  clearSession();
  $('authHint').textContent='Sign in again. Check your credentials and local URL.';
  if(!$('login').open)$('login').showModal();
 }
 if(r.ok && token && !token.startsWith('device.'))sessionStorage.setItem('zc.token',token);
 if(!r.ok)throw Error(r.status===403?'Session changed. Reload this private page.':'Connection interrupted. Check recent operations before another request.');
 const out=await r.json();
 if((action==='advanced_fee_preview'||action==='fee_preview')&&attempt<6&&out.error?.startsWith('Another request is running.')){
  await new Promise(resolve=>setTimeout(resolve,150*(attempt+1)));
  return call(action,args,attempt+1);
 }
 if(out.error)throw Error(out.error);return out;
}
function alertAction(label,action){
 const button=document.createElement('button');
 button.type='button';button.className='small';button.textContent=label;
 button.onclick=action;
 $('alert').append(' ',button);
}
function showOffline(){
 $('title').textContent=tab==='system'?'System':'Node unavailable';
 $('subtitle').textContent=tab==='system'?'Updates, backups and recovery':'Refresh to reconnect. System remains available.';
 $('systemPage').hidden=tab!=='system';
 $('treasury').hidden=tab!=='treasury';
 $('tablePage').hidden=true;
}
let earningsSince=0;
async function refresh(){
 if(!token||busy||reading||quoting||forcing)return;
 $('refresh').disabled=true;
 const watch=networkMap.watch();
 reading=call('view',{...(earningsSince?{earnings_since:earningsSince}:{}),...(watch?{liveTraffic:true}:{})});
 try{
  const firstView=!data;
  const fresh=await reading;
  // A refresh started before an acknowledged edit may still carry the previous schedule.
  if(fresh.node===data?.node&&fresh.rebalanceProfile?.revision<data.rebalanceProfile?.revision)
   fresh.rebalanceProfile=data.rebalanceProfile;
  data=fresh;last=Date.now();
  if(firstView&&tab==='system')systemTools();
  $('updated').textContent='Updated '+new Date().toLocaleTimeString();
  $('name').textContent=data.alias;
  instanceTitle();
  $('network').textContent='XBT mainnet · '+num(data.height);
  $('dot').className='green';
  if(!data.sync&&!data.pending)error('Chain sync unverified. Funding, splicing and rebalancing paused. Fee edits remain available.');else if(data.liveRun)error();else if(data.pending)error(data.hold||"Pending native confirmation");else if(data.isolated?.length)error('Blocked pending CLN confirmation · '+data.isolated.join(', ')+(data.rebalanceProfile?.paused?'. Automatic rebalancing paused at the pending payment limit.':'. Other eligible channels remain available.'));else if(data.activating)error(`Funding confirmed. Awaiting lock-in: ${num(data.activating-(data.remoteSplices||0))}. Peer splices: ${num(data.remoteSplices||0)}. Independent operations available.${data.independentBatch?' For splice-ins, select at least two unrelated eligible channels and choose Review batch.':''}`);else error();
  if(!data.liveRun&&(data.pending||data.activating||data.isolated?.length||!data.sync)){
   alertAction('View problems',()=>{setLayout(true);switchTab('problems')});
  }
  if(data.series){
   const q=data.series;
   const cancel=document.createElement('button');
   cancel.type='button';cancel.className='small';cancel.textContent='Cancel remaining groups';
   cancel.onclick=async()=>{
    cancel.disabled=true;
    try{
     const result=await call('cancel_groups',{id:q.id});
     error(result.message);
     await refresh();
     if(!data.series)error(result.message);
    }catch(e){cancel.disabled=false;error(e.message+' ');$('alert').append(cancel)}
   };
   $('alert').append(' Group '+q.group+' / '+q.groups+' · '+(q.remaining?q.remaining+' channels queued. ':'No other channels queued. '),cancel);
  }
  if(sessionStorage.getItem('zc.returnSystem')){
   sessionStorage.removeItem('zc.returnSystem');
   switchTab('system');
  }
  pollRecovery();render();if(watch)networkMap.observeTraffic(watch,data.liveTraffic);if(tab!=='automation'||$('enabled').checked)scheduleEstimate();
 }catch(e){
  last=0;$('dot').className='amber';
  if(!data)showOffline();
  else $('updated').textContent='Last refresh failed · Showing saved data';
  const pendingRequest=e.message.startsWith('Another request');
  error(e.message+(token&&!pendingRequest&&!e.message.startsWith('Connection interrupted.')?' Check the node connection and refresh. Verify previous requests before retrying.':''));
  if(token&&tab!=='system')alertAction('Open System',()=>switchTab('system'));
  buttons();
 }
 finally{reading=null;$('refresh').disabled=false}
}
function receive(){
 const expandedReceipts=new Set(Array.from($('treasury').querySelectorAll('[data-receipt][open]'),el=>el.dataset.receipt));
 const c=data.channels.filter(x=>!x.closure),w=data.wallet,confirmed=add(w.filter(x=>x.status==='confirmed'),'amount');
 const available=add(w.filter(x=>x.status==='confirmed'&&!x.reserved),'amount');
 const pending=add(w.filter(x=>x.status!=='confirmed'),'amount');
 const owned=add(c,'owned'),remote=add(c,'remote'),total=add(c,'capacity');
 const sending=add(c.filter(x=>x.usable),'spend'),receiving=add(c.filter(x=>x.usable),'receive');
 const resolving=data.channels.some(x=>x.closure==="unresolved");
 const opening=data.history.some(x=>x.kind==='open'&&x.status==='pending'&&x.change==null);
 const equity=resolving||data.splicing||opening||owned==null?null:owned+confirmed+pending;
 $('treasury').innerHTML=`<div class="stats">
 <div class="panel asset"><div class="kicker"><span class="icon">Σ</span> Owned equity${explain('Owned equity')}</div>
 <strong>${sat(equity)} <em>${denomination}</em></strong>${line('Local channel balance',amount(owned))}${line('Wallet incl. pending',amount(confirmed+pending))}${data.splicing?'<small>Equity pending splice confirmation.</small>':opening?'<small>Opening unverified. Equity unavailable.</small>':resolving?'<small>Closure settlement pending. Equity unavailable.</small>':c.length<data.channels.length?'<small>Closed channels excluded. Wallet proceeds counted once.</small>':''}</div>
 <div class="panel asset"><div class="kicker"><span class="icon">${walletIcon}</span> Confirmed wallet${explain('Confirmed wallet')}</div>
 <strong>${sat(confirmed)} <em>${denomination}</em></strong>${line('Unreserved',amount(available))}${line('Unconfirmed',amount(pending))}</div>
 <div class="panel capacity"><div class="kicker">Total Capacity${explain('Total Capacity')} <small>${c.length} channels</small></div>
 <strong>${sat(total)} <em>${denomination}</em></strong>${total&&owned!=null?bars(owned*100/total,true):''}
 <div class="sides"><div>${dot('green','Outbound')}${explain('Outbound')}<b>${amount(owned)}</b><small>Spendable · ${amount(sending)}</small></div>
 <div>${dot('blue','Inbound')}${explain('Inbound')}<b>${amount(remote)}</b><small>Receivable · ${amount(receiving)}</small></div></div></div>
 </div>
 <div class="panel receive"><div class="kicker"><span class="icon">↙</span><h2>Receive XBT on-chain</h2><small>Native ${data?.caps?.lnd?'LND':'CLN'} wallet</small></div>
 <div class="address"><code id="address">${esc(data.address)}</code><button id="copy">Copy address</button></div>
 <div class="outputs"><h3>Wallet outputs</h3>${w.map(x=>`<div class="output"><code title="${esc(x.output)}">${short(x.output)}</code><span>${x.reserved?'Reserved':esc(x.status)} · ${num(x.depth)} confirmations</span><b>${amount(x.amount)}</b></div>`).join('')||'No wallet outputs'}</div></div>
 ${lightningPanel(receiving)}
 ${earningsHtml()}${historyHtml()}`;
 if($('earningsPeriod'))$('earningsPeriod').onclick=()=>{
  modal('Accounting period','<label class="field">Start date (UTC)<input type="date" id="earningsStart" min="1970-01-01" max="'+new Date().toISOString().slice(0,10)+'" value="'+(earningsSince?new Date(earningsSince*1000).toISOString().slice(0,10):'')+'"></label><p>Clear the date for all retained history. Only this view changes. No records are deleted.</p>',()=>{},'Apply');
  configAction=async()=>{
   const date=$('earningsStart');
   if(!date.reportValidity())return;
   earningsSince=date.value?date.valueAsNumber/1000:0;
   $('dialog').close();
   if(reading)await reading;
   await refresh();
  };
 };
 for(const receipt of $('treasury').querySelectorAll('[data-receipt]'))receipt.open=expandedReceipts.has(receipt.dataset.receipt);
 describeSections($('treasury'));
 $('copy').onclick=()=>copyText('address','copy');
 $('createInvoice').onclick=newInvoice;
 for(const b of $('treasury').querySelectorAll('[data-bolt12]'))b.onclick=()=>showBolt12(data.bolt12[b.dataset.bolt12]);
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
 <p>XBT Lightning · ${amount(receivable)} receivable</p>
 ${!invoices?'<p role="status">Invoice history unavailable. Refresh to check the node.</p>':invoices.length?
 '<h3>Recent BOLT11 invoices</h3>'+invoices.map((i,n)=>`<button class="invoiceRow" data-invoice="${n}">
 <span>${esc(i.description)}<small>${invoiceTime(i)}</small></span><b>${amount(i.received??i.amount)}</b>
 <span class="invoiceState ${invoiceState(i)}">${invoiceState(i)}</span></button>`).join(''):''}${offerHistory()}</div>`;
}
function offerHistory(){
 const rows=data.bolt12;
 if(!rows?.length)return '';
 return '<h3>Reusable BOLT12 offers</h3>'+rows.map((o,n)=>`<button class="invoiceRow" data-bolt12="${n}">
 <span>${esc(o.description)}<small>${o.payments?num(o.payments.length)+' received · '+amount(o.payments.reduce((a,p)=>a+p.msat,0)):'History unavailable'}</small></span>
 <b>${o.sat?amount(o.sat*1000):'Payer chooses'}</b><span>${o.active?'View & copy':'Disabled'}</span></button>`).join('');
}
function receiveType(bolt12){
 return '<label class="field">Payment request<select id="receiveType"><option value="11">BOLT11 · One-time invoice</option><option value="12" '+(bolt12?'selected':'')+'>BOLT12 · Reusable offer</option></select></label>';
}
function bindReceiveType(){
 $('receiveType').onchange=()=>{
  if($('receiveType').value==='12')newBolt12();else newInvoice();
  $('receiveType').focus();
 };
}
function newBolt12(){
 const node=data.node;
 if(!data.caps?.bolt12||data.caps?.lnd||!data.bolt12){
  const hint=data.caps?.lnd?'This LND adapter supports BOLT11 invoices only.':data.caps?.bolt12?
   'Could not load offers. Refresh Treasury.':'Enable BOLT 12 offers in Node Settings → Bundled plugins and restart CLN to use BOLT12.';
  modal('Receive Lightning',receiveType(true)+'<p>'+hint+'</p>',null);
  bindReceiveType();return;
 }
 modal('Receive Lightning',receiveType(true)+'<label class="field">Public description<input id="bolt12Name" maxlength="100" value="Lightning payment"></label>'+
 '<label class="field">Amount in sat (optional)<input type="number" min="1" step="1" id="bolt12Sat" placeholder="Payer chooses"></label>'+
 '<p>Share the same code for every payment. It has no scheduled expiry. Leave the amount blank for the payer to choose. Sharing the code can reveal your node identity.</p>',()=>{},'Create offer');
 bindReceiveType();
 configAction=()=>{
  const description=$('bolt12Name').value.trim(),input=$('bolt12Sat'),sat=input.valueAsNumber;
  if(!description||!input.reportValidity()||(input.value&&(!Number.isSafeInteger(sat)||sat<1))){
   $('error').textContent='Enter a description and either a whole positive amount or no amount.';return;
  }
  saveBolt12('bolt12_create',{node,description,...(input.value?{sat}:{})});
 };
}
async function saveBolt12(action,args){
 if(block()||args.node!==data.node||!data.sync){$('error').textContent='Refresh and check node status.';return}
 busy=true;$('accept').disabled=$('cancel').disabled=true;
 try{
  if(reading)await reading;
  const result=await call(action,args);
  if(result.disabled)$('dialog').close();
  else showBolt12(result);
 }catch(e){modal('Check offers','<p>'+esc(e.message)+'</p><p>Check Treasury before trying again.</p>',null)}
 finally{busy=false;$('accept').disabled=$('cancel').disabled=false;await refresh()}
}
function showBolt12(o){
 const node=data.node;
 modal('BOLT12 offer',`<p>${esc(o.description)} · ${o.sat?amount(o.sat*1000):'Payer chooses the amount'}</p>
 ${o.active?'<p>Requires a wallet with XBT BOLT12 support.</p><canvas id="invoiceQR" aria-label="BOLT12 offer QR code"></canvas><code id="bolt11">'+esc(o.offer)+'</code><button id="copyOffer" type="button">Copy offer</button> <button type="button" id="disableOffer">Disable offer</button>':'<p>Disabled</p>'}
 <h3>Payments received</h3>${!o.payments?'<p>Refresh Treasury for payment history.</p>':o.payments.map(p=>line(new Date(p.at*1000).toLocaleString(),amount(p.msat))).join('')||'<p>No recorded payments.</p>'}`,null);
 if(!o.active)return;
 $('copyOffer').onclick=()=>copyText('bolt11','copyOffer');
 $('disableOffer').onclick=()=>{
  if(confirm('Disable this offer? Shared copies will stop accepting new requests.'))saveBolt12('bolt12_disable',{node,id:o.id,confirm:true});
 };
 invoiceQR(o.offer);
}
function newInvoice(){
 if(block()||!data.sync)return;
 const id=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
 modal('Receive Lightning',receiveType(false)+field('invoiceSat','Amount (sat)','',1)+
  '<label class="field">Description (optional)<input id="invoiceNote" maxlength="120" placeholder="Zeus Lightning payment"></label>'+
  '<p>Share only with an XBT Lightning wallet. The invoice expires in one hour. The payer can see the description.</p>',()=>{},'Create invoice');
 bindReceiveType();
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
 invoiceQR(i.bolt11);
}
function invoiceQR(value){
 try{drawPaymentQR(value,$('invoiceQR'))}
 catch{ $('invoiceQR').hidden=true;$('error').textContent='QR unavailable. Copy the invoice instead.' }
}
function drawPaymentQR(value,canvas){
  const qr=qrcode(0,'M');
  if(/^lno1/i.test(value)||/^bc1/i.test(value))qr.addData(value,'Byte');
  else qr.addData(value.toUpperCase(),'Alphanumeric');
  qr.make();
  const ctx=canvas.getContext('2d'),n=qr.getModuleCount();
  canvas.width=canvas.height=(n+8)*6;
  ctx.fillStyle='white';ctx.fillRect(0,0,canvas.width,canvas.height);ctx.fillStyle='black';
  for(let y=0;y<n;y++)for(let x=0;x<n;x++)if(qr.isDark(y,x))ctx.fillRect((x+4)*6,(y+4)*6,6,6);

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
 if(r.kind==='close'&&!r.force&&r.status==='settled')return line('Wallet proceeds',amount(r.proceeds))+line('Total transaction fee',amount(r.mining_fee));
 if(r.kind==='open'){
  const batch=r.count>1&&r.partial_allowed!=null;
  const summary=batch?line('Partial funding',r.partial_allowed?'Allowed':'Off')+line('Offered to node',num(r.offered_count)+' / '+num(r.count)):'';
  const diagnostics=(r.rejections||[]).map(d=>
   '<p><b>'+ (d.peer?detailText(d.peer):'Funding request')+'</b>'+
   (d.reason?'<br>Node reported “'+esc(d.reason)+'”':'')+'</p>'+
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
function breakdown(label,rows){
 return rows.length?'<details class="breakdown"><summary>'+label+' · '+num(rows.length)+'</summary>'+rows.join('')+'</details>':''
}
function operationDetails(r){
 const rows=r.details||[],paragraph=d=>'<p>'+detailText(d)+'</p>';
 if(r.kind==='fees')return breakdown('Channel fee results',rows.map(paragraph));
 if(!['balance','shift'].includes(r.kind))return rows.map(paragraph).join('');
 const failed=[],settled=[],pairs=[],skipped=[],other=[],totals=[];
 for(const d of rows){
  const group=/^\d+ attempts · /.test(d)?totals:d.includes(' · Failed route · ')?failed:d.includes(' sat settled · ')?settled:
   / · (complete|partial|unfilled) · /.test(d)?pairs:d.includes(' · skipped · ')?skipped:other;
  group.push(paragraph(d))
 }
 return totals.join('')+breakdown('Failed routes',failed)+breakdown('Settled routes',settled)+
  breakdown('Pair results',pairs)+breakdown('Skipped channels',skipped)+breakdown('Other details',other)
}
function historyHtml(){
 if(!data.history.length)return '';
 return '<div class="panel activity"><h3>Recent operations</h3>'+data.history.map(x=>`<details data-receipt="${esc(x.id||'')}"><summary>${esc(new Date(x.created*1000).toLocaleString())} · ${esc({shift:'Rebalance',balance:x.schedule_revision?'Simple rebalance':'Batch rebalance',fees:'Fee update',open:'Opening',splice:'Splice',close:'Channel close'}[x.kind])} ${x.groups?' · Group '+x.group+' / '+x.groups:''} · <b>${esc(x.status)}</b> ${x.funded_count?num(x.funded_count)+'/'+num(x.count)+' funded':x.count?num(x.done)+'/'+num(x.count):''} ${x.status==='pending'&&(x.kind==='close'||x.kind==='splice'||x.kind==='open'&&x.change==null)?'· fee pending':x.fee!=null?'· '+amount(x.fee)+' paid':''}</summary><p>${esc(x.message)}</p>
 ${funded(x)}${report(x)}${x.txid?'<code>'+esc(x.txid)+'</code>':''}${x.change!=null?line('Wallet change',amount(x.change)):''}${x.moved?line('Moved',amount(x.moved)):''}
 ${operationDetails(x)}</details>`).join('')+'</div>';
}
const realPpm=(earned,volume)=>volume>0&&earned!=null?earned/volume*1e6:null;
const ours={alias:'Channel',state:'State',online:'Link',uptime:'Uptime %',capacity:'Capacity',owned:'Our side',remote:'Theirs',spend:'Spendable',receive:'Receivable',base:'Base',ppm:'PPM',realPpm:'Real ppm',attempts:'Attempts',settled:'Settled',volume:'Forwarded',earned:'Earned',cost:'Spent'};
const others={alias:'Node',online:'Link',uptime:'Est. uptime %',count:'Channels',capacity:'Total capacity',central:'Centrality %',outgoing:'Out ppm',incoming:'In ppm',base:'Out base',minimumSat:'Opening min.'};
const sideSort=k=>k==='owned'||k==='remote';
const head=keys=>keys.split(' ').map(k=>`<button data-sort="${k}"${sideSort(k)?' title="Sort by percentage of channel capacity"':''}>${(channels()?ours:others)[k]}${k===key?(descending?' ↓':' ↑'):''}</button>`).join('');
const mobileKeys={'Uptime %':'uptime','State / link':'state online',Capacity:'capacity','Our side / theirs':'owned remote','Spend / receive':'spend receive',
 'Base / ppm':'base ppm','Real ppm':'realPpm','Settled / attempts':'settled attempts',Forwarded:'volume','Earned / spent':'earned cost',
 Link:'online','Est. uptime %':'uptime',Channels:'count','Centrality %':'central','Out ppm':'outgoing','In ppm':'incoming','Out base':'base','Opening min.':'minimumSat'};
function columnGuide(key,label){
 if(channels()&&key==='uptime')return guide(label,columnHelp.connectedCycles);
 return guide(label,!channels()&&key==='capacity'?valueHelp['Public capacity']:columnHelp[key]);
}
function td(title,body,cls=''){
 const mobile=cls?'':`<span class="mobileGuide">${title}${columnGuide(mobileKeys[title],title)}</span>`;
 return `<td class="${cls}" data-label="${title}">${mobile}${body}</td>`;
}
let selectable=[];
const idOf=x=>channels()?x.id:x.peer;
const cost=x=>x.mining_sat==null?null:x.mining_sat*1000+x.paid+(x.splice_paid||0);
function channelState(c,raw=false){
 if(c.quarantined&&!raw)return '<span class="channel-warning">Blocked</span>';
 const normal=c.state==='CHANNELD_NORMAL'&&!c.closure;
 let label=c.state||'Unknown';
 if(!raw){
  if(c.closure)label=c.closure==='settled'?'Closed · on-chain':'Settlement pending';
  else if(normal)label='Normal';
  else if(['CHANNELD_AWAITING_LOCKIN','DUALOPEND_AWAITING_LOCKIN'].includes(c.state))label='Awaiting lock-in';
  else label=label.replace(/^CHANNELD_/,'').replaceAll('_',' ').toLowerCase().replace(/^./,x=>x.toUpperCase());
 }
 return `<span class="${normal?'':'channel-warning'}">${esc(label)}</span>`;
}
function balanceShare(c,side){
 return !c.closure&&c.capacity>0&&c[side]!=null?c[side]/c.capacity:null;
}
function balanceCell(c,side){
 const share=balanceShare(c,side);
 return share==null?sat(c[side]):`<span title="${num(100*share)}% of capacity">${sat(c[side])}</span>`;
}
function uptime(c){
 const a=c.availability;
 return a?.samples?100*a.enabled/a.samples:null;
}
function uptimeCell(c,direct=channels()){
 const pct=uptime(c),a=c.availability;
 if(pct==null)return '<span title="No observations yet">—</span>';
 const label=pct>99.9&&pct<100?'&gt;99.9':pct>0&&pct<0.1?'&lt;0.1':num(Math.round(pct*10)/10);
 return `<span title="${num(a.enabled)} / ${num(a.samples)} · ${esc(direct?columnHelp.connectedCycles:columnHelp.uptime)}">${label}%</span>`;
}
// Move one table between pages so all funding actions use the same review path.
const mapCandidates=new Set(),mapPicked=new Map();
let candidateOwner='',pickNoticeTimer;
function mapEligible(peer){
 return peer.peer!==data.node&&!peer.closure&&![peer.peer,peer.scid,peer.output].some(k=>data.excluded.includes(k));
}
function expandOpen(expand){
 $('mapOpenToggle').setAttribute('aria-expanded',String(expand));
 $('mapOpenBody').hidden=!expand;
}
$('mapOpenToggle').onclick=()=>expandOpen($('mapOpenBody').hidden);
$('mapOpenClear').onclick=()=>{
 mapCandidates.clear();mapPicked.clear();expanded.clear();page=0;
 $('overrideMinimum').checked=false;$('search').value='';$('toolsError').textContent='';
 $('mapPickNotice').hidden=true;table();
};
function addMapNode(id){
 const peer=data.peers.find(p=>p.peer===id);
 let message='Only peers listed in Available nodes can be added.';
 if(id===data.node)message='You cannot open a channel to your own node.';
 else if(data.excluded.includes(id))message='This peer is protected.';
 else if(peer&&mapEligible(peer)){
  const added=!mapCandidates.has(id);
  mapCandidates.add(id);mapPicked.set(id,id);
  $('search').value='';expandOpen(true);table(id);
  message=alias(peer)+(added?' added':' selected')+' · '+selected()+' selected in Open Channels';
 }
 const notice=$('mapPickNotice');
 notice.textContent=message;notice.hidden=false;
 clearTimeout(pickNoticeTimer);pickNoticeTimer=setTimeout(()=>notice.hidden=true,3000);
}
function table(reveal){
 const map=tab==='map';
 const rows=channels()?data.channels:map?data.peers.filter(p=>mapCandidates.has(p.peer)&&mapEligible(p)):data.peers;
 if(map){
  const valid=new Set(rows.map(p=>p.peer));
  for(const id of mapCandidates)if(!valid.has(id)){mapCandidates.delete(id);mapPicked.delete(id)}
  $('mapOpenCount').textContent=rows.length+' nodes · '+selected()+' selected';
  $('mapOpenClear').disabled=!rows.length;
  $('mapLegend').classList.toggle('hasBatch',mapPicked.size>0);
  networkMap.paint();
 }
 const query=$('search').value.trim().toLowerCase();
 const value=x=>sideSort(key)?balanceShare(x,key):
  key==='uptime'?uptime(x):key==='minimumSat'?data.opening_minimums?.[x.peer]?.minimum_sat:key==='realPpm'?realPpm(x.earned,x.volume):key==='cost'?cost(x):key==='alias'?alias(x):x[key];
 const list=rows.filter(x=>[x.alias,x.peer,x.scid].join(' ').toLowerCase().includes(query)).sort((a,b)=>{
  const x=value(a),y=value(b);
  return x==null||y==null?Number(x==null)-Number(y==null):(descending?-1:1)*(typeof x==='string'?x.localeCompare(y):x-y);
 });
 const per=18,pages=Math.max(1,Math.ceil(list.length/per));
 if(map&&reveal)page=Math.floor(list.findIndex(p=>p.peer===reveal)/per);
 page=Math.max(0,Math.min(pages-1,page));
 $('results').textContent=list.length+' '+(channels()?'channels':'nodes')+' · '+selected()+' selected';
 $('page').textContent=(page+1)+' / '+pages;
 $('prev').disabled=page===0;$('next').disabled=page===pages-1;
 $('sort').value=key;$('order').textContent=descending?'↓':'↑';
 $('legend').textContent=(channels()?'Green = local · Blue = remote':'Est. uptime = enabled inbound observations / known samples over 30 UTC days · Public policies can be stale')+
  (xbt()?' · Amounts in XBT':' · Base in msat · Other amounts in sat');
 const columns=channels()?['alias','state online','uptime','capacity','owned remote','spend receive','base ppm','realPpm','settled attempts','volume','earned cost']:['alias','online','uptime','count','capacity','central','outgoing','incoming','base','minimumSat'];
 const max=Math.max(1,...rows.map(x=>x.capacity||0));
 const out=list.slice(page*per,(page+1)*per).map(c=>{
  const id=idOf(c),open=expanded.has(id),protectedPeer=c.closure||[c.peer,id,c.scid,c.output].some(k=>data.excluded.includes(k));
  const status=`<span class="status ${c.online?'':'off'}">${dot(c.online?'green':'amber',c.online?'Connected':'Disconnected')}</span>`;
  const name=td('Name',`<button class="alias" data-do="expand" aria-expanded="${open}" title="${esc(c.peer)}">${open?'▾':'▸'} ${esc(alias(c))}</button>${c.splice_hold?'<small style="display:block;white-space:normal">Splice paused · '+esc(holdText(c.splice_hold))+'</small>':''}`,'peer');
  const controls=td('Manage',`<div class="manage">
  ${c.can_reconnect?'<button data-do="reconnect" title="Reconnect only. Channel protections remain active.">Reconnect</button>':!c.online?'<button data-do="connect" title="Connect">Connect</button>':''}
  <button data-do="open" ${protectedPeer?'disabled':''}>Open</button>
  ${channels()?`<button data-do="splice" title="${esc(c.splice_block||'Add or withdraw channel funds')}">Splice</button>
  <button data-do="close" title="${esc(c.close_block||'Request a cooperative close')}">Close</button>`:''}
  <input type="checkbox" ${protectedPeer?'disabled':''} aria-label="Select ${esc(alias(c))}" ${picked.has(id)?'checked':''}></div>`,'manageCell');
  const split=(a,b)=>`<b>${a}</b><small>${b}</small>`;
  const limit=data.opening_minimums?.[c.peer];
  const minimum=limit?split(principal(limit.minimum_sat),(limit.usable?'Usable · ':'')+'Until '+esc(new Date(limit.expires*1000).toLocaleString(undefined,{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'}))):'—';
  const row=channels()?
    td('State / link',channelState(c)+status)+td('Uptime %',uptimeCell(c))+td('Capacity',sat(c.capacity)+(c.capacity&&c.owned!=null?bars(c.owned*100/c.capacity):''))+
    td('Our side / theirs',c.closure?'—':split(balanceCell(c,'owned'),balanceCell(c,'remote')))+td('Spend / receive',c.closure?'—':split(sat(c.spend),sat(c.receive)))+
    td('Base / ppm',split(baseFee(c.base),num(c.ppm)))+td('Real ppm',num(realPpm(c.earned,c.volume)))+
    td('Settled / attempts',num(c.settled)+' / '+num(c.attempts))+
    td('Forwarded',sat(c.volume))+td('Earned / spent',split(sat(c.earned),sat(cost(c)))):
    td('Link',status)+td('Est. uptime %',uptimeCell(c))+td('Channels',num(c.count))+td('Capacity',`<span title="${amount(c.capacity)}">${compact(c.capacity)}</span><div class="gauge"><i style="width:${Math.sqrt(c.capacity/max)*100}%"></i></div>`)+
    td('Centrality %',num(c.central)+'%')+td('Out ppm',num(c.outgoing))+td('In ppm',num(c.incoming))+td('Out base',baseFee(c.base))+td('Opening min.',minimum);
  const attrs=`data-row="${esc(id)}" ${protectedPeer?'data-protected':''}`;
  return `<tr ${attrs}>${name+row+controls}</tr>${open?`<tr class="more" ${attrs}><td colspan="${columns.length+1}">${detail(c)}</td></tr>`:''}`;
 }).join('');
 $('grid').innerHTML=`<table class="${channels()?'local':'public'}"><thead><tr>${columns.map(x=>'<th>'+head(x)+columnGuide(x,x.split(' ').map(k=>(channels()?ours:others)[k]).join(' / '))+'</th>').join('')}<th>Manage${explain('Manage',columnHelp)} <input type="checkbox" class="all" aria-label="Select all matching rows" title="All matching rows across pages"></th></tr></thead><tbody>${out}</tbody></table>`+(out?'':'<p class="empty">No matches</p>');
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
 const peer=`<div><small>Public key${explain('Public key')}</small><code>${esc(c.peer)}</code></div>`;
 const field=(k,v)=>`<div><small>${k}${explain(k)}</small><span>${esc(v??'Unknown')}</span></div>`;
 return `<div class="detail">${peer}${channels()?field('Channel ID',c.id)+field('Funding outpoint',c.output)+field('Short channel ID',c.scid)+
  `<div><small>State${explain('State')}</small>${channelState(c,true)}</div>`+field('Funding',c.origin)+field('Visibility',c.private?'Private':'Public')+
  field('In-flight HTLCs',c.htlcs)+field('Maximum outgoing HTLC',amount(c.maxhtlc))+field('Local reserve',amount(c.reserve))+
  field('Mining share',c.mining_sat==null?'Unknown':principal(c.mining_sat))+field('Rebalance fees',amount(c.paid))+field('Recorded splice fees',amount(c.splice_paid||0))+field('Splice',data.independentBatch?(c.batch_in_block||(c.lease?'Active lease':'Batch splice-in only')):c.splice_block||(!data.sync?'Waiting for synchronization':'Available'))+field('Latest failure',c.last_failure||'None'):
  field('Advertised addresses',c.addresses.join(' · ')||'None advertised')+field('Public capacity',amount(c.capacity))+field('Estimated uptime',columnHelp.uptime)} </div>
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
 for(const b of $('grid').querySelectorAll('[data-do]:not([data-do=expand]),input'))b.disabled=!!block()||(b.dataset.do!=='reconnect'&&b.closest('tr').hasAttribute('data-protected'))||(['open','shift','splice','close'].includes(b.dataset.do))&&!data.sync;
 const chosen=data?.channels.filter(c=>picked.has(c.id))||[];
 const create=$('createInvoice');
 if(create)create.disabled=!!block()||!data.sync||!data.invoices;
 if(channels())for(const b of $('grid').querySelectorAll('[data-do=fees],[data-do=shift],[data-do=open],[data-do=splice],[data-do=close]')){
  const c=data.channels.find(c=>c.id===b.closest('tr').dataset.row);
  if(!c|| (b.dataset.do==='close'?c.close_block!==null:b.dataset.do==='splice'?c.splice_block!==null:b.dataset.do==='fees'?!c.fee_eligible:b.dataset.do==='shift'?!c.usable:['CHANNELD_AWAITING_LOCKIN','DUALOPEND_AWAITING_LOCKIN'].includes(c.state)))b.disabled=true;
 }
 $('minimumOption').hidden=!Object.keys(data?.opening_minimums||{}).length;
 if($('minimumOption').hidden)$('overrideMinimum').checked=false;
 $('batch').textContent=selected()?'Review batch ('+selected()+')':'Review batch';
 $('partialOption').querySelector('.partialText').textContent=data?.caps?.lnd?'Skip unreachable peers':channels()?'Allow partial openings':'Allow partial batch';
 $('partialOption').hidden=$('connectionLimits').hidden=selected()<2;
 $('batch').disabled=!!block()||!selected()||!data.sync;
 $('selectionHint').textContent=!data?'':block()?'See the status above before making changes.':!data.sync?'Funding and rebalancing require chain sync.':
  !selected()?(channels()?'Select channels to edit fees, rebalance or review a batch.':'Select nodes to review a batch.'):
  channels()?[!chosen.some(c=>c.fee_eligible)?'Select a fee-eligible channel to edit fees.':'',chosen.filter(c=>c.route_eligible).length<2?'Rebalancing needs two eligible channels.':''].filter(Boolean).join(' '):'';
 for(const el of document.querySelectorAll('.all'))el.disabled=!!block()||!selectable.length;
 $('subset').disabled=!!block()||!data.sync||chosen.filter(c=>c.route_eligible).length<2;
 $('restart').disabled=!data?.can_restart||!!settingsBlocked()||(data.safe&&(!data.sync||data.caps?.lnd));
 $('policy').disabled=!!block()||!chosen.some(c=>c.fee_eligible);$('balance').disabled=!!block()||!data.sync;
}
function guide(label,hint){
 return `<span class="guideHint" role="button" tabindex="0" aria-label="Help for ${esc(label)}" data-guide="${esc(hint)}"></span>`;
}
const bubble=$('guideBubble');
let guideTarget=null;
function hideGuide(){
 guideTarget?.removeAttribute('aria-describedby');
 guideTarget=null;
 bubble.hidden=true;
}
function showGuide(target){
 if(!target||!document.documentElement.classList.contains('guiding'))return;
 hideGuide();
 guideTarget=target;
 const host=target.closest('dialog')||document.body;
 if(bubble.parentElement!==host)host.append(bubble);
 bubble.textContent=data?.caps?.lnd?target.dataset.guide.replaceAll('CLN','Lightning Fork'):target.dataset.guide;
 bubble.hidden=false;
 target.setAttribute('aria-describedby',bubble.id);
 positionGuide();
}
function positionGuide(){
 if(!guideTarget)return;
 const rect=guideTarget.getBoundingClientRect(),width=bubble.offsetWidth,height=bubble.offsetHeight;
 if(rect.bottom<0||rect.top>innerHeight||rect.right<0||rect.left>innerWidth)return hideGuide();
 const left=Math.min(rect.left+(rect.width-width)/2,document.documentElement.clientWidth-width-10);
 const top=rect.top>=height+18?rect.top-height-8:Math.min(rect.bottom+8,innerHeight-height-10);
 bubble.style.left=Math.max(10,left)+'px';
 bubble.style.top=Math.max(10,top)+'px';
}
function setGuide(on){
 hideGuide();
 document.documentElement.classList.toggle('guiding',on);
 $('guide').setAttribute('aria-checked',String(on));
}
try{setGuide(localStorage.getItem('zeus.guide')==='on')}catch{setGuide(false)}
$('guide').onclick=()=>{
 const on=$('guide').getAttribute('aria-checked')!=='true';
 setGuide(on);
 try{localStorage.setItem('zeus.guide',on?'on':'off')}catch{}
};
for(const event of ['pointerover','focusin'])document.addEventListener(event,e=>{
 if(e.target.matches('.guideHint'))showGuide(e.target);
});
for(const event of ['pointerout','focusout'])document.addEventListener(event,e=>{
 if(e.target===guideTarget&&e.pointerType!=='touch')hideGuide();
});
document.addEventListener('click',e=>{
 if(!e.target.matches('.guideHint')){hideGuide();return}
 e.preventDefault();
 e.stopPropagation();
 showGuide(e.target);
},true);
document.addEventListener('keydown',e=>{
 if(e.key==='Escape'&&guideTarget){e.preventDefault();e.stopPropagation();hideGuide();return}
 if(e.target.matches('.guideHint')&&['Enter',' '].includes(e.key)){
  e.preventDefault();
  e.stopPropagation();
  showGuide(e.target);
 }
},true);
window.addEventListener('scroll',positionGuide,true);
window.addEventListener('resize',hideGuide);
document.addEventListener('close',hideGuide,true);
new MutationObserver(()=>{
 if(guideTarget&&!guideTarget.isConnected)hideGuide();
}).observe(document.body,{subtree:true,childList:true});

const marketHeadings={flow:'Real Experience',pricing:'Advertised market conditions',effective:'Derived from advertised market conditions',history:'My Node history'};
const marketHints={
 name:'Channel alias and short ID. A splice can leave a separate record under the old ID.',
 earned:'Routing fees earned from settled forwards through the outgoing channel.',
 forwarded:'Outgoing volume of settled forwards during the selected period.',
 real:'Routing revenue divided by forwarded volume × 1,000,000. Includes base fees.',
 forwards:'Number of settled forwards in the selected period.',
 moved:'Liquidity delivered by settled circular payments, credited to the receiving channel.',
 fees:'Routing fees paid on settled rebalance parts, including base fees. Excludes mining costs.',
 success:'Settled parts divided by settled plus confirmed failed attempts. Retries count separately.',
 samples:'Number of settled rebalance parts used to measure cost.',
 failed:'Confirmed failed attempts. Unresolved payments are excluded.',
 cost:'Total routing fees paid divided by replenished volume × 1,000,000 for the selected sources.',
 median:'Middle rate across settled rebalance parts. Each part counts equally.',
 p90:'90th percentile of settled part rates using nearest rank. At least 90% cost this rate or less.',
 net:'Real ppm minus rebalance ppm. The volumes differ, so this spread alone cannot measure profit.',
 inbound:'Median advertised ppm into our peers from other nodes. Only active public directions count.',
 outbound:'Median advertised ppm our peers charge to forward to other nodes. Excludes channels to us.',
 lower:'25th percentile of advertised rates into our peers, excluding our policies.',
 upper:'75th percentile of advertised rates into our peers, excluding our policies.',
 weighted:'Median incoming ppm weighted by announced capacity. Actual available liquidity is unknown.',
 own:'Our advertised rate toward the peer. The summary shows the median across channels.',
 rank:'Share of competing rates below ours, counting half of ties. The summary uses the median channel percentile.',
 offers:'Active public policies into our peers, excluding our own. Each peer is included once in the total.',
 base:'Our fixed forwarding fee in millisatoshis. The summary uses the median across channels.',
 count:'Hourly pricing snapshots recorded by this node in the selected period. Retained for 180 days.',
 first:'Earliest observation shown for this period and channel selection.',
 last:'Most recent observation shown for this period and channel selection.',
 change:'Last shown incoming median minus the first for this metric. Requires values at both endpoints.',
 at:'Local time of the snapshot. Longer periods show the last observation of each UTC day.'
};
const standardSizes=[10000,100000,1000000];
const sizeLabel=sat=>({10000:'10k',100000:'100k',1000000:'1M'}[sat]||num(sat))+' sat';
const rateLabels={effective:'Market In',outRate:'Market Out',ourRate:'Our fee',rateRank:'Our percentile',count:'In policies'};
const rateHints={
 effective:'Median fee into peers from other nodes, including base, in ppm.',
 outRate:'Median fee from peers to other nodes, including base, in ppm.',
 ourRate:'Our advertised fee including base, in ppm. Summary uses the median across eligible channels.',
 rateRank:'Our effective fee compared with incoming offers at this amount. Ties count half. Summary uses the median channel percentile.',
 count:'Incoming policies that allow this amount. Liquidity is unverified.'
};
function rateFields(sat){
 return Object.fromEntries(Object.entries(rateLabels).map(([k,label])=>[k+sat,label]));
}
function feeHint(key){
 return marketHints[key]||rateHints[key.match(/^(cap|prob)(25|50|75)/)?.[0]]||rateHints[key.replace(/\d+$/,'')];
}
for(const k of ['inbound','outbound','lower','upper','weighted','rank']){
 marketHints['fixed'+k]='Fixed base fees only, in msat. '+marketHints[k].replace('ppm','base fee');
}

$('marketDays').parentElement.insertAdjacentHTML('beforeend',guide('Period','Filters settled activity and saved snapshots. Live prices always use the current public graph.'));
$('marketSource').parentElement.insertAdjacentHTML('beforeend',guide('Rebalances','Filters rebalance attempts and costs only. Choose All sources to combine manual, Simple and Advanced payments.'));
document.querySelector('[data-mode="automatic"]').insertAdjacentHTML('afterend',guide('Operating mode','Off stops future checks. Simulation forecasts without spending. Automatic can pay for one qualifying proposal per interval with the browser closed. Off cannot cancel a submitted payment.'));
// Explanations use stable field IDs or locally defined labels. Never interpret node text as markup.
const sectionHelp={
 'Dashboard plugins':'Optional read-only panels. Check compatibility before enabling a signed plugin. Executable plugins are disabled.',
 'API keys':'Start with a read-only key. Keep it private. Revoke a lost key and update your MCP client.',
 'Recovery':'Verify your archive, key and node identity offline. Do not start a second copy of this node.',
 'Software updates':'Review compatibility and active schedules before installation. Resume paused schedules manually after verification.',
 'Recent BOLT11 invoices':'Each invoice can be paid once. Open an unpaid invoice to copy its code or scan the QR.',
 'Reusable BOLT12 offers':'Share one offer with compatible wallets. Each payment gets its own invoice. Disabling an offer stops new requests.',
 'Saved policy':'These settings control scheduled and forced reviews. Preview edits separately before saving.',
 'Network-wide benchmark':'Compare advertised fees across the visible public graph. Simple Fees uses offers into each peer instead.',
 'Data exclusions':'Hide matched peer activity from Data totals, rows and charts. Saved per node across devices. Records and automation stay unchanged.',
 'History':'The chart uses the full selected period across all pages. Change the interval to group observations.',
 'Preview fees':'Calculate proposals using your edits without saving or publishing fees.',
 'Discard edits':'Restore saved settings. Peer and channel exclusions save immediately and stay in effect.',
 'Save changes':'Save the previewed policy for future reviews. Active automation can publish changes using it.',
 'Force fees now':'Queue the reviewed changes on the server. After acceptance you can close the browser. Saving new settings or exclusions cancels remaining changes.',
 'System':'Check for signed updates, verify a configured backup and find recovery instructions. Updates affect this Linux account only. Checking never installs a release.',
 'Network Map':'Explore channels known to this node. Size reflects capacity. Red marks your node and direct channel peers. Select any node to highlight its neighbours.\n\nLive shows the last saved observation. Historic preserves channel mappings for 180 days. Disconnection is measured only for your own channel peers.',
 'Channel fee results':'Status of the policy update for each selected channel. Check skipped or unsuccessful entries before retrying.',
 'Failed routes':'Attempts that did not settle. A failed hop can belong to an intermediate node, even when both endpoint channels are online.',
 'Settled routes':'Completed payment parts. The fee is the amount paid across the route to deliver that part.',
 'Pair results':'Compare the amount moved with the plan for each sending and receiving channel pair. Several attempts can contribute to one result.',
 'Skipped channels':'Channels omitted from this run and the recorded reason. Eligibility can change with connectivity and balances.',
 'Other details':'Additional execution notes, including limits and reasons a run stopped.',
 'Open channel':'Check the peer identity, principal and mining fee. Funds move from the wallet into a new channel once funding succeeds.',
 'Review channel close':'Check the channel and expected proceeds. A cooperative close requires the peer to participate. Settlement and confirmation can take time.',
 'Review fee changes':'Check which channels will advertise the new fixed and proportional fees. Changes can affect future traffic.',
 'Review proposed payment':'Recheck the proposed liquidity move and route before submitting a real circular payment.',
 'Review rebalance':'Check the sending and returning channels, amount and fee ceilings before authorizing a circular payment.',
 'Review batch rebalance':'Check the proposed pairs and total fee allowance. A partial result can move less than planned and still incur fees.',
 'Review splice':'Verify the direction and capacity change before authorizing an on-chain transaction. Multiple transactions can each incur fees.',
 'Lightning invoice':'Only share the invoice with the intended payer. Check for a paid status before treating the funds as received.',
 'Turn Safe Mode off?':'Unlocks additional operations and settings. Review each proposed action carefully, especially changes that affect startup or spending.',
 'Reviewed destinations':'Verify the identities and amounts. Any partial opening must stay within the reviewed set.',
 'Fee update recipients':'These are the channels selected to advertise the new forwarding policy.',
 'Channel and wallet details':'Verify the channel identifiers and wallet destination before confirming the close.',
 'Channel capacity':'Compare the proposed capacity with the existing funding for each selected channel.',
 Treasury:'Your wallet holds on-chain funds. Channels split liquidity between your node and its peers.\n\nOwned equity combines wallet funds with your side of channels. A pending funding change can delay the total.',
 'Our channels':'Each row represents one channel. Expand a name for funding details, reserves and individual actions.\n\nUse the checkboxes to review operations on several channels. The selection can span pages.',
 'Problems':'Check pending payments, offline peers and channel state changes here. A blocked peer stays out of Zeus operations while the node tracks its payment. Expiry is a block height, not a guaranteed release time.',
 'Available nodes':'These peers appear in the public graph and have no channel with this node. A connection alone does not create a channel.\n\nCompare advertised policies and capacity before reviewing a funding transaction.',
 'Node Settings':'Compare running values with defaults and saved configuration. Live changes can take effect immediately. Startup changes require a CLN restart.',
 Statistics:'Compare settled activity on this node with the public fee policies it observes. Expand a card for channel details.\n\nA dash means there is insufficient data to calculate a value.',
 'Data':'Review up to 180 days of local activity. Each settled forward is a separate part. The map reveals adjacent channels only. Rebalance routes come from the Zeus journal. Earlier records depend on retained data.',
 'Peer exclusions':'Check only the actions you want CLBOSS to skip. Each choice covers every channel with that peer, including future channels. Clearing a box leaves any separate exclusions set directly in CLBOSS in place.',
 'Full Auto':'Start or stop CLBOSS on compatible Core Lightning nodes. Exclusions apply to every channel of a peer.',
 'Auto Fees':'Manage published forwarding fees. Preview requires no fee changes. Enabling permits scheduled changes on all eligible channels except exclusions.',
 'Advanced Fees':'Set independent base and ppm bounds, preview market targets and inspect each channel’s pricing curve. Enabling this schedule turns off Simple Fees.',
 'Simple Fees':'Enabling Simple Fees turns off Advanced Fees. Choose any percentile between 0 and 100. Zeus weights each offer by the square root of capacity times estimated availability, then fits the two fees using relative error. Saved limits override movement limits.',
 'Network-wide pricing':'Active public policies for all destinations visible to this node. Effective nodes measures how evenly the weight is distributed across sources. The network benchmark is independent of your channel peers.',
 'Market overview':'This preview shows proposed changes before review timers apply. Previewing leaves published fees unchanged.',
 'Market liquidity and competition':'Incoming public policies eligible at the selected size. Capital weights by advertised channel size. Probability weights by the chance of enough directional balance, assuming a uniform balance. Neither measures actual liquidity.',
 'Auto Rebalance':'Zeus can move liquidity between your channels while the browser is closed. Simple follows balance thresholds. Advanced evaluates forecast income and costs.\n\nThe settings for manual rebalancing are separate.',
 'Real Experience':'Actual forwards and rebalance attempts recorded on this node. The selected period limits both, while the source filter only affects rebalances.',
 'Derived from advertised market conditions':'These estimates combine base and variable fees, channel capacities and advertised limits at each payment size.',
 'Advertised market conditions':'These live prices come from public channel announcements seen by your node. They describe individual directions, without revealing balances or guaranteed routes.',
 'My Node history':'This node saves hourly observations of advertised prices for up to 180 days. Coverage starts when collection begins.',
 'Statistics filters':'Choose the reporting period and which rebalance sources to include. Live policy cards always use the current graph.',
 Forwarding:'When this node relays a payment, it earns the difference between the incoming and outgoing amounts. Only settled forwards contribute to these totals.\n\nExpand to compare actual revenue and volume by outgoing channel.',
 Rebalancing:'Circular payments leave through one channel and return through another. The returning channel gains local liquidity.\n\nZeus assigns the delivered amount and route fee to that receiving channel. A payment can have several parts or retries.',
 'Liquidity costs':'Compare the rate earned on forwards with the rate paid to replenish channels. Total fees divided by delivered volume gives larger payments more weight.\n\nThe median and P90 give each settled part equal weight. The rate spread alone cannot establish profit.',
 'Peer pricing — Base fees (msat)':'Fixed fee per forward. In covers other nodes forwarding into our peers. Out covers our peers forwarding elsewhere. 1,000 msat equals 1 sat.',
 'Peer pricing — Variable fees (ppm)':'In describes what other nodes charge to forward into your peers. Out describes what those peers charge to forward elsewhere.\n\nThe comparison excludes your own directions. Use your percentile to see where your advertised fee sits among competitors.',
 'Effective market fees (ppm)':'Each row converts the fixed base fee and proportional rate into a single rate for that payment size. Base fees matter more for small payments.\n\nOnly policies allowing that amount count. A full route can include several such fees.',
 'Fee history':'Compare saved pricing snapshots for all peers or one channel. The change measures the difference between the first and last incoming medians shown.\n\nChanges in the set of available policies can also move the median.',
 'Aggregate Statistics':'Forwarding activity across all channels in retained CLN history. Searching or selecting rows leaves these totals unchanged.',
 'Aggregate statistics':'Simple rebalance payments in the selected window. A run can contain multiple payment attempts. Unresolved payments remain separate until CLN confirms the outcome.',
 'Channel balance':'Current local balance as a share of each channel’s capacity, compared with the saved thresholds. Each channel counts once, including offline channels.\n\nChanging the statistics period leaves this live view unchanged.',
 'Simple rebalance':'Schedules real circular payments when balances fall outside your thresholds. Other eligible channels can supply or absorb funds without crossing the target.\n\nLimits apply per run. Switching off prevents new attempts but cannot cancel a submitted payment.',
 'Advanced rebalance':'Forecasts whether adding liquidity could earn more than the routing cost and income forgone on the sending channel.\n\nSimulation only forecasts. Automatic can spend routing fees when the economic and budget checks pass.',
 'Economic settings':'Set the evidence window, demand forecast and spending limits. A longer forecast may justify more liquidity, but adds uncertainty.',
 'Scenario lab':'Test the current form against fictional channels. This includes unsaved edits and never submits a payment.',
 'Observed economics':'Compares settled forwarding income with recorded circular payment costs over the same period. It excludes mining and operating costs.',
 'Channel profiles':'Compare measured traffic with predicted demand. A channel can be low on local funds yet have too little expected traffic to justify a refill.',
 'Forecast check':'Uses earlier traffic to predict later recorded demand. Compare the model error with the error from predicting no depletion.',
 'How decisions work':'Explains which demand, liquidity and cost checks lead to a proposal or a decision to hold.',
 'Automatic payments':'Recorded Advanced payment outcomes. A forecast only appears here if it led to an automatic payment attempt.',
 'Forecast history':'Earlier recommendations and estimated costs. A proposal does not establish that funds moved.',
 'Successful execution logs':'Settled Simple rebalance parts. Each row shows the route, delivered amount and actual fee. The rate includes every paid hop.',
 'Failed execution logs':'Confirmed failed attempts. A retry can follow a different path or use a smaller amount. Failed parts do not add to paid routing fees.',
 'Unresolved attempts logs':'CLN has not confirmed a final outcome. A timeout alone does not establish failure. Wait for reconciliation before retrying.',
 'Advanced routing':'Controls route choice, retry behavior and limits. Each enabled fee cap must be respected, including when the total fee limit is automatic.',
 'Route estimate':'A preview using current routes and balances. Liquidity can change between the estimate and execution.',
 'Receive XBT on-chain':'Use this address for an on-chain transfer to the CLN wallet. Check the network and address before sending.',
 'Wallet outputs':'Individual unspent on-chain outputs. Confirmation depth counts blocks. A reserved output may already be committed to another transaction.',
 'Receive Lightning':'Create an invoice for the payer. Receiving requires inbound liquidity and a working route to this node.',
 'Recent invoices':'Open an invoice to check its amount, expiry and payment status. Verify settlement here before treating a payment as received.',
 'Lightning earnings':'Routing revenue less tracked channel and rebalance costs. Funding principal remains an asset. Missing fee records can leave the result incomplete.',
 'Recent operations':'Expand a recorded operation for its status and fees. Pending operations can still change as CLN reconciles payments or funding.',
 'Connection limits':'Bounds the time spent connecting to peers before funding. Short limits can exclude slow peers.',
 'Bundled plugins':'Configure optional components shipped with CLN. Review each component’s warning before changing its startup behavior.',
 'Optional lease rates':'Terms advertised for providing leased liquidity. Leave blank to avoid advertising lease rates.',
 'Circular rebalance':'Send through one channel and receive through another on this node. The route fee is the cost of moving liquidity.',
 'Rebalance all':'Review a one-time plan for eligible channels using manual settings. A review does not start a recurring schedule.',
 'Rebalance selected':'Restrict the manual plan to selected channels. Include channels with liquidity to send and space to receive.',
 'Edit fees':'Change what you charge when forwarding through these channels. Existing forwards keep their historical fees.',
 'Review batch':'Choose the operation and check the amount per channel. Multiple transactions can each incur mining fees.',
 Splice:'Change the capacity of an existing channel using an on-chain transaction. Review the direction, amount and mining cost.',
 'Safe Mode':'Restricts higher-risk operations and advanced settings. Turning it off leaves native CLN checks in place.'
};
const fieldHelp={
 afCompensate:'Fit both fees inside the bounds so one can offset a limit on the other. When off, each fee is clamped separately after the fit.',
 afSpeed:'Use the larger of the percentage or minimum movement per window. Hard bounds and P0 take priority. Turning this off allows the full change.',
 afInterval:'Whole hours between channel reviews. Set hours to zero for intervals under an hour.',
 afIntervalMinutes:'Add 0 to 59 whole minutes. The combined interval must be at least one minute.',
 afWindow:'Hours that one movement allowance lasts, starting with the first fee change on the channel.',
 afPercent:'Percentage of the starting base and ppm available to move in either direction during the window.',
 afBaseStep:'Minimum allowance for changes in the base fee, in millisatoshis.',
 afPpmStep:'Minimum allowance for changes in the variable rate, in ppm.',
 afPpmAdjustment:'Enter a negative percentage for a discount or a positive one for a premium. Zeus adjusts the final ppm, rounds up and respects the rate and speed limits.',
 afBaseAdjustment:'Enter a negative percentage for a discount or a positive one for a premium. Zeus adjusts the final base fee, rounds up to whole msat and respects the base and speed limits.',
 afFloor:'Lowest allowed variable rate in ppm.',
 afCeiling:'Highest allowed variable rate in ppm. The base fee adds to the total price.',
 afLow:'Minimum fixed fee per part in millisatoshis.',
 afHigh:'Maximum fixed fee per part in millisatoshis.',
 afTarget:'Market percentile at the midpoint between the Advanced Fees thresholds. With Progressive Fees off it applies at all balances.',
 afDeviation:'Maximum shift in percentile points above or below the center, clamped to P0–P100.',
 afSteepness:'Any positive exponent. Below 1 changes faster near the midpoint. Above 1 changes faster near the thresholds.',
 afProgressive:'Raise the percentile as local balance declines and lower it as balance rises. These thresholds are independent of Auto Rebalance.',
 afLowerBand:'At or below this outbound percentage, the target reaches the central percentile plus the maximum deviation, capped at P100. Default 25%.',
 afUpperBand:'At or above this outbound percentage, the target reaches the central percentile minus the maximum deviation, floored at P0. Default 75%.',
 afInterpolation:'Market fit recalculates at each balance. Standard interpolation orders individual fits. Joint fit searches for ordered fees across the entire band.',
 afJointPoints:'Choose 1–15 points. One holds a constant policy. More points allow finer changes across the band. The default is 8.',
 afModel:'Choose three or nine reference payment sizes relative to each channel’s capacity.',

 feeInterval:'Hours between automatic reviews of each channel. A review can leave fees unchanged.',
 feeCompensate:'Off applies base and ppm limits independently after fitting. On lets Zeus adjust one fee when a limit restricts the other.',
 feeSpeed:'On limits how far each fee can move per window. Off allows the full calculated change within your limits.',
 feeWindow:'Hours from the first adjustment during which reviews share one movement allowance per channel.',
 feePercent:'Maximum movement as a percentage of the starting fee. A larger minimum allowance takes precedence.',
 feeBaseStep:'Minimum room to adjust the base fee per window. A smaller change is still allowed. 1,000 msat equals 1 sat.',
 feePpmStep:'Minimum room to adjust the variable rate per window. Zeus can move less or leave the rate unchanged.',
 feeTarget:'Choose a position among competing fees into each peer. 50 targets the weighted median. Your own channels are excluded.',
 feeFloor:'Lowest allowed variable rate in parts per million. The fixed fee is separate.',
 feeLimit:'Highest variable rate per million sat forwarded. Small payments can have higher effective ppm once the base fee is included.',
 baseMin:'Lowest fixed fee per forwarded part in millisatoshis. This floor also applies at percentile zero.',
 baseMax:'Highest fixed fee per forwarded part in millisatoshis. The variable fee is added separately.',
 networkSize:'Choose the payment amount used for both live and historical effective rates. Earlier samples may lack custom sizes.',
 recordDays:'Select the period for totals, rows and the chart, up to 180 days of available records.',
 failureKind:'Separate failed forwards from failed attempts to rebalance your own channels.',
 recordSeries:'Choose which locally saved observations to inspect.',
 recordScope:'Show pricing history for one channel or across peers.',
 historyDays:'Number of days included in the chart and table, up to 180 days.',
 historyMetric:'Choose the value plotted for each interval.',
 historySize:'Calculate effective rates for this payment size using saved observations.',
 historyHours:'Hours follow the local clock. Days start at midnight and weeks start on Monday.',
 onlyExcluded:'Show only peers currently selected in the exclusion list.',
 'bundle-experimental-dual-fund':'Advertise support for channels where both parties can contribute funds.',
 'bundle-funder-policy':'Choose how the wallet contribution is calculated for qualifying requests.',
 'bundle-funder-policy-mod':'Contribution under the selected policy. Check the unit when changing policies.',
 'bundle-funder-min-their-funding':'Reject requests below this peer contribution.',
 'bundle-funder-max-their-funding':'Reject requests above this peer contribution.',
 'bundle-funder-per-channel-min':'Minimum wallet contribution to a qualifying channel.',
 'bundle-funder-per-channel-max':'Maximum wallet contribution to any one channel.',
 'bundle-funder-reserve-tank':'Keep this amount out of the automatic funding pool.',
 'bundle-funder-fund-probability':'Percentage of qualifying requests considered for funding.',
 'bundle-funder-fuzz-percent':'Randomly vary the calculated contribution within this percentage.',
 'bundle-funder-lease-requests-only':'Restrict contributions to requests for leased liquidity.',
 invoiceSat:'Amount requested from the payer. The invoice expires in one hour.',
 invoiceNote:'Visible to the payer. Avoid including private information.',
 src:'Local liquidity decreases on this channel by the payment plus routing fees.',
 dst:'Local liquidity increases on this channel by the delivered amount.',
 move:'Principal to deliver back to your node, excluding route fees.',
 low:'Below this local share, a channel needs more local liquidity.',
 high:'Above this local share, a channel can supply excess liquidity.',
 target:'Desired local percentage after a move. Available routes may only get partway there.',
 autoTarget:'Uses the local share of eligible capacity within the band and keeps 5% of transferable liquidity in reserve.',
 max:'Maximum routing fees for this operation across all parts and retries.',
 auto:'Calculate the fee allowance from the route estimate and margin. Other enabled caps still apply.',
 margin:'Extra percentage allowed above estimated routing fees.',
 priority:'Favor recent successes and shorter paths, or prioritize the cheapest route within your limits.',
 capChannel:'Share one fee allowance across all payments leaving each outgoing channel in this run.',
 channelLimit:'Maximum fees paid from each sending channel across pairs and rounds.',
 capRate:'Apply a separate fee rate ceiling to each payment part.',
 maxPpm:'Total route fee divided by the delivered part amount × 1,000,000, including base fees.',
 verifySeconds:'How long to wait for CLN to confirm a payment. An unresolved payment pauses the batch.',
 excludeFailed:'Try alternatives before reusing a direction that failed. Disabled directions remain excluded.',
 retryPct:'Reduce the amount tried at the failed hop to this percentage. Stop below the minimum part.',
 autoTime:'Allow three seconds per pair per round, bounded to 600–900 seconds.',
 seconds:'Time allowed for execution. Payments already submitted still need a confirmed outcome.',
 rounds:'Maximum passes over each channel pair per run. A new run starts its own count.',
 minimum:'Smallest payment part to attempt. A higher minimum can leave small gaps unfilled.',
 memory:'Minutes of prior route outcomes to consider. Zero uses only evidence from the current run.',
 base:'Fixed amount charged once per forwarded part, regardless of size.',
 ppm:'Variable forwarding fee in parts per million of the outgoing amount, added to the base fee.',
 interval:'Minutes between scheduled starts or after completion, depending on the schedule.',
 sequential:'Start the countdown when the previous run finishes.',
 fixed:'Keep fixed start times. Skip missed slots while another run is active.',
 statsPeriod:'Filter Simple payment statistics by a rolling window or a local calendar day within the retained week.',
 size:'Funding or splice amount for each selected channel. Check the combined amount before approving.',
 overrideMinimum:'Include peers below their last reported minimum in the next opening review only. The peer may still refuse. The amount stays unchanged.',
 partial:'Allow eligible peers to proceed if others cannot participate in the opening.',
 connectSeconds:'Maximum time to connect to one peer within the overall window.',
 windowSeconds:'Shared connection deadline for all peers in this batch.',
 spliceDirection:'In moves wallet funds into the channel. Out returns channel funds to the wallet.',
 spliceAmount:'Change in channel capacity. Leave room for the on-chain fee.',
 batchKind:'Opening creates additional channels. Splicing changes the capacity of existing channels.',
 partialSplice:'Allow a subset of eligible channels to proceed.',
 mitigation:'Keep proven and untested peers in separate transactions. Skip previous batch input refusals and prevent individual fallback.',
 batchMinimum:'Every transaction must retain at least this many channels, including after a refusal.',
 batchPolicy:'Discovery admits untested peers separately. Maximum compatibility requires a verified multi-channel success.',
 adaptive:'Retry eligible peers once after a verified, attributed abort. Refusing peers are skipped. Further transactions may cost additional fees.',
 fallback:'Allow separate splice transactions if grouping fails. Each can incur a mining fee.',
 extraFees:'Approves the additional mining costs described in this review.',
 closeConfirm:'Confirm the channel identity before approving closure. Closing moves settlement on-chain.',
 settingValue:'Proposed configuration value. Review the effect and application time before saving.',
 bundleEnabled:'Choose whether CLN loads this component on its next start.',
 confirmRestart:'Restarting the node temporarily interrupts Lightning service.',
 confirmRisk:'Acknowledge the risk described in this review before applying the change.'
};
const valueHelp={
 'Mining fee':'Cost of including the transaction on-chain, separate from Lightning routing fees.',
 'Total transaction fee':'Full on-chain transaction cost, which may be shared between participants.',
 'Total principal':'Combined funding amount before mining fees.',
 'Maximum principal':'Most that can be committed if every reviewed peer accepts.',
 'Estimated fee · full selection':'Expected mining cost if all selected peers participate.',
 'Selected channels':'Channels selected for this operation before eligibility checks.',
 'Direction':fieldHelp.spliceDirection,'Per channel':fieldHelp.size,
 'Maximum funded transactions':'Upper bound on the number of transactions allowed for this batch.',
 'Total capacity change':'Combined change in selected channel capacities.',
 'Eligible / selected':'How many selected channels meet the current operation requirements.',
 'Initial groups':'Proposed groups of channels sharing transactions before any retries.',
 'Unmatched surplus / deficit':'Liquidity the plan could not pair with a suitable channel.',
 'Normal / funded':'Channels ready for normal use compared with the total successfully funded.',
 'Installed':'Whether this component is available in the current CLN installation.',
 'Owned equity':'Local channel balances plus wallet outputs, including pending funds. Hidden while ownership is uncertain.',
 'Local channel balance':'Your share of channel funds, including amounts held in reserve.',
 'Wallet incl. pending':'Confirmed and unconfirmed wallet outputs combined.',
 'Confirmed wallet':'Total confirmed on-chain outputs, including reserved funds. Channel readiness is tracked separately.',
 Unreserved:'Confirmed wallet funds that CLN has not reserved. Mining fees can reduce what you can use.',
 Unconfirmed:'Wallet outputs still awaiting on-chain confirmation.',
 'Total Capacity':'Combined channel value on both sides. The remote portion belongs to peers.',
 Outbound:'Your local balances. Spendable counts only funds currently available to send through usable channels.',
 Inbound:'Balances held by peers. Receivable counts usable inbound room after channel constraints.',
 'Routing revenue':marketHints.earned,'Forwarded volume':marketHints.forwarded,'Real ppm':marketHints.real,
 'Real fee':'Settled forwarding income divided by forwarded volume, expressed as a percentage.',
 Settled:'Completed forwarding attempts in retained CLN history.',Attempts:'All retained forwarding attempts, including failures.',
 'Success rate':'Share of retained forwarding attempts that settled.',
 'Channel opening fees':'Recorded mining fees attributed to opening channels.',
 'Splice fees':'Recorded mining costs of resizing channels.',
 'Channel closing fees':'Recorded mining fees associated with channel closures.',
 'Rebalancing fees':'Routing fees paid to move liquidity between your channels.',
 'Total costs':'Sum of recorded opening, splice, closing and rebalance costs.',
 'Net earnings':'Forwarding revenue minus tracked costs. This excludes other operating expenses.',
 'Return on funded capital':'Net earnings divided by cumulative local opening contributions, including channels later closed.',
 'Funded at opening':'Local contributions at original openings. Reusing the same sats in a later opening counts again.',
 'Deployed principal':'Local contributions adjusted for splice deposits, withdrawals and closures. Excludes wallet funds and routing gains.',
 'Average deployed':'Time-weighted local principal from the first recorded local deployment to now, including idle periods.',
 'Return on average deployed':'Net earnings divided by average deployed principal over retained history. Not annualized.',
 'Total routed':'Liquidity delivered by settled Simple rebalance parts during this period.',
 'Routing fees':marketHints.fees,'Real average rate':marketHints.cost,
 'Successful payments':'Settled payment parts. One pair may need several parts.',
 'Failed payments':marketHints.failed,'Average settled payment':'Total delivered liquidity divided by the number of settled parts.',
 'Channels affected':'Distinct channels at either end of settled payments. Each channel counts once.',
 'Channels restored to band':'Channels recorded moving back inside the thresholds. Earlier payments may lack balance snapshots.',
 'Planned liquidity moved':'Delivered amount divided by planned amount for completed runs grouped by start time.',
 'Next scheduled execution':'Next eligible start. An active run or unresolved payment can delay execution.',
 'Public key':'The node identifier. Verify this key before funding because aliases can be duplicated.',
 'Channel ID':'Full channel identifier used by CLN.',
 'Funding outpoint':'Transaction ID and output index securing this channel.',
 'Short channel ID':'Block, transaction and output position of the funding output. Can change after a splice.',
 State:'Native CLN lifecycle state. A connected peer can still have an unusable channel.',
 Funding:'How the channel was funded.',Visibility:'Whether the channel is announced to the public network.',
 'In-flight HTLCs':'Payments still awaiting settlement or failure. They can temporarily lock liquidity.',
 'Maximum outgoing HTLC':'Largest permitted single outgoing payment part. Available liquidity can be lower.',
 'Local reserve':'Amount that must remain on your side of the channel.',
 'Mining share':'Recorded share of the on-chain mining fee attributed to this channel.',
 'Rebalance fees':marketHints.fees,'Recorded splice fees':'Mining costs recorded for channel capacity changes.',
 'Latest failure':'Most recent recorded failure. Conditions can change before another attempt.',
 'Advertised addresses':'Connection endpoints published by the peer. Reachability is unverified.',
 'Public capacity':'Sum of publicly announced channel sizes across both sides.',
 'Estimated move':'Principal covered by the current route estimate. Actual settlement may be lower.',
 'Time limit':fieldHelp.seconds,'Auto time limit':fieldHelp.autoTime,'Routing fee':'Estimated cost and effective rate of the quoted routes, including base fees.',
 'Manual limit':fieldHelp.max,'Auto limit':fieldHelp.auto,'Request covered':'Share of the requested amount covered by the estimate.',
 'Remaining surplus / deficit':'Liquidity still above or below target after the proposed moves.',
 'Per outgoing channel':fieldHelp.channelLimit,'Per payment part':fieldHelp.maxPpm,'Rounds per pair':fieldHelp.rounds,
 'Route history':fieldHelp.memory,'Payment verification':fieldHelp.verifySeconds,'Routing priority':fieldHelp.priority,
 'Minimum part':fieldHelp.minimum,'Auto target balance':fieldHelp.autoTarget,'Exclude failed directions':fieldHelp.excludeFailed,
 'Balance target':'Desired local share or progress toward the reviewed balance plan.',
 'Eligible local share':'Local liquidity as a fraction of eligible channel capacity.',
 'Maximum to move':'Maximum principal covered by this review. A partial result can move less.',
 'Approved fee ceiling':'Maximum fees permitted by the reviewed plan.',
 'Fee allowance remaining':'Unspent portion of the approved routing fee budget.',
 'Reviewed liquidity remaining':'Principal in the reviewed plan that has not settled.',
 'Routing fees paid':marketHints.fees,Moved:'Principal delivered by completed circular payments.',
 'Base fee':fieldHelp.base,'Proportional fee':fieldHelp.ppm,'Fee rate':'Mining fee in satoshis per 1,000 weight units of the on-chain transaction.',
 'Wallet available':'Confirmed unreserved wallet funds before transaction fees.',
 'Channel spendable':'Local funds available after reserves and channel restrictions.',
 'Amount per channel':fieldHelp.size,'Estimated mining fee':'Projected on-chain cost. Final costs depend on the funded transaction.',
 'Wallet change':'Remaining funds returned to the wallet after paying for funding and mining fees.',
 'Funded principal':'Value committed to channels, separate from fees.',
 'Wallet proceeds':'Funds expected back in the on-chain wallet.',
 'Funding rule':'Conditions required before Zeus submits a funding transaction.',
 'Individual fallback':fieldHelp.fallback,'Partial funding':fieldHelp.partial,
 Current:'Value currently in use by CLN.',Default:'Baseline value when no override applies.',Saved:'Value stored for startup. It may differ from the running value.',
 'Next start':'Configuration to load when CLN next starts.'
};
const columnHelp={
 alias:'Expand the name to inspect identifiers and details. Aliases need not be unique.',
 'state online':'State describes channel readiness. Link shows whether the peer is connected.',
 capacity:'Total funds on both sides. The bar shows the local and remote shares.',
 'owned remote':'Balances before reserves and pending payment constraints. Each side sorts by its share of channel capacity. Hover over a balance to see the percentage.',
 'spend receive':'Usable amounts for sending and receiving after channel constraints.',
 'base ppm':'Our fixed fee and proportional rate for forwarding out through this channel.',
 realPpm:marketHints.real,'settled attempts':'Settled forwards compared with all recorded forwarding attempts.',
 volume:marketHints.forwarded,'earned cost':'Forwarding revenue compared with recorded mining share, rebalance fees and splice costs.',
 online:'Whether your node has an active connection with this peer.',
 connectedCycles:'Share of recorded map cycles when your node was connected to this peer over 30 UTC days. Parallel channels share one result. Every disconnected cycle counts.',
 uptime:'Map observations with at least one enabled public channel toward this node, divided by observations with known inbound policies over 30 UTC days. Advertisements can be stale. This estimate cannot confirm reachability.',
 count:'Public channels seen for this node.',central:'Share of shortest paths through this node in the public graph. This does not measure actual traffic.',
 outgoing:'Median advertised proportional fee for forwarding out of this node.',
 incoming:'Median advertised proportional fee peers charge to forward into this node.',
 minimumSat:'Minimum reported by this peer during a rejected opening. Smaller openings are skipped for seven days. A usable minimum applies after reserves and fees. A dash means unknown.',
 base:'Median fixed fee charged by the node on outgoing directions.',
 Manage:'Open creates a channel. Splice resizes one. Close starts settlement on-chain. Select eligible rows across pages for batch review.'
};
function explain(label,help=valueHelp){
 return Object.hasOwn(help,label)?guide(label,help[label]):'';
}
function describeSections(root){
 for(const el of root.querySelectorAll('h1,h2,h3,summary,.mcHeader strong')){
  if(el.querySelector('.guideHint')||el.matches('.marketCard>summary,.settingSection>summary'))continue;
  const label=el.textContent.split(' · ')[0].trim().replace(/^Review (batch )?splice .+$/,'Review splice');
  if(!label)continue;
  if(el.matches('#economic>summary'))el.firstChild.after(fragment(explain('Advanced rebalance',sectionHelp)));
  else el.insertAdjacentHTML('beforeend',explain(label,sectionHelp));
 }
}
function fragment(html){
 const template=document.createElement('template');
 template.innerHTML=html;
 return template.content;
}
function describeFields(root){
 for(const input of root.querySelectorAll('label input[id],label select[id],label textarea[id]')){
  const label=input.closest('label');
  if(label.querySelector('.guideHint'))continue;
  const name=label.firstChild.textContent.trim()||label.textContent.trim();
  const hint=fieldHelp[input.id]||(input.id.startsWith('bundle-')&&data?.settings?.find(x=>x.key===input.id.slice(7))?.help);
  if(!hint)continue;
  const icon=fragment(guide(name||input.id,hint));
  if(input.id==='partial'){
   const text=document.createElement('span');
   text.className='partialText';text.textContent=name;label.lastChild.replaceWith(text);
  }
  if(input.matches('[type=checkbox],[type=radio]')||input.id==='size')label.append(icon);
  else input.before(icon);
 }
}

let feeView=null,feeSerial=0;
$('feeSwitchLabel').onclick=e=>e.stopPropagation();
$('feeRows').onchange=async e=>{
 const box=e.target,node=data.node;
 if(!box.dataset.scope||feeView?.node!==node)return;
 const exclude=box.checked;
 box.checked=!exclude;
 if(!exclude&&feeView.profile.enabled&&!confirm('Remove this exclusion? Simple Fees may automatically update eligible channels.'))return;
 box.disabled=true;
 try{
  await call('fee_exclude',{node,scope:box.dataset.scope,key:box.value,exclude,revision:feeView.profile.revision});
  if(tab==='autoFees'&&data.node===node)await showFees(true);
 }catch(err){box.disabled=false;$('feeMessage').textContent=err.message}
};
const feeInputs={stepPercent:'feePercent',baseStep:'feeBaseStep',ppmStep:'feePpmStep',intervalHours:'feeInterval',windowHours:'feeWindow',target:'feeTarget',floor:'feeFloor',ceiling:'feeLimit',low:'baseMin',high:'baseMax'};
function feeSpeedUI(){
 $('feeCompensationNote').textContent=$('feeCompensate').checked?
  'Zeus can raise ppm to offset a capped base fee, or adjust the base when ppm reaches a limit.':
  'Zeus calculates both fees first. Limiting one leaves the other unchanged.';
 const on=$('feeSpeed').checked;
 $('feeSteps').hidden=$('feeSteps').disabled=!on;
 $('feeDirect').hidden=on;
}
function feeParams(){
 const limitSpeed=$('feeSpeed').checked;
 const params={limitSpeed,compensate:$('feeCompensate').checked};
 for(const [k,id] of Object.entries(feeInputs)){
  const input=$(id);
  params[k]=!limitSpeed&&$('feeSteps').contains(input)?feeView.profile[k]:input.valueAsNumber;
 }
 return params;
}
function speedLabel(p){
 return p.limitSpeed?p.stepPercent+'% · at least '+num(p.baseStep)+' msat / '+num(p.ppmStep)+' ppm per '+p.windowHours+' h':'Full adjustment in one step';
}
function feeEdited(){return feeView&&Object.entries(feeParams()).some(([k,v])=>v!==feeView.profile[k])}
function feeValid(){
 const p=feeParams();
 $('feeLimit').setCustomValidity(p.ceiling<p.floor?'Maximum ppm must be at least minimum ppm.':'');
 $('baseMax').setCustomValidity(p.high<p.low?'Maximum base must be at least minimum base.':'');
 return $('feeControls').reportValidity();
}
function feeLabel(p){return 'P'+p.target+' · '+num(p.floor)+'–'+num(p.ceiling)+' ppm · '+num(p.low)+'–'+num(p.high)+' msat · review every '+p.intervalHours+' h · '+speedLabel(p)+' · compensation '+(p.compensate?'on':'off')}
function expandSimpleFees(open){
 $('feesBody').hidden=!open;
 $('feesFold').setAttribute('aria-expanded',String(open));
}
$('feesFold').onclick=()=>expandSimpleFees($('feesBody').hidden);
$('feeReset').onclick=()=>showFees();
$('feeSave').onclick=async()=>{
 if(!feeView||!feeEdited()||!feeValid()||feeView.node!==data.node)return;
 const node=data.node,params=feeParams(),p=feeView.profile;
 if(p.enabled&&!confirm('Replace the active automatic fee policy with '+feeLabel(params)+'? '+(p.limitSpeed&&!params.limitSpeed?'This starts an immediate review at full adjustment. ':'')+'Current fees outside these bounds may change in a single step.'))return;
 $('feeSave').disabled=true;
 const serial=++feeSerial;
 try{
  await call('fee_save',{node,...params,revision:p.revision,confirm:p.enabled});
  if(serial===feeSerial&&data.node===node&&tab==='autoFees')await showFees(false,true);
 }catch(e){$('feeSave').disabled=false;$('feeMessage').textContent=e.message}
};
let feeSort=-1,feeDirection=1,forcing=false;
const feeHelp={
 Channels:'All channels considered in this preview, including skipped channels.',
 Eligible:'Channels with enough pricing evidence that pass the current policy checks.',
 Skipped:'Channels left unchanged. See Status for each reason.',
 'Eligible sat':'Total capacity of eligible channels in sat. Available outbound liquidity can be lower.',
 'Base changes':'↑ counts proposed base fee increases. ↓ counts decreases. Unchanged and skipped channels are excluded.',
 'PPM changes':'↑ counts proposed rate increases. ↓ counts decreases. Unchanged and skipped channels are excluded.',
 'Would change':'Each eligible channel counts once, even when both fees change.',
 Compensation:fieldHelp.feeCompensate,
 Target:'Saved percentile for competing offers into each channel peer.',
 Variable:'Saved minimum and maximum variable fees in ppm.',
 Base:'Saved fixed fee limits in millisatoshis per forwarded part.',
 'Review interval':fieldHelp.feeInterval,
 'Adjustment speed':'The saved movement limit per window. Minimum allowances permit small fees to move.',
 'Next check':'When automation next checks for due channels. Each channel has its own review timer.',
 Channel:'Peer and short channel ID. Parallel channels are evaluated separately.',
 'Exclude peer':'Immediately protect all current and future channels to this peer from Simple Fees.',
 'Exclude channel':'Immediately protect this channel only. A peer exclusion still takes precedence.',
 'Capacity · sat':'Total channel size. Zeus samples payments at 0.1%, 1% and 10% of capacity.',
 'Base · msat':'Fixed fee in millisatoshis. An arrow shows the proposed change from the current fee.',
 'Variable · ppm':'Rate per million sat forwarded. An arrow shows the proposed change before adding the base fee.',
 'Market targets · sat → ppm':'Payment size and competing effective rate including base. Targets can exceed your limits. The proposed fees respect them.',
 Confidence:'Measures how many independent competitors contribute and how evenly they share the weight. Concentration lowers the effective count.',
 Status:'The proposed action, next review time or reason for skipping. Hold means no change is proposed.'
};
function guideHeaders(headers,help){
 for(const th of headers)th.insertAdjacentHTML('beforeend',explain(th.textContent,help));
}
const feeHeaders=Array.from($('feeTable').tHead.rows[0].cells);
function sortFeeRows(){
 if(feeSort<0)return;
 const body=$('feeRows'),rows=Array.from(body.rows);
 rows.sort((a,b)=>{
  const x=a.keys[feeSort],y=b.keys[feeSort];
  if(x==null||y==null)return Number(x==null)-Number(y==null);
  return feeDirection*(typeof x==='string'?x.localeCompare(y,undefined,{numeric:true,sensitivity:'base'}):x-y);
 });
 body.append(...rows);
}
feeHeaders.forEach((th,i)=>{
 const b=document.createElement('button');
 b.type='button';b.textContent=th.textContent;
 b.title=({4:'Proposed base, or current if skipped',5:'Proposed ppm, or current if skipped',6:'Target ppm at the smallest qualifying size',7:'Confidence by effective competitors'})[i]||'Sort by '+b.textContent;
 b.onclick=()=>{
  feeDirection=feeSort===i?-feeDirection:(i===0||i===8?1:-1);
  feeSort=i;
  feeHeaders.forEach(h=>h.removeAttribute('aria-sort'));
  th.setAttribute('aria-sort',feeDirection===1?'ascending':'descending');
  sortFeeRows();
 };
 th.replaceChildren(b);
});
guideHeaders(feeHeaders,feeHelp);
let batchPoll=null;
function displayBatch(batch,node){
 clearTimeout(batchPoll);
 const active=!!batch?.active;
 $('feeCancel').hidden=!active;
 $('feeCancel').dataset.batch=batch?.id||'';
 $('forceResult').textContent=batch?.id?
  `Updated ${batch.done} of ${batch.total} · ${batch.skipped} skipped · ${batch.message}${active?' You can close the browser.':''}`:'';
 if(active){
  $('feeForce').disabled=true;
  if(!feeView?.profile.enabled)$('feeSwitch').disabled=true;
  batchPoll=setTimeout(()=>pollBatch(node),4000);
 }
}
async function pollBatch(node){
 if(node!==data?.node)return;
 try{
  const batch=await call('fee_batch_status',{node});
  if(node!==data?.node||forcing)return;
  displayBatch(batch,node);
  if(!batch.active&&tab==='autoFees'&&!feeEdited())await showFees();
 }catch{
  $('forceResult').textContent='Checking server progress…';
  batchPoll=setTimeout(()=>pollBatch(node),8000);
 }
}
async function batchRequest(action,payload){
 forcing=true;
 clearTimeout(batchPoll);
 $('feesBody').inert=true;
 const result=$('forceResult');
 try{
  for(let retry=0;retry<=12;retry++){
   if(data.node!==payload.node)return;
   const reply=await call(action,payload);
   if(!reply.busy){displayBatch(reply,payload.node);return}
   result.textContent='Waiting for the server to accept the request…';
   await new Promise(resolve=>setTimeout(resolve,300+retry*150));
  }
  result.textContent='Server busy. Request was not accepted. Refresh to check progress.';
 }catch(e){
  result.textContent=e.message+' Refresh to check server progress.';
  try{
   const batch=await call('fee_batch_status',{node:payload.node});
   if(batch.active&&data.node===payload.node)displayBatch(batch,payload.node);
  }catch{}
 }finally{
  forcing=false;
  $('feesBody').inert=false;
  if($('feeCancel').hidden&&tab==='autoFees'&&!feeEdited()&&action==='fee_cancel')await showFees();
 }
}
$('feeForce').onclick=async()=>{
 if(forcing||!feeView?.ready||feeEdited()||feeView.node!==data.node)return;
 const {node,profile,quotes,ticket,reviewed}=feeView,changes=quotes.filter(q=>q.change&&!q.reason);
 if(!changes.length||!confirm(`Queue ${changes.length} fee changes on the server? ${feeLabel(profile)}. This skips the review timer. Exclusions, limits and remaining allowances apply. Changed proposals are skipped. The batch expires in two hours. Automation stays ${profile.enabled?'on':'off'}.`))return;
 await batchRequest('fee_batch',{node,revision:profile.revision,confirm:true,ticket,reviewed});
};
$('feeCancel').onclick=async()=>{
 if(!forcing&&confirm('Cancel all remaining changes? Submitted updates remain in effect.'))
  await batchRequest('fee_cancel',{node:data.node,id:$('feeCancel').dataset.batch});
};
async function showFees(edit=false,saved=false,passive=false){
 if(forcing)return;
 $('feeForce').disabled=true;
 const serial=++feeSerial,node=data.node;
 if(feeView)feeView.at=Date.now();

 if(feeView)feeView.ready=false;
 $('feeSwitch').disabled=!feeView?.profile.enabled;
 $('feeMessage').textContent=(saved?'Changes saved. ':'')+'Checking advertised policies…';
 try{
  const result=await call('fee_preview',{node,...(passive?{passive:true}:{}),...(edit?feeParams():{})});
  if(serial!==feeSerial||tab!=='autoFees'||data.node!==node)return;
  const {profile:p,quotes,ready}=result;
  feeView={...result,node,at:Date.now()};
  if(!edit){
   for(const [k,id] of Object.entries(feeInputs))$(id).value=p[k];
   $('feeSpeed').checked=p.limitSpeed;
   $('feeCompensate').checked=p.compensate;
  }
  feeSpeedUI();
  const savedLine=(label,value)=>line(label,value,feeHelp);
  $('feeSaved').innerHTML=savedLine('Target','P'+p.target)+savedLine('Variable',num(p.floor)+'–'+num(p.ceiling)+' ppm')+savedLine('Base',num(p.low)+'–'+num(p.high)+' msat')+savedLine('Compensation',p.compensate?'On':'Off')+savedLine('Review interval',p.intervalHours+' h')+savedLine('Adjustment speed',speedLabel(p))+savedLine('Next check',p.enabled?ecoTime(p.due):'Off');
  $('feeSave').disabled=!feeEdited();
  $('feeMode').textContent=p.enabled?'On':'Off';
  $('feeSwitch').checked=p.enabled;
  $('feeStamp').textContent='Preview · '+new Date().toLocaleTimeString();

  const eligible=quotes.filter(q=>!q.reason);
  const changes=(current,next)=>{
   const up=eligible.filter(q=>q[next]>q[current]).length;
   const down=eligible.filter(q=>q[next]<q[current]).length;
   return '<span role="img" aria-label="'+up+' increases, '+down+' decreases">↑&nbsp;'+num(up)+' · ↓&nbsp;'+num(down)+'</span>';
  };
  const stats={'Channels':num(quotes.length),'Eligible':num(eligible.length),'Skipped':num(quotes.length-eligible.length),
   'Eligible sat':num(eligible.reduce((t,q)=>t+q.capacity/1000,0)),
   'Base changes':changes('base','nextBase'),'PPM changes':changes('ppm','nextPpm'),
   'Would change':num(eligible.filter(q=>q.change).length)};
  $('feeTotals').innerHTML=Object.entries(stats).map(([label,v])=>'<div><small>'+label+explain(label,feeHelp)+'</small><b>'+v+'</b></div>').join('');

  const show=(a,b)=>num(a)+(b!=null&&a!==b?' → '+num(b):'');
  const keys=[];
  $('feeRows').innerHTML=quotes.map(q=>{
   const name=alias(data.channels.find(c=>c.id===q.id)||q);
   const exclusion=(scope,key)=>`<td><input type="checkbox" data-scope="${scope}" aria-label="Exclude ${scope==='peers'?'peer':'channel'} ${esc(name)} ${esc(q.scid||'')}" value="${esc(key)}" ${p[scope].includes(key)?'checked':''}></td>`;
   const due=(p.checked[q.id]||0)+$('feeInterval').valueAsNumber*3600;
   const status=q.reason||(due>Date.now()/1000?'Next review '+ecoTime(due):q.change?'Proposed':'Hold');
   keys.push([name,+p.peers.includes(q.peer),+p.channels.includes(q.id),q.capacity,q.nextBase??q.base,
    q.nextPpm??q.ppm,q.points?.[0]?.[1],q.effectiveNodes??(q.confidence?0:null),status.startsWith('Next review')?'Next review '+due:status]);
   return `<tr><td>${esc(name)}<small>${esc(q.scid||short(q.id))}</small></td>${exclusion('peers',q.peer)}${exclusion('channels',q.id)}<td>${num(q.capacity/1000)}</td><td>${show(q.base,q.nextBase)}</td><td>${show(q.ppm,q.nextPpm)}</td><td>${(q.points||[]).map(([s,v])=>num(s)+' → '+num(v)).join('<br>')||'—'}</td><td>${esc(q.confidence||'—')}${q.effectiveNodes?'<small>'+num(q.effectiveNodes)+' effective</small>':''}</td><td>${esc(status)}${q.reset?'<small>Limit resets '+esc(ecoTime(q.reset))+'</small>':''}</td></tr>`;
  }).join('');
  Array.from($('feeRows').rows).forEach((row,i)=>row.keys=keys[i]);
  sortFeeRows();
  $('feeForce').disabled=!ready||feeEdited()||!eligible.some(q=>q.change);
  displayBatch(result.batch,node);
  $('feeMessage').textContent=saved?'Changes saved.':feeEdited()?'Preview only · settings not saved.':!ready?(!data.sync?'Waiting for chain sync.':'Pending work. Check Problems before forcing fees.'):!eligible.some(q=>q.change)?'No eligible fee changes to apply.':p.enabled?'Using saved settings.':'Preview only · automation off.';
  $('feeSwitch').disabled=!p.enabled&&(!ready||feeEdited()||!!result.batch?.active);
 }catch(e){if(serial===feeSerial){
   $('feeMessage').textContent=(saved?'Changes saved. Preview unavailable. ':'')+e.message;
   $('feeSwitch').disabled=!feeView?.profile.enabled;
  }}
}
$('feeControls').oninput=()=>{
 feeSpeedUI();
 $('feeForce').disabled=true;
 feeSerial++;
 $('feeLimit').setCustomValidity('');$('baseMax').setCustomValidity('');
 $('feeSwitch').disabled=!feeView?.profile.enabled;
 $('feeSave').disabled=!feeEdited();
 $('feeMessage').textContent='Preview to recalculate. Saved settings are unchanged.';
 $('feeStamp').textContent='Previous preview';
};
$('feeControls').onsubmit=e=>{e.preventDefault();if(feeValid())showFees(true)};
async function toggleFees(enable){
 const node=data.node,params=feeParams();
 $('feeSwitch').checked=!enable;
 if(enable&&(!feeView?.ready||feeEdited()||feeView.node!==node||!confirm(`Enable Simple Fees and turn off Advanced Fees for this node? Apply to all eligible current and future channels except exclusions and protected zero fees? Zeus will start on the next check and continue while the dashboard is running, even with the browser closed. ${feeLabel(params)}. Fee bounds override movement limits. Manual edits may be replaced.`)))return;
 ++feeSerial;
 $('feeSwitch').disabled=true;
 try{
  await call(enable?'fee_enable':'fee_disable',enable?{node,...params,all_eligible:true,revision:feeView.profile.revision,confirm:true}:{node});
  if(tab==='autoFees'&&data.node===node){
   if(enable)advancedFees.switchedOff();
   $('feeSwitch').checked=enable;
   $('feeMode').textContent=enable?'On':'Off';
   if(feeView)feeView.profile.enabled=enable;
   await showFees(!!feeEdited());
  }
 }catch(e){$('feeSwitch').disabled=false;$('feeMessage').textContent=e.message}
}
$('feeSwitch').onchange=e=>toggleFees(e.target.checked);

function simpleFeesSwitchedOff(){
 if(!feeView?.profile.enabled)return;
 Object.assign(feeView.profile,{enabled:false,due:null});
 $('feeSwitch').checked=false;
 $('feeMode').textContent='Off';
 $('feeSaved').lastElementChild.lastElementChild.textContent='Off';
 $('feeSwitch').disabled=!feeView.ready||feeEdited()||!!feeView.batch?.active;
 if(!feeEdited())$('feeMessage').textContent='Preview only · automation off.';
}

// Advanced Fees owns its drafts, previews, exclusions, batch and schedule.
const advancedFees=(()=>{
 const fields={intervalHours:'afInterval',intervalMinutes:'afIntervalMinutes',windowHours:'afWindow',stepPercent:'afPercent',baseStep:'afBaseStep',
  ppmStep:'afPpmStep',target:'afTarget',floor:'afFloor',ceiling:'afCeiling',low:'afLow',high:'afHigh',
  baseAdjustment:'afBaseAdjustment',ppmAdjustment:'afPpmAdjustment',
  model:'afModel',deviation:'afDeviation',steepness:'afSteepness',lowerBand:'afLowerBand',upperBand:'afUpperBand'};
 for(let n=1;n<=15;n++)$('afJointPoints').add(new Option(String(n),String(n)));
 const flags={compensate:'afCompensate',limitSpeed:'afSpeed',progressive:'afProgressive'};
 let view=null,node=null,serial=0,waiting=false,previewing=false,poll=null,channel='',sort=0,direction=1;
 const message=text=>$('afMessage').textContent=text;
 const current=stamp=>stamp===serial&&node===data?.node&&tab==='autoFees';
 const name=q=>alias(data.channels.find(c=>c.id===q.id)||q);
 const title=q=>name(q)+' · '+(q.scid||short(q.id));
 function toggleUI(on){
  $('afSwitch').checked=on;
  $('afMode').textContent=on?'On':'Off';
 }
 function draft(){
  const cfg={};
  for(const [k,id] of Object.entries(flags))cfg[k]=$(id).checked;
  for(const [k,id] of Object.entries(fields)){
   const input=$(id);
   cfg[k]=(!cfg.limitSpeed&&$('afSteps').contains(input)||!cfg.progressive&&$('afCurveSettings').contains(input))?
    view.profile[k]:input.tagName==='SELECT'?Number(input.value):input.valueAsNumber;
  }
  const selected=$('afInterpolation').value;
  cfg.jointFit=cfg.progressive?selected==='joint':view.profile.jointFit;
  cfg.interpolation=cfg.progressive&&!cfg.jointFit?Number(selected):view.profile.interpolation;
  cfg.jointPoints=cfg.progressive&&cfg.jointFit?Number($('afJointPoints').value):view.profile.jointPoints;
  return cfg;
 }
 function changed(cfg,other){return Object.keys(cfg).some(k=>cfg[k]!==other[k])}
 function loadForm(p){
  $('afInterpolation').value=p.jointFit?'joint':p.interpolation;
  $('afJointPoints').value=p.jointPoints;
  for(const [k,id] of Object.entries(fields))$(id).value=p[k];
  for(const [k,id] of Object.entries(flags))$(id).checked=p[k];
 }
 function curveName(cfg){
  if(cfg.jointFit)return 'Joint fit · '+cfg.jointPoints+'-point';
  const count=cfg.interpolation;
  return count?count+'-point':'Market fit';
 }
 function curveHelp(cfg){
  if(!cfg.deviation)return 'Zero deviation uses the fixed central market fit.';
  if(cfg.jointFit)return 'Fit base and ppm together to reduce percentile error across payment sizes. '+
   (cfg.jointPoints===1?'One policy stays fixed across the band.':'Fees stay flat or fall as outbound increases.');
  const count=cfg.interpolation;
  if(!count)return 'Fit the market at every balance. Base and ppm can move in opposite directions.';
  if(count===1)return 'Hold the central fee at every balance. The progressive percentile is shown for comparison.';
  return 'Fit '+count+' points across the percentile range. '+(count%2?
   'Keep the central market fit.':'At the midpoint, average the two nearest policies.');
 }
 const reviewSeconds=cfg=>cfg.intervalHours*3600+cfg.intervalMinutes*60;
 const reviewLabel=cfg=>[cfg.intervalHours+' h',cfg.intervalMinutes+' min'].join(' ');
 function modelUI(cfg){
  const seconds=reviewSeconds(cfg);
  $('afIntervalMinutes').setCustomValidity(seconds<60?'Set a review interval of at least one minute.':
   seconds>Number.MAX_SAFE_INTEGER?'Review interval is too long.':'');
  $('afSteps').hidden=$('afSteps').disabled=!cfg.limitSpeed;
  $('afCurveSettings').hidden=$('afCurveSettings').disabled=!cfg.progressive;
  $('afJointField').hidden=$('afJointPoints').disabled=!cfg.jointFit;
  $('afCurveHelp').textContent=curveHelp(cfg);
  $('afSizes').textContent=(cfg.model===9?'0.1%, 0.5%, 1%, 5%, 10%, 25%, 50%, 75% and 90%':'0.1%, 1% and 10%')+' of each channel’s capacity';
  for(const button of document.querySelectorAll('#advancedFees [data-power]'))
   button.setAttribute('aria-pressed',String(+button.dataset.power===cfg.steepness));
  $('afCeiling').setCustomValidity(cfg.ceiling<cfg.floor?'Maximum ppm must cover the minimum.':'');
  $('afHigh').setCustomValidity(cfg.high<cfg.low?'Maximum base must cover the minimum.':'');
  $('afSteepness').setCustomValidity(cfg.steepness>0?'':'Enter an exponent greater than zero.');
  const {lowerBand:low,upperBand:high}=cfg,mid=(low+high)/2;
  const valid=Number.isInteger(low)&&Number.isInteger(high)&&low>=0&&high<=100&&low<high;
  $('afUpperBand').setCustomValidity(low>=high?'Upper threshold must exceed the lower threshold.':'');
  if(!valid){
   $('afBand').textContent='Enter whole percentages from 0 to 100 with the lower threshold first.';
   return;
  }
  const levels=Number.isFinite(cfg.target+cfg.deviation)?
   '≤ '+low+'% → P'+num(Math.min(100,cfg.target+cfg.deviation))+'   ·   '+mid+'% → P'+num(cfg.target)+
   '   ·   ≥ '+high+'% → P'+num(Math.max(0,cfg.target-cfg.deviation)):'';
  $('afBand').textContent=levels?((cfg.jointFit||cfg.interpolation)&&cfg.deviation?'Reference percentiles':'Target percentiles')+' · '+levels:'';
 }
 function enabled(){
  if(!view)return;
  const cfg=draft(),dirty=changed(cfg,view.profile),stale=changed(cfg,view.preview);
  $('afSave').disabled=waiting||!dirty;
  $('afPreview').disabled=waiting;
  $('afReset').disabled=waiting;
  $('afSwitch').disabled=waiting||(!view.profile.enabled&&(dirty||stale||!view.ready||!!view.batch.active));
  $('afForce').disabled=waiting||dirty||stale||!view.ready||!!view.batch.active||!view.quotes.some(q=>!q.reason&&q.change);
 }
 const adjustment=value=>value?' ('+(value>0?'+':'')+value+'%)':'';
 function describe(cfg){
  return 'Zeus '+cfg.model+' · P'+cfg.target+(cfg.progressive?' ±'+cfg.deviation+' points · '+curveName(cfg)+' · exponent '+cfg.steepness+
   ' · outbound thresholds '+cfg.lowerBand+'% and '+cfg.upperBand+'%':' · fixed percentile')+
   ' · '+num(cfg.low)+'–'+num(cfg.high)+' msat'+adjustment(cfg.baseAdjustment)+
   ' · '+num(cfg.floor)+'–'+num(cfg.ceiling)+' ppm'+adjustment(cfg.ppmAdjustment)+' · every '+reviewLabel(cfg)+' · '+
   (cfg.limitSpeed?cfg.stepPercent+'% (minimum '+cfg.baseStep+' msat / '+cfg.ppmStep+' ppm) per '+cfg.windowHours+' h':'full adjustment')+
   ' · compensation '+(cfg.compensate?'on':'off');
 }
 function saved(p){
  const values={'Model':'Zeus '+p.model,'Central percentile':'P'+p.target,'Progressive Fees':p.progressive?
    curveName(p)+' · ±'+p.deviation+' points · exponent '+p.steepness:'Off',
   ...(p.progressive?{'Outbound thresholds':p.lowerBand+'% / '+p.upperBand+'%'}:{}),'Variable':num(p.floor)+'–'+num(p.ceiling)+' ppm'+adjustment(p.ppmAdjustment),
   'Base':num(p.low)+'–'+num(p.high)+' msat'+adjustment(p.baseAdjustment),'Compensation':p.compensate?'On':'Off',
   'Adjustment speed':p.limitSpeed?p.stepPercent+'% · ≥ '+num(p.baseStep)+' msat / '+num(p.ppmStep)+' ppm per '+p.windowHours+' h':'Full adjustment',
   'Review interval':reviewLabel(p),'Next check':p.enabled?ecoTime(p.due):'Off'};
  $('afSaved').innerHTML=Object.entries(values).map(([k,v])=>line(k,esc(v))).join('');
  toggleUI(p.enabled);
 }
 function progress(batch){
  clearTimeout(poll);
  $('afCancel').hidden=!batch.active;
  $('afProgress').textContent=batch.id?'Updated '+batch.done+' of '+batch.total+' · '+batch.skipped+' skipped · '+batch.message:'';
  if(batch.active)poll=setTimeout(checkStatus,4000);
 }
 async function checkStatus(){
  if(node!==data?.node||tab!=='autoFees'||waiting)return;
  const stamp=serial;
  try{
   const status=await call('advanced_fee_status',{node});
   if(!current(stamp))return;
   toggleUI(status.enabled);
   if(!view){
    $('afSwitch').disabled=false;
    if(status.batch.active)progress(status.batch);
   }else if(view.profile.enabled!==status.enabled||view.batch.active&&!status.batch.active){
    await preview(true,true);
   }else{
    view.batch=status.batch;progress(view.batch);enabled();
   }
  }catch{
   if(!current(stamp))return;
   if(!view)$('afMode').textContent='Check';
   if(view?.batch.active)poll=setTimeout(checkStatus,8000);
  }
 }
 function overview(){
  const cfg=draft(),quotes=view.quotes,eligible=quotes.filter(q=>!q.reason);
  const stale=changed(cfg,view.preview);
  const state=view.failed?'Last preview · refresh failed':stale?'Previous preview · settings changed':
   changed(cfg,view.profile)?'Unsaved preview':'Preview';
  const model='Zeus '+view.preview.model+(view.preview.progressive&&view.preview.deviation&&(view.preview.jointFit||view.preview.interpolation)?
   ' · '+curveName(view.preview):'');
  $('afStamp').textContent=model+' · '+state+' · '+new Date(view.reviewed*1000).toLocaleTimeString();
  const count=fn=>eligible.filter(fn).length;
  function movement(field,next){
   const up=count(q=>q[next]>q[field]),down=count(q=>q[next]<q[field]);
   return '<span role="img" aria-label="'+up+' increases, '+down+' decreases">↑&nbsp;'+num(up)+' · ↓&nbsp;'+num(down)+'</span>';
  }
  const changes=count(q=>q.change),skipped=quotes.length-eligible.length;
  const metrics=[
   ['Channels',num(quotes.length),'All channels reviewed for Advanced Fees.'],
   ['Eligible',num(eligible.length),'Channels that qualify under this Advanced Fees policy.'],
   ['Skipped',num(skipped),'Check the channel table for the reason each channel was skipped.'],
   ['Eligible sat',num(eligible.reduce((total,q)=>total+q.capacity,0)/1000),'Total capacity of eligible channels in sat.'],
   ['Base changes',movement('base','nextBase'),'Proposed increases and decreases in the base fee.'],
   ['PPM changes',movement('ppm','nextPpm'),'Proposed increases and decreases in the variable rate.'],
   ['Would change',num(changes),'Channels with either fee changing. Each channel counts once, before review timers.']
  ];
  $('afTotals').innerHTML=metrics.map(([label,value,hint])=>
   '<div><small>'+label+guide(label,hint)+'</small><b>'+value+'</b></div>').join('');
  if(stale||view.failed)$('afSummary').textContent=state;
  else $('afSummary').innerHTML='<b>'+model+' preview</b><span>'+eligible.length+' eligible · '+
   skipped+' skipped · '+changes+' would change</span>';
 }
 function edit(){
  if(!view||waiting)return;
  const cfg=draft();modelUI(cfg);enabled();overview();
  const stale=changed(cfg,view.preview);
  $('afGraph').hidden=stale||!channel;
  message(stale?'Preview to recalculate.':changed(cfg,view.profile)?'Unsaved preview.':'Using saved settings.');
 }
 $('afControls').oninput=edit;
 for(const b of document.querySelectorAll('#advancedFees [data-power]'))b.onclick=()=>{
  $('afSteepness').value=b.dataset.power;edit();
 };
 const headers=Array.from($('afTable').tHead.rows[0].cells);
 headers.forEach((th,i)=>{
  const button=document.createElement('button');
  button.type='button';button.textContent=th.textContent;
  button.onclick=()=>{
   direction=sort===i?-direction:i===0||i===10?1:-1;sort=i;renderRows();
  };
  th.replaceChildren(button);
 });
 function renderRows(){
  const p=view.profile,quotes=view.quotes;
  const blended=view.preview.progressive&&(view.preview.jointFit||view.preview.interpolation)&&view.preview.deviation;
  headers[2].firstChild.textContent=blended?'Reference percentile':'Target percentile';
  headers[5].firstChild.textContent=blended?'Market reference':'Market targets';
  const entries=quotes.map((q,index)=>{
   const due=(p.checked[q.id]||0)+reviewSeconds(view.preview);
   const state=q.reason||(p.enabled&&due>Date.now()/1000?'Next '+ecoTime(due):q.change?'Proposed':'Hold');
   const keys=[name(q),q.outbound,q.percentile,q.nextBase??q.base,q.nextPpm??q.ppm,q.points?.[0]?.[1],
    q.effectiveNodes,q.capacity,+p.peers.includes(q.peer),+p.channels.includes(q.id),state];
   return {q,index,state,key:keys[sort]};
  });
  entries.sort(({key:a},{key:b})=>a==null||b==null?Number(a==null)-Number(b==null):
   direction*(typeof a==='string'?a.localeCompare(b,undefined,{numeric:true,sensitivity:'base'}):a-b));
  headers.forEach((th,i)=>i===sort?th.setAttribute('aria-sort',direction===1?'ascending':'descending'):th.removeAttribute('aria-sort'));
  const show=(a,b)=>num(a)+(b!=null&&a!==b?' → '+num(b):'');
  $('afRows').innerHTML=entries.map(({q,index,state})=>{
   const exclude=(scope,id)=>'<td><input type="checkbox" data-index="'+index+'" data-scope="'+scope+
    '" aria-label="Exclude '+(scope==='peers'?'peer ':'channel ')+esc(title(q))+'" '+(p[scope].includes(id)?'checked':'')+'></td>';
   const graph=q.reason||q.outbound==null?'':'<button type="button" class="small" data-graph="'+index+'">Show graph</button>';
   const sizes=q.points?'<details><summary>'+q.points.length+' sizes</summary><small>'+q.points.map(([sat,v])=>num(sat)+' sat → '+num(v)+' ppm').join('<br>')+'</small></details>':'—';
   return '<tr class="'+(q.id===channel?'afSelected':'')+'"><td>'+esc(name(q))+'<small>'+esc(q.scid||short(q.id))+'</small>'+graph+
    '</td><td>'+(q.outbound==null?'—':num(q.outbound)+'%')+'</td><td>'+(q.percentile==null?'—':'P'+num(q.percentile))+
    '</td><td>'+show(q.base,q.nextBase)+'</td><td>'+show(q.ppm,q.nextPpm)+'</td><td>'+sizes+'</td><td>'+esc(q.confidence||'—')+
    (q.effectiveNodes?'<small>'+num(q.effectiveNodes)+' effective</small>':'')+'</td><td>'+num(q.capacity/1000)+'</td>'+
    exclude('peers',q.peer)+exclude('channels',q.id)+'<td>'+esc(state)+(q.reset?'<small>Limit resets '+esc(ecoTime(q.reset))+'</small>':'')+'</td></tr>';
  }).join('');
 }
 async function preview(keep=false,passive=false,focus=false,notice=''){
  if(waiting||node!==data?.node)return;
  const cfg=keep&&view?draft():null;
  if(cfg&&!$('afControls').reportValidity())return;
  const stamp=++serial;
  waiting=previewing=true;$('afBody').inert=true;$('afSwitch').disabled=!view?.profile.enabled;
  message((notice?notice+' ':'')+'Checking advertised policies…');
  try{
   const result=await call('advanced_fee_preview',{node,...cfg,passive,curveChannel:channel});
   if(!current(stamp))return;
   view={...result,preview:cfg||result.profile,at:Date.now()};
   if(!cfg)loadForm(result.profile);
   $('afInputs').disabled=false;
   modelUI(view.preview);saved(view.profile);progress(view.batch);overview();
   const selected=view.quotes.find(q=>q.id===channel&&q.curve);
   $('afGraph').hidden=!selected;
   if(!selected)channel='';
   renderRows();
   message(notice||(cfg&&changed(cfg,view.profile)?'Preview only · settings not saved.':
    !view.ready?'Check sync and pending operations.':view.profile.enabled?'Using saved settings.':'Preview only · automation off.'));
   if(selected){
    graphOptions(selected);
    if(focus)requestAnimationFrame(()=>{
     if(current(stamp)){$('afGraph').scrollIntoView({block:'nearest'});$('afPlot').focus({preventScroll:true})}
    });
   }
  }catch(e){
   if(current(stamp)){
    message((notice?notice+' Preview unavailable. ':'')+e.message);
    if(view){view.ready=false;view.failed=true;overview()}
    else $('afStamp').textContent='Preview unavailable · refresh to retry';
    $('afGraph').hidden=true;channel='';
   }
  }finally{
   if(stamp===serial){
    waiting=previewing=false;$('afBody').inert=false;
    if(!view){$('afReset').disabled=false;checkStatus()}
    enabled();
   }
  }
 }
 async function write(action,params,keep,notice){
  // A stop supersedes a graph request. Never interrupt a pending write.
  if(node!==data?.node||waiting&&!(previewing&&action==='disable'))return;
  previewing=false;
  const stamp=++serial;
  waiting=true;$('afBody').inert=true;$('afSwitch').disabled=true;
  try{
   const result=await call('advanced_fee_'+action,{node,...params});
   if(!current(stamp))return;
   if(result.busy)throw Error('Dashboard busy. Try again after the current operation.');
   if(action==='enable')simpleFeesSwitchedOff();
   if(action==='enable'||action==='disable'){
    const on=action==='enable';
    toggleUI(on);
    if(view)view.profile.enabled=on;
   }
   waiting=false;
   await preview(keep&&$('afControls').checkValidity(),true,false,notice);
  }catch(e){
   if(current(stamp))message(e.message);
  }finally{
   if(stamp===serial){waiting=false;$('afBody').inert=false;enabled()}
  }
 }
 function expand(open){
  $('afFold').setAttribute('aria-expanded',String(open));$('afBody').hidden=!open;
 }
 $('afFold').onclick=()=>{
  expand($('afBody').hidden);
  if(!$('afBody').hidden&&(!view||view.failed))preview(!!view,true);
 };
 $('afControls').onsubmit=e=>{e.preventDefault();preview(true)};
 $('afReset').onclick=()=>preview();
 $('afSave').onclick=()=>{
  if(!view||!$('afControls').reportValidity())return;
  const cfg=draft(),p=view.profile;
  if(!changed(cfg,p))return;
  if(p.enabled&&!confirm('Replace active Advanced Fees settings? '+describe(cfg)+'. Changes can trigger an immediate review.'))return;
  write('save',{...cfg,revision:p.revision,band:[cfg.lowerBand,cfg.upperBand],confirm:p.enabled},false,'Changes saved.');
 };
 $('afSwitch').onchange=async e=>{
  const on=e.target.checked;e.target.checked=!on;
  if(!on){await write('disable',{},true,'Advanced Fees off.');return}
  expand(true);
  if(!view)await preview(false,true);
  if(!view||!view.ready||view.profile.enabled||waiting||changed(draft(),view.profile)||changed(draft(),view.preview))return;
  if(confirm('Enable Advanced Fees and turn off Simple Fees? '+describe(view.profile)+
    '. All eligible current and future channels are included except protected zero fees and Advanced Fees exclusions. Reviews run with the browser closed and can replace manual fees.'))
   await write('enable',{...draft(),revision:view.profile.revision,band:view.band,confirm:true,all_eligible:true},false,'Advanced Fees on.');
 };
 $('afForce').onclick=()=>{
  if(!view||!view.ready||changed(draft(),view.profile)||changed(draft(),view.preview))return;
  const count=view.quotes.filter(q=>q.change&&!q.reason).length;
  if(count&&confirm('Apply '+count+' Advanced Fees changes now? '+describe(view.profile)+
   '. Review timers are skipped. Changed proposals are skipped. The batch expires in two hours.'))
   write('batch',{revision:view.profile.revision,reviewed:view.reviewed,ticket:view.ticket,confirm:true},false,'Batch submitted.');
 };
 $('afCancel').onclick=()=>{
  if(view?.batch.active&&confirm('Cancel the remaining Advanced Fees changes?'))write('cancel',{id:view.batch.id},true,'Batch cancelled.');
 };
 $('afRows').onchange=e=>{
  const box=e.target,scope=box.dataset.scope;
  if(!scope||!view)return;
  const q=view.quotes[+box.dataset.index],exclude=box.checked;
  box.checked=!exclude;
  if(!$('afControls').reportValidity())return;
  if(!exclude&&view.profile.enabled&&!confirm('Remove this exclusion from active Advanced Fees?'))return;
  write('exclude',{scope,key:scope==='peers'?q.peer:q.id,exclude,revision:view.profile.revision},true,'Exclusion saved.');
 };
 $('afRows').onclick=e=>{
  const b=e.target.closest('[data-graph]');
  if(!b||waiting||!$('afControls').reportValidity())return;
  channel=view.quotes[+b.dataset.graph].id;
  preview(true,true,true);
 };
 function feeMsat(base,ppm,sat){
  return BigInt(base)+BigInt(ppm)*BigInt(sat)/1000n;
 }
 function largestRise(points,sat){
  let before=feeMsat(points[0][2],points[0][3],sat),rise=0n,detail='';
  for(let i=1;i<points.length;i++){
   const a=points[i-1],b=points[i],after=feeMsat(b[2],b[3],sat);
   if(after-before>rise){
    rise=after-before;
    detail='Largest sampled rise · '+num(a[0])+'% → '+num(b[0])+'% outbound · '+
     num(Number(before)/1000)+' → '+num(Number(after)/1000)+' sat · '+
     num(a[2])+' → '+num(b[2])+' msat base · '+num(a[3])+' → '+num(b[3])+' ppm';
   }
   before=after;
  }
  return detail;
 }
 function graphChecks(q){
  const anchors=$('afAnchors'),warnings=$('afReversals');
  anchors.hidden=!q.anchors;
  anchors.replaceChildren();
  warnings.replaceChildren();
  warnings.hidden=true;
  $('afMetric').querySelector('[value=target]').textContent=q.anchors?'Reference percentile':'Target percentile';
  if(q.anchors){
   const list=document.createElement('div'),count=q.anchors.length,joint=view.preview.jointFit;
   list.className='afPoints';
   let adjusted=0;
   for(const a of q.anchors){
    const block=document.createElement('span'),label=document.createElement('b');
    label.textContent=num(a.outbound)+'% outbound · P'+num(a.percentile);
    block.append(label,num(a.base)+' msat + '+num(a.ppm)+' ppm');
    if(a.original){
     adjusted++;
     const raw=document.createElement('small');
     raw.textContent=(joint?'Market fit · ':'Original fit · ')+num(a.original[0])+' msat + '+num(a.original[1])+' ppm';
     block.append(raw);
    }
    list.append(block);
   }
   if(count>3){
    const details=document.createElement('details'),summary=document.createElement('summary');
    summary.textContent=count+(joint?' joint fit points':' interpolation points')+(!joint&&adjusted?' · '+adjusted+' adjusted':'');
    details.append(summary,list);
    anchors.append(details);
   }else anchors.append(list);
   const note=document.createElement('small');
   note.textContent=(q.curveBefore?'Fit points are shown before discounts and premiums. ':'')+(!joint&&adjusted&&count<=3?'Crossing market fits adjusted. ':'')+
    (count===1?'The base fee and ppm stay fixed.':'Fees stay flat or fall as outbound increases. Market ranks can still move in steps.');
   anchors.append(note);
   return;
  }
  // Check all qualifying amounts, even when the operator is looking at just one.
  for(const [sat] of q.points){
   const detail=largestRise(q.curve,sat);
   if(!detail)continue;
   if(warnings.hidden){
    warnings.hidden=false;
    warnings.append('Fee reversals at sampled balances');
   }
   const button=document.createElement('button');
   button.type='button';button.textContent=num(sat)+' sat';
   button.value=String(sat);button.dataset.detail=detail;
   button.onclick=()=>{$('afAmount').value=button.value;$('afAmount').onchange()};
   warnings.append(button);
  }
  if(!warnings.hidden)warnings.append(document.createElement('small'));
 }
 function showReversal(){
  const warnings=$('afReversals');
  if(warnings.hidden)return;
  const note=warnings.querySelector('small');
  note.textContent='';
  for(const button of warnings.querySelectorAll('button')){
   const selected=button.value===$('afAmount').value;
   button.setAttribute('aria-pressed',String(selected));
   if(selected)note.textContent=button.dataset.detail;
  }
  note.hidden=!note.textContent;
 }
 function graphOptions(q){
  const choices=view.quotes.filter(x=>!x.reason&&x.outbound!=null).sort((a,b)=>title(a).localeCompare(title(b)));
  $('afChannel').replaceChildren(...choices.map(x=>new Option(title(x),x.id)));
  $('afChannel').value=q.id;
  const previous=$('afAmount').value;
  $('afAmount').replaceChildren(new Option('No Payment',''),...q.points.map(([sat])=>new Option(num(sat),String(sat))));
  if(q.points.some(([sat])=>String(sat)===previous))$('afAmount').value=previous;
  else if(previous)$('afMetric').value='policy';
  graphChecks(q);draw();
 }
 $('afChannel').onchange=()=>{channel=$('afChannel').value;preview(true,true)};
 $('afClose').onclick=()=>{channel='';$('afGraph').hidden=true;renderRows()};
 $('afMetric').onchange=draw;
 $('afAmount').onchange=()=>{
  const metric=$('afMetric');
  if(!$('afAmount').value)metric.value='policy';
  else if(metric.value!=='realPpm')metric.value='fee';
  draw();
 };
 function draw(){
  const q=view.quotes.find(x=>x.id===channel);
  if(!q?.curve)return;
  showReversal();
  const amount=$('afAmount').selectedIndex-1;
  $('afFeeMetric').disabled=$('afRealPpmMetric').disabled=amount<0;
  if($('afMetric').selectedOptions[0].disabled)$('afMetric').value='policy';
  const plot=$('afPlot'),points=q.curve,live=points.findIndex(pt=>pt[0]===q.outbound);
  const metric=$('afMetric').value,bands=view.preview.progressive?view.band:[];
  const values={
   target:points.map(pt=>pt[1]),base:points.map(pt=>pt[2]),ppm:points.map(pt=>pt[3]),
   rank:q.curveRanks.map(ranks=>{
    if(amount>=0)return ranks[amount];
    const sorted=[...ranks].sort((a,b)=>a-b),mid=Math.floor(sorted.length/2);
    return sorted.length%2?sorted[mid]:(sorted[mid-1]+sorted[mid])/2;
   })
  };
  const before={};
  if(q.curveBefore){
   if(view.preview.baseAdjustment)before.base=q.curveBefore.map(pair=>pair[0]);
   if(view.preview.ppmAdjustment)before.ppm=q.curveBefore.map(pair=>pair[1]);
  }
  if(amount>=0){
   const sat=q.points[amount][0];
   const payment=(base,ppm)=>Number(feeMsat(base,ppm,sat))/1000;
   const realPpm=fee=>fee*1_000_000/sat;
   values.fee=points.map(([,,base,ppm])=>payment(base,ppm));
   values.realPpm=values.fee.map(realPpm);
   if(q.curveBefore){
    before.fee=q.curveBefore.map(([base,ppm])=>payment(base,ppm));
    before.realPpm=before.fee.map(realPpm);
   }
  }
  const lanes=metric==='policy'?[['rank','target'],['base'],['ppm']]:
   metric==='rates'?[['base'],['ppm']]:[[metric]];
  const labels={rank:'Percentile',target:q.anchors?'Reference':'Target',base:'Base · msat',ppm:'PPM',fee:'Fee · sat',realPpm:'Real PPM'};
  const x=i=>points[i][0]*10;
  const vertical=(r,color,dash='')=>'<path d="M'+r*10+' 2V98" stroke="'+color+'" stroke-dasharray="'+dash+'" vector-effect="non-scaling-stroke"/>';
  const grid=[6,50,94].map(h=>'<path d="M0 '+h+'H1000" stroke="var(--line)" vector-effect="non-scaling-stroke"/>').join('')+
   bands.map(r=>vertical(r,'var(--sub)','5 5')).join('')+vertical(q.outbound,'var(--chart-net,#326ac2)');
  const positions={};
  function lane(keys){
   const all=keys.flatMap(k=>values[k].concat(before[k]||[])),min=Math.min(...all),max=Math.max(...all);
   const primary=keys[0],format=v=>(primary==='target'||primary==='rank'?'P':'')+num(v);
   function series(k,original){
    const ys=(original?before[k]:values[k]).map(v=>max===min?50:6+88*(max-v)/(max-min));
    if(!original)positions[k]=ys;
    const style=original?' afBefore':before[k]?' afAfter':'';
    let path='M0 '+ys[0];
    for(let i=1;i<points.length;i++)path+=k==='target'?'L'+x(i)+' '+ys[i]:'H'+x(i)+'V'+ys[i];
    return '<path class="afSeries'+style+'" data-series="'+k+'" d="'+path+'" stroke="currentColor" fill="none" vector-effect="non-scaling-stroke"/>';
   }
   const paths=keys.map(k=>(before[k]?series(k,true):'')+series(k,false)).join('');
   return '<div class="afScale"><span>'+(min===max?'':format(max))+'</span><b>'+labels[primary]+
    '</b><span>'+format(min)+'</span></div><svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true">'+grid+paths+
    '<line y1="0" y2="100" stroke="var(--ink)" stroke-dasharray="3 4" vector-effect="non-scaling-stroke"/>'+
    keys.map(k=>'<path data-series="'+k+'" data-dot="'+k+'" stroke="currentColor" stroke-linecap="round" stroke-width="8" vector-effect="non-scaling-stroke"/>').join('')+'</svg>';
  }
  plot.classList.toggle('afStack',lanes.length>1);
  plot.innerHTML=lanes.map(lane).join('')+'<div class="afAxis">'+[0,25,50,75,100].map(r=>'<span style="left:'+r+'%">'+r+'</span>').join('')+'</div>';
  $('afCurrent').textContent='Current '+num(q.outbound)+'%';
  $('afLimits').hidden=!bands.length;
  $('afLimits').textContent='Thresholds '+bands.join(' / ')+'%';
  $('afRankNote').textContent=amount<0?'Market percentile is the median across '+q.points.length+' qualifying sizes. Ties count half.':
   'Market percentile is for the selected payment. Ties count half.';
  if(q.curveBefore)$('afRankNote').textContent+=' Fee values read original → adjusted.';
  if(lanes.some(keys=>before[keys[0]]))$('afRankNote').textContent+=' Dashed lines show original fees. Solid lines show adjusted fees.';
  const cursors=plot.querySelectorAll('line'),dots=plot.querySelectorAll('[data-dot]');
  const keys=['outbound','target','rank','base','ppm'];
  if(amount>=0)keys.push('fee','realPpm');
  const readings=keys.map(key=>{
   const label=document.createElement('b');
   if(positions[key])label.dataset.series=key;
   return label;
  });
  $('afValues').replaceChildren(...readings);
  let cursor=live;
  function show(i){
   cursor=Math.max(0,Math.min(points.length-1,i));
   const [r,p]=points[cursor];
   const compare=key=>(before[key]?num(before[key][cursor])+' → ':'')+num(values[key][cursor]);
   const reading=[num(r)+'% outbound',labels.target+' P'+num(p),'Market P'+num(values.rank[cursor]),
    compare('base')+' msat base'+adjustment(view.preview.baseAdjustment),
    compare('ppm')+' ppm'+adjustment(view.preview.ppmAdjustment)];
   if(amount>=0)reading.push(compare('fee')+' sat','Real PPM '+compare('realPpm'));
   readings.forEach((el,j)=>el.textContent=reading[j]);
   plot.setAttribute('aria-valuenow',r);
   plot.setAttribute('aria-valuetext',reading.join(', '));
   for(const line of cursors)for(const a of ['x1','x2'])line.setAttribute(a,x(cursor));
   for(const dot of dots){
    dot.setAttribute('d','M'+x(cursor)+' '+positions[dot.dataset.dot][cursor]+'h0');
   }
  }
  plot.onpointermove=plot.onpointerdown=e=>{
   const rect=plot.querySelector('svg').getBoundingClientRect(),r=100*(e.clientX-rect.left)/rect.width;
   show(points.reduce((best,pt,i)=>Math.abs(pt[0]-r)<Math.abs(points[best][0]-r)?i:best,0));
  };
  plot.onpointerleave=e=>{if(e.pointerType==='mouse')show(live)};
  plot.onkeydown=e=>{
   const dest={Home:0,End:points.length-1,ArrowLeft:cursor-1,ArrowRight:cursor+1,ArrowDown:cursor-1,ArrowUp:cursor+1,Escape:live};
   if(Object.hasOwn(dest,e.key)){e.preventDefault();show(dest[e.key])}
  };
  show(live);
 }
 function enter(){
  node=data?.node;serial++;view=null;channel='';waiting=previewing=false;clearTimeout(poll);
  $('afBody').inert=false;$('afGraph').hidden=true;$('afRows').replaceChildren();
  $('afSaved').replaceChildren();$('afSummary').replaceChildren();message('');
  $('afInputs').disabled=$('afPreview').disabled=$('afSave').disabled=$('afSwitch').disabled=true;
  $('afAmount').value='';$('afMetric').value='policy';
  $('afMode').textContent='Checking…';
  $('afTotals').replaceChildren();$('afStamp').textContent='Checking advertised policies…';
  $('afForce').disabled=true;$('afCancel').hidden=true;$('afProgress').textContent='';
 }
 function update(force=false){
  if(node!==data.node)enter();
  if(waiting)return;
  if(!view||(!changed(draft(),view.profile)&&(force||view.failed||Date.now()-view.at>120000)))preview(false,true);
  else if($('afBody').hidden)checkStatus();
 }
 function switchedOff(){
  toggleUI(false);
  if(!view?.profile.enabled)return;
  Object.assign(view.profile,{enabled:false,due:null});
  saved(view.profile);enabled();
  if(!changed(draft(),view.profile)){
   renderRows();message('Preview only · automation off.');
  }
 }
 return {enter,update,switchedOff};
})();

const competitionLabels={capital:'Capacity · sat',liquidity:'Est. liquidity · sat',cap25:'Cap P25',cap50:'Cap P50',cap75:'Cap P75',capRank:'Our cap percentile',prob25:'Prob P25',prob50:'Prob P50',prob75:'Prob P75',probRank:'Our prob percentile'};
function competitionFields(sat){
 return Object.fromEntries(Object.entries(competitionLabels).map(([k,label])=>[k+sat,label]));
}
for(const [k,label] of Object.entries(competitionLabels)){
 rateHints[k]=k==='capital'?'Total public channel capacity of eligible competing incoming policies.':k==='liquidity'?'Estimated incoming balance on directions able to carry this amount, assuming uniformly distributed balances.':
 (k.startsWith('cap')?'Weighted by advertised capacity. ':'Weighted by estimated availability, 1 minus payment divided by capacity. ')+
 (k.endsWith('Rank')?'Our effective fee percentile, ties count half. Summary uses the median channel percentile.':label.slice(-3)+' of effective incoming fees, in ppm including base.');
}
const marketGroups={
 flow:['Forwarding','Settled forwards',{earned:'Revenue',forwarded:'Forwarded',real:'Real ppm',forwards:'Forwards'},'real'],
 refill:['Rebalancing','Receiving channels',{moved:'Replenished',fees:'Fees paid',success:'Success',samples:'Settled samples',failed:'Failed'},'samples'],
 costs:['Liquidity costs','Settled parts',{cost:'Rebalance ppm',median:'Median ppm',p90:'P90 ppm',real:'Real ppm',net:'Net ppm'},'cost'],
 pricing:['Peer pricing — Variable fees (ppm)','Live · excludes base',{inbound:'In P50',outbound:'Out P50',lower:'In P25',upper:'In P75',weighted:'Weighted In',own:'Our ppm',rank:'Our percentile',offers:'In policies'},'inbound'],
 fixed:['Peer pricing — Base fees (msat)','Live · fixed only',{fixedinbound:'In P50',fixedoutbound:'Out P50',fixedlower:'In P25',fixedupper:'In P75',fixedweighted:'Weighted In',base:'Our base',fixedrank:'Our percentile',offers:'In policies'},'fixedinbound'],
 effective:['Effective market fees (ppm)','Live · base included',{},'effective100000'],
 competition:['Market liquidity and competition','Estimates · effective ppm',{},'prob50100000'],
 history:['Fee history','Hourly · 180-day retention',{count:'Snapshots',first:'First shown',last:'Last shown',change:'In change · ppm'},'at']
};
function sizeOptions(select,sizes,history=false){
 const options=(history?'<option value="pricing">Variable fees (ppm)</option><option value="fixed">Base fees (msat)</option>':'')+
  sizes.map(s=>`<option value="${s}">${history?'Effective ppm · ':''}${sizeLabel(s)}</option>`).join('');
 if(select.innerHTML===options)return;
 const old=select.value;
 select.innerHTML=options;
 select.value=[...select.options].some(o=>o.value===old)?old:history?'pricing':'100000';
}
function rateSummary(total,sizes){
 const cells=Object.keys(rateLabels);
 return '<span class="rateRow"><small>Payment</small>'+cells.map(k=>'<small>'+rateLabels[k]+guide(rateLabels[k],rateHints[k])+'</small>').join('')+'</span>'+
 sizes.map(s=>'<span class="rateRow"><strong>'+sizeLabel(s)+'</strong>'+cells.map(k=>'<b data-label="'+rateLabels[k]+'">'+marketValue(total[k+s],k+s)+'</b>').join('')+'</span>').join('');
}
let marketData=null,marketRequest=0;
const marketSort={};
$('marketGroups').innerHTML=Object.entries(marketGroups).map(([id,[label,tag,fields,order]])=>{
 marketSort[id]=[order,true];
 return `${marketHeadings[id]?'<h2 class="marketHeading">'+marketHeadings[id]+'</h2>':''}<details class="panel marketCard" id="mc-${id}">
 <summary><span class="mcHeader"><strong>${label}</strong><small>${tag}</small></span><span class="mcNumbers"></span></summary>
 <div class="mcBody">
 ${id==='effective'?'<form id="feeForm" class="marketTools"><label>Custom payment (sat) <input type="number" id="customSat" min="1" max="2100000000000000" step="1" required placeholder="250000"></label><button>Add amount</button><small role="status" id="sizeStatus"></small></form><div class="marketTools" id="savedSizes"></div><p class="feeNote">Track up to 20 custom amounts hourly. Removing an amount keeps past observations. No payment is sent.</p>':''}
 <div class="marketTools">
 ${id==='competition'?'<label>Payment <select id="competitionSize"></select></label><small>Cap weights by capacity. Prob assumes uniform balances. Actual liquidity is unknown.</small>':''}
 ${id==='effective'?'<label>By channel <select id="rateSize"></select></label>':''}
 ${id==='history'?'<label>Metric <select id="feeMetric"></select></label>':''}
 ${id==='history'?'<label>History for <select id="feeScope"><option value="">All peers</option></select></label>'+guide('History for','Select all peers or one channel to see locally saved pricing observations.')+'<small id="feeStep"></small>':
 '<input type="search" placeholder="Search alias or channel ID" aria-label="Search '+label+'">'+guide('Search','Filter this table by alias or short channel ID. Summary totals stay unchanged.')+'<label><input type="checkbox"> With activity</label>'+guide('With activity','Show channels with forwards or rebalance attempts during the selected period.')+
 '<small class="mcCount"></small>'}
 </div><div class="ecoScroll"><table aria-label="${label}"><thead></thead><tbody></tbody></table></div></div></details>`;
}).join('');
$('mc-history').previousElementSibling.insertAdjacentHTML('beforebegin',`
 <h2 class="marketHeading">Network-wide benchmark</h2>
 <details class="panel marketCard" id="networkFees">
 <summary><span class="mcHeader"><strong>Network-wide pricing</strong><small>Active public directions · effective ppm</small></span><span class="mcNumbers" id="networkLive"></span></summary>
 <div class="mcBody">
 <div class="marketTools"><label>Payment <select id="networkSize"></select></label><small id="networkWindow"></small></div>
 <p class="feeNote">Includes the entire public graph visible to this node. Weighted prices use the square root of capacity times estimated availability. Simple Fees uses competitors into each peer. The network benchmark is for comparison only.</p>
 <div class="ecoScroll"><table aria-label="Network pricing history"><thead></thead><tbody></tbody></table></div>
 </div></details>`);
const networkHelp={
 Payment:'Payment amount in sat used to convert base and variable fees to a single effective ppm rate.',
 Observed:'Local time of the saved sample. Daily history shows the last observation of each day.',
 'Weighted P25':'Effective ppm at the lower quarter of market weight. Larger channels with more estimated availability carry more weight.',
 'Weighted P50':'Weighted median effective ppm, including the base fee at the selected size.',
 'Weighted P75':'Effective ppm where cumulative weight reaches 75% of the market, ordered from cheapest to highest.',
 'Unweighted P50':'Median effective ppm when each eligible channel direction counts equally.',
 'Eligible policies':'Active public channel directions whose advertised limits permit this amount. Actual liquidity is unknown.',
 'Weighted nodes':'Distinct source nodes contributing positive weight at this size. Multiple channels from one source count once.',
 'Effective nodes':'Equivalent number of equally weighted sources. A smaller value means a few nodes dominate the benchmark.'
};
const networkFields={p25:'Weighted P25',p50:'Weighted P50',p75:'Weighted P75',median:'Unweighted P50',policies:'Eligible policies',nodes:'Weighted nodes',effective:'Effective nodes'};
function networkPrices(){
 if(!marketData)return;
 const {network:now={}}=marketData.market,{points=[],step}=marketData.networkSeries||{};
 const sizes=new Set([...standardSizes,...(marketData.market.custom||[])]);
 for(const point of points)for(const k of Object.keys(point))if(/^\d+$/.test(k))sizes.add(Number(k));
 const select=$('networkSize');
 sizeOptions(select,[...sizes].sort((a,b)=>a-b));
 const size=select.value,labels=Object.entries(networkFields);
 $('networkLive').innerHTML='<span><small>Payment'+explain('Payment',networkHelp)+'</small><b>'+sizeLabel(Number(size))+'</b></span>'+labels.map(([k,label])=>'<span><small>'+label+explain(label,networkHelp)+'</small><b>'+num(now[size]?.[k])+'</b></span>').join('');
 $('networkWindow').textContent=(step===86400?'Daily closing samples':'Hourly samples')+' · '+$('marketDays').selectedOptions[0].textContent;
 const table=$('networkFees').querySelector('table');
 table.tHead.innerHTML='<tr><th>Observed</th>'+labels.map(([,label])=>'<th>'+label+'</th>').join('')+'</tr>';
 guideHeaders(table.tHead.rows[0].cells,networkHelp);
 table.tBodies[0].innerHTML=points.map(p=>'<tr><td>'+ecoTime(p.at)+'</td>'+labels.map(([k])=>'<td>'+num(p[size]?.[k])+'</td>').join('')+'</tr>').join('')||'<tr><td colspan="8">History starts at the next hourly observation.</td></tr>';
}
$('networkSize').onchange=networkPrices;
async function saveFeeSize(sat,remove=false){
 const node=data.node;
 $('sizeStatus').textContent='Saving…';
 try{
  await call('fee_size',{node,sat,remove});
  if(data?.node!==node)return;
  $('sizeStatus').textContent=remove?'Removed':'Saved';
  if(!remove)$('customSat').value='';
  await loadMarket();
  if(!remove&&marketData?.market?.custom?.includes(sat)){$('rateSize').value=String(sat);$('rateSize').onchange()}
 }catch(e){$('sizeStatus').textContent=e.message}
}
$('feeForm').onsubmit=e=>{
 e.preventDefault();
 const sat=$('customSat').valueAsNumber;
 if(standardSizes.includes(sat)){$('sizeStatus').textContent='Already tracked as a standard amount.';return}
 if(marketData?.market.custom?.includes(sat)){$('sizeStatus').textContent='Already tracked.';return}
 saveFeeSize(sat);
};
$('savedSizes').onclick=e=>{
 const button=e.target.closest('button[data-remove-size]');
 if(button)saveFeeSize(Number(button.dataset.removeSize),true);
};
$('rateSize').onchange=()=>{marketSort.effective=['effective'+$('rateSize').value,true];marketTable('effective')};
$('competitionSize').onchange=()=>{marketSort.competition=['prob50'+$('competitionSize').value,true];marketTable('competition')};
$('feeMetric').onchange=()=>{marketSort.history=['at',true];marketTable('history')};
for(const id of ['safety','balance','subset','policy','batch','feePreview','feeReset','feeSave','feeForce']){
 const button=$(id),label={safety:'Safe Mode',balance:'Rebalance all',subset:'Rebalance selected',policy:'Edit fees',batch:'Review batch'}[id]||button.textContent;
 const group=document.createElement('span');
 group.className='guidedAction';
 button.before(group);
 group.append(button,fragment(explain(label,sectionHelp)));
}
describeSections(document.querySelector('main'));
describeFields(document.querySelector('main'));
$('group').insertAdjacentHTML('afterend',guide('Settings filter','Filter by availability, application time or pending changes. Safe Mode can lock advanced options.'));
$('restart').insertAdjacentHTML('afterend',guide('Restart node','Applies startup changes and temporarily interrupts node services. Review pending changes first.'));
$('sort').parentElement.insertAdjacentHTML('beforeend',guide('Sort by','Choose a column and reverse the order with the arrow. Sorting includes all matching pages.'));
$('nextExecution').before(fragment(explain('Next scheduled execution')));
function marketValue(v,k){
 if(v==null)return '—';
 if(['moved','fees','forwarded','earned'].includes(k))return amount(v);
 if(['first','last','at'].includes(k))return ecoTime(v);
 return (k==='change'&&v>0?'+':'')+num(v)+((['rank','fixedrank','success'].includes(k)||/^(rate|cap|prob)Rank/.test(k))?'%':'');
}
function marketTable(id){
 if(!marketData)return;
 const box=$('mc-'+id),history=id==='history',live=['pricing','fixed','effective','competition'].includes(id);
 const {points,count}=marketData.series,first=points.at(-1),last=points[0];
 const custom=marketData.market.custom||[];
 const sizes=standardSizes.concat(custom).sort((a,b)=>a-b);
 if(id==='competition'){
  sizeOptions($('competitionSize'),sizes);
  const sat=$('competitionSize').value;
  box.querySelector('.mcHeader>small').textContent=sizeLabel(Number(sat))+' · effective ppm';
  if(!Object.hasOwn(competitionFields(sat),marketSort.competition[0])&&marketSort.competition[0]!=='name')marketSort.competition=['prob50'+sat,true];
 }
 if(id==='effective'){
  sizeOptions($('rateSize'),sizes);
  const buttons=custom.map(s=>`<button type="button" data-remove-size="${s}">Remove ${sizeLabel(s)}</button>`).join('');
  if($('savedSizes').innerHTML!==buttons)$('savedSizes').innerHTML=buttons;
  if(!Object.hasOwn(rateFields($('rateSize').value),marketSort.effective[0])&&marketSort.effective[0]!=='name')marketSort.effective=['effective'+$('rateSize').value,true];
 }
 if(history){
  const amounts=new Set(sizes);
  for(const point of points)for(const k of Object.keys(point))if(/^effective\d+$/.test(k))amounts.add(Number(k.slice(9)));
  sizeOptions($('feeMetric'),[...amounts].sort((a,b)=>a-b),true);
 }
 const metric=$('feeMetric').value;
 const incomingKey=metric==='fixed'?'fixedinbound':metric==='pricing'?'inbound':'effective'+metric;
 const fields=history?{...marketGroups.history[2],change:'In change · '+(metric==='fixed'?'msat':'ppm')}:
  id==='competition'?competitionFields($('competitionSize').value):id==='effective'?rateFields($('rateSize').value):marketGroups[id][2];
 const summary=history?{count,first:first?.at,last:last?.at,
  change:count>1&&first[incomingKey]!=null&&last[incomingKey]!=null?last[incomingKey]-first[incomingKey]:null}:live?marketData.market.total:marketData.total;
 box.querySelector('.mcNumbers').innerHTML=id==='effective'?rateSummary(summary,sizes):Object.entries(fields).map(([k,label])=>
  `<span><small>${label}${guide(label,feeHint(k))}</small><b>${marketValue(summary[k],k)}</b></span>`).join('');
 if(!box.open)return;
 const [key,desc]=marketSort[id];
 let rows;
 if(history){
  rows=points.slice();
  $('feeStep').textContent=marketData.series.step===3600?'Hourly observations':'Last observation each UTC day';
  $('feeStep').textContent+=' · — means unavailable or unrecorded';
 }else{
  const term=box.querySelector('input[type=search]').value.toLowerCase().trim();
  const active=box.querySelector('input[type=checkbox]').checked;
  rows=marketData.records.filter(c=>(!live||c.live)&&(!active||c.samples||c.failed||c.forwards)&&
   (c.name+' '+c.scid).toLowerCase().includes(term));
  box.querySelector('.mcCount').textContent=rows.length+' channel records';
 }
 rows.sort((a,b)=>{
  const x=a[key],y=b[key];
  return x==null||y==null?Number(x==null)-Number(y==null):(desc?-1:1)*(typeof x==='string'?x.localeCompare(y):x-y);
 });
 const columns=history?(marketGroups[metric]?.[2]||{...rateFields(metric),...competitionFields(metric)}):fields;
 box.querySelector('thead').innerHTML='<tr>'+Object.entries(history?{at:'Observed',...columns}:{name:'Channel',...columns}).map(([k,label])=>
  `<th aria-sort="${k===key?(desc?'descending':'ascending'):'none'}"><button data-market="${k}">${label}${k===key?(desc?' ↓':' ↑'):''}</button>${guide(label,feeHint(k))}</th>`).join('')+'</tr>';
 box.querySelector('tbody').innerHTML=rows.map(c=>'<tr><td>'+(history?ecoTime(c.at):
  '<b>'+esc(c.name)+'</b><small>'+esc(c.scid)+'</small>')+'</td>'+
  Object.keys(columns).map(k=>'<td>'+marketValue(c[k],k)+'</td>').join('')+'</tr>').join('')||
  `<tr><td colspan="${1+Object.keys(columns).length}">${history?'No samples in this period':'No matching channels'}</td></tr>`;
}
for(const id of Object.keys(marketGroups)){
 const box=$('mc-'+id);
 box.ontoggle=()=>{
  if(id==='history'&&!box.open&&$('feeScope').value){$('feeScope').value='';loadMarket();return}
  marketTable(id);
 };
 box.oninput=e=>{if(e.target.tagName==='INPUT'&&e.target.id!=='customSat')marketTable(id)};
 box.onclick=e=>{
  const k=e.target.dataset.market;
  if(!k)return;
  const [key,descending]=marketSort[id];
  marketSort[id]=[k,k===key?!descending:k!=='name'];marketTable(id);
 };
}
async function loadMarket(){
 const ticket=++marketRequest,node=data.node;
 const current=()=>ticket===marketRequest&&tab==='statistics'&&data?.node===node;
 const days=Number($('marketDays').value),mode=$('marketSource').value,channel=$('feeScope').value;
 if(marketData?.node!==node){$('savedSizes').replaceChildren();$('customSat').value='';$('sizeStatus').textContent=''}
 if(marketData?.node!==node||marketData.days!==days||marketData.mode!==mode||marketData.channel!==channel){
  marketData=null;
  for(const el of $('marketGroups').querySelectorAll('thead,tbody,.mcNumbers,.mcCount,#feeStep'))el.replaceChildren();
  $('marketState').textContent='Checking retained history…';
 }
 try{
  const result=await call('market_statistics',{node,days,mode,channel});
  if(!current())return;
  const byId=new Map(result.channels.map(c=>[c.scid,c]));
  const live=new Map(result.market.rows.map(c=>[c.id,c]));
  const records=data.channels.filter(c=>!c.closure).map(c=>{
   const stats=c.scid?byId.get(c.scid):null;
   byId.delete(c.scid);
   return {samples:0,failed:0,forwards:0,earned:0,forwarded:0,moved:0,fees:0,...stats,...live.get(c.id),
    id:c.id,live:true,name:alias(c),scid:c.scid||short(c.id)};
  });
  const choices=records.map(c=>[c.id,c.name+' · '+c.scid]).sort((a,b)=>a[1].localeCompare(b[1]));
  for(const [id,scid] of result.archived)if(!live.has(id))choices.push([id,'Historical · '+(scid||short(id))]);
  if(channel&&!choices.some(([id])=>id===channel))choices.push([channel,short(channel)]);
  const options='<option value="">All peers</option>'+choices.map(([id,label])=>`<option value="${esc(id)}">${esc(label)}</option>`).join('');
  if($('feeScope').innerHTML!==options){$('feeScope').innerHTML=options;$('feeScope').value=channel}
  for(const c of byId.values())records.push({...c,name:c.scid==='Unattributed'?'Unknown channel':'Historical ID'});
  marketData={...result,node,days,mode,channel,records};
  $('marketState').textContent=ecoTime(result.at)+' · '+result.approximate+' attempts dated by run · '+result.unknown+' incomplete attempts excluded · '+result.skipped+' unusable forwards';
  networkPrices();
  for(const id of Object.keys(marketGroups))marketTable(id);
 }catch(e){if(current())$('marketState').textContent=(marketData?'Showing previous results. ':'')+e.message}
}
$('marketDays').onchange=$('marketSource').onchange=$('feeScope').onchange=loadMarket;
function forwardSummary(){
 const panel=$('forwarding');
 panel.hidden=!channels();
 if(panel.hidden)return;
 const attempts=Object.values(data.forwards).reduce((a,b)=>a+b,0),settled=data.forwards.settled||0;
 const {volume,revenue}=data.routing||{};
 const realFee=volume>0?(100*revenue/volume).toLocaleString('en-US',{maximumSignificantDigits:6})+'%':'—';
 const metrics=[['Routing revenue',amount(data.routing?.revenue)],['Forwarded volume',amount(data.routing?.volume)],
  ['Real fee',realFee],['Real ppm',num(realPpm(revenue,volume))],['Settled',num(settled)],['Attempts',num(attempts)],['Success rate',attempts?(100*settled/attempts).toFixed(2)+'%':'—']];
 panel.innerHTML='<div class="kicker"><h3>Aggregate Statistics</h3><small>All channels · '+(data?.caps?.lnd?'LND settlements and locally observed failures':'Retained CLN history')+'</small></div>'+
  '<div class="forwardMetrics">'+metrics.map(([label,value])=>`<div><small>${label}${explain(label)}</small><b>${value}</b></div>`).join('')+'</div>';
 describeSections(panel);
}
const retryWindows=[30,120,600];
let retryPeer=null;
function pollRecovery(){
 const r=retryPeer;
 if(!r)return;
 const c=data.channels.find(c=>c.id===r.id&&c.peer===r.peer);
 if(tab!=='problems'||$('problems').hidden||data.node!==r.node||!c||c.online||c.closure||c.inflight||c.state!=='CHANNELD_NORMAL'||Date.now()>r.end||
    !(c.can_reconnect||(data.caps.connect&&!data.excluded.includes(c.peer)))){
  retryPeer=null;return;
 }
 if(document.hidden||$('dialog').open||block()||Date.now()<r.due)return;
 r.index++;
 if(r.index===retryWindows.length)retryPeer=null;
 else r.due=Date.now()+retryWindows[r.index]*1000;
 connectPeer(c);
}
function recoveryDetails(c){
 if(!c||data.caps.lnd||c.closure||c.state!=='CHANNELD_NORMAL'||c.delay==null)return '';
 return (c.earliest_expiry&&!c.pending_transfer?line('Earliest HTLC expiry',num(c.earliest_expiry)+' · '+num(Math.max(0,c.earliest_expiry-data.height))+' blocks remaining'):'')+
  line('Latest commitment fee',amount(c.commitment_fee))+
  line('Local delay after unilateral confirmation',num(c.delay)+' blocks')+
  '<p>Keep CLN and the chain backend online. The commitment fee excludes sweeps and fee bumps. HTLCs may take longer to resolve.</p>'+
  (c.force_block?'<p>'+esc(c.force_block)+'</p>':'');
}
function recoveryHistory(r){
 return '<article class="panel problem"><h3>On-chain recovery · '+esc(r.scid)+'</h3>'+
  (r.txid?'<code>'+esc(r.txid)+'</code>':'')+
  (r.confirmed?line('Funding spend confirmed',num(r.confirmed))+
   (r.local_commitment?line('Local commitment delay',num(Math.max(0,r.confirmed+r.delay-data.height))+' blocks remaining'):'')+
   line('Verified wallet receipts to date',amount(r.receipts))+
   line('Still unspent and unreserved',amount(r.available))+
   '<p>Receipts can be partial. Batched sweeps may be missing. Check Treasury for spendable outputs.</p>':
   '<p>Waiting for a confirmed funding spend. Do not retry.</p>')+'</article>';
}
function problemRows(){
 const issues=[];
 if(!data.sync)issues.push({title:'Chain synchronization unverified',note:'Check your node and chain backend before funding or rebalancing.',tab:'settings'});
 const kinds={open:'Channel opening',splice:'Splice',balance:'Rebalance',shift:'Rebalance',close:'Channel close',fees:'Fee update'};
 for(const op of data.operation_issues||[]){
  if(data.liveRun?.id===op.id)continue;
  const impact={blocking:'New channel and payment requests paused',queued:'Splice groups queued',isolated:'Affected peers unavailable',activation:'Awaiting activation'}[op.scope];
  issues.push({op,title:kinds[op.kind]||'Pending operation',impact,note:op.message||'Waiting for native confirmation.',tab:'treasury'});
 }
 if(data.pending&&!data.liveRun&&!data.operation_issues?.length)issues.push({title:'Operation awaiting confirmation',note:data.hold||'Check recent operations before retrying.',tab:'treasury'});
 for(const c of data.channels){
  if(c.closure==='settled')continue;
  const h=c.pending_transfer;
  if(h&&c.closure)issues.push({c,title:'Rebalance awaiting on-chain settlement',note:'CLN is tracking this local force close. Zeus excludes the peer while the payment is pending. Other eligible channels remain available.'});
  else if(h)issues.push({c,title:'Rebalance pending',note:'The self-invoice expired. CLN still holds the outgoing payment. Zeus excludes this peer and checks the outcome automatically. Do not resend the payment.'});
  else if(c.quarantined)issues.push({c,title:'Peer blocked',note:'A local protection rule excludes this peer. Review the local protection settings before resuming activity.'});
  else if(c.closure||c.inflight||c.state!=='CHANNELD_NORMAL')issues.push({c,title:c.closure?'Settlement pending':c.inflight?'Funding change in progress':'Channel unavailable',note:c.closure?'Keep the chain backend online and check the funding spend and wallet settlement. Do not repeat the close.':
   c.state==='CLOSINGD_SIGEXCHANGE'?'The peers are exchanging closing signatures. Keep the node online and check peer connectivity. Do not repeat the close.':
   c.inflight||c.state?.includes('AWAITING')?'Check the funding transaction and peer connectivity. Wait for confirmation and lock-in before changing this channel.':
   'Check the channel state and peer connection on the node. Refresh after the native operation finishes.'});
  else if(!c.online)issues.push({c,title:'Peer disconnected',note:'The peer is disconnected. Check its availability or try reconnecting.',connect:true});
  else if(c.splice_hold)issues.push({c,title:'Splice cooldown',note:holdText(c.splice_hold)});
 }
 return issues;
}
function showProblems(issues){
 const panel=$('problems');
 $('subtitle').textContent=issues.length?'Review current issues and available actions':'No current issues detected';
 const priority=item=>item.op?3:item.c?.pending_transfer?2:item.c?0:1;
 const sorted=issues.slice().sort((a,b)=>priority(b)-priority(a));
 panel.innerHTML='<div class="problemActions"><button id="checkProblems">Check again</button><button id="manageRouting">Manage auto rebalancing</button></div>'+
 sorted.map(({c,title,note,connect,tab,op,impact},i)=>{
  const h=c?.pending_transfer;
  return `<article class="panel problem"><div class="kicker"><h3>${esc(c?alias(c):title)}</h3><span class="channel-warning">${c?esc(title):esc(impact||'Node')}</span></div>
  ${op?`<small>${esc(op.phase||'pending')} · ${esc(new Date(op.created*1000).toLocaleString())} · ${esc(op.id)}</small>
   ${op.references.length?`<p>${op.references.map(esc).join('<br>')}</p>`:''}
   ${op.txid?`<small>Transaction · ${esc(op.txid)}</small>`:''}`:''}
  ${c?`<small>${esc(c.scid||short(c.peer))} · ${channelState(c,true)} · ${c.online?'Connected':'Disconnected'}</small>`:''}
  <p>${esc(note)}</p>
  ${op?`<p>${esc(op.next_step)}</p><small>Rechecked on refresh. No need to resubmit.</small>`:''}
  ${h?line('Payment',amount(h.amount))+line('Submitted',esc(new Date(h.created*1000).toLocaleString()))+line('Outgoing HTLC',esc(h.state))+line('Expiry block',num(h.expiry)+' · '+(h.expiry>data.height?num(h.expiry-data.height)+' blocks remaining':'Awaiting resolution'))+(c.closure?'<p>Keep CLN and the chain backend online. Do not retry this payment.</p>':'<p>Expiry can trigger an on-chain close. A reconnect may allow CLN to resolve the payment without closing.</p>'):''}
  ${recoveryDetails(c)}
  <div class="problemActions"><button data-inspect="${i}">${c?'View channel':tab==='settings'?'Node settings':'Recent operations'}</button>
  ${c?.can_reconnect||(connect&&data.caps.connect&&!data.excluded.includes(c.peer))?`<button data-reconnect="${i}" ${block()?'disabled':''}>Reconnect</button>
  ${!data.caps.lnd&&c.state==='CHANNELD_NORMAL'&&!c.inflight?`<button data-retry="${i}" ${retryPeer&&retryPeer.id!==c.id?'disabled':''}>${retryPeer?.id===c.id?'Stop retries · '+(3-retryPeer.index)+' left':'Enable auto reconnect'}</button>`:''}`:''}
  ${c?.close_block===null?`<button data-close="${i}" ${block()||!data.sync?'disabled':''}>Review cooperative close</button>`:''}
  ${c?.force_block===null?`<button data-force="${i}" class="channel-warning" ${block()||!data.sync?'disabled':''}>Review force close</button>`:''}</div></article>`;
 }).join('');
 panel.insertAdjacentHTML('beforeend',(data.recoveries||[]).map(recoveryHistory).join(''));
 panel.querySelectorAll('[data-retry]').forEach(b=>b.onclick=()=>{
  const c=sorted[b.dataset.retry].c;
  if(retryPeer){retryPeer=null;showProblems(issues);return}
  if(block()||!confirm('Try reconnecting to '+alias(c)+' after 30 seconds, then 2 and 10 minutes? Only while Problems is visible. Leaving this tab cancels future tries. No payments or closures.'))return;
  retryPeer={id:c.id,peer:c.peer,node:data.node,index:0,due:Date.now()+30000,end:Date.now()+1200000};
  showProblems(issues);
 });
 panel.querySelectorAll('[data-force],[data-close]').forEach(b=>b.onclick=()=>{
  if(block()||!data.sync)return;
  retryPeer=null;
  const force=b.hasAttribute('data-force'),c=sorted[b.dataset.force??b.dataset.close].c;
  request('review',{args:{kind:'close',id:c.id,...(force?{force:true}:{})}});
 });
 $('checkProblems').onclick=refresh;
 $('manageRouting').onclick=()=>switchTab('automation');
 panel.querySelectorAll('[data-inspect]').forEach(b=>b.onclick=()=>{
  const {c,tab:target,op}=sorted[b.dataset.inspect];
  if(!c){
   switchTab(target);
   const receipt=op&&Array.from($('treasury').querySelectorAll('[data-receipt]')).find(el=>el.dataset.receipt===op.id);
   if(receipt){receipt.open=true;receipt.querySelector('summary').focus();receipt.scrollIntoView({block:'center'})}
   return;
  }
  switchTab('channels');$('search').value=c.scid||c.peer;expanded.add(c.id);table();
 });
 panel.querySelectorAll('[data-reconnect]').forEach(b=>b.onclick=()=>{
  const c=sorted[b.dataset.reconnect].c;
  if(block()||(!c.can_reconnect&&data.excluded.includes(c.peer)))return;
  switchTab('channels');$('search').value=c.scid||c.peer;table();connectPeer(c);
 });
}

function displayRun(){
 const run=data.liveRun,detail=tab==='automation';
 $('runNotice').hidden=!run||detail;
 $('viewRun').hidden=!document.documentElement.classList.contains('advanced');
 $('liveRun').hidden=!run||!detail;
 if(!run||!detail)return;
 $('liveMode').textContent='Auto Rebalance in progress · '+run.mode;
 $('runClock').textContent=Math.floor(run.elapsed/60)+'m '+String(run.elapsed%60).padStart(2,'0')+'s elapsed';
 const metrics=[['Round',run.cycle?run.cycle+' / '+run.rounds:'Planning'],['Attempts',num(run.attempts)],
  ['Settled',num(run.successes)],['Failed',num(run.failures)],['Moved',amount(run.moved)],['Fees',amount(run.fee)]];
 $('runMetrics').innerHTML=metrics.map(([label,value])=>`<div><small>${label}</small><b>${value}</b></div>`).join('');
 $('runNote').textContent='Manual channel changes resume after the run unless a payment needs verification.';
}
$('viewRun').onclick=()=>switchTab('automation');
let pollingRun=false;
setInterval(async()=>{
 const current=data;
 if(!current?.liveRun||tab!=='automation'||document.hidden||pollingRun||reading||busy||!token)return;
 pollingRun=true;
 try{
  const {live}=await call('progress',{id:current.liveRun.id});
  if(data!==current||tab!=='automation')return;
  if(!live){await refresh();return}
  current.liveRun=live;displayRun();
 }catch{if(data===current)$('runNote').textContent='Progress update unavailable. Waiting for the next refresh.'}
 finally{pollingRun=false}
},3000);
function render(){
 modeButton();
 if(!data){showOffline();return}
 evidenceProfile(data.node);decisionBriefStatus();
 displayRun();
 const items=channels()?data.channels:data.peers;
 $('title').textContent={treasury:'Treasury',channels:'Our channels',nodes:'Available nodes',settings:'Node Settings',system:'System',automation:'Auto Rebalance',autoFees:'Auto Fees',fullAuto:'Full Auto',records:'Data',statistics:'Statistics',map:'Network Map',problems:'Problems'}[tab];
 $('title').insertAdjacentHTML('beforeend',explain($('title').textContent,sectionHelp));
 forwardSummary();
 $('subtitle').textContent=tab==='treasury'?'Wallet balances and directional liquidity':channels()?
   items.filter(c=>!c.closure).length+' channels · '+(items.some(c=>c.closure)?items.filter(c=>c.closure).length+' on-chain · ':'')+items.filter(c=>c.usable).length+' operational':
   items.length+' peers without a channel · '+items.filter(p=>p.online).length+' connected';
 $('version').textContent=(data?.caps?.lnd?'Lightning Fork (LND) · ':'Core Lightning · ')+data.version;$('identity').textContent=short(data.node);$('identity').title=data.node;
 const treasury=tab==='treasury',prefs=tab==='settings';
 $('settings').hidden=!prefs;
 $('systemPage').hidden=tab!=='system';
 $('automation').hidden=tab!=='automation';
 $('treasury').hidden=!treasury;$('tablePage').hidden=treasury||prefs||tab==='system'||tab==='automation'||tab==='autoFees'||tab==='fullAuto'||tab==='statistics'||tab==='records'||tab==='map'||tab==='problems';
 pluginPanels();
 $('autoFees').hidden=tab!=='autoFees';
 $('fullAuto').hidden=tab!=='fullAuto';
 document.querySelector('[data-tab="fullAuto"]').textContent=data.fullAutoReserved?'Full Auto · Reserved':'Full Auto';
 $('bossLock').hidden=!data.fullAutoReserved||!['autoFees','automation'].includes(tab);
 $('market').hidden=tab!=='statistics';
 $('records').hidden=tab!=='records';
 $('networkMap').hidden=tab!=='map';
 $('problems').hidden=tab!=='problems';
 const issues=problemRows();
 document.querySelector('[data-tab="problems"]').textContent='Problems'+(issues.length?' · '+issues.length:'');
 if(tab==='system'){$('subtitle').textContent='Updates, backups, recovery and integrations';return}
 if(tab==='problems'){showProblems(issues);return}
 if(tab==='records'){
  $('subtitle').textContent=recordKind==='inventory'?'Observability · UTC':'Settled activity · 180-day history · Local time';
  if(recordNode!==data.node){recordNode=data.node;restoreHistorySettings();$('recordScope').replaceChildren(new Option('All peers',''));recordPage=1;recordUntil=null;recordKey=''}
  loadRecords();return;
 }
 if(tab==='map'){
  if(candidateOwner!==data.node){
   candidateOwner=data.node;mapCandidates.clear();mapPicked.clear();expandOpen(false);
   $('mapPickNotice').hidden=true;
  }
  for(const id of ['balance','policy','subset'])$(id).hidden=true;
  table();networkMap.open();return;
 }
 if(tab==='autoFees'){
  $('subtitle').textContent='Automations · Advertised forwarding fees';
  advancedFees.update();
  if(!feeView||feeView.node!==data.node||(!feeEdited()&&Date.now()-feeView.at>120000))showFees(false,false,true);
  return;
 }
 if(tab==='fullAuto'){
  $('subtitle').textContent='Automations · Core Lightning node management';fullAuto.update();return;
 }
 if(tab==='statistics'){
  $('subtitle').textContent='Automations · Forwarding revenue and liquidity costs';
  loadMarket();return;
 }
 if(tab==='automation'){
  $('subtitle').textContent='Automations · All eligible channels';
  showProfile();
  loadAutoStats();
  if(data.advancedMode)ecoBadge(data.advancedMode);
  if($('economic').open) economic();
  for(const panel of document.querySelectorAll('.runLog[open]'))loadAttempts(panel,Number(panel.dataset.page||1));
  return;
 }
 if(prefs){preferences();buttons();return}
 if(treasury){receive();return}
 for(const id of ['balance','policy','subset'])$(id).hidden=!channels();
 for(const k of picked.keys())if(!items.some(x=>idOf(x)===k))picked.delete(k);
 table();
 $('activity').innerHTML=historyHtml();describeSections($('activity'));
}
const apiTools=(()=>{
 const local=location.hostname==='127.0.0.1';
 document.querySelector('[data-system="api"]').hidden=!local;
 $('apiUrl').textContent=location.origin+'/api/v1/';
 $('apiConfig').textContent=JSON.stringify({mcpServers:{zeus:{command:'python3',args:['-IBS','/absolute/path/zeus_mcp.py','--port',location.port||'80','--key-file','/absolute/path/zeus.key']}}},null,2);
 for(const id of ['apiUrl','apiConfig','apiSecret'])$(id+'Copy').onclick=()=>copyText(id,id+'Copy');
 let generation=0,working=false;
 function wipe(){
  $('apiSecret').textContent='';
  $('apiOnce').hidden=true;
  $('apiSecretCopy').textContent='Copy key';
 }
 function leave(){
  generation++;wipe();
  $('apiMessage').textContent='';
  $('apiMode').value='read';
  $('apiLabel').value='';
  $('apiList').replaceChildren();
 }
 function list(keys){
  $('apiList').replaceChildren();
  if(!keys.length)$('apiList').textContent='No active keys.';
  for(const key of keys){
   const row=document.createElement('div'),label=document.createElement('span'),remove=document.createElement('button');
   row.className='sysRow';
   label.textContent=key.label+' · '+(key.mode==='read'?'Read-only':'Full control')+' · '+new Date(key.created*1000).toLocaleString();
   remove.textContent='Revoke';
   remove.onclick=()=>{
    if(confirm('Revoke access for '+key.label+'? Running jobs will continue.'))execute('revoke',{id:key.id});
   };
   row.append(label,remove);$('apiList').append(row);
  }
 }
 async function execute(operation,fields={}){
  if(working||!local)return;
  working=true;
  const current=generation;
  $('apiMessage').textContent='';
  $('apiCreate').disabled=true;
  try{
   if(operation==='schema'){
    const spec=await call('api_keys',{operation});
    if(current!==generation)return;
    const a=document.createElement('a');
    a.href=URL.createObjectURL(new Blob([JSON.stringify(spec,null,2)],{type:'application/json'}));
    a.download='zeus-openapi.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
    return;
   }
   if(operation!=='list'){
    const result=await call('api_keys',{operation,...fields});
    if(current!==generation)return;
    wipe();
    if(operation==='create'){
     $('apiSecret').textContent=result.token;
     $('apiOnce').hidden=false;
     $('apiLabel').value='';$('apiMode').value='read';
    }
   }
   const result=await call('api_keys',{operation:'list'});
   if(current===generation)list(result.keys);
  }catch(e){if(current===generation)$('apiMessage').textContent=e.message}
  finally{
   working=false;$('apiCreate').disabled=false;
   if(current!==generation&&!$('sysApi').hidden&&!$('systemPage').hidden)execute('list');
  }
 }
 $('apiDismiss').onclick=wipe;
 $('apiSchema').onclick=()=>execute('schema');
 $('apiCreate').onclick=()=>{
  const mode=$('apiMode').value,label=$('apiLabel').value.trim();
  if(!label){$('apiLabel').focus();$('apiMessage').textContent='Enter a key name.';return}
  if(mode==='full'&&!confirm('Full control can disable Safe Mode, spend funds, change settings and start automations. Grant this access?'))return;
  execute('create',{label,mode,confirm:mode==='full'});
 };
 window.addEventListener('pagehide',leave);
 return {leave,load:()=>execute('list')};
})();

function pluginPanels(){
 const labels={below:'Below band',inside:'In band',above:'Above band',local_percent:'Local balance',channels:'Channels',peers:'Peers',online:'Online'};
 const rows=(data.plugin_panels||[]).filter(p=>p.slot===tab);
 $('pluginPanels').hidden=!rows.length;
 $('pluginPanels').innerHTML=rows.map(p=>`<section class="panel pluginCard">
 <div class="pluginLine"><h2>${esc(p.name)}</h2><small>Plugin · ${num(p.threshold)}–${100-p.threshold}% local</small></div>
 <div class="pluginValues">${Object.entries(p.values).map(([k,v])=>`<div><small>${esc(labels[k])}</small><b>${num(v)}${k==='local_percent'&&v!=null?'%':''}</b></div>`).join('')}</div></section>`).join('');
}
const dashboardPlugins=(()=>{
 const slots={autoFees:'Auto Fees',automation:'Auto Rebalance',statistics:'Statistics',records:'Data',map:'Network Map',treasury:'Treasury'};
 const url='https://raw.githubusercontent.com/EarthSkyman/zeus-control-plugins/main/catalog.json';
 let current,owner,working=false;
 const notice=text=>$('pluginNotice').textContent=text;
 function paint(){
  const runner=current.runner;
  const isolation=runner?.isolated?'Isolation check passed':runner?.reason==='missing_libseccomp'?
   'Isolation unavailable · libseccomp2 missing':'Isolation check unavailable';
  $('pluginRunner').textContent='Executable plugins disabled · '+isolation;
  $('pluginRows').innerHTML=current.plugins.map(p=>{
   const button=(op,label,disabled=false)=>`<button type="button" data-op="${op}" ${disabled?'disabled':''}>${label}</button>`;
   return `<article class="pluginCard" data-plugin="${esc(p.id)}">
   <div class="pluginLine"><h3>${esc(p.name)} · ${esc(p.version)}</h3><strong>${!p.compatible?'Incompatible':p.enabled?'Enabled':p.installed?'Disabled':'Available'}</strong></div>
   <small>${esc(slots[p.slot])} · ${esc(p.backends.join(' + ').toUpperCase())} · Read only</small>
   <p>${esc(p.description)}</p>
   <div class="pluginLine">${p.installed?
    button(p.enabled?'disable':'enable',p.enabled?'Disable':'Enable',!p.compatible)+
    (p.update?button('update','Update to '+esc(p.update)):'')+
    `<label>Lower bound (%) <input type="number" min="1" max="49" required value="${p.threshold}"></label>`+
    button('configure','Save band')+button('remove','Uninstall'):button('install','Install',!p.compatible)}</div></article>`;
  }).join('')||'<p>No plugins in the catalog.</p>';
 }
 async function run(operation,args={}){
  if(working||!data)return;
  working=true;
  const node=data.node;
  notice(operation?'Saving…':'Loading…');
  try{
   if(reading)await reading;
   if(operation&&(!current||node!==owner))throw Error('Refresh the plugin list.');
   if(operation==='catalog'&&!args.catalog){
    const res=await fetch(url,{credentials:'omit',referrerPolicy:'no-referrer',redirect:'error',cache:'no-store',signal:AbortSignal.timeout(8000)});
    if(!res.ok)throw Error('Catalog unavailable. Import a signed catalog file or retry later.');
    args.catalog=await res.text();
   }
   if(args.catalog?.length>24000)throw Error('Catalog too large.');
   const result=await call(operation?'plugin_change':'plugin_list',operation?
    {node,operation,revision:current.revision,confirm:true,...args}:{node});
   if(node!==data.node)return;
   current=result;owner=node;data.plugin_panels=result.panels;
   paint();pluginPanels();
   notice('Signed catalog · Revision '+result.sequence+(operation==='install'||operation==='update'?' · Enable to display this plugin.':''));
  }catch(e){notice(e.message==='Failed to fetch'?'GitHub unavailable. You can import a signed catalog file.':e.message)}
  finally{working=false}
 }
 $('pluginRows').onclick=e=>{
  const btn=e.target.closest('[data-op]');
  if(!btn||working)return;
  const card=btn.closest('article'),op=btn.dataset.op,args={plugin:card.dataset.plugin};
  if(op==='configure'){
   const input=card.querySelector('input');
   if(!input.reportValidity())return;
   args.threshold=input.valueAsNumber;
  }else if(!confirm(btn.textContent+' · '+card.querySelector('h3').textContent+'?'))return;
  if(op==='remove')args.keep=confirm('Keep settings for a future installation? Choose Cancel to erase them.');
  run(op,args);
 };
 $('pluginCheck').onclick=()=>run('catalog');
 $('pluginRefresh').onclick=()=>run();
 $('pluginExport').onclick=()=>{
  if(!current||owner!==data.node)return notice('Refresh the plugin list.');
  const link=document.createElement('a');
  link.href=URL.createObjectURL(new Blob([JSON.stringify(current.backup)],{type:'application/json'}));
  link.download='zeus-plugin-settings.json';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
 };
 $('pluginRestore').onchange=async e=>{
  const file=e.target.files[0];e.target.value='';
  if(!file||!confirm('Restore plugin settings and disable restored plugins?'))return;
  if(file.size>24000)return notice('File too large.');
  await run('restore',{backup:await file.text()});
 };
 $('pluginFile').onchange=async e=>{
  const file=e.target.files[0];e.target.value='';
  if(!file)return;
  if(file.size>24000)return notice('Catalog too large.');
  try{await run('catalog',{catalog:await file.text()})}catch{notice('Could not read the file.')}
 };
 return ()=>run();
})();
const systemTools=(()=>{
 let state, report, working=false, watching=false;
 const send=(operation,fields={})=>call('system',{operation,...fields});
 const date=seconds=>new Date(seconds*1000).toLocaleString();
 const message=text=>{
  $('sysMessage').hidden=!text;
  $('sysMessage').textContent=text;
 };
 const controls=()=>{
  const locked=working||watching;
  $('sysCheck').disabled=locked||!state?.trusted;
  $('sysReview').disabled=locked;
  $('sysPause').disabled=locked;
  $('sysInstall').disabled=locked||!!(report?.warnings.length&&!$('sysRisk').checked);
  $('sysCancel').disabled=locked;
  $('sysCreate').disabled=$('sysVerify').disabled=locked||!state?.backup;
 };
 function showStatus(s){
  state=s;
  const {latest,progress}=s;
  $('sysInstalled').textContent='Installed · '+s.version;
  const cln=data&&!data.caps?.lnd;
  $('sysBossInfo').textContent=!cln?'CLBOSS requires local XBT Core Lightning. It is unavailable on LND.':
   s.clbossInstalled?'CLBOSS XBT2 detected. Review activation separately in Automations → Full Auto.':
   'CLBOSS requires a separate installation on the CLN host with administrator approval. Updating Zeus leaves the plugin unchanged.';
  $('sysBossSetup').hidden=!cln||!!s.clbossInstalled||!s.managed;
  $('sysAvailable').textContent=!s.managed?'Use the host installation method to update this instance.':
   !s.trusted?'Release verification key unavailable. Check local Setup.':
   !latest.checked?'Check GitHub to look for a newer version.':
   (latest.version?'Available · '+latest.version:'No newer version found')+' · Checked '+date(latest.checked);
  $('sysReview').hidden=!s.trusted||!latest.version||!!report||watching;
  $('sysReview').textContent='Review '+latest.version;
  $('sysProgress').hidden=!progress.state;
  const labels={verifying:'Downloading and verifying',installing:'Installing',installed:'Installed',failed:'Update failed. Check the installed version and review again.'};
  if(progress.state)$('sysProgress').textContent=labels[progress.state]+' · '+progress.target+' · '+date(progress.at);
  $('sysPreview').hidden=!s.preview;$('sysPreview').textContent=s.preview||'';
  $('sysBuild').textContent='Dashboard '+s.version+(data?' · '+(data.caps?.lnd?'LND':'CLN')+' '+data.version:'');
  $('sysNode').textContent=data?data.alias+' · '+data.node:'Node identity unavailable';
  $('sysBackupStatus').textContent=s.backup?(data?.system?.backup||'Verify the saved backup on this host.'):'No backup plan configured for this installation.';
  $('sysRecoveryText').textContent=!data?'Node unavailable. Verify the backend and node identity in Setup before recovery.':data.caps?.lnd?'LND recovery requires your original wallet seed and a channel backup.':'CLN recovery material includes the node secret and emergency channel data.';
  controls();
 }
 function review(r){
  report=r;
  $('sysFindings').hidden=!r;
  $('sysReview').hidden=!!r||!state?.latest.version||!state.trusted;
  $('sysRisk').checked=false;
  if(!r)return;
  $('sysReviewTitle').textContent='Review '+r.target;
  const items=$('sysIssues');
  items.replaceChildren();
  function line(text){
   const el=document.createElement('p');el.textContent=text;items.append(el);
  }
  line('Node · '+r.node);
  r.blocks.forEach(x=>line('Blocked · '+x));
  r.warnings.forEach(x=>line('Pending · '+x));
  if(r.offline.length)line('Disconnected · '+r.offline.join(', ')+'. Disconnection alone does not block installation.');
  if(r.schedules.length)line('Active schedules · '+r.schedules.join(', ')+'. Pausing cancels queued rebalances and fee batches. Schedules stay off until restarted.');
  const ready=!r.blocks.length&&!r.schedules.length;
  if(ready&&!r.warnings.length)line('Ready to install. You may need to sign in again.');
  $('sysPause').hidden=!r.schedules.length;
  $('sysPause').textContent=r.blocks.length?'Pause active schedules':'Pause active schedules to continue';
  $('sysInstall').hidden=!ready;
  $('sysInstall').textContent=(r.warnings.length?'Install anyway · ':'Install ')+r.target;
  $('sysRiskLabel').hidden=!ready||!r.warnings.length;
  controls();
 }
 async function watch(target){
  watching=true;controls();
  message('Waiting for signed update verification and dashboard restart…');
  for(let i=0;i<90;i++){
   await new Promise(resolve=>setTimeout(resolve,2000));
   if(!token){sessionStorage.setItem('zc.returnSystem','1');break;}
   try{
    const s=await send('status');
    if(s.version===target&&s.progress.state==='installed'){
     sessionStorage.setItem('zc.returnSystem','1');
     location.reload();return;
    }
    if(s.progress.target===target&&s.progress.state==='failed'){
     $('sysReview').hidden=!s.latest.version;
     showStatus(s);message('Update failed. Check the installed version before retrying.');break;
    }
   }catch{} // The web service is unavailable during the switch.
   if(i===89)message('Update outcome unknown. Refresh and check the installed version before retrying.');
  }
  watching=false;controls();
 }
 async function execute(operation){
  if(working||watching)return;
  const target=state?.latest.version;
  const prompts={pause:'Pause schedules and cancel queued rebalance and fee work? Submitted operations still need verification. Schedules stay off until you restart them.',
   install:'Install '+target+' and restart only the dashboard? Verify recovery material first.',
   createBackup:'Create an encrypted backup using the configured destination?'};
  if(prompts[operation]&&!confirm(prompts[operation]))return;
  working=true;controls();message('Working…');
  try{
   const result=await send(operation,{version:target,digest:report?.digest,confirm:!!prompts[operation],acceptRisk:$('sysRisk').checked});
   message('');
   if(operation==='status')showStatus(result);
   if(operation==='check'){review(null);showStatus({...state,latest:result})}
   if(operation==='review'||operation==='pause'){
    review(result);
    if(operation==='pause')message('Schedules paused. Check your node before resuming schedules or requesting new batches.');
   }
   if(operation==='install'&&result.started){review(null);$('sysReview').hidden=true;await watch(target)}
   if(operation==='verifyBackup'||operation==='createBackup')
    $('sysBackupStatus').textContent=(result.current?'Backup verified and current':'Backup outdated. Create a fresh copy')+' · Saved '+date(result.saved);
  }catch(e){
   if(['pause','install','check'].includes(operation))review(null);
   message(e.message);
  }finally{working=false;controls()}
 }
 const pages={password:'sysPassword',plugins:'sysPlugins',api:'sysApi',updates:'sysUpdates',backups:'sysBackups',recovery:'sysRecovery',about:'sysAbout'};
 const tabs=document.querySelectorAll('[data-system]');
 tabs.forEach(b=>b.onclick=()=>{
  tabs.forEach(t=>{
   t.setAttribute('aria-pressed',String(t===b));
   $(pages[t.dataset.system]).hidden=t!==b;
  });
  if(b.dataset.system!=='password')resetPasswordForm();
  if(b.dataset.system==='plugins')dashboardPlugins();
  if(b.dataset.system==='api')apiTools.load();else apiTools.leave();
  if(!working)message('');
 });
 for(const [id,op] of Object.entries({sysCheck:'check',sysReview:'review',sysPause:'pause',sysInstall:'install',sysVerify:'verifyBackup',sysCreate:'createBackup'}))
  $(id).onclick=()=>execute(op);
 $('sysCancel').onclick=()=>{review(null);message('')};
 $('sysRisk').onchange=controls;
 return ()=>{if(!working){review(null);execute('status')}};
})();

for(const id of ['bossSetup','sysBossSetup']){
 const setup=$('bossSetupTemplate').content.cloneNode(true);
 const command=setup.querySelector('code'),copy=setup.querySelector('button');
 command.id=id+'Command';copy.id=id+'Copy';
 copy.onclick=()=>copyText(command.id,copy.id);
 $(id).append(setup);
}
const fullAuto=(()=>{
 const hints={
  'min-onchain':'How much CLBOSS aims to leave in the on-chain wallet when funding channels. Raising this target leaves less for new channels. It does not lock the funds.',
  'min-channel':'Smallest channel CLBOSS will open, in satoshis. Raising it can delay openings until more funds are available.',
  'max-channel':'Largest channel CLBOSS will open, in satoshis. Zeus requires at least three times the minimum channel size plus 20,000 sat. Existing channels keep their size.',
  zerobasefee:'Controls the fixed charge per forwarded part. “allow” lets CLBOSS choose zero, “require” forces zero and “disallow” sets a minimum of 1 msat. The proportional fee still applies.',
  'auto-open':'Off blocks new channel funding inside CLBOSS. On allows it to choose peers and spend wallet funds without asking for each opening. Maximum channel limits each channel, not total spending. Review and approve this at every start.',
  'auto-close':'Experimental. Lets CLBOSS close channels it rates poorly without asking you again. Closures can incur mining fees and reduce routing capacity.',
  'min-nodes-to-process':'How many nodes CLBOSS needs to see before it looks for popular peers to open channels with. −1 uses the network default of 800 on XBT. A lower value lets this search run on a smaller network.',
  'candidate-record-window-days':'How far back CLBOSS looks when ranking potential channel partners you have used before. A shorter window gives more weight to recent performance and may leave too little history to rank a peer.',
  'candidate-keeper-tral-bps':'Minimum annualized net return on your average local balance for a peer to rank ahead of untested peers. CLBOSS subtracts rebalance costs from forwarding earnings. 50 basis points means 0.5% per year. Peers below the threshold rank last.',
  'candidate-min-record-days':'How many days of observed channel operation CLBOSS needs within the record window before it trusts a peer’s return. Peers with less history are treated as untested.',
  'candidate-prefer-spliceable':'Among untested peers, prefer those that advertise splicing. Splicing allows channel capacity to change without closing the channel. This preference does not initiate a splice.',
  'rebalance-mode':'“xrebalance” uses circular payments to move liquidity between your channels and can spend routing fees. It requires the xrebalance plugin. “off” stops both scheduled and demand-triggered rebalancing while other CLBOSS functions continue.',
  'xrebalance-per-hour':'Average number of scheduled rebalance attempts per hour. Timing varies and a cycle can find no suitable route. Zero pauses scheduled attempts only. Choose “off” under Rebalance mode to stop demand-triggered attempts too.',
  'xrebalance-earnings-window-days':'Days of forwarding earnings, volume and rebalance costs used to estimate each peer’s net earnings per million sats forwarded. CLBOSS measures incoming and outgoing traffic separately. Shorter windows react faster to recent changes.',
  'xrebalance-route-cost-floor':'Minimum combined net earnings rate for the next amount added to a scheduled rebalance. A higher floor can reduce the amount moved. “auto” varies the threshold each cycle using current earnings. CLBOSS calculates the actual fee budget separately.',
  'xrebalance-fill-loc':'When your local share falls below this percentage, CLBOSS can move funds in to restore that share. It combines channels with the same peer and requires a positive outgoing earnings rate. Raising the target requests more outbound liquidity.',
  'xrebalance-drain-loc':'When your local share exceeds this percentage, CLBOSS can move the excess out toward the fill targets. It combines channels with the same peer and requires a positive incoming earnings rate. Lowering the threshold frees more funds to move.',
  'xrebalance-maxparts':'Maximum number of paths for one rebalance. More paths can use smaller amounts of available liquidity. Each extra part can incur another base fee.',
  'xrebalance-grant':'Assumed earnings in parts per million (ppm) for a peer with little or no forwarding history. A positive value can justify spending on unproven peers. Rebalance costs reduce that credit. Zero uses measured earnings only.',
  'xrebalance-grant-weight':'How much forwarding volume the assumed earnings cover, as a percentage of peer capacity. At 25%, the assumption disappears once that direction has forwarded a quarter of capacity within the earnings window. Has no effect when prior earnings are zero.',
  'xrebalance-gain':'Scales the net earnings rate used to select rebalances and budget route fees. 1 uses the calculated rate. Below 1 is more conservative. Above 1 can allow fees higher than estimated earnings.',
  'swap-providers':'Comma-separated addresses of administrator-approved XBT swap services. Swaps can move funds between Lightning and the on-chain wallet and incur fees. Leave blank to disable new swaps on this XBT build.',
  'swap-selection':'How CLBOSS chooses among eligible quotes. “weighted” favors cheaper quotes, “random” gives each an equal chance and “best-rate” takes the lowest fee.',
  'swap-max-provider-fee-ppm':'Reject quotes above this share of the swap amount, including the provider’s percentage and mining fees. 20,000 ppm is 2%. −1 removes the limit. Separate routing costs can still apply.',
  'skip-cln-version-check':'Bypasses the Core Lightning v25.09 minimum version check. Only enable this for an older build verified to include the required routing and payment features. Skipping the check cannot add missing features.'
 };
 const exclusions={
  lnfee:'Keep CLBOSS from changing your forwarding fees for this peer. Existing fees stay in place.',
  balance:'Exclude this peer as a source or destination for CLBOSS rebalances. Ordinary forwards can still move liquidity.',
  open:'Prevent CLBOSS from opening new channels to this peer. Existing channels stay open unless closed separately.',
  close:'Prevent CLBOSS from automatically closing channels with this peer. The peer can still close them.'
 };
 $('bossFold').after(fragment(guide('CLBOSS','Switch on to review the saved settings. Confirming stops other Zeus automations and lets CLBOSS spend funds even with Safe Mode on. Switching off does not restart the other automations.')));
 let node,view,review,waiting=false,dirty=false,stamp=0,loaded=0;
 const message=text=>$('bossMessage').textContent=text;
 function fold(open){
  $('bossBody').hidden=!open;
  $('bossFold').setAttribute('aria-expanded',String(open));
 }
 function controls(){
  const active=view?.reserved,locked=waiting||!view||!!review;
  $('bossSetup').hidden=!view?.needsInstall||!!data?.caps?.lnd;
  $('bossSwitch').checked=!!view?.running;
  $('bossMode').textContent=!view?'Checking…':view.running?'On':active?'Check':'Off';
  $('bossSwitch').disabled=locked||(!active&&(dirty||!!view.reason||!view.supported));
  $('bossEdit').disabled=locked||active||!view?.supported;
  $('bossDefaults').disabled=$('bossEdit').disabled;
  $('bossSave').disabled=$('bossEdit').disabled||!dirty;
  $('bossReload').disabled=waiting;
  $('bossState').textContent=dirty?'Unsaved changes':active?'Stop to edit':'Saved settings';
  $('bossReview').hidden=!review;
  $('bossStart').disabled=waiting||!!(review?.settings['auto-open']&&!$('bossAllowOpen').checked);
  $('bossCancel').disabled=waiting;
 }
 function renderForm(){
  let group,box;
  const root=$('bossFields');
  root.replaceChildren();
  for(const f of view.fields){
   if(group!==f.group){
    group=f.group;
    const h=document.createElement('h3');
    h.textContent=group;
    box=document.createElement('div');box.className='bossGrid';
    root.append(h,box);
    if(group==='Swaps')h.insertAdjacentHTML('afterend','<p>Blank disables new swaps on XBT. Bitcoin providers are unavailable. Only administrator-approved XBT providers can be used.</p>');
   }
   const label=document.createElement('label');
   const input=document.createElement(f.choices?'select':'input');
   input.id='boss-'+f.key;
   const v=view.settings[f.key];
   const initial=f.default===''?'blank':typeof f.default==='boolean'?(f.default?'on':'off'):String(f.default);
   const help=fragment(guide(f.label,hints[f.key]+'\nDefault · '+initial));
   if(typeof f.default==='boolean'){
    label.className='autoSwitch';input.type='checkbox';input.checked=v;
    label.append(input,f.label,help);
   }else{
    label.className='field';
    if(f.choices)for(const choice of f.choices)input.add(new Option(choice,choice));
    else if(typeof f.default==='number'){
     input.type='number';input.required=true;
     input.step=f.key.startsWith('xrebalance-')&&f.key!=='xrebalance-maxparts'?'any':'1';
     if(f.min!==null)input.min=f.min;
     if(f.max!==null)input.max=f.max;
    }else if(f.key!=='swap-providers')input.required=true;
    input.value=v;label.append(f.label,help,input);
   }
   input.title='clboss-'+f.key+' · Default '+(f.default===''?'empty':String(f.default));
   box.append(label);
  }
  const peers=new Map(Object.keys(view.peers).map(id=>[id,[]]));
  for(const c of data.channels){
   if(!/^0[23][a-f0-9]{64}$/.test(c.peer))continue;
   if(!peers.has(c.peer))peers.set(c.peer,[]);
   peers.get(c.peer).push(c);
  }
  const list=$('bossPeers');
  list.replaceChildren();
  for(const [id,channels] of peers){
   const row=document.createElement('div');
   const text=document.createElement('div'),detail=document.createElement('small');
   text.textContent=channels[0]?.alias||short(id);
   detail.textContent=channels.map(c=>c.scid||short(c.id)).join(' · ')||'No current channels';
   text.append(detail);row.title=id;row.append(text);
   for(const [key,name] of Object.entries({lnfee:'Fees',balance:'Rebalance',open:'Open',close:'Close'})){
    const label=document.createElement('label'),input=document.createElement('input');
    input.type='checkbox';input.dataset.peer=id;input.value=key;
    input.checked=view.peers[id]?.includes(key)||false;
    input.setAttribute('aria-label','Exclude '+name+' · '+(channels[0]?.alias||id));
    label.append(input,name,fragment(guide('Exclude '+name,exclusions[key]+' Applies to all current and future channels with this peer.')));
    row.append(label);
   }
   list.append(row);
  }
  if(!peers.size)list.textContent='No channel peers available.';
  $('bossSearch').value='';
  $('bossInfo').textContent=view.running?'Running independently in Core Lightning.':
   view.reserved?'Start or stop unconfirmed. Verify the plugin and clear the reservation.':
   (view.reason||'Ready for review.')+' · '+(view.xrebalance?'xrebalance detected':'Rebalancing requires xrebalance v0.4.11+');
 }
 function draft(){
  const settings={},peers={};
  for(const f of view.fields){
   const el=$('boss-'+f.key);
   settings[f.key]=el.type==='checkbox'?el.checked:el.type==='number'?el.valueAsNumber:el.value;
  }
  for(const el of $('bossPeers').querySelectorAll('input:checked'))(peers[el.dataset.peer]??=[]).push(el.value);
  return {settings,peers};
 }
 async function request(operation='status',args={}){
  if(waiting)return;
  const epoch=++stamp;
  waiting=true;review=null;controls();message('');
  try{
   const send=(op,extra={})=>call('full_auto',{node,operation:op,revision:view?.revision,...extra});
   const result=await send(operation,args);
   if(epoch!==stamp||node!==data.node)return;
   if(operation==='review'){
    review=result;view.revision=result.revision;
    $('bossSummary').textContent=(result.schedules.length?'Turn off '+result.schedules.join(', '):'No active Zeus schedules')+
     ' · '+Object.keys(result.peers).length+' peers with exclusions · Reserve '+num(result.settings['min-onchain'])+
     ' sat · Auto-close '+(result.settings['auto-close']?'on':'off')+' · Swaps '+(result.settings['swap-providers']?'configured':'off');
    const opens=result.settings['auto-open'];
    $('bossAllowOpen').checked=false;
    $('bossOpeningConsent').hidden=!opens;
    $('bossOpeningState').textContent=opens?
     'Automatic channel opening ON · Up to '+num(result.settings['max-channel'])+' sat per channel. No total spending cap.':
     'Automatic channel opening OFF · CLBOSS cannot fund new channels.';
    fold(true);$('bossReview').hidden=false;$('bossReview').scrollIntoView({block:'nearest'});
   }else{
    const next=operation==='status'?result:await send('status');
    if(epoch!==stamp||node!==data.node)return;
    view=next;dirty=false;loaded=Date.now();renderForm();
    if(view.reserved&&!view.running)fold(true);
    if(operation==='save')message('Saved. Full Auto remains off.');
    if(operation==='stop')message('Full Auto stopped. Other schedules remain off.');
    if(['start','stop'].includes(operation))await refresh();
   }
  }catch(e){
   if(epoch!==stamp)return;
   if(['start','stop','status'].includes(operation))view=null;
   message(e.message+' Reload to verify status.');fold(true);
  }finally{if(epoch===stamp){waiting=false;controls()}}
 }
 $('bossOpen').onclick=()=>switchTab('fullAuto');
 $('bossFold').onclick=()=>fold($('bossBody').hidden);
 $('bossEdit').oninput=e=>{if(e.target.id!=='bossSearch'){dirty=true;controls()}};
 $('bossSearch').oninput=e=>{
  for(const row of $('bossPeers').children)row.hidden=!(row.title+' '+row.firstChild.textContent).toLowerCase().includes(e.target.value.toLowerCase());
 };
 $('bossDefaults').onclick=()=>{
  const current=draft();view.peers=current.peers;
  for(const f of view.fields)view.settings[f.key]=f.default;
  renderForm();dirty=true;controls();
 };
 $('bossReload').onclick=()=>{if(!dirty||confirm('Discard unsaved settings?'))request()};
 $('bossForm').onsubmit=e=>{e.preventDefault();if(dirty&&!$('bossSave').disabled)request('save',draft())};
 $('bossSwitch').onchange=()=>{
  controls();
  if(view.reserved){
   if(confirm('Stop CLBOSS and clear its reservation? Check for pending swaps and payments first. Other automations stay off.'))request('stop',{confirm:true});
  }else request('review');
 };
 $('bossAllowOpen').onchange=controls;
 $('bossStart').onclick=()=>request('start',{ticket:review.ticket,confirm:true,confirm_open:$('bossAllowOpen').checked});
 $('bossCancel').onclick=()=>{review=null;controls()};
 return {update(force=false){
  if(node!==data.node){
   node=data.node;stamp++;view=review=null;dirty=waiting=false;loaded=0;
   $('bossFields').replaceChildren();$('bossPeers').replaceChildren();fold(false);
  }
  if(!dirty&&!review&&!waiting&&(force||Date.now()-loaded>15000))request();
 }};
})();

function switchTab(name){
 if(tab==='system'&&name!=='system')resetPasswordForm();
 if(tab==='map')networkMap.leave(name==='map');
 if(name==='records'){
  recordKey='';
  if(tab!=='map'){recordUntil=null;recordPage=1}
 }
 if(name==='autoFees'){
  expandSimpleFees(false);
  feeView=null;$('feeSwitch').disabled=true;$('feeMode').textContent='Checking…';$('feeRows').replaceChildren();$('feeTotals').replaceChildren();
 }
 if(name==='system'){systemTools();if(!$('sysPlugins').hidden)dashboardPlugins();if(!$('sysApi').hidden)apiTools.load()}
 else apiTools.leave();
 if(name!=='problems')retryPeer=null;
 $('overrideMinimum').checked=false;
 if(['map','problems','records','fullAuto'].includes(name)&&!document.documentElement.classList.contains('advanced'))return;
 if(tab==='automation'&&name!=='automation'){
  $('autoForm').querySelector('#resetRouting')?.remove();
  generation++;clearTimeout(quoteTimer);
  $('autoFields').replaceChildren();
 }
 if(name==='automation'&&tab!=='automation')$('body').replaceChildren();
 if(tab==='map'&&name!=='map'){
  $('activity').before($('nodeTable'));$('mapPickNotice').hidden=true;
 }
 if(name==='map')$('mapOpenBody').append($('nodeTable'));
 picked=name==='map'?mapPicked:new Map();
 tab=name;if(name==='fullAuto'&&data)fullAuto.update(true);page=0;expanded.clear();$('search').value='';$('toolsError').textContent='';
 if(name==='autoFees')advancedFees.enter();
 key='capacity';descending=true;
 $('sort').innerHTML=Object.entries(channels()?ours:others).map(([v,n])=>`<option value="${v}">${n}${sideSort(v)?' %':''}</option>`).join('');
 document.querySelectorAll('[data-tab]').forEach(b=>b.classList.toggle('selected',b.dataset.tab===name));
 render();
}

const detailText=d=>{
 const peer=d.split(' · ')[0],name=data.peers.find(c=>c.peer===peer)?.alias||data.channels.find(c=>c.peer===peer||c.id===peer)?.alias;
 if(xbt())d=d.replace(/\b(\d+) \/ (\d+) sat\b/g,(_,a,b)=>decimal(a,8)+' / '+principal(b))
  .replace(/\b(\d+) (m?sat)\b/g,(_,n,u)=>decimal(n,u==='msat'?11:8)+' XBT');
 return esc(name?name+' · '+d:d);
};
const funded=r=>r.funded_sat==null?'':line('Your funded principal',principal(r.funded_sat))+(r.peer_funded_sat?line('Peer contributions',principal(r.peer_funded_sat)):'')+(r.status==='pending'?line('Normal / funded',num(r.done)+' / '+num(r.funded_count)):'');
let build=null,quoteTimer,quoting=null,generation=0;
function scheduleEstimate(){
 const panel=$('estimate');
 const profile=tab==='automation',form=profile?$('autoForm'):$('form');
 const visible=()=>profile?tab==='automation'&&!$('dialog').open:$('dialog').open;
 if(!panel||!visible()||busy||profile&&$('simpleBody').hidden)return;
 const auto=$('auto').checked,seconds=$('seconds'),timed=$('autoTime').checked;
 $('channelLimit').disabled=!$('capChannel').checked;
 $('maxPpm').disabled=!$('capRate').checked;
 $('retryPct').disabled=!$('excludeFailed').checked;
 const target=$('target'),automatic=$('autoTarget')?.checked;
 if($('targetHint'))$('targetHint').hidden=!automatic;
 for(const [input,enabled] of [[seconds,timed],[target,automatic]]){
  if(!input||input.readOnly===enabled)continue;
  if(enabled){
   input.dataset.manual=input.value;
   input.value='';
   input.placeholder='Calculating…';
  }else{
   input.value=input.dataset.manual;
   input.placeholder='';
  }
  input.readOnly=enabled;
 }
 $('max').disabled=auto;
 $('max').parentElement.hidden=auto;
 $('margin').disabled=!auto;
 $('margin').parentElement.hidden=!auto;
 const seq=++generation;
 clearTimeout(quoteTimer);
 const current=()=>seq===generation&&panel.isConnected&&visible()&&!busy;
 const note=panel.querySelector('small'),rows=panel.querySelectorAll('.line');
 const previous=panel.dataset.ready==='yes';
 const timeLabel=timed?'Auto time limit':'Time limit',feeLabel=auto?'Auto limit':'Manual limit';
 if(!previous){
  rows[1].firstElementChild.innerHTML=timeLabel+explain(timeLabel);
  rows[3].firstElementChild.innerHTML=feeLabel+explain(feeLabel);
 }
 function unavailable(reason){
  if(automatic)target.placeholder='Unavailable';
  if(timed)seconds.placeholder='Unavailable';
  note.textContent=(previous?'Previous estimate. ':'')+reason;
 }
 if(profile&&data.liveRun){
  if(automatic)target.placeholder='Run in progress';
  if(timed)seconds.placeholder='Run in progress';
  note.textContent=(previous?'Previous estimate. ':'')+'Estimates refresh after the current run.';
  return;
 }
 if(form.querySelector(':invalid')){unavailable('Enter valid routing limits.');return}
 note.textContent=previous?'Updating… Showing previous estimate.':'Estimating from current routes…';
 quoteTimer=setTimeout(async()=>{
  try{
   if(reading)await reading;
   if(quoting)await quoting.catch(()=>{});
   if(!current()||profile&&(profileSaving||forceSaving))return;
   const args=profile?balanceArgs():build();
   if(profile&&profileDraft.excludedPeers?.length)args.excludedPeers=profileDraft.excludedPeers;
   const pending=quoting=call('estimate',{args});
   let q;
   try{q=await pending}finally{if(quoting===pending)quoting=null}
   if(!current())return;
   if(automatic)target.value=q.target;
   if(timed)seconds.value=q.seconds;
   const values=[principal(q.total_sat),q.seconds+' s',
    amount(q.fee)+' · '+num(q.fee*1000/q.total_sat)+' ppm',amount(q.maxfee),
    q.requested_sat?fixed(100*q.total_sat/q.requested_sat):amount(q.surplus)+' / '+amount(q.shortfall)];
   rows[1].firstElementChild.innerHTML=timeLabel+explain(timeLabel);
   rows[3].firstElementChild.innerHTML=feeLabel+explain(feeLabel);
   rows.forEach((row,i)=>{row.lastElementChild.textContent=values[i]});
   panel.dataset.ready='yes';
   note.textContent='Current estimate. Liquidity may change.';
  }catch(e){if(current())unavailable(e.message)}
 },350);
}
$('body').addEventListener('input',scheduleEstimate);
$('dialog').addEventListener('close',()=>{generation++;clearTimeout(quoteTimer)});

function modal(title,html,make,label='Review'){
 review=null;configAction=null;build=make;
 $('modalTitle').textContent=title;$('body').innerHTML=html;$('body').scrollTop=0;$('dialog').scrollTop=0;$('error').textContent='';
 $('accept').textContent=label;$('accept').hidden=!make;$('cancel').textContent=make?'Cancel':'Done';
 describeFields($('body'));
 describeSections($('dialog'));
 if(!$('dialog').open){
  const first=document.documentElement.classList.contains('guiding')?
   [...$('dialog').querySelectorAll('input,select,textarea,button')].find(el=>!el.disabled&&!el.closest('[hidden],details:not([open])')):null;
  first?.setAttribute('autofocus','');
  $('dialog').showModal();
  first?.removeAttribute('autofocus');
 }
 scheduleEstimate()
}
// Keep RPC amounts in integer sat or msat. Parse the decimal digits without floating-point multiplication.
const placesFor=id=>({invoiceSat:8,size:8,move:8,spliceAmount:8,minimum:8,base:11,max:11,channelLimit:11})[id];
function val(id){
 const input=$(id),places=placesFor(id);
 if(!places)return input.valueAsNumber;
 const digits=xbt()?places:Number(input.dataset.satDigits||0);
 const [whole,fraction='']=input.value.split('.');
 if(!/^(?:\d+\.?\d*|\.\d+)$/.test(input.value)||fraction.slice(digits).replace(/0/g,''))return NaN;
 const n=Number(whole+fraction.slice(0,digits).padEnd(digits,'0'));
 return Number.isSafeInteger(n)?n:NaN;
}
document.addEventListener('input',e=>{
 const id=e.target.id;
 if(placesFor(id))e.target.setCustomValidity(Number.isFinite(val(id))?'':'Enter a whole number of '+(placesFor(id)===8?'sat':'msat')+' in decimal notation.');
});
function field(id,label,v,min=0,max=null,satDigits=0){
 const places=xbt()?placesFor(id):satDigits;
 const format=n=>places&&n!==''?decimal(n,places):n;
 if(xbt()&&places)label=label.replace(/\(m?sat\)/,'(XBT)');
 return `<label class="field">${label}<input type="number" data-sat-digits="${satDigits}" step="${format(1)}" min="${format(min)}" ${max==null?'':'max="'+format(max)+'"'} id="${id}" required value="${format(v)}"></label>`;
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
 if(data){render();observationAmounts()}
}
for(const b of document.querySelectorAll('#units button'))b.onclick=()=>setUnit(b.dataset.unit);
const ids=()=>Array.from(picked.keys());
const holdText=h=>h.reason+' · Until '+new Date(h.until*1000).toLocaleString();
function splice(c){
 const wallet=add(data.wallet.filter(x=>x.status==='confirmed'&&!x.reserved),'amount');
 modal('Splice · '+alias(c),line('Channel',esc(c.scid))+line('Capacity',amount(c.capacity))+
  line('Wallet available',amount(wallet))+line('Channel spendable',amount(c.spend))+
  (c.splice_hold?'<p>'+esc(holdText(c.splice_hold))+'</p><label class="choice"><input type="checkbox" required id="overrideHold"> Override cooldown for this splice only</label>':'')+
  '<label class="field">Direction<select id="spliceDirection">'+
  (data.caps.splicein?'<option value="in">Splice in · Wallet to channel</option>':'')+
  (data.caps.spliceout?'<option value="out">Splice out · Channel to wallet</option>':'')+
  '</select></label>'+field('spliceAmount','Amount (sat)','',1)+
  '<p>Your node sets the mining fee. Leave enough funds on the sending side to cover it.</p>',
  ()=>({kind:'splice',id:c.id,...($('overrideHold')?.checked?{override_hold:true}:{}),direction:$('spliceDirection').value,sat:val('spliceAmount')}));
}
function editFees(keys){
 const c=data.channels.find(c=>c.fee_eligible&&keys.includes(c.id));
 modal('Edit fees · '+keys.length+' selected',field('base','Base fee (msat)',c.base??0)+field('ppm','Proportional fee (ppm)',c.ppm??0),
  ()=>({kind:'fees',ids:keys,base:val('base'),ppm:val('ppm')}));
}
const routingKey='zeus.routing.v1';
const routingDefaults={capChannel:true,channelLimit:5000,capRate:true,maxPpm:150,verifySeconds:30,priority:'reliable',excludeFailed:true,retryPct:25,autoTime:false,seconds:600,rounds:5,minimum:10000,memory:30};
const maxInteger=Number.MAX_SAFE_INTEGER;
const routingRanges={channelLimit:[0,maxInteger],maxPpm:[0,maxInteger],verifySeconds:[1,maxInteger],seconds:[1,maxInteger],
 rounds:[1,maxInteger],minimum:[1,2100000000000000],memory:[0,Math.floor(maxInteger/60)],retryPct:[1,99]};
function validRouting(key,value){
 if(key==='priority')return ['cheapest','reliable'].includes(value);
 if(typeof routingDefaults[key]==='boolean')return typeof value==='boolean';
 const [lo,hi]=routingRanges[key];
 return Number.isSafeInteger(value)&&value>=lo&&value<=hi;
}
function routingPrefs(){
 const prefs={...routingDefaults};
 try{
  const saved=JSON.parse(localStorage.getItem(routingKey)||'{}');
  for(const key of Object.keys(prefs))if(validRouting(key,saved[key]))prefs[key]=saved[key];
 }catch{}
 return prefs
}
function routingFields(p){
 const check=(id,label)=>'<label class="choice"><input type="checkbox" id="'+id+'" '+(p[id]?'checked':'')+'> '+label+'</label>';
 return '<label class="field">Routing priority<select id="priority"><option value="reliable">Most likely to succeed</option>'+
  '<option value="cheapest" '+(p.priority==='cheapest'?'selected':'')+'>Cheapest</option></select></label>'+
  '<small>Prefer fewer hops and recent successes, or minimize routing fees. Both respect your fee limit.</small>'+
  check('capChannel','Limit fees per outgoing channel')+
  field('channelLimit','Maximum per outgoing channel (sat)',p.channelLimit,...routingRanges.channelLimit,3)+
  '<small>Shared across all pairs and rounds in this run. Both limits apply with auto fees.</small>'+
  check('capRate','Limit fee rate per payment part')+
  field('maxPpm','Maximum effective rate (ppm)',p.maxPpm,...routingRanges.maxPpm)+
  '<small>Includes base fees across the entire route.</small>'+
  field('verifySeconds','Payment verification (seconds)',p.verifySeconds,...routingRanges.verifySeconds)+
  '<small>An unresolved payment pauses the batch.</small>'+
  check('excludeFailed','Exclude failed channel directions')+
  '<small>Try other routes first. Disabled directions stay excluded in either mode.</small>'+
  field('retryPct','Retry limit at failed hop (%)',p.retryPct,...routingRanges.retryPct)+
  '<small>Percentage of the failed amount including downstream fees. Repeated failures reduce it again. Below the minimum part, Zeus skips the retry.</small>'+
  check('autoTime','Auto execution time limit')+
  field('seconds','Execution time limit (seconds)',p.seconds,...routingRanges.seconds)+
  '<small>Auto allows 3 seconds per pair per round, bounded to 600–900 seconds.</small>'+
  field('rounds','Maximum rounds per pair',p.rounds,...routingRanges.rounds)+
  field('minimum','Minimum part (sat)',p.minimum,...routingRanges.minimum)+
  field('memory','Route history (minutes)',p.memory,...routingRanges.memory)+
  '<small>Zero ignores previous runs. This run still tracks confirmed outcomes.</small>'+
  '<p id="routingNote">Advanced settings are saved in this browser.</p>'+
  '<button class="small" type="button" id="resetRouting">Restore defaults</button>'
}
function saveRouting(e){
 const input=e.target,key=input.id;
 if(!input.closest('#routingFields')||!Object.hasOwn(routingDefaults,key))return;
 const value=input.type==='checkbox'?input.checked:key==='priority'?input.value:val(key);
 if(!validRouting(key,value))return;
 try{localStorage.setItem(routingKey,JSON.stringify({...routingPrefs(),[key]:value}))}
 catch{$('routingNote').textContent='Browser storage unavailable. Changes apply to this form only.'}
}
$('body').addEventListener('input',saveRouting);
$('body').addEventListener('click',e=>{
 if(e.target.id!=='resetRouting')return;
 $('routingFields').innerHTML=routingFields(routingDefaults);
 try{localStorage.removeItem(routingKey)}
 catch{$('routingNote').textContent='Browser storage unavailable. Defaults apply to this form only.'}
 scheduleEstimate()
});
function tuning(single=false,prefs=routingPrefs()){
 return '<label class="choice"><input id="auto" type="checkbox"> Auto fee limit</label>'+
 field('margin','Margin above estimate (%)',25,0,maxInteger)+
 '<div id="estimate" role="status">'+
 ['Estimated move','Time limit','Routing fee','Manual limit',single?'Request covered':'Remaining surplus / deficit']
  .map(label=>line(label,'—')).join('')+'<small></small></div>'+
 '<details class="tuning"><summary>Advanced routing</summary>'+
 '<div id="routingFields">'+routingFields(prefs)+'</div></details>'
}
const tuningArgs=()=>({adaptive:true,auto_time:$('autoTime').checked,...($('autoTime').checked?{}:{seconds:val('seconds')}),
 channel_limit:$('capChannel').checked?val('channelLimit'):null,max_ppm:$('capRate').checked?val('maxPpm'):null,
 verify_seconds:val('verifySeconds'),priority:$('priority').value,exclude_failed:$('excludeFailed').checked,retry_pct:$('excludeFailed').checked?val('retryPct'):25,
 ...($('auto').checked?{auto:true,margin:val('margin')}:{maxfee:val('max')}),rounds:val('rounds'),minimum:val('minimum'),memory:val('memory')});
function shift(c){
 const select=(id,label,selected)=>`<label class="field">${label}<select id="${id}">${data.channels.map(x=>`<option value="${esc(x.id)}" ${x.id===selected?'selected':''}>${esc(alias(x))} · ${esc(x.scid)} · ${amount(id==='src'?x.spend:x.receive)}</option>`).join('')}</select></label>`;
 const other=data.channels.find(x=>x.id!==c.id&&(c.spend?x.receive:x.spend));
 modal('Circular rebalance',select('src','Send through · spendable',c.spend?c.id:other?.id)+select('dst','Return through · receivable',c.spend?other?.id:c.id)+
 field('move','Amount (sat)',10000,1)+field('max','Maximum fee (msat)',5000,0,maxInteger)+tuning(true),
 ()=>({kind:'shift',source:$('src').value,dest:$('dst').value,sat:val('move'),...tuningArgs()}));
}
function balanceFields(prefs){
 return '<p>Channels outside the band trigger a move toward the target. Other channels can help without crossing the target.</p>'+
 field('low','Lower threshold (%)',25,0,98)+field('high','Upper threshold (%)',75,2,100)+field('target','Target local balance (%)',50,1,99)+
 '<label class="choice"><input id="autoTarget" type="checkbox"> Auto target balance</label>'+
 '<small id="targetHint" hidden>Uses the local share of eligible capacity within your thresholds. Keeps 5% of each channel’s transferable liquidity in reserve.</small>'+
 field('max','Maximum total fee (sat)',100_000,0,maxInteger,3)+tuning(false,prefs)
}
const balanceArgs=keys=>({kind:'balance',ids:keys,low:val('low'),high:val('high'),...($('autoTarget').checked?{auto_target:true}:{target:val('target')}),...tuningArgs()});
function balance(keys){
 modal(keys?'Rebalance selected · '+keys.length:'Rebalance all',balanceFields(),()=>balanceArgs(keys));
}
// Advanced rebalance has its own form, storage and simulation lifecycle.
const ecoFields={
 interval:['Interval (minutes)','Time from a completed forecast to the next background check.'],
 days:['Lookback (days)','Use retained settled traffic over this window. Missing days contribute no assumed demand.'],
 horizon:['Forecast horizon (days)','Estimate how much net outbound demand could consume spendable funds in this period.'],
 evidence:['Forwards for full weight','Below this count, scale demand down in proportion to the observed sample.'],
 reserve:['Channel reserve (%)','Protect this share of capacity on the donor’s local side and the receiver’s remote side.'],
 cooldown:['Cooldown (hours)','Wait after a successful Zeus circular payment involving either endpoint.'],
 roi:['Minimum return (%)','Require projected net gain divided by routing fees to meet this percentage. Free routes still need a positive gain.'],
 minimum:['Minimum payment (sat)','Ignore smaller payments to avoid inefficient small transfers.'],
 maximum:['Maximum payment (sat)','Limit the principal of a single proposal. Principal remains on your node.'],
 ppm:['Maximum fee rate (ppm)','Cap total routing fees per million units delivered, including base fees.'],
 fee:['Maximum fee (sat)','Absolute routing fee ceiling per proposed payment. The rate cap also applies.'],
 daily:['24-hour budget (sat)','Subtract confirmed Zeus rebalance fees over the last 24 hours before quoting. Only Advanced proposals use this limit.'],
 weekly:['7-day budget (sat)','Subtract confirmed Zeus rebalance fees over the last seven days. The tighter budget applies.']
};
let ecoState=null,ecoBusy=false,ecoDirty=false,ecoStop=0;
const ecoTime=t=>t>8640000000000?'Beyond calendar range':new Date(t*1000).toLocaleString();
const ecoName=id=>{const c=data.channels.find(c=>c.id===id);return esc(c?alias(c)+' · '+c.scid:short(id))};
const ecoHints={
 'Proposed principal':'Total liquidity the forecast recommends moving. The principal stays on your node.',
 'Quoted fees':'Estimated routing fees for all proposed moves.',
 'Projected net':'Expected extra forwarding revenue less donor opportunity cost and routing fees.',
 'Fee budget left before quotes':'Smaller remaining allowance across the daily and weekly budgets before this forecast.',
 'Projected fees earned':'Expected forwarding income from the added liquidity.',
 'Donor opportunity cost':'Income the sending channel could lose by giving up spendable funds.',
 'Route cost':'Estimated fee for this circular payment.',
 'Channel observations':'Number of channel and time window combinations tested.',
 'Forecast error':'Mean absolute difference between predicted and observed net outbound demand.',
 'Error assuming no depletion':'Average absolute error if the model always predicted zero depletion.',
 'Pairs checked':'Candidate sending and receiving channel pairs evaluated.',
 'Channels with outgoing traffic':'Channels with settled outbound forwards in the lookback period.',
 'Unusable forward records':'Forward records excluded because required data was missing or invalid.',
 Time:'Local time of the recorded event.',Status:'Recorded payment state or reason for the channel recommendation.',
 Moved:'Liquidity delivered by the automatic payment.',Fees:'Routing fees for the payment, or estimated fees in forecast history.',
 Proposals:'Number of recommended moves.',Principal:'Total amount recommended for transfer.',
 'Net forecast':'Estimated income after routing fees and donor opportunity cost.',
 Window:'Period covered by this row.',Forwards:marketHints.forwards,Forwarded:marketHints.forwarded,Revenue:marketHints.earned,
 'Rebalance fees':'Routing fees paid for Zeus circular payments during the window.',
 Difference:'Forwarding income less rebalance fees. Excludes mining and operating expenses.',
 Channel:marketHints.name,Flow:'Channel role inferred from incoming and outgoing traffic.',
 In:'Settled forwarding volume entering this channel.',Out:'Settled forwarding volume leaving this channel.',
 Earned:marketHints.earned,Paid:marketHints.fees,Rebalances:'Settled parts versus attempts to replenish this channel.',
 Spendable:'Local liquidity available to send through the channel.',
 'Net demand':'Predicted outgoing volume after natural replenishment and adjustment for limited history.',
 Target:'Desired local share of channel capacity based on forecast demand and reserve.',
 'Synthetic case':'Simulated conditions using the settings currently in the form.',
 Incoming:'Simulated volume arriving on the receiving channel.',
 'Route ppm':'Assumed routing cost per million units delivered.',
 'Donor ppm':'Assumed forwarding revenue rate of the channel supplying liquidity.',
 Decision:'The forecast recommendation or reason for skipping this scenario.'
};
const ecoLabel=label=>label+guide(label,ecoHints[label]);
const ecoTable=(heads,rows)=>'<div class="ecoScroll"><table><thead><tr>'+heads.map(h=>'<th>'+ecoLabel(h)+'</th>').join('')+'</tr></thead><tbody>'+
 rows.map(row=>'<tr>'+row.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';
function ecoControls(state){
 $('ecoInputs').innerHTML=Object.entries(ecoFields).map(([k,[name,hint]])=>{
  const id='eco-'+k,[,min,max]=state.bounds[k]||[];
  const input=`<input required type="number" step="1" id="${id}" min="${min}" max="${max}" value="${state.options[k]}">`;
  return `<div class="ecoField"><div><label for="${id}">${name}</label>${guide(name,hint+(k==='reserve'?' Range 0–100%.':' Minimum '+num(min)+'.'))}</div>
   ${input}</div>`;
 }).join('');
}
function ecoValues(){
 return Object.fromEntries(Object.keys(ecoState.defaults).map(k=>[k,$('eco-'+k).valueAsNumber]));
}
function ecoChanges(dirty){
 ecoDirty=dirty;
 $('ecoDirty').textContent=dirty?'Unsaved changes':'Saved on this node';
 $('ecoRun').disabled=dirty||ecoBusy;
 $('ecoSave').disabled=!dirty||ecoBusy;
 $('ecoCases').replaceChildren();
}
function ecoRender(state){
 const report=state.latest;
 $('ecoReady').hidden=false;
 ecoBadge(state.mode);
 for(const button of document.querySelectorAll('.ecoModes [data-mode]'))
  button.setAttribute('aria-pressed',String(button.dataset.mode===state.mode));
 $('ecoSchedule').textContent=state.enabled?'Next check · '+ecoTime(state.due):'No scheduled checks';
 $('ecoDescription').textContent={
  off:'Background checks are off. You can still simulate and review a payment.',
  simulation:'Zeus checks routes in the background without submitting payments.',
  automatic:'Zeus can execute the highest projected net gain once per interval. Off stops new attempts.'
 }[state.mode];
 $('ecoPayments').innerHTML=state.payments.length?ecoTable(['Time','Status','Moved','Fees'],state.payments.map(x=>[ecoTime(x.at),esc(x.status),amount(x.moved),amount(x.fee)])):'<p>No automatic payments recorded.</p>';
 $('ecoHistory').innerHTML=state.history.length?'<p>Last 30 forecasts · No payments submitted by simulations</p>'+
  ecoTable(['Time','Proposals','Principal','Fees','Net forecast'],state.history.map(h=>[ecoTime(h.at),h.count,amount(h.volume),amount(h.cost),amount(h.net)])):'<p>No forecasts recorded.</p>';
 const box=$('ecoResults');
 if(!report){box.innerHTML='<p>Simulate now to inspect settled traffic, funding needs and available routes.</p>';return}
 const {summary:s,channels,options:o}=report;
 const stale=Object.keys(o).some(k=>o[k]!==state.options[k]);
 const open=new Set([...box.querySelectorAll('details[open]')].map(x=>x.id));
 const metrics=[['Proposed principal',amount(s.volume)],['Quoted fees',amount(s.cost)],['Projected net',amount(s.net)],['Fee budget left before quotes',amount(report.remaining)]];
 let html=`<div class="ecoDecision"><div class="kicker"><h3>${s.count?s.count+(s.count===1?' proposed move':' proposed moves'):'Hold liquidity'}</h3><small>${ecoTime(report.at)} · ${o.horizon}-day forecast</small></div>
 <div class="forwardMetrics">${metrics.map(([k,v])=>'<div><small>'+ecoLabel(k)+'</small><b>'+v+'</b></div>').join('')}</div></div>`;
 if(stale)html+='<p>These results use earlier settings. Simulate again for updated recommendations.</p>';
 for(const [i,x] of report.offers.entries()){
  html+='<div class="ecoOffer">'+line(ecoName(x.source)+' → '+ecoName(x.dest),amount(x.amount))+
   line(ecoLabel('Projected fees earned'),amount(x.gross))+line(ecoLabel('Donor opportunity cost'),amount(x.opportunity))+
   line(ecoLabel('Route cost'),amount(x.fee))+line(ecoLabel('Projected net'),amount(x.net))+
   '<small>'+esc(x.path.join(' → '))+'</small><button type="button" data-eco-review="'+i+'" '+(stale||data.pending?'disabled':'')+'>Review payment</button></div>';
 }
 html+='<p>'+ecoLabel('Pairs checked')+' · '+report.checked+' &nbsp; '+ecoLabel('Channels with outgoing traffic')+' · '+channels.filter(c=>c.count).length+' &nbsp; '+report.skipped+' '+ecoLabel('Unusable forward records')+'</p>';
 html+=Object.entries(report.rejects).map(([reason,n])=>'<p>'+esc(reason)+' · '+n+'</p>').join('');
 html+='<details id="ecoObserved"><summary>Observed economics</summary><p>Settled forwarding revenue minus Zeus circular fees. Excludes mining costs and other operating expenses.</p>'+
 ecoTable(['Window','Forwards','Forwarded','Revenue','Rebalance fees','Difference'],report.periods.map(p=>[p.days+' d',num(p.payments),amount(p.volume),amount(p.revenue),amount(p.fees),amount(p.revenue-p.fees)]))+'</details>';
 html+='<details id="ecoProfiles"><summary>Channel profiles · '+channels.length+'</summary><p>'+o.days+' days of observations. Demand and target are forecasts. Fees paid are attributed to the receiving channel.</p>'+
 ecoTable(['Channel','Flow','Forwards','In','Out','Earned','Paid','Rebalances','Spendable','Net demand','Target','Status'],[...channels].sort((a,b)=>b.shortage-a.shortage||b.outgoing-a.outgoing).map(c=>[
 ecoName(c.id),esc(c.role),num(c.count),amount(c.incoming),amount(c.outgoing),amount(c.revenue),amount(c.paid),c.successes+' / '+c.attempts,amount(c.spend),amount(c.demand),c.capacity?fixed(c.target*100/c.capacity):'—',esc(c.reason||(c.request?'Shortfall '+amount(c.request):c.spare?'Spare '+amount(c.spare):'Hold'))]))+'</details>';
 const replay=report.replay;
 if(replay){
  html+='<details id="ecoReplay"><summary>Forecast check · '+replay.windows+' historical windows</summary>'+
   '<p>Each test uses the previous '+o.days+' days to predict the next '+o.horizon+' days of net outbound demand. Lower mean absolute error is better. Observed traffic can be limited by available liquidity.</p>'+
   (replay.samples?line(ecoLabel('Channel observations'),num(replay.samples))+line(ecoLabel('Forecast error'),amount(Math.round(replay.error/replay.samples)))+
    line(ecoLabel('Error assuming no depletion'),amount(Math.round(replay.baseline/replay.samples)))+
    '<p>This checks recorded flows only. It cannot establish profit from an unexecuted payment.</p>':
    '<p>Insufficient history for a complete window.'+(replay.first?' Earliest retained forward · '+ecoTime(replay.first):'')+'</p>')+'</details>';
 }
 html+='<details id="ecoMethod"><summary>How decisions work</summary><p>Net demand is outgoing volume less organic replenishment, scaled to the forecast horizon and reduced for sparse observations. Only demand beyond spendable liquidity can justify a new payment.</p><p>Gross value uses the lower of historical yield and current advertised price at the observed mean size. Projected net subtracts the donor’s potential earnings and route fee. At most 32 pairs and five disjoint moves are considered.</p><p>Remote liquidity is unknown. A quote is an estimate. Quiet channels may have unseen demand. History is local, retained for up to 180 days and keyed by short channel ID.</p></details>';
 box.innerHTML=html;
 describeSections(box);
 for(const id of open)if($(id))$(id).open=true;
}
function ecoBadge(mode){
 $('ecoMode').classList.toggle('observing',mode==='automatic');
 $('ecoMode').textContent={off:'Off',simulation:'Simulation',automatic:'Automatic'}[mode];
}
async function economic(action='economic_status',mode=ecoState?.mode){
 if(ecoBusy||!data||tab!=='automation'||!$('economic').open||busy)return;
 if(ecoState&&ecoState.node!==data.node){ecoState=null;ecoDirty=false;$('ecoReady').hidden=true}
 const node=data.node,epoch=ecoStop;
 ecoBusy=true;
 $('ecoNotice').textContent=action==='economic_simulate'?'Checking liquidity and routes…':'';
 for(const id of ['ecoRun','ecoSave','ecoTest','ecoReset'])$(id).disabled=true;
 try{
  if(reading)await reading;
  if(quoting)await quoting.catch(()=>{});
  if(data.node!==node)return;
  if(epoch!==ecoStop)return;
  const body={node,revision:ecoState?.revision};
  if(action==='economic_save'||action==='economic_lab'){
   body.options=ecoValues();
   body.mode=mode;
   if(action==='economic_save'&&mode==='automatic'){
    const o=body.options;
    if(!confirm(`Authorize recurring Advanced payments every ${o.interval} minutes, starting now? Up to ${o.maximum} sat moved per check. Fees limited to ${o.fee} sat per payment, ${o.ppm} ppm, ${o.daily} sat per 24 hours and ${o.weekly} sat per 7 days. Runs with the browser closed.`))return;
    body.authorize_payments=true;
   }
  }
  if(action==='economic_save')for(const el of $('ecoInputs').querySelectorAll('input'))el.disabled=true;
  const state=await call(action,body);
  if(data.node!==node||epoch!==ecoStop)return;
  if(action==='economic_lab'){
   $('ecoCases').innerHTML=ecoTable(['Synthetic case','Forwards','Incoming','Net demand','Route ppm','Donor ppm','Decision','Projected net'],state.map(x=>[esc(x.name),x.count,amount(x.incoming),amount(x.demand),x.route,x.donor,esc(x.reason),amount(x.net)]));
   return;
  }
  if(ecoState?.node!==node||action==='economic_save'||(!ecoDirty&&ecoState.revision!==state.revision)){
   ecoControls(state);ecoChanges(false);
  }else if(ecoDirty&&ecoState.revision!==state.revision){
   $('ecoNotice').textContent='Another session changed the settings. Reload before saving.';
   return;
  }
  data.advancedMode=state.mode;
  ecoState=state;
  ecoRender(state);
 }catch(e){$('ecoNotice').textContent=e.message}
 finally{
  ecoBusy=false;
  for(const el of $('ecoInputs').querySelectorAll('input'))el.disabled=false;
  $('ecoRun').disabled=ecoDirty;$('ecoSave').disabled=!ecoDirty;
  $('ecoTest').disabled=false;$('ecoReset').disabled=false;
 }
}
$('economic').ontoggle=()=>{if($('economic').open)economic()};
$('economic').onclick=e=>{
 const mode=e.target.dataset.mode;
 if(mode){
  if(mode==='off'){
   if(ecoDirty&&!confirm('Stop Advanced and discard unsaved economic settings?'))return;
   const node=data.node,epoch=++ecoStop;
   $('ecoNotice').textContent='Stopping Advanced…';
   call('stop_advanced',{node}).then(state=>{
    if(data.node!==node||epoch!==ecoStop)return;
    data.advancedMode=state.mode;ecoState=state;
    ecoControls(state);ecoChanges(false);ecoRender(state);
    $('ecoNotice').textContent='Advanced is off. Submitted payments can still settle.';
   }).catch(err=>{$('ecoNotice').textContent='Stop unconfirmed. '+err.message});
  }else if(ecoState&&!ecoBusy&&mode!==ecoState.mode){
   if(ecoDirty){$('ecoOptions').open=true;$('ecoNotice').textContent='Save economic settings before switching modes.';return}
   if(mode==='automatic'&&data.rebalanceProfile?.profile?.enabled){
    $('ecoNotice').textContent='Switch Simple rebalance off before starting Automatic.';return
   }
   economic('economic_save',mode);
  }
  return;
 }
 const index=e.target.dataset.ecoReview;
 if(index==null||ecoBusy||busy)return;
 if(ecoDirty){$('ecoNotice').textContent='Save settings and simulate again before reviewing.';return}
 const offer=ecoState.latest.offers[Number(index)];
 modal('Review proposed payment','<p>Rechecking current demand and route…</p>',null);
 request('review',{args:{kind:'shift',adaptive:true},economic:{node:ecoState.node,revision:ecoState.revision,...offer}});
};
$('ecoForm').oninput=()=>ecoChanges(true);
$('ecoForm').onsubmit=e=>{e.preventDefault();economic('economic_save')};
$('ecoReset').onclick=()=>{ecoControls({...ecoState,options:ecoState.defaults});ecoChanges(true)};
$('ecoRun').onclick=()=>economic('economic_simulate');
$('ecoTest').onclick=()=>{
 if(!$('ecoForm').checkValidity()){$('ecoOptions').open=true;$('ecoForm').reportValidity();return}
 economic('economic_lab')
};
let statsRequest=0;
function localDate(date){
 return [date.getFullYear(),String(date.getMonth()+1).padStart(2,'0'),String(date.getDate()).padStart(2,'0')].join('-');
}
function statsPeriod(){
 const period=$('statsPeriod').value,day=$('statsDay');
 day.hidden=period!=='day';
 if(day.hidden)return {period};
 day.max=localDate(new Date());
 day.min=localDate(new Date(Date.now()-7*86400000));
 if(!day.value)day.value=day.max;
 if(!day.validity.valid)return null;
 const start=new Date(day.value+'T00:00:00'),end=new Date(start);
 end.setDate(start.getDate()+1);
 return {period,start:start.getTime()/1000,end:end.getTime()/1000};
}
$('statsPeriod').onchange=$('statsDay').onchange=()=>{
 $('autoMetrics').replaceChildren();
 $('autoPending').textContent='Loading statistics…';
 loadAutoStats();
};
async function loadAutoStats(){
 const request=++statsRequest,node=data.node;
 const current=()=>request===statsRequest&&node===data?.node&&tab==='automation';
 try{
  const range=statsPeriod();
  if(!range){
   $('autoMetrics').replaceChildren();
   $('autoPending').textContent='Choose a date within the last seven days.';
   return;
  }
  const {settled,failed,unresolved,moved,fees,channels,restored,untracked,planned,delivered}=await call('rebalance_logs',{outcome:'statistics',...range});
  if(!current())return;
  const resolved=settled+failed;
  const metrics=[['Total routed',amount(moved)],['Routing fees',amount(fees)],
   ['Real average rate',moved?num(1e6*fees/moved)+' ppm':'—'],
   ['Successful payments',num(settled)],['Failed payments',num(failed)],
   ['Success rate',resolved?(100*settled/resolved).toFixed(2)+'%':'—'],
   ['Average settled payment',settled?amount(Math.round(moved/settled)):'—'],
   ['Channels affected',num(channels)],
   ['Channels restored to band',untracked===settled&&settled?'—':num(restored)],
   ['Planned liquidity moved',planned?(100*delivered/planned).toFixed(2)+'%':'—']];
  $('autoMetrics').innerHTML=metrics.map(([label,value])=>`<div><small>${label}${label==='Success rate'?guide(label,marketHints.success):explain(label)}</small><b>${value}</b></div>`).join('');
  $('autoPending').textContent=num(unresolved)+' unresolved · Success rate excludes unresolved attempts. Plan totals use finished runs by start time.'+
   (range.period==='day'?' Local time · Only the last seven days are retained.':'')+
   (untracked?' Band restoration data unavailable for '+num(untracked)+' earlier payments.':'');
 }catch{
  if(!current())return;
  $('autoMetrics').replaceChildren();
  $('autoPending').textContent='Statistics unavailable. Retrying on refresh.';
 }
}
// The map only reads observations and log rows. It never issues a routing command.
// Keep progress relative to the current hop when the camera moves. Consume the
// frame's remaining CSS pixels across as many projected segments as necessary.
function advanceTraffic(track,points,now){
 let remaining=Math.max(0,now-track.previous)*track.rate/1000;
 track.previous=now;
 while(track.hop<points.length-1){
  const a=points[track.hop],b=points[track.hop+1];
  const length=Math.hypot(b.px-a.px,b.py-a.py);
  const distance=length*(1-track.fraction);
  if(remaining<distance){
   track.fraction+=remaining/length;
   break;
  }
  remaining-=distance;
  track.fraction=0;
  track.hop++;
  track.arrivals.push(now-remaining*1000/track.rate);
 }
 return track.hop+track.fraction;
}
const networkMap=(()=>{
 const canvas=$('mapCanvas'),ctx=canvas.getContext('2d'),info=$('mapInfo');
 let owner='',snapshot=null,nodes=new Map(),edges=[],selected='',hover='',trace=null,steps=[],active=-1;
 let historic=false,fetching=false,recover=null,request=0,checked=0,dirty=false,frame=0,drag=null;
 let zoom=1,dx=0,dy=0,width=0,height=0,scale=1,units='',positions={};
 const search=$('mapSearch').querySelector('input');
 const palette=()=>{const css=getComputedStyle($('mapStage'));
  return Object.fromEntries(['Red','Grey','Link','Yellow','Try','Ok','ink','inset','surface','sub'].map(k=>[k,css.getPropertyValue('--'+(k[0]===k[0].toUpperCase()?'map':'')+k).trim()]))};
 const title=id=>nodes.get(id)?.alias||(id?short(id):'Unknown');
 const name=id=>esc(title(id));
 const tone=n=>n.id===owner?'Red':n.missed>snapshot.threshold?'Yellow':n.direct?'Red':'Grey';
 const notice=msg=>{$('mapNotice').hidden=!msg;$('mapNotice').textContent=msg};
 const hint=(target,label,body)=>target.insertAdjacentHTML('beforeend',guide(label,body));
 hint($('mapMinutes').parentElement,'Refresh interval','Minutes between background observations. Live opens the last saved graph immediately. Missed observations never count as disconnects.');
 hint($('mapThreshold').parentElement,'Offline after','Yellow marks direct channel peers disconnected for more than this many consecutive observations. Gossip alone cannot confirm remote uptime.');
 hint($('mapDates'),'Historic snapshots','Choose a recorded local time within the last 180 days. History begins at the first successful collection.');
 hint(document.querySelector('.mapTabs'),'Map views','Live shows the newest saved graph. Historic lets you inspect earlier channel mappings without changing your node.');
 function fit(){zoom=1;dx=dy=0;paint()}
 function paint(){
  if(!frame)frame=requestAnimationFrame(()=>{frame=0;if(tab==='map')draw()});
 }
 const layout=$('mapLayoutMode'),center=$('mapCenter');
 hint($('mapLayoutLabel'),'Layout','Capacity ranks total channel size. Centrality measures shortest paths through each node. Connectivity counts unique peers. Profitability uses your recorded 30-day margin. Force-directed groups linked nodes.');
 hint($('mapCenterLabel'),'Center my node','Pin your node at the graph origin. Turn off to position it by the same rules as every other node.');
 const panel=canvas.closest('.mapPanel'),full=$('mapFull'),hideNames=$('mapHide');
 function syncFull(){
  const expanded=document.fullscreenElement===panel||panel.classList.contains('expandedMap');
  full.textContent=expanded?'Exit full screen':'Full screen';
  full.setAttribute('aria-pressed',String(expanded));
  paint();
 }
 document.addEventListener('fullscreenchange',syncFull);
 full.onclick=async()=>{
  if(document.fullscreenElement===panel){await document.exitFullscreen();return}
  if(!panel.classList.contains('expandedMap')&&document.fullscreenEnabled){
   try{await panel.requestFullscreen();return}catch{}
  }
  panel.classList.toggle('expandedMap');
  syncFull();
 };
 document.addEventListener('keydown',e=>{
  if(e.key==='Escape'&&panel.classList.contains('expandedMap')){
   e.stopPropagation();panel.classList.remove('expandedMap');syncFull();
  }
 },true);
 const lines=$('mapChannels');
 hint($('mapChannelsLabel'),'Channels','Turn off to hide channel lines. Select a node to show only its channels. Click empty space to clear the selection.');
 hint($('mapHideLabel'),'Hide names','Hover over a node to see its name or tap it for details. Map preferences are saved automatically for this node in this browser.');
 const spacingInput=$('mapSpacing');
 let spread=1;
 const distanceFactor=()=>trace?1:spread;
 hint($('mapSpacingLabel'),'Node spacing','Set distances from 0.5× to 10× without resizing nodes. Middle-drag anywhere to pan. Fit adjusts zoom to show the graph. Spacing saves automatically.');
 spacingInput.oninput=()=>{
  const next=spacingInput.valueAsNumber;
  if(!spacingInput.validity.valid||!Number.isFinite(next)||next===spread)return;
  // Keep the point at the viewport center fixed.
  dx*=next/spread;dy*=next/spread;spread=next;
  saveView();paint();
 };
 spacingInput.onblur=()=>{spacingInput.value=spread};
 spacingInput.onkeydown=e=>{if(e.key==='Enter')spacingInput.blur()};
 const emphasize=$('mapEmphasize'),perspective=$('mapPerspective'),fade=$('mapFade'),backdrop=$('mapBackdrop');
 const effects=$('mapEffects'),depthPanel=$('mapDepth');
 hint($('mapEmphasizeLabel'),'Emphasize me','Enlarge your marker. Turn off to size it by capacity like other nodes. Your ring stays visible in both modes.');
 hint($('mapPerspectiveLabel'),'Stronger perspective','Near nodes appear larger and move farther as you rotate. The underlying layout stays fixed.');
 hint($('mapFadeLabel'),'Fade distant objects','Dim distant nodes and channels to reduce overlap. Selected links stay prominent.');
 hint($('mapBackdropLabel'),'Shaded background','Replace the dot grid with a soft gradient in 3D.');
 // Replay uses a separate transparent layer so the graph only redraws on view changes.
 const light=$('trafficLight'),glow=light.getContext('2d'),hud=$('trafficHud');
 const from=$('trafficFrom'),through=$('trafficTo'),speed=$('trafficSpeed'),lists=$('trafficLists');
 const status=$('trafficStatus'),toggle=$('trafficToggle'),traffic=$('trafficAll');
 const columns={rebalance:$('trafficRebalances'),forward:$('trafficForwards')};
 let highlights=null,batch=null,history=[],generation=0,loading=false;
 const [timed,fixed]=speed.querySelectorAll('optgroup');
 for(let i=1;i<=10;i++)timed.append(new Option(i+' s',i));
 for(const rate of [50,100,150,200,300,400,600,800,1000])fixed.append(new Option(rate+' px/s','px'+rate));
 hint(speed.parentElement,'Playback','Seconds set the total time for each transaction. Fixed speed moves the light in screen pixels per second. Longer paths take longer. Changes apply from the next transaction, including live traffic.');
 const live=$('trafficLive');
 hint($('trafficLiveLabel'),'Live traffic','Animate new settled activity on each dashboard refresh while the live map is visible. Uses Replay speed and Data exclusions. Dates apply only to history.');
 let watching=null,inView=false;
 function watch(){
  return live.checked&&inView&&!document.hidden&&tab==='map'&&snapshot&&!historic&&!trace&&owner===data?.node?watching:null;
 }
 function syncWatch(){
  if(!live.checked||!inView||document.hidden||tab!=='map'||!snapshot||historic||trace||owner!==data?.node){
   watching=null;
   if(batch?.live)stopReplay('Live traffic paused.');
  }else if(!watching){
   watching={seen:null};
   setTimeout(()=>{if(watch())refresh()},0);
  }
 }
 new IntersectionObserver(([entry])=>{inView=entry.isIntersecting;syncWatch()}).observe(canvas);
 document.addEventListener('visibilitychange',syncWatch);
 live.onchange=()=>{saveReplay();syncWatch()};
 function observeTraffic(session,feed){
  if(session!==watch()||!feed)return;
  // Baseline each viewing session and exclusion revision. Ignore overlapping observations.
  const baseline=!session.seen||session.revision!==feed.revision;
  const fresh=baseline?[]:feed.rows.filter(r=>!session.seen.has(r.ref));
  session.revision=feed.revision;
  session.seen??=new Map();
  for(const row of feed.rows)session.seen.set(row.ref,Date.now());
  for(const [ref,at] of session.seen)if(Date.now()-at>3600000)session.seen.delete(ref);
  if(baseline&&batch?.live)stopReplay('Live traffic updated.');
  if(fresh.length&&!highlights&&!loading&&(!batch||batch.live))startReplay(fresh,true);
 }
 const replayKey=()=>'zeus.replay.'+owner;
 function restoreReplay(){
  let pref;
  try{pref=JSON.parse(localStorage.getItem(replayKey()))}catch{}
  live.checked=pref?.live===true;
  from.value=pref?.from||'';through.value=pref?.through||'';
  speed.value=pref?.speed||'3';
  if(!speed.value)speed.value='3';
  lists.hidden=true;toggle.setAttribute('aria-expanded','false');
  status.textContent='Blank dates use all retained activity · Local time · Data exclusions apply';
 }
 function saveReplay(){
  try{localStorage.setItem(replayKey(),JSON.stringify({from:from.value,through:through.value,speed:speed.value,live:live.checked}))}
  catch{notice('Replay settings could not be saved in this browser.')}
 }
 function peerAt(scid){
  const edge=snapshot?.edges[scid];
  return edge?.[0]===owner?edge[1]:edge?.[1]===owner?edge[0]:null;
 }
 function routeIds(row){
  if(row.path.length<2)return null;
  const ids=[row.forward?peerAt(row.path[0]):owner];
  for(const [i,scid] of row.path.entries()){
   const edge=snapshot.edges[scid],last=ids.at(-1);
   if(!edge||!nodes.has(last))return null;
   const next=edge[0]===last?edge[1]:edge[1]===last?edge[0]:null;
   if(!nodes.has(next)||(row.hops?.[i]?.[0]&&row.hops[i][0]!==next))return null;
   ids.push(next);
  }
  return (row.forward?ids.length===3&&ids[1]===owner:ids.at(-1)===owner)?ids:null;
 }
 function renderTraffic(more=null){
  for(const [kind,box] of Object.entries(columns)){
   if(more&&kind!==more)continue;
   const rows=history.filter(r=>r.kind===kind).reverse();
   const limit=more?box.querySelectorAll('[data-row]').length+100:100;
   const peer=scid=>peerAt(scid)?name(peerAt(scid)):esc(scid||'Unknown');
   box.innerHTML=rows.slice(0,limit).map(r=>{
    return '<div class="trafficRow"><span>'+peer(r.path[0])+' → '+peer(r.path.at(-1))+
     '<small>'+(r.approximate?'≈ ':'')+esc(ecoTime(r.at))+' · '+esc(amount(r.amount))+
     ' · '+(r.forward?'Earned ':'Paid ')+esc(amount(r.fee))+'</small></span><div class="routeActions"><button data-show="'+r.index+'">Show</button><button data-row="'+r.index+'">Replay</button></div></div>';
   }).join('')||'<small>No activity in this range.</small>';
   if(rows.length>limit)box.insertAdjacentHTML('beforeend','<button data-more="'+kind+'">Show more · '+num(rows.length-limit)+' remaining</button>');
   if(!more)box.scrollTop=0;
  }
 }
 function clearHighlights(){
  if(!highlights)return;
  ({zoom,dx,dy,yaw,pitch}=highlights.camera);
  highlights=null;hud.hidden=true;$('trafficStop').textContent='Stop';
  viewControls();paint();
 }
 function exitRoute(){
  if(!trace)return;
  trace=recover=null;active=-1;selected=hover='';drag=null;
  request++;fetching=false;info.scrollTop=0;notice('');
  if(snapshot){showInfo();tabs()}
  fit();
 }
 function leave(reselect){
  if(reselect){if(trace)$('mapLive').click();return}
  leaveReplay();
  if(trace){exitRoute();historic=false;checked=0;watching=null}
  else if(fetching&&!dirty){request++;fetching=false;checked=0;historic=!!snapshot&&snapshot.at!==snapshot.latest}
 }
 function showPaths(rows){
  if(batch)stopReplay();
  else clearHighlights();
  const links=new Map(),vertices=new Set();
  let count=0;
  for(const row of rows){
   const ids=routeIds(row);
   if(!ids)continue;
   count++;
   row.path.forEach((scid,i)=>{
    const a=ids[i],b=ids[i+1];
    vertices.add(a);vertices.add(b);
    links.set(scid,{a,b});
   });
  }
  const skipped=rows.length-count;
  const label=count+' highlighted'+(skipped?' · '+skipped+' unavailable on this map':'');
  if(!count){
   status.textContent=rows.length?'No complete paths on this map. Try a historic observation.':'No activity in this range.';
   notice(status.textContent);return;
  }
  exitRoute();
  highlights={links,vertices,camera:{zoom,dx,dy,yaw,pitch},failed:rows[0].outcome==='failed',planned:rows[0].outcome==='unresolved'};
  hud.firstElementChild.textContent=status.textContent=label+(highlights.failed?' · Failed attempt':highlights.planned?' · Unconfirmed':'');
  $('trafficStop').textContent='Clear highlights';hud.hidden=false;
  hover=selected='';notice('');showInfo();fit();zoom=1/spread;
  canvas.scrollIntoView({block:'center'});
 }
 function stopReplay(message){
  clearHighlights();
  generation++;loading=false;traffic.disabled=false;
  if(batch){
   cancelAnimationFrame(batch.frame);
   if(!batch.live){
    ({zoom,dx,dy,yaw,pitch,selected}=batch.camera);
   }
   batch=null;hud.hidden=light.hidden=true;showInfo();paint();
  }
  if(message)status.textContent=message;
 }
 function leaveReplay(){
  watching=null;stopReplay();history=[];lists.hidden=true;toggle.setAttribute('aria-expanded','false');
  for(const box of Object.values(columns))box.replaceChildren();
  status.textContent='Blank dates use all retained activity · Local time · Data exclusions apply';
 }
 // The dashboard writer can temporarily block reads. Never retry a settings change.
 async function readMap(action,args,current){
  for(let attempt=0;current();attempt++){
   try{return await call(action,args)}
   catch(e){
    if(!e.message.startsWith('Another request')||attempt>=4)throw e;
    await new Promise(resolve=>setTimeout(resolve,300*2**attempt));
   }
  }
 }
 async function loadTraffic(play=false){
  if(play||!highlights)stopReplay();
  const ticket=++generation,node=owner;
  history=[];
  for(const box of Object.values(columns))box.replaceChildren();
  if(!snapshot){status.textContent='Waiting for the network graph…';return}
  const first=from.value?new Date(from.value+'T00:00:00').getTime()/1000:0;
  const end=through.value?new Date(through.value+'T00:00:00'):null;
  if(end)end.setDate(end.getDate()+1);
  const stop=end?end.getTime()/1000:Number.MAX_SAFE_INTEGER;
  if(!from.validity.valid||!through.validity.valid||!(stop>first)){status.textContent='Choose a valid date range.';return}
  loading=traffic.disabled=true;
  const rows=[];
  try{
   let until,revision;
   for(const kind of ['forward','rebalance']){
    for(let page=1;;page++){
     status.textContent='Loading activity · '+num(rows.length)+' records';
     const log=await readMap('transaction_history',{node,kind,page,days:180,sort:'at',desc:false,replay:[first,stop],until},
      ()=>ticket===generation);
     if(ticket!==generation)return;
     until=log.until;
     if(revision!==undefined&&revision!==log.exclusions?.revision)throw Error('Exclusions changed. Reload Replay.');
     revision=log.exclusions?.revision;
     for(const r of log.rows)if(r.at>=first&&r.at<stop)rows.push({...r,kind,forward:kind==='forward'});
     if(page>=log.pages)break;
    }
   }
   history=rows.sort((a,b)=>a.at-b.at);
   history.forEach((r,i)=>r.index=i);
   if(!lists.hidden)renderTraffic();
   status.textContent=num(rows.length)+' records · Local time · Oldest first during replay · Data exclusions apply';
   if(play)startReplay(rows);
  }catch(e){
   if(ticket===generation){
    status.textContent=e.message+' ';
    const retry=document.createElement('button');
    retry.textContent='Retry';retry.onclick=()=>loadTraffic(play);status.append(retry);
   }
  }
  finally{if(ticket===generation)loading=traffic.disabled=false}
 }
 function startReplay(rows,isLive=false){
  if(!isLive){stopReplay();exitRoute()}
  if(!snapshot||trace)return;
  const queue=[];
  for(const row of rows){
   const ids=routeIds(row);
   if(ids)queue.push({row,ids});
  }
  const skipped=rows.length-queue.length;
  const note=skipped?' · '+skipped+' unavailable on this map':'';
  if(!queue.length){status.textContent=rows.length?'No complete paths'+note:'No activity in this range.';return}
  if(isLive&&batch?.live){
   batch.queue.push(...queue);
   return;
  }
  batch={live:isLive,queue,index:0,camera:{zoom,dx,dy,yaw,pitch,selected},note};
  hud.hidden=light.hidden=false;
  if(!isLive){
   selected=hover='';showInfo();fit();zoom=1/spread;
   canvas.scrollIntoView({block:'center'});
  }
  batch.frame=requestAnimationFrame(animateTraffic);
 }
 function animateTraffic(now){
  if(!batch)return;
  if(tab!=='map'||owner!==data?.node){leaveReplay();return}
  const {queue,index,note}=batch,{row,ids}=queue[index];
  if(batch.start==null){
   batch.start=now;
   batch.track=speed.value.startsWith('px')?
    {rate:Number(speed.value.slice(2)),previous:now,hop:0,fraction:0,arrivals:[now]}:null;
   if(!batch.track)batch.ms=Number(speed.value)*1000;
   const label=(batch.live?'Live · ':'')+(index+1)+' / '+queue.length+' · '+(row.forward?'Routed':'Rebalance')+' · '+ecoTime(row.at)+' · '+amount(row.amount);
   hud.firstElementChild.textContent=label;
   status.textContent=label+note;
  }
  if(light.width!==canvas.width||light.height!==canvas.height){light.width=canvas.width;light.height=canvas.height}
  glow.setTransform(light.width/width,0,0,light.height/height,0,0);
  glow.clearRect(0,0,width,height);
  const pts=ids.map(id=>nodes.get(id)),last=pts.length-1;
  const color=row.forward?'#21daca':'#ff5379';
  const position=batch.track?advanceTraffic(batch.track,pts,now):Math.min(1,(now-batch.start)/batch.ms)*last;
  const hop=Math.min(last-1,Math.floor(position));
  const a=pts[hop],b=pts[hop+1],fraction=position-hop;
  const x=a.px+(b.px-a.px)*fraction,y=a.py+(b.py-a.py)*fraction;
  glow.save();glow.lineCap='round';glow.strokeStyle=color;glow.lineWidth=2.5;
  glow.shadowColor=color;glow.shadowBlur=10;
  glow.globalAlpha=.4;glow.beginPath();
  pts.forEach(n=>glow.lineTo(n.px,n.py));glow.stroke();
  glow.globalAlpha=1;glow.beginPath();
  for(let i=0;i<=hop;i++)glow.lineTo(pts[i].px,pts[i].py);
  glow.lineTo(x,y);glow.stroke();
  function pulse(px,py,r,strength){
   const g=glow.createRadialGradient(px,py,0,px,py,r);
   g.addColorStop(0,'white');g.addColorStop(.33,color);g.addColorStop(1,color+'00');
   glow.globalAlpha=strength;glow.fillStyle=g;glow.fillRect(px-r,py-r,2*r,2*r);
  }
  pts.forEach((n,i)=>{
   if(batch.track&&i>batch.track.hop)return;
   const age=batch.track?now-batch.track.arrivals[i]:(position-i)*batch.ms/last;
   if(age>=-90&&age<360)pulse(n.px,n.py,n.radius+19,1-Math.abs(age)/(age<0?90:360));
  });
  pulse(x,y,16,1);glow.fillStyle='white';glow.beginPath();glow.arc(x,y,4,0,2*Math.PI);glow.fill();
  glow.restore();
  if(position>=last){
   if(index+1===queue.length){
    batch.frame=requestAnimationFrame(()=>{
     if(index+1===queue.length)stopReplay((batch.live?'Live traffic · ':'Replayed ')+queue.length+note);
     else{batch.index++;batch.start=null;animateTraffic(performance.now())}
    });return;
   }
   batch.index++;batch.start=null;
  }
  batch.frame=requestAnimationFrame(animateTraffic);
 }
 toggle.onclick=()=>{
  lists.hidden=!lists.hidden;toggle.setAttribute('aria-expanded',String(!lists.hidden));
  if(lists.hidden||loading)return;
  if((batch&&!batch.live)||(highlights&&history.length))renderTraffic();
  else loadTraffic();
 };
 traffic.onclick=()=>loadTraffic(true);
 $('trafficStop').onclick=()=>{
  if(!highlights)return stopReplay('Replay stopped.');
  clearHighlights();
  if(!loading)status.textContent='Highlights cleared.';
 };
 lists.onclick=e=>{
  const b=e.target.closest('button');
  if(!b||loading)return;
  if(b.dataset.more)renderTraffic(b.dataset.more);
  else if(b.dataset.showAll)showPaths(history.filter(r=>r.kind===b.dataset.showAll));
  else if(b.dataset.show!=null)showPaths([history[Number(b.dataset.show)]]);
  else if(b.dataset.play)startReplay(history.filter(r=>r.kind===b.dataset.play));
  else if(b.dataset.row)startReplay([history[Number(b.dataset.row)]]);
 };
 speed.onchange=saveReplay;
 from.onchange=through.onchange=()=>{
  saveReplay();stopReplay('Range changed.');history=[];
  if(!lists.hidden)loadTraffic();
 };
 const three=$('map3D'),spatial=()=>three.checked&&!trace;
 const gestures=$('mapGesture'),flatHint=gestures.textContent,flatLabel=canvas.getAttribute('aria-label');
 let yaw=0,pitch=0;
 hint($('map3DLabel'),'3D map','Drag to rotate. Hold Shift while dragging to pan. Use Fit to recenter or Reset view to restore the initial angle. Saved 2D positions stay unchanged.');
 effects.onclick=()=>{
  depthPanel.hidden=!depthPanel.hidden;
  effects.setAttribute('aria-expanded',String(!depthPanel.hidden));
 };
 function viewControls(){
  emphasize.disabled=!!trace;
  effects.hidden=!spatial();
  if(effects.hidden){depthPanel.hidden=true;effects.setAttribute('aria-expanded','false')}
  $('mapStage').classList.toggle('shaded',spatial()&&backdrop.checked);
  spacingInput.disabled=lines.disabled=hideNames.disabled=!!trace;
  three.disabled=!!trace;
  gestures.textContent=spatial()?'Drag to rotate · Middle-drag or Shift-drag to pan · Scroll to zoom · Select a node':flatHint;
  canvas.setAttribute('aria-label',spatial()?'3D network graph. Arrow keys rotate, Shift and arrows pan, plus and minus zoom. Search or use the peer list to select nodes.':flatLabel);
  $('mapReset').title=spatial()?'Restore initial rotation and zoom':'Clear manually dragged positions for this layout';
  $('mapReset').textContent=spatial()?'Reset view':'Reset layout';
 }
 function saveView(){
  try{localStorage.setItem('zeus.layout.'+owner,JSON.stringify([layout.value,center.checked,three.checked,hideNames.checked,spread,lines.checked,emphasize.checked,perspective.checked,fade.checked,backdrop.checked]))}
  catch{notice('Map preferences could not be saved in this browser.')}
 }
 lines.onchange=()=>{
  saveView();
  if(!lines.checked&&selected)pick('');
  else paint();
 };
 for(const control of [emphasize,perspective,fade,backdrop]){
  control.onchange=()=>{saveView();viewControls();paint()};
 }
 hideNames.onchange=()=>{saveView();paint()};
 three.onchange=()=>{saveView();drag=null;hover='';viewControls();fit()};
 function orbit(x,y){
  yaw+=x*.008;
  pitch=Math.max(-Math.PI/2,Math.min(Math.PI/2,pitch-y*.008));
  hover='';paint();
 }
 // Lift the ranked spiral into concentric shells before applying manual 2D edits.
 function project(n){
  const [x,y,z]=n.xyz;
  const u=x*Math.cos(yaw)+z*Math.sin(yaw),v=z*Math.cos(yaw)-x*Math.sin(yaw);
  const depth=y*Math.sin(pitch)+v*Math.cos(pitch);
  // The graph fits a unit sphere. Keep its silhouette inside Fit with a closer camera.
  const lens=perspective.checked?Math.sqrt(1.65**2-1)/(1.65-depth):3.2/(3.2-depth);
  const size=Math.max(1,Math.min(width-48,height-124))*.47*zoom*lens*spread;
  return {x:u*size,y:(y*Math.cos(pitch)-v*Math.sin(pitch))*size,depth,lens};
 }
 const placementKey=()=>'zeus.map.'+owner+'.'+layout.value+'.'+center.checked;
 function restorePositions(){
  positions={};
  try{
   const legacy=layout.value==='capacity'&&center.checked?localStorage.getItem('zeus.map.'+owner):null;
   positions=JSON.parse(localStorage.getItem(placementKey())||legacy)||{};
  }catch{}
 }
 function changeLayout(){
  saveView();
  restorePositions();fit();hover='';
  if(snapshot)build();
 }
 layout.onchange=center.onchange=changeLayout;
 $('mapReset').onclick=()=>{
  if(spatial()){yaw=pitch=0;fit();return}
  positions={};
  try{localStorage.setItem(placementKey(),'{}')}catch{}
  fit();if(snapshot)build();
 };
 // Bounded cooling with repulsion and a spring per channel. Deterministic spiral seed.
 function relax(list){
  const count=list.length,spacing=600/Math.sqrt(count);
  const links=edges.map(e=>[nodes.get(e.a),nodes.get(e.b)]);
  const rounds=Math.max(16,Math.min(120,Math.floor(24000/count)));
  const stride=Math.max(1,Math.ceil(count/500));
  for(let t=0;t<rounds;t++){
   for(const n of list){n.fx=-n.x*.35;n.fy=-n.y*.35}
   for(let i=0;i<count;i++){
    const a=list[i];
    for(let j=i+1+t%stride;j<count;j+=stride){
     const b=list[j],x=a.x-b.x,y=a.y-b.y;
     const force=spacing*spacing*stride/(x*x+y*y+1);
     a.fx+=x*force;a.fy+=y*force;b.fx-=x*force;b.fy-=y*force;
    }
   }
   for(const [a,b] of links){
    const x=a.x-b.x,y=a.y-b.y,k=Math.hypot(x,y)/spacing;
    a.fx-=x*k;a.fy-=y*k;b.fx+=x*k;b.fy+=y*k;
   }
   for(const n of list){
    if(n.id===owner&&center.checked)continue;
    const step=Math.min(.4,34*(1-t/rounds)**2/Math.max(.001,Math.hypot(n.fx,n.fy)));
    n.x+=n.fx*step;n.y+=n.fy*step;
   }
  }
  let extent=1;
  for(const n of list)extent=Math.max(extent,Math.hypot(n.x,n.y));
  for(const n of list){n.x*=480/extent;n.y*=310/extent}
 }
 function position(list){
  const mode=layout.value,pinned=center.checked;
  const score=n=>mode==='centrality'?n.central:mode==='connectivity'?n.peers.size:mode==='profit'?n.profit:n.capacity;
  const ranked=list.filter(n=>!pinned||n.id!==owner);
  ranked.sort((a,b)=>(score(b)??-Infinity)-(score(a)??-Infinity)||a.id.localeCompare(b.id));
  const known=ranked.filter(n=>score(n)!=null).length;
  const gap=known<ranked.length;
  if(pinned)Object.assign(nodes.get(owner),{x:0,y:0});
  ranked.forEach((n,i)=>{
   const angle=i*2.39996323;
   const r=i<known?Math.sqrt((i+Number(pinned))/Math.max(1,known-1+Number(pinned)))*(gap ? .76 : 1):
    Math.sqrt(.68+.32*(i-known+1)/(ranked.length-known));
   n.x=Math.cos(angle)*r*480;n.y=Math.sin(angle)*r*310;
  });
  if(mode==='force')relax(list);
  for(const n of list){
   const x=n.x/480,y=n.y/310;
   // Stable latitude per public key keeps successive snapshots comparable.
   let hash=2166136261;
   for(const ch of n.id)hash=Math.imul(hash^ch.charCodeAt(0),16777619);
   hash=Math.imul(hash^(hash>>>16),0x85ebca6b);
   const latitude=hash/2147483648*(mode==='force'?.55:.96);
   const ring=Math.sqrt(1-latitude*latitude);
   n.xyz=[x*ring,y*ring,Math.hypot(x,y)*latitude];
   const xy=positions[n.id];
   if(!(pinned&&n.id===owner)&&Array.isArray(xy)&&xy.length===2&&xy.every(Number.isFinite))[n.x,n.y]=xy;
  }
  $('mapCriterion').textContent={
   capacity:'Larger total channel capacity toward the center',
   connectivity:'More distinct channel peers toward the center',
   centrality:'Higher shortest-path betweenness toward the center',
   force:'Connected nodes attract each other. Parallel channels strengthen the link.',
   profit:'30-day forwarding revenue − rebalance fees · '+(known?'Higher margins toward the center.'+(gap?' Outer ring has no data.':''):'No settled peer activity in retained history.')
  }[mode];
 }
 function build(){
  nodes=new Map();edges=[];
  for(const [id,n] of Object.entries(snapshot.nodes))nodes.set(id,{...n,id,capacity:0,links:[],peers:new Set(),direct:false});
  for(const [scid,[a,b,cap]] of Object.entries(snapshot.edges)){
   const direct=a===owner||b===owner;
   const edge={scid,a,b,cap,direct};
   edges.push(edge);
   for(const id of [a,b]){
    const n=nodes.get(id);
    n.links.push(edge);n.capacity+=cap;n.peers.add(id===a?b:a);
    if(direct)n.direct=true;
   }
  }
  const sorted=[...nodes.values()].sort((a,b)=>b.capacity-a.capacity||a.id.localeCompare(b.id));
  const max=sorted[0]?.capacity||1;
  for(const n of sorted)n.r=3.6+7*Math.sqrt(n.capacity/max);
  position(sorted);
  $('mapNames').replaceChildren(...sorted.map(n=>new Option(title(n.id)+' · '+short(n.id),n.id)));
  if(!nodes.has(selected))selected='';
  if(trace)resolveRoute();
  showInfo();paint();
 }
 // Fill historic gaps only where the previous or following endpoint proves direction.
 function resolveRoute(){
  const path=trace.path,ids=Array(path.length+1).fill(null);
  if(trace.forward)ids[1]=owner;
  else ids[0]=ids[path.length]=owner;
  for(const [i,hop] of (trace.hops||[]).entries())if(hop[0])ids[i+1]=hop[0];
  for(const order of [path.map((_,i)=>i),path.map((_,i)=>i).reverse()]){
   for(const i of order){
    const edge=snapshot.edges[path[i]];
    if(!edge)continue;
    const [a,b]=edge,other=k=>k===a?b:k===b?a:null;
    if(!ids[i+1])ids[i+1]=other(ids[i]);
    if(!ids[i])ids[i]=other(ids[i+1]);
   }
  }
  const failed=trace.outcome==='failed'&&trace.channel?path.indexOf(trace.channel):-1;
  steps=path.map((scid,i)=>{
   const msat=trace.forward?trace.amount+(i?0:trace.fee):trace.hops?.[i]?.[1]??(i===path.length-1?trace.amount:null);
   const next=trace.forward?(i?null:trace.amount):trace.hops?.[i+1]?.[1];
   const state=trace.outcome==='settled'?'Ok':failed<0?'Grey':i<failed?'Try':i===failed?'Red':'Grey';
   return {scid,i,a:ids[i],b:ids[i+1],state,msat,fee:next!=null&&msat!=null?msat-next:null};
  });
 }
 function showInfo(){
  units=denomination;
  const colors=palette();
  const dot=k=>'<i style="background:'+colors[k]+'"></i>';
  const labels=trace?[['Ok','Settled'],['Try','Attempted'],['Red','Reported failure'],['Grey','Unconfirmed']]:
    [['Red','My node & channel peers'],['Link','My channels'],['Grey','Other'],['Yellow','Disconnected']];
  $('mapLegend').innerHTML=labels.map(([k,t])=>'<span>'+dot(k)+t+'</span>').join('')+
   (trace?'':'<span class="batchKey"><i></i>Open Channels selection</span>');
  $('mapStamp').textContent=(historic?'Historic':'Last observation')+' · '+ecoTime(snapshot.at);
  $('subtitle').textContent=num(nodes.size)+' nodes · '+num(edges.length)+' channels · Every '+snapshot.minutes+' min';
  viewControls();
  layout.disabled=center.disabled=$('mapReset').disabled=!!trace;
  $('mapCriterion').hidden=!!trace;
  if(trace){
   const paid=trace.outcome==='settled';
   info.innerHTML='<div class="mapBack"><button data-return>← '+(trace.fromData?'Data':'Logs')+'</button><button data-clear>Clear route</button><button data-on-map>Show on map</button></div>'+
    '<small>'+esc(ecoTime(trace.at))+(trace.fromData?'':' · Run '+esc(trace.run.slice(0,8)))+'</small><h2>'+esc({settled:'Settled',failed:'Failed',unresolved:'Unresolved'}[trace.outcome])+' route'+guide('Route','Numbers follow the logged channel order. Dashed segments have no confirmed traversal. Missing historical identities stay unknown. Hop fees are differences between successive amounts.')+'</h2>'+
    line(trace.forward?'Forwarded':paid?'Delivered':'Requested',amount(trace.amount))+(paid?line(trace.forward?'Fees earned':'Fees paid',amount(trace.fee)):'')+
    (trace.reason?'<p>'+esc(trace.reason)+'</p>':'')+
    (trace.outcome==='failed'&&!steps.some(s=>s.state==='Red')?'<p>Failure location unknown.</p>':'')+
    '<p>'+(trace.forward?'Incoming peer → your node → outgoing peer. Other hops are unknown.':trace.hops?.every(h=>h[0])?'Recorded hop identities.':'Reconstructed from channel IDs where possible.')+' '+(paid?'':'Amounts are planned.')+'</p>'+
    steps.map(s=>'<button class="mapPeer '+(active===s.i?'active':'')+'" data-hop="'+s.i+'"><span>'+dot(s.state)+(s.i+1)+'. '+name(s.a)+' → '+name(s.b)+'<small>'+esc(s.scid)+' · '+({Ok:'Settled',Red:'Reported failure',Try:'Attempted',Grey:'Unconfirmed'})[s.state]+'</small></span><span>'+amount(s.msat)+(s.fee!=null?'<small>'+amount(s.fee)+' fee</small>':'')+'</span></button>').join('');
   return;
  }
  const n=nodes.get(selected||owner);
  const links=[...n.links].sort((a,b)=>b.cap-a.cap);
  const status=n.id===owner?'My node':n.direct?(n.missed?'Disconnected · '+n.missed+' cycles':'Direct channel peer'):'Public network';
  info.innerHTML='<div class="mapBack"><small>'+dot(tone(n))+status+'</small>'+(selected?'<button data-clear>Overview</button>':'')+'</div>'+
   '<h2>'+name(n.id)+'</h2><code>'+esc(n.id)+'</code>'+
   [['Capacity',amount(n.capacity),'capacity'],['Channels',num(links.length),'count'],['Peers',num(n.peers.size)],['Centrality',n.central==null?'—':num(n.central)+'%','central'],['Out ppm',num(n.outgoing),'outgoing'],['In ppm',num(n.incoming),'incoming'],['Out base',n.base==null?'—':num(n.base)+' msat','base']].map(([label,v,k])=>line(label, v+guide(label,k==='capacity'?'Combined size of the mapped channels, counting each short ID once.':columnHelp[k]||'Distinct neighbours connected by mapped channels.'))).join('')+
   (layout.value==='profit'?line('30-day margin',amount(n.profit)+guide('30-day margin','Your settled outgoing forwarding revenue less fees paid to refill this peer’s channels. Your node shows the total across all channels. Excludes chain fees and operating costs. A dash means no settled data.')):'')+
   '<h3>Channel neighbours'+guide('Channel neighbours','Each row is one channel in this snapshot. Select a neighbour to see its other channels. Capacity includes both sides.')+'</h3>'+links.map(e=>{
    const id=e.a===n.id?e.b:e.a;
    return '<button class="mapPeer" data-peer="'+esc(id)+'"><span>'+dot(tone(nodes.get(id)))+name(id)+'<small>'+esc(e.scid)+'</small></span><span>'+amount(e.cap)+'</span></button>';
   }).join('');
 }
 function pick(id){
  exitRoute();selected=id;hover='';active=-1;info.scrollTop=0;notice('');
  showInfo();paint();
 }
 function draw(){
  width=canvas.clientWidth;height=canvas.clientHeight;
  if(!width||!height)return;
  const dpr=Math.min(devicePixelRatio||1,2);
  if(canvas.width!==Math.round(width*dpr)||canvas.height!==Math.round(height*dpr)){
   canvas.width=Math.round(width*dpr);canvas.height=Math.round(height*dpr);
  }
  ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,width,height);
  if(!snapshot)return;
  const c=palette(),focus=nodes.get(hover||selected),small=width<530;
  const markerScale=Math.min((width-48)/960,(height-150)/620)*zoom;
  scale=markerScale*distanceFactor();
  const cx=width/2+dx,cy=height/2+dy;
  const space=spatial(),order=space?[...nodes.values()]:nodes.values();
  for(const n of nodes.values()){
   const point=space?project(n):null;
   n.px=cx+(space?point.x:n.x*scale);n.py=cy+(space?point.y:n.y*scale);
   n.depth=point?.depth??0;
   n.radius=(n.id===owner&&emphasize.checked?11:n.r)*Math.min(1.7,Math.max(.58,markerScale**.46))*(point?.lens??1);
  }
  if(space)order.sort((a,b)=>a.depth-b.depth);
  const fading=space&&fade.checked;
  function stroke(a,b,color,weight,opacity){
   ctx.globalAlpha=space?opacity*(.76+.12*(a.depth+b.depth)):opacity;ctx.strokeStyle=color;ctx.lineWidth=weight;
   if(fading&&a!==focus&&b!==focus){
    const proximity=(2+a.depth+b.depth)/4;
    ctx.globalAlpha*=.14+.86*proximity**2;
   }
   ctx.beginPath();ctx.moveTo(a.px,a.py);ctx.lineTo(b.px,b.py);ctx.stroke();
  }
  if(lines.checked)for(const e of edges){
   if(focus&&(e.a===focus.id||e.b===focus.id))continue;
   stroke(nodes.get(e.a),nodes.get(e.b),e.direct?c.Link:c.Grey,.55+Math.min(3,Math.sqrt(e.cap/2e9)),trace?.055:highlights?.045:focus?.075:e.direct?.57:.19);
  }
  const linked=lines.checked?focus:nodes.get(selected);
  if(linked&&!trace)for(const e of linked.links)stroke(linked,nodes.get(e.a===linked.id?e.b:e.a),e.direct?c.Link:c.Grey,1.8,.87);
  if(highlights){
   ctx.save();ctx.globalAlpha=1;
   ctx.strokeStyle=highlights.failed?c.Try:highlights.planned?c.Grey:c.Ok;
   ctx.lineWidth=2.6;
   if(highlights.failed||highlights.planned)ctx.setLineDash([6,4]);
   for(const {a,b} of highlights.links.values()){
    const u=nodes.get(a),v=nodes.get(b);
    ctx.beginPath();ctx.moveTo(u.px,u.py);ctx.lineTo(v.px,v.py);ctx.stroke();
   }
   ctx.restore();
  }
  function circle(n,r,color,outline){
   if(space&&r===n.radius){
    const light=ctx.createRadialGradient(n.px-r*.34,n.py-r*.4,0,n.px,n.py,r);
    light.addColorStop(0,'#fff');light.addColorStop(.42,color);light.addColorStop(1,color);
    color=light;
   }
   ctx.fillStyle=color;ctx.beginPath();ctx.arc(n.px,n.py,r,0,Math.PI*2);ctx.fill();
   ctx.lineWidth=1.5;ctx.strokeStyle=outline;ctx.stroke();
  }
  for(const n of order){
   ctx.globalAlpha=trace?.09:focus&&n!==focus&&!focus.peers.has(n.id)?.18:1;
   if(space&&n!==focus&&n.id!==owner)ctx.globalAlpha*=fading?.62+.38*n.depth:.8+.2*n.depth;
   if(highlights){
    if(highlights.vertices.has(n.id)){
     ctx.globalAlpha=1;
     circle(n,n.radius+4,c.inset,highlights.failed?c.Try:highlights.planned?c.Grey:c.Ok);
    }else if(n!==focus)ctx.globalAlpha*=.35;
   }
   if(n.id===owner||n===focus)circle(n,n.radius+3,c.inset,n===focus?c.ink:c.Red);
   circle(n,n.radius,c[tone(n)],c.inset);
  }
  ctx.globalAlpha=1;
  if(trace){drawTrace(c,cx,cy);return}
  // Keep checked peers visible even when focus or depth fades the other markers.
  for(const id of mapPicked.keys()){
   const n=nodes.get(id);
   if(!n)continue;
   ctx.beginPath();ctx.arc(n.px,n.py,n.radius+6,0,Math.PI*2);
   ctx.strokeStyle=c.inset;ctx.lineWidth=4;ctx.stroke();
   ctx.strokeStyle=c.Ok;ctx.lineWidth=2;ctx.stroke();
  }
  const boxes=[];
  ctx.font='600 12px system-ui';ctx.textBaseline='middle';
  const targets=hideNames.checked?(hover&&focus?[focus]:[]):focus?[focus,...[...focus.peers].map(k=>nodes.get(k))]:[nodes.get(owner),...[...nodes.values()].filter(n=>n.id!==owner).sort((a,b)=>b.capacity-a.capacity).slice(0,small?3:12*zoom)];
  for(const n of targets){
   const t=title(n.id),w=Math.min(ctx.measureText(t).width,160)+10;
   const x=Math.min(width-w-4,Math.max(4,n.px-w/2));
   if(n.px<0||n.px>width||n.py<0||n.py>height)continue;
   for(const sign of [1,-1]){
    const y=n.py+sign*(n.radius+(mapPicked.has(n.id)?20:13));
    if(y<10||y>height-10||boxes.some(([l,r,v])=>x<r&&x+w>l&&Math.abs(v-y)<21))continue;
    ctx.fillStyle=n===focus?c.ink:c.surface;ctx.beginPath();ctx.roundRect(x,y-10,w,20,5);ctx.fill();
    ctx.fillStyle=n===focus?c.surface:c.ink;ctx.fillText(t,x+5,y,w-10);boxes.push([x,x+w,y]);break;
   }
  }
 }
 function drawTrace(c,cx,cy){
  const markers=trace.forward?[...steps,{i:2,a:steps[1].b,state:'Ok'}]:steps;
  const count=markers.length;
  const points=markers.map(s=>{
   if(trace.forward)return {x:cx+(s.i-1)*width*.32*zoom,y:cy};
   const a=s.i*2*Math.PI/count-Math.PI/2;
   return {x:cx+Math.cos(a)*width*.34*zoom,y:cy+Math.sin(a)*(height-182)*.48*zoom};
  });
  for(const s of steps){
   const a=points[s.i],b=points[(s.i+1)%count],angle=Math.atan2(b.y-a.y,b.x-a.x);
   const length=Math.hypot(a.x-b.x,a.y-b.y)-17;
   ctx.save();ctx.translate(a.x,a.y);ctx.rotate(angle);
   ctx.strokeStyle=ctx.fillStyle=c[s.state];ctx.lineWidth=active===s.i?5:3;
   if(s.state==='Grey')ctx.setLineDash([6,5]);
   const off=count===2?6:0;
   ctx.beginPath();ctx.moveTo(12,off);ctx.lineTo(length-7,off);ctx.stroke();
   ctx.beginPath();ctx.moveTo(length,off);ctx.lineTo(length-12,off-7);ctx.lineTo(length-12,off+7);ctx.fill();
   ctx.restore();
  }
  ctx.textAlign='center';ctx.textBaseline='middle';ctx.font='bold 12px system-ui';
  points.forEach(({x,y},i)=>{
   const s=markers[i],local=i===(trace.forward?1:0);
   ctx.beginPath();ctx.arc(x,y,13,0,Math.PI*2);ctx.fillStyle=local?c.Red:c.surface;ctx.fill();
   ctx.lineWidth=2;ctx.strokeStyle=active===i?c[s.state]:c.ink;ctx.stroke();
   ctx.fillStyle=local?'white':c.ink;ctx.fillText(String(i+1),x,y);
   const w=Math.min(155,width*.28,ctx.measureText(title(s.a)).width+12);
   const left=Math.max(2,Math.min(width-w-2,x-w/2)),top=y+(y<cy?-36:16);
   ctx.fillStyle=c.surface;ctx.beginPath();ctx.roundRect(left,top,w,21,5);ctx.fill();
   ctx.fillStyle=c.ink;ctx.fillText(title(s.a),left+w/2,top+10,w-8);
  });
  ctx.textAlign='start';
 }
 function zoomAt(f,x=width/2,y=height/2){
  const next=Math.max(Math.min(.4,1/distanceFactor()),Math.min(8,zoom*f)),ratio=next/zoom;
  dx=(x-width/2)*(1-ratio)+dx*ratio;dy=(y-height/2)*(1-ratio)+dy*ratio;
  zoom=next;paint();
 }
 function hit(x,y){
  if(trace)return null;
  let best=null,dist=Infinity;
  for(const n of nodes.values()){
   const d=Math.hypot(n.px-x,n.py-y);
   if(spatial()&&d<=n.radius){
    if(dist>0||n.depth>best.depth){best=n;dist=0}
   }else if(d<Math.max(n.radius+3,10)&&d<dist){best=n;dist=d}
  }
  return best;
 }
 canvas.onwheel=e=>{e.preventDefault();zoomAt(e.deltaY<0?1.18:1/1.18,e.offsetX,e.offsetY)};
 canvas.onpointerdown=e=>{
  if(!snapshot||drag||(e.button!==0&&e.button!==1))return;
  const middle=e.button===1;
  if(middle){e.preventDefault();canvas.style.cursor='grabbing';hover='';paint()}
  canvas.setPointerCapture(e.pointerId);
  drag={middle,pan:middle||(spatial()&&e.shiftKey),id:e.pointerId,x:e.offsetX,y:e.offsetY,node:middle?null:hit(e.offsetX,e.offsetY),moved:false};
 };
 canvas.onpointermove=e=>{
  if(!drag){
   const n=hit(e.offsetX,e.offsetY);
   canvas.style.cursor=n?'pointer':'grab';
   if((n?.id||'')!==hover){hover=n?.id||'';paint()}
   return;
  }
  if(e.pointerId!==drag.id)return;
  const x=e.offsetX-drag.x,y=e.offsetY-drag.y;
  if(!drag.moved&&Math.hypot(x,y)<4)return;
  drag.moved=true;drag.x=e.offsetX;drag.y=e.offsetY;
  if(drag.pan){dx+=x;dy+=y;paint();return}
  if(spatial()){orbit(x,y);return}
  if(drag.node&&drag.node.id===owner&&center.checked)return;
  if(drag.node){drag.node.x+=x/scale;drag.node.y+=y/scale}
  else{dx+=x;dy+=y}
  paint();
 };
 canvas.onpointerup=e=>{
  if(!drag||drag.id!==e.pointerId)return;
  const d=drag;drag=null;
  if(d.middle){canvas.style.cursor='grab';return}
  if(!d.moved&&!trace)pick(d.node?.id||'');
  if(!spatial()&&d.node&&d.moved&&!(d.node.id===owner&&center.checked)){
   positions[d.node.id]=[d.node.x,d.node.y];
   try{localStorage.setItem(placementKey(),JSON.stringify(positions))}catch{}
  }
 };
 canvas.ondblclick=e=>{
  if(trace||!snapshot||e.button!==0||e.shiftKey)return;
  const n=hit(e.offsetX,e.offsetY);
  if(n&&n.id===selected)addMapNode(n.id);
 };
 canvas.onauxclick=e=>{if(e.button===1)e.preventDefault()};
 canvas.onpointercancel=canvas.onlostpointercapture=()=>{if(drag){drag=null;canvas.style.cursor='grab'}};
 canvas.onpointerleave=()=>{hover='';paint()};
 canvas.onkeydown=e=>{
  if(e.key==='+'||e.key==='=')zoomAt(1.25);
  else if(e.key==='-')zoomAt(.8);
  else if(e.key==='Escape'&&snapshot){pick('');fit()}
  else if(e.key.startsWith('Arrow')){
   e.preventDefault();
   const x=({ArrowLeft:-32,ArrowRight:32}[e.key]||0),y=({ArrowUp:-32,ArrowDown:32}[e.key]||0);
   if(spatial()&&!e.shiftKey)orbit(x,y);
   else{dx-=x;dy-=y;paint()}
  }
 };
 $('mapPlus').onclick=()=>zoomAt(1.25);
 $('mapMinus').onclick=()=>zoomAt(.8);
 $('mapFit').onclick=()=>{fit();zoom=1/distanceFactor()};
 $('mapHome').onclick=()=>{if(snapshot)locate(owner)};
 function locate(id){
  pick(id);fit();
  if(spatial()){const p=project(nodes.get(id));dx=-p.x;dy=-p.y;return}
  if(width>0){
   const unit=Math.min((width-48)/960,(height-150)/620)*spread;
   dx=-nodes.get(id).x*unit;dy=-nodes.get(id).y*unit;
  }
 }
 $('mapSearch').onsubmit=e=>{
  e.preventDefault();
  const q=search.value.trim().toLowerCase();
  const n=nodes.get(q)||[...nodes.values()].find(n=>n.alias?.toLowerCase()===q)||[...nodes.values()].find(n=>n.alias?.toLowerCase().includes(q)||n.id.startsWith(q));
  if(n){locate(n.id);search.value=''}else notice('No matching node in this observation.');
 };
 info.onclick=e=>{
  const b=e.target.closest('button');
  if(!b)return;
  if(b.hasAttribute('data-return')){
   const {outcome,fromData}=trace;
   if(full.getAttribute('aria-pressed')==='true')full.click();
   if(fromData){switchTab('records');return}switchTab('automation');
   document.querySelector('[data-outcome="'+outcome+'"]').scrollIntoView();return;
  }
  if(b.hasAttribute('data-on-map')){showPaths([trace]);return}
  if(b.hasAttribute('data-clear')){
   if(trace)$('mapLive').click();
   else {pick('');fit()}
  }
  if(b.dataset.peer)locate(b.dataset.peer);
  if(b.dataset.hop!=null){active=Number(b.dataset.hop);info.querySelectorAll('[data-hop]').forEach(x=>x.classList.toggle('active',x===b));paint()}
 };
 const day=t=>new Date(t*1000).toLocaleDateString();
 function timesForDay(){
  $('mapTime').replaceChildren(...snapshot.times.filter(t=>day(t)===$('mapDay').value).map(t=>new Option(new Date(t*1000).toLocaleTimeString(),t)));
 }
 function tabs(){
  syncWatch();
  $('mapLive').setAttribute('aria-pressed',String(!historic));
  $('mapHistoric').setAttribute('aria-pressed',String(historic));
  $('mapDates').hidden=!historic;
  if(historic&&snapshot){
   $('mapDay').replaceChildren(...[...new Set(snapshot.times.map(day))].map(d=>new Option(d,d)));
   $('mapDay').value=day(snapshot.at);timesForDay();$('mapTime').value=snapshot.at;
  }
 }
 async function load(at=0,settings=null){
  const ticket=++request;
  fetching=true;
  const node=owner;
  if(!snapshot)notice('Loading the latest channel graph…');
  try{
   const args={node,at,...settings,known:snapshot?.at};
   const result=settings?await call('map_settings',args):await readMap('network_map',args,()=>ticket===request);
   if(node!==owner||ticket!==request)return;
   checked=Date.now();
   if(settings){dirty=false;$('mapOptions').hidden=true;$('mapPrefs').setAttribute('aria-expanded','false')}
   if(!dirty){$('mapMinutes').value=result.minutes;$('mapThreshold').value=result.threshold}
   if(result.nodes||settings||snapshot?.threshold!==result.threshold||snapshot?.minutes!==result.minutes){
    if(batch||highlights)stopReplay('Map changed.');
    snapshot={...snapshot,...result};
    notice('');tabs();build();
    if(!lists.hidden&&!loading){
     if(history.length)renderTraffic();else loadTraffic();
    }
   }else if(snapshot){notice('');tabs();paint()}
   const route=recover;recover=null;
   if(route && trace===route && steps.some(s=>!s.a||!s.b)){
    const prior=snapshot.times.find(t=>t<=route.at);
    if(prior&&prior!==snapshot.at){historic=true;return load(prior)}
   }
  }catch(e){if(ticket===request){if(snapshot){historic=snapshot.at!==snapshot.latest;showInfo()}notice(e.message);tabs()}}
  finally{if(ticket===request)fetching=false}
 }
 function open(row=null){
  if(owner!==data.node){
   leaveReplay();owner=data.node;restoreReplay();recover=null;checked=0;request++;fetching=false;dirty=false;
   selected=hover='';snapshot=null;historic=false;trace=null;nodes.clear();edges=[];info.replaceChildren();
   search.value='';$('mapNames').replaceChildren();$('mapStamp').textContent='';tabs();
   emphasize.checked=true;perspective.checked=fade.checked=backdrop.checked=false;
   layout.value='capacity';center.checked=true;three.checked=false;hideNames.checked=true;lines.checked=true;spread=1;yaw=pitch=0;
   try{
    const pref=JSON.parse(localStorage.getItem('zeus.layout.'+owner));
    if(Array.isArray(pref)&&[...layout.options].some(o=>o.value===pref[0])){
     emphasize.checked=pref[6]!==false;perspective.checked=pref[7]===true;
     fade.checked=pref[8]===true;backdrop.checked=pref[9]===true;
     layout.value=pref[0];center.checked=pref[1]!==false;
     three.checked=pref[2]===true;hideNames.checked=pref[3]!==false;lines.checked=pref[5]!==false;
     if(Number.isFinite(pref[4])&&pref[4]>=.5&&pref[4]<=10)spread=pref[4];
    }
   }catch{}
   spacingInput.value=spread;viewControls();restorePositions();
   fit();
  }
  if(row){
   leaveReplay();trace=row;active=-1;selected=hover='';historic=false;info.scrollTop=0;fit();
   if(snapshot){resolveRoute();showInfo();tabs()}
   recover=row;if(!fetching||snapshot)load();return;
  }
  syncWatch();
  if(snapshot){
   if(units!==denomination||(!trace&&info.querySelector('[data-return]')))showInfo();
   $('subtitle').textContent=num(nodes.size)+' nodes · '+num(edges.length)+' channels · Every '+snapshot.minutes+' min';
   paint();
  }else $('subtitle').textContent='Lightning · Network observations';
  if(!batch&&!highlights&&!fetching&&(!snapshot||(!historic&&Date.now()-checked>55000)))load();
 }
 $('mapDay').onchange=()=>{timesForDay();load(Number($('mapTime').value))};
 $('mapTime').onchange=()=>load(Number($('mapTime').value));
 $('mapLive').onclick=()=>{exitRoute();historic=false;tabs();load()};
 $('mapHistoric').onclick=()=>{exitRoute();historic=true;tabs();if(snapshot)load(snapshot.at)};
 $('mapPrefs').onclick=()=>{const el=$('mapOptions');el.hidden=!el.hidden;$('mapPrefs').setAttribute('aria-expanded',String(!el.hidden))};
 $('mapOptions').oninput=()=>{dirty=true};
 $('mapOptions').onsubmit=e=>{
  e.preventDefault();
  load(historic?snapshot?.at:0,{minutes:$('mapMinutes').valueAsNumber,threshold:$('mapThreshold').valueAsNumber});
 };
 new ResizeObserver(paint).observe(canvas);
 new MutationObserver(paint).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
 return {open,paint,leave,watch,observeTraffic,archive(at){trace=recover=null;selected=hover='';historic=true;load(at)}};
})();

let exclusionDraft=null;
function filterChanged(d){
 return d.selected.size!==d.saved.length||d.saved.some(k=>!d.selected.has(k));
}
function updateExclusionButtons(){
 const d=exclusionDraft,changed=filterChanged(d);
 $('saveExclusions').disabled=$('resetExclusions').disabled=d.busy||!changed;
 $('exclusionCount').textContent=num(d.selected.size)+' selected'+(changed?' · Unsaved changes':'');
}
function listDataPeers(){
 const d=exclusionDraft,query=$('exclusionSearch').value.trim().toLowerCase();
 const keys=new Set([...d.names.keys(),...d.selected]);
 if(/^0[23][a-f0-9]{64}$/.test(query)&&query!==d.node)keys.add(query);
 const matches=[...keys].filter(k=>k!==d.node&&/^0[23][a-f0-9]{64}$/.test(k)&&
  (!$('onlyExcluded').checked||d.selected.has(k))&&(k.includes(query)||(d.names.get(k)||'').toLowerCase().includes(query)));
 matches.sort((a,b)=>Number(d.selected.has(b))-Number(d.selected.has(a))||(d.names.get(a)||a).localeCompare(d.names.get(b)||b));
 $('exclusionPeers').innerHTML=matches.map(k=>'<label><input type="checkbox" value="'+k+'" '+(d.selected.has(k)?'checked':'')+'><span>'+
  esc(d.names.get(k)||'Peer')+'<small>'+k+'</small></span></label>').join('')||'<small>No matching peers.</small>';
 updateExclusionButtons();
}
function showExclusions(node,log){
 const policy=log.exclusions;
 $('dataExclusions').hidden=$('exclusionSummary').hidden=!policy;
 if(!policy)return;
 $('exclusionSummary').hidden=!policy.peers.length;
 $('exclusionSummary').textContent='Excluded peers · '+num(policy.peers.length)+' · Records hidden in this period · '+num(log.hidden);
 if(exclusionDraft?.node!==node||(!filterChanged(exclusionDraft)&&exclusionDraft.revision!==policy.revision)){
  exclusionDraft={node,revision:policy.revision,saved:policy.peers,selected:new Set(policy.peers)};
  $('exclusionSearch').value='';$('onlyExcluded').checked=false;$('exclusionStatus').textContent='';
 }
 const d=exclusionDraft;
 d.names=new Map(Object.entries(log.knownPeers||{}));
 for(const c of [...data.peers,...data.channels])if(c.peer)d.names.set(c.peer,c.alias||d.names.get(c.peer));
 if(d.revision!==policy.revision)$('exclusionStatus').textContent='Saved list changed elsewhere. Discard edits to reload.';
 listDataPeers();
}
$('exclusionSearch').oninput=$('onlyExcluded').onchange=listDataPeers;
$('exclusionPeers').onchange=e=>{
 const c=e.target,d=exclusionDraft;
 if(c.checked)d.selected.add(c.value);else d.selected.delete(c.value);
 updateExclusionButtons();
};
$('resetExclusions').onclick=()=>{
 exclusionDraft=null;recordKey='';loadRecords();
};
$('saveExclusions').onclick=async()=>{
 const d=exclusionDraft;
 if(!d||d.busy||d.node!==data.node||!filterChanged(d))return;
 d.busy=true;$('dataExclusions').inert=true;
 try{
  const result=await call('save_data_exclusions',{node:d.node,peers:[...d.selected],revision:d.revision});
  if(exclusionDraft!==d||data.node!==d.node)return;
  d.revision=result.revision;d.saved=result.peers;
  $('exclusionStatus').textContent='Exclusions saved for this node.';
  $('exclusionSearch').value='';$('onlyExcluded').checked=false;
  recordUntil=null;recordPage=1;recordKey='';
  if(tab==='records')await loadRecords();
 }catch(e){$('exclusionStatus').textContent=e.message}
 finally{d.busy=false;$('dataExclusions').inert=false;if(d===exclusionDraft)updateExclusionButtons()}
};

let recordSort='at',recordDesc=true,chartPayment=100000;
const recordHelp={
 Time:'Local event or observation time. An approximate time is marked with ≈.',
 'Settled forwards':'Each successfully forwarded payment part counts once, including separate parts of a larger payment.',
 'Successful payments':'Settled rebalance payments, including successful parts of incomplete runs.',
 Forwarded:'Amount passed to the next peer, excluding fees earned by this node.',
 Rebalanced:'Liquidity delivered back to this node by successful circular payments.',
 'Fees earned':'Fees collected from settled forwards, including fixed and variable charges.',
 'Fees paid':'Routing costs paid to other nodes for successful rebalances.',
 'Effective rate':'Total fees divided by total volume, multiplied by one million. Larger payments carry more weight.',
 'Effective ppm':'Fee for this part divided by its amount, multiplied by one million. Includes the base fee.',
 'Incoming peer':'The previous hop visible to this node. The original sender may be further away.',
 'Outgoing peer':'The next hop visible to this node. The final recipient may be further away.',
 'Attempted outgoing peer':'The next hop the node tried to use before forwarding failed.',
 Outcome:'A local failure originated here. Other failures may have occurred further along the route.',
 Map:'Forwards show adjacent hops only. Rebalances show the recorded route when available.',
 Mode:'How Zeus initiated the rebalance.',
 'Sent via':'First channel used to send the circular payment.',
 'Returned via':'Last channel on which the payment returned.',
 'Return via':'Intended return channel of this attempt.',
 Requested:'Attempted payment amount. Failed attempts add no settled volume.',
 'Reported failure':'Channel reported in the failure response, when available.',
 'In P50 · ppm':marketHints.inbound,'Out P50 · ppm':marketHints.outbound,
 'In base · msat':'Median fixed fee into peers from competing nodes.',
 'Out base · msat':'Median fixed fee from peers to other nodes.',
 'Our base · msat':marketHints.base,'Our ppm':marketHints.own,
 'Payment · sat':networkHelp.Payment,P25:networkHelp['Weighted P25'],P50:networkHelp['Weighted P50'],
 P75:networkHelp['Weighted P75'],Policies:networkHelp['Eligible policies'],
 'Proposed volume':'Amount the model proposed moving in this forecast.',
 'Estimated cost':'Forecast routing cost for the proposed moves.',
 'Projected net':'Expected net result of the forecast. Actual earnings may differ.',
 Channels:'Number of channels included in the saved observation.',
 'Local balance':'Total balance on our side of the sampled channels.',
 Capacity:'Combined size of the sampled channels.',
 Spendable:'Amount available to send at the time of the snapshot.',
 'Channel breakdown':'Expand to inspect balances and estimates by channel.',
 'Network map':'Open the graph recorded at this time.'
};
function sortableHistory(fields){
 if(!fields)return;
 const headers=$('recordHead').querySelectorAll('th');
 fields.forEach((field,i)=>{
  const th=headers[i],button=document.createElement('button');
  button.type='button';
  button.textContent=th.textContent;
  if(field===recordSort)th.setAttribute('aria-sort',recordDesc?'descending':'ascending');
  button.onclick=()=>{
   recordDesc=field===recordSort?!recordDesc:!['incoming','outgoing','source','status','channel'].includes(field);
   recordSort=field;recordPage=1;loadRecords();
  };
  th.replaceChildren(button);
 });
}
const chartMetrics={
 forward:{fee:'Fees earned',amount:'Forwarded volume',events:'Settled forwards',ppm:'Effective ppm'},
 rebalance:{fee:'Fees paid',amount:'Rebalanced volume',events:'Successful payments',ppm:'Effective ppm'},
 failures:{events:'Failed forwards'},
 failed_rebalance:{events:'Failed attempts',amount:'Requested volume'},
 prices:{inbound:'In P50 · ppm',outbound:'Out P50 · ppm',fixedinbound:'In base · msat',fixedoutbound:'Out base · msat',base:'Our base · msat',own:'Our ppm',offers:'Offers'},
 network:{p50:'P50 · ppm',p25:'P25 · ppm',p75:'P75 · ppm',policies:'Policies'},
 forecasts:{net:'Projected net',volume:'Proposed volume',cost:'Estimated cost',count:'Offers'},
 balances:{local:'Local balance',capacity:'Capacity',spendable:'Spendable',channels:'Channels'},
 maps:{events:'Map snapshots'}
};
let historyMetrics={};
function setHistoryDays(days){
 const select=$('recordDays'),value=String(days);
 select.querySelector('[data-custom]')?.remove();
 if(!Array.from(select.options).some(o=>o.value===value)){
  const option=new Option('Last '+value+' days',value);
  option.dataset.custom='';select.add(option);
 }
 select.value=$('historyDays').value=value;
}
function restoreHistorySettings(){
 let saved;
 try{saved=JSON.parse(localStorage.getItem('zeus.history.'+recordNode))}catch{}
 const days=saved?.days,hours=$('historyHours');
 setHistoryDays(Number.isInteger(days)&&days>=1&&days<=180?days:180);
 hours.value=Array.from(hours.options).some(o=>o.value===saved?.hours)?saved.hours:'24';
 historyMetrics={};
 for(const [kind,choices] of Object.entries(chartMetrics)){
  const metric=saved?.metrics?.[kind];
  if(typeof metric==='string'&&Object.hasOwn(choices,metric))historyMetrics[kind]=metric;
 }
}
function saveHistorySettings(){
 const settings={days:Number($('recordDays').value),hours:$('historyHours').value,metrics:historyMetrics};
 try{localStorage.setItem('zeus.history.'+recordNode,JSON.stringify(settings))}catch{}
}
function historyRange(left,right){
 const a=new Date(left*1000),b=new Date(right*1000);
 const clock={hour:'2-digit',minute:'2-digit',hourCycle:'h23'};
 if(a.getTimezoneOffset()!==b.getTimezoneOffset())clock.timeZoneName='shortOffset';
 const day=a.toLocaleDateString(),next=b.toLocaleDateString();
 return day+' '+a.toLocaleTimeString(undefined,clock)+' – '+(day===next?'':next+' ')+b.toLocaleTimeString(undefined,clock);
}
async function showHistoryParts(kind,log,index,current,page=1){
 const {start,starts,stop,points}=log.chart,point=points[index];
 const box=$('historyBreakdown'),body=box.querySelector('div');
 const loading=document.createElement('p');
 loading.textContent='Loading transactions…';
 body.replaceChildren(loading);
 try{
  // Use the same cutoff, exclusions and half-open interval across all pages.
  const replay=[Math.max(start,starts[index]),starts[index+1]??stop];
  const part=await call('transaction_history',{node:data.node,kind,days:180,until:log.until,replay,page});
  if(!current()||!loading.isConnected||!box.open)return;
  if(part.exclusions?.revision!==log.exclusions?.revision||part.count!==point.events||
     part.fees!==point.fee||part.volume!==point.amount)throw Error('History changed. Refresh the chart.');
  const forward=kind==='forward';
  const peer=id=>esc(data.channels.find(c=>c.scid===id)?.alias||id||'—');
  body.innerHTML='<div class="ecoScroll"><table><thead><tr><th>Local time</th><th>'+
   (forward?'Fees earned':'Fees paid')+'</th><th>'+(forward?'Forwarded':'Rebalanced')+
   '</th><th>'+(forward?'Incoming → outgoing':'Sent via → returned via')+'</th></tr></thead><tbody>'+
   part.rows.map(r=>'<tr><td>'+(r.approximate?'≈ ':'')+esc(ecoTime(r.at))+'</td><td>'+amount(r.fee)+
    '</td><td>'+amount(r.amount)+'</td><td>'+peer(r.path[0])+' → '+peer(r.path.at(-1))+'</td></tr>').join('')+
   '</tbody></table></div>';
  if(part.pages>1){
   body.insertAdjacentHTML('beforeend','<div class="pager"><button>Previous</button>'+page+' / '+part.pages+'<button>Next</button></div>');
   body.querySelectorAll('button').forEach((button,i)=>{
    const target=page+(i?1:-1);
    button.disabled=target<1||target>part.pages;
    button.onclick=()=>showHistoryParts(kind,log,index,current,target);
   });
  }
 }catch(e){if(current())loading.textContent=e.message}
}
function renderHistoryChart(kind,log,current){
 const {start,starts,stop,step,points,sizes,payment}=log.chart;
 const metric=$('historyMetric'),plot=$('historyPlot'),choices=chartMetrics[kind];
 metric.replaceChildren(...Object.entries(choices).map(([k,label])=>new Option(label,k)));
 metric.dataset.kind=kind;
 if(historyMetrics[kind])metric.value=historyMetrics[kind];
 $('historySizeLabel').hidden=kind!=='network'||!sizes.length;
 if(kind==='network'){
  chartPayment=payment;
  $('historySize').replaceChildren(...sizes.map(v=>new Option(num(v)+' sat',v)));
  $('historySize').value=payment;
 }
 $('historyChart').hidden=false;
 let selected;
 function draw(){
  const box=$('historyBreakdown'),settled=starts&&(kind==='forward'||kind==='rebalance');
  box.open=false;
  box.querySelector('div').replaceChildren();
  const k=metric.value,event='events' in choices,money=['amount','fee','local','capacity','spendable','volume','cost','net'].includes(k);
  const values=points.map(p=>p[k]??(event&&k!=='ppm'?0:null));
  const formatted=v=>v==null?'No sample':money?amount(v):num(v);
  const samples=values.filter(v=>v!=null);
  const upper=Math.max(0,...samples),lower=Math.min(0,...samples);
  const span=upper-lower||1,n=values.length,dx=1000/n;
  const x=i=>(i+.5)*dx,y=v=>upper===lower?192:12+180*(upper-v)/span;
  const base=y(0);
  let marks='',path='',connected=false;
  values.forEach((v,i)=>{
   if(v==null){connected=false;return}
   if(event){
    if(v)marks+='<rect x="'+(x(i)-Math.max(.5,dx*.38))+'" y="'+Math.min(base,y(v))+'" width="'+Math.max(1,dx*.76)+'" height="'+Math.max(1,Math.abs(y(v)-base))+'"/>';
   }else{
    path+=(connected?'L':'M')+x(i)+' '+y(v);
    if(n<=100||(!connected&&values[i+1]==null))marks+='<circle cx="'+x(i)+'" cy="'+y(v)+'" r="3"/>';
    connected=true;
   }
  });
  const grid=[12,57,102,147,192,base].map(h=>'<path d="M0 '+h+'H1000" stroke="var(--line)" />').join('');
  plot.innerHTML='<svg viewBox="0 0 1000 204" preserveAspectRatio="none" aria-hidden="true">'+grid+
   '<g fill="var(--green)">'+marks+'</g><path d="'+path+'" stroke="var(--green)" fill="none" stroke-width="2" vector-effect="non-scaling-stroke"/>'+
   '<line id="historyCursor" y1="0" y2="204" stroke="var(--ink)" stroke-dasharray="4 4"/><circle id="historyDot" r="4" fill="var(--ink)"/></svg>';
  $('historyHigh').textContent=upper===lower?'':formatted(upper);
  const mid=(upper+lower)/2;
  $('historyMiddle').textContent=mid!==upper&&(!money||Number.isInteger(mid))&&(k!=='events'||Number.isInteger(mid))?formatted(mid):'';
  $('historyLow').textContent=samples.length?formatted(lower):'—';
  const date=i=>{
   const d=new Date(starts[i]*1000);
   return d.toLocaleDateString()+(step<86400?' '+d.toLocaleTimeString(undefined,{hour:'2-digit',minute:'2-digit',hourCycle:'h23'}):'');
  };
  $('historyStart').textContent=starts?date(0):ecoTime(start);
  $('historyEnd').textContent=starts?(n>1?date(n-1):''):ecoTime(log.until);
  $('historyMidDate').textContent=starts?(n>2?date(Math.floor(n/2)):''):ecoTime((start+log.until)/2);
  $('historyHelp').textContent=(event?(k==='ppm'?'Total fees divided by total volume per interval. Empty intervals have no rate.':'Totals per interval. Zero means no matching records.'):'Last observation per interval. Gaps indicate missing samples.')+
   (settled?' Select a bar or press Enter to see its transactions.':' Hover, tap or use the arrow keys.');
  function inspect(i){
   const next=Math.min(n-1,Math.max(0,i));
   if(next!==selected)box.open=false;
   const index=selected=next;
   const v=values[index],left=starts?starts[index]:start+index*step;
   const right=starts?(starts[index+1]??stop??log.until):Math.min(log.until,left+step);
   const partial=left<start||right>log.until;
   const text=historyRange(left,right)+(partial?' (partial)':'')+' · '+formatted(v);
   const point=points[index];
   box.hidden=!settled||!point.events;
   if(!box.hidden){
    const noun=kind==='forward'?'forward':'rebalance';
    box.querySelector('summary').textContent=num(point.events)+' '+noun+(point.events===1?'':'s')+
     ' · '+(kind==='forward'?'Fees earned ':'Fees paid ')+amount(point.fee);
   }
   $('historyValue').textContent=text;
   plot.setAttribute('aria-valuenow',index);
   plot.setAttribute('aria-valuetext',text);
   $('historyCursor').setAttribute('x1',x(index));$('historyCursor').setAttribute('x2',x(index));
   $('historyDot').setAttribute('cx',x(index));$('historyDot').setAttribute('cy',v==null?-50:y(v));
  }
  plot.setAttribute('aria-valuemax',n-1);
  plot.setAttribute('aria-label',choices[k]);
  box.ontoggle=()=>{
   if(box.open&&!box.hidden)showHistoryParts(kind,log,selected,current);
   else box.querySelector('div').replaceChildren();
  };
  const pointAt=e=>{
   const box=plot.getBoundingClientRect();
   inspect(Math.floor((e.clientX-box.left)*n/box.width));
  };
  plot.onpointerdown=pointAt;
  plot.onpointermove=e=>{if(!box.open)pointAt(e)};
  plot.onclick=e=>{
   pointAt(e);
   if(!box.hidden)box.open=true;
  };
  plot.onkeydown=e=>{
   if(e.key==='Enter'&&!box.hidden){e.preventDefault();box.open=!box.open;return}
   if(e.key==='Escape'){box.open=false;return}
   const move={ArrowLeft:selected-1,ArrowRight:selected+1,Home:0,End:n-1}[e.key];
   if(move!=null){e.preventDefault();inspect(move)}
  };
  const last=points.findLastIndex(p=>p[k]!=null);
  inspect(selected??((starts||last<0)?n-1:last));
 }
 metric.onchange=()=>{historyMetrics[kind]=metric.value;saveHistorySettings();draw()};
 draw();
}
$('historyHours').onchange=()=>{saveHistorySettings();recordPage=1;loadRecords()};
$('historySize').onchange=()=>{chartPayment=Number($('historySize').value);loadRecords()};

let recordKind='forward',recordPage=1,recordUntil=null,recordNode='',recordKey='',recordSerial=0;
function chooseRecords(kind){
 if(recordKind!==kind){recordSort='at';recordDesc=true}
 $('subtitle').textContent=kind==='inventory'?'Observability · UTC':'Settled activity · 180-day history · Local time';
 recordKind=kind;recordPage=1;recordUntil=null;recordKey='';loadRecords();
}
$('forwardTab').onclick=()=>chooseRecords('forward');
$('rebalanceTab').onclick=()=>chooseRecords('rebalance');
$('failureTab').onclick=$('failureKind').onchange=()=>chooseRecords($('failureKind').value);
$('archiveTab').onclick=$('recordSeries').onchange=$('recordScope').onchange=()=>chooseRecords($('recordSeries').value);
$('recordDays').onchange=()=>{
 $('historyDays').value=$('recordDays').value;
 saveHistorySettings();
 chooseRecords(recordKind);
};
$('historyDays').onchange=()=>{
 const days=$('historyDays'),select=$('recordDays');
 if(!days.reportValidity()){days.value=select.value;return}
 setHistoryDays(days.valueAsNumber);
 select.onchange();
};
$('historyDays').onkeydown=e=>{if(e.key==='Enter')e.target.blur()};
$('recordPrev').onclick=()=>{recordPage--;loadRecords()};
$('recordNext').onclick=()=>{recordPage++;loadRecords()};
async function loadRecords(){
 const node=data.node,kind=recordKind,days=Number($(kind==='inventory'?'obsDays':'recordDays').value),forward=kind==='forward';
 const failed=kind==='failures'||kind==='failed_rebalance',archive=!failed&&!forward&&kind!=='rebalance';
 const channel=kind==='prices'?$('recordScope').value:'';
 const hours=Number($('historyHours').value);
 const timeZone=Intl.DateTimeFormat().resolvedOptions().timeZone;
 $('recordDays').options[0].textContent=hours===24?'Today':'Last 24 hours';
 const key=[node,kind,days,recordPage,denomination,channel,recordSort,recordDesc,hours,chartPayment,timeZone].join('/');
 if(key===recordKey)return;
 recordKey=key;
 const ticket=++recordSerial,current=()=>tab==='records'&&data?.node===node&&ticket===recordSerial;
 const obs=kind==='inventory';
 $('recordDays').parentElement.hidden=obs;
 $('obsPanel').hidden=!obs;
 $('recordPanel').hidden=obs;
 $('obsTab').setAttribute('aria-pressed',String(obs));
 if(obs){
  for(const id of ['forwardTab','rebalanceTab','failureTab','archiveTab'])$(id).setAttribute('aria-pressed','false');
  collectionHealth();liveLoad();
  if(marketProfile!==node)marketLoad();
  if(decisionNode!==node)decisionLoad();
  if(historyNode!==node)historyRequest();
  if($('obsResults').dataset.node!==node){
   $('obsResults').replaceChildren();$('obsPreview').hidden=true;
   $('obsStatus').textContent='Select a period and refresh to scan retained history.';
  }
  $('obsRefresh').disabled=false;
  return;
 }
 $('forwardTab').setAttribute('aria-pressed',String(forward));
 $('rebalanceTab').setAttribute('aria-pressed',String(kind==='rebalance'));
 $('failureTab').setAttribute('aria-pressed',String(failed));
 $('failureTools').hidden=!failed;
 $('archiveTab').setAttribute('aria-pressed',String(archive));
 $('archiveTools').hidden=!archive;
 $('recordScopeLabel').hidden=kind!=='prices';
 $('recordPager').hidden=$('recordScroll').hidden=true;
 $('dataExclusions').hidden=$('exclusionSummary').hidden=true;
 $('historyChart').hidden=false;
 $('historyBreakdown').open=false;
 $('historyBreakdown').hidden=true;
 $('historyPlot').replaceChildren();
 $('historyValue').textContent='Loading…';
 $('recordTotals').replaceChildren();$('recordRows').replaceChildren();
 $('recordNote').textContent='Loading history…';
 try{
  const aliases=['incoming','outgoing'].includes(recordSort)?Object.fromEntries(data.channels.filter(c=>c.scid&&c.alias).map(c=>[c.scid,c.alias])):{};
  const log=await call('transaction_history',{node,kind,channel,days,hours,timeZone,payment:chartPayment,sort:recordSort,desc:recordDesc,aliases,page:recordPage,...(recordUntil?{until:recordUntil}:{})});
  if(!current())return;
  recordUntil=log.until;
  showExclusions(node,log);
  $('historyChart').hidden=!log.chart;
  if(log.chart)renderHistoryChart(kind,log,current);
  const peer=scid=>{
   const name=data.channels.find(c=>c.scid===scid)?.alias;
   return name?esc(name)+'<small>'+esc(scid)+'</small>':esc(scid||'—');
  };
  if(archive||failed){
   const series={
    prices:['Hourly advertised fees. Medians use competing peer policies.', ['In P50 · ppm','Out P50 · ppm','In base · msat','Out base · msat','Our base · msat','Our ppm','Offers'],
      v=>[v.inbound,v.outbound,v.fixedinbound,v.fixedoutbound,v.base,v.own,v.offers].map(num)],
    network:['Network-wide effective ppm including base fees. Each size uses qualifying policies.', ['Payment · sat','P25','P50','P75','Policies'],
      v=>Object.keys(v).sort((a,b)=>a-b).map(k=>[k,v[k].p25,v[k].p50,v[k].p75,v[k].policies].map(num))],
    forecasts:['Advanced rebalance forecasts. These are estimates, separate from settled payments.', ['Offers','Proposed volume','Estimated cost','Projected net'],
      v=>[num(v.count),amount(v.volume),amount(v.cost),amount(v.net)]],
    balances:['Hourly samples from Advanced rebalance evaluations. Demand and rate are estimates.', ['Channels','Local balance','Capacity','Spendable','Channel breakdown'],
      v=>{
       const list=Object.entries(v),total=i=>amount(list.reduce((t,[,a])=>t+a[i],0));
       return [num(list.length),total(0),total(1),total(2),'<details><summary>View channels</summary>'+list.map(([id,a])=>'<p>'+peer(id)+' · Local '+amount(a[0])+' / '+amount(a[1])+' · Spendable '+amount(a[2])+' · Demand '+amount(a[3])+' · '+num(a[4])+' ppm</p>').join('')+'</details>'];
      }],
    maps:['Open the network graph observed at the selected time.', ['Network map'],(_,i)=>['<button data-archive="'+i+'">Open snapshot</button>']],
    failed_rebalance:['Failed attempts only. Amounts were requested and are excluded from settled totals. ≈ indicates run time.', ['Mode','Sent via','Return via','Requested','Reported failure','Map'],
      (_,i)=>{
       const r=log.rows[i];
       return [esc(r.source),peer(r.path[0]),peer(r.path.at(-1)),amount(r.amount),esc(r.channel||'—'),
        r.path.length?'<button data-failed="'+i+'">Show route</button>':'—'];
      }],
    failures:['Observed failures only. LND coverage starts with local monitoring. No fees earned.', ['Incoming peer','Attempted outgoing peer','Outcome'],
      (_,i)=>[peer(log.rows[i].path[0]),peer(log.rows[i].path[1]),log.rows[i].status==='local_failed'?'Local failure':'Failed']]
   };
   if(kind==='prices'){
    $('recordScope').replaceChildren(new Option('All peers',''),...log.scopes.map(([k,id])=>new Option([data.channels.find(c=>c.id===k)?.alias,id||short(k)].filter(Boolean).join(' · '),k)));
    $('recordScope').value=channel;
   }
   const [note,headers,cells]=series[kind];
   $('recordNote').textContent=num(log.count)+' records through '+ecoTime(log.until)+' · '+note;
   if(!log.count)return;
   $('recordHead').innerHTML='<tr><th>Time</th>'+headers.map(h=>'<th>'+h+'</th>').join('')+'</tr>';
   $('recordRows').innerHTML=log.rows.map((r,i)=>{
    const values=cells(r.values,i);
    return (kind==='network'?values:[values]).map(cols=>'<tr><td>'+(r.approximate?'≈ ':'')+esc(ecoTime(r.at))+'</td>'+cols.map(c=>'<td>'+c+'</td>').join('')+'</tr>').join('');
   }).join('');
   $('recordRows').onclick=e=>{
    const attempt=e.target.closest('[data-failed]');
    if(attempt&&current()){
     switchTab('map');
     networkMap.open({...log.rows[Number(attempt.dataset.failed)],fromData:true,outcome:'failed'});
     return;
    }
    const b=e.target.closest('[data-archive]');
    if(b&&current()){switchTab('map');networkMap.archive(log.rows[Number(b.dataset.archive)].at)}
   };
  }else{
   const metric=(label,value)=>'<div><small>'+label+explain(label,recordHelp)+'</small><b>'+value+'</b></div>';
   $('recordTotals').innerHTML=metric(forward?'Settled forwards':'Successful payments',num(log.count))+
    metric(forward?'Forwarded':'Rebalanced',amount(log.volume))+metric(forward?'Fees earned':'Fees paid',amount(log.fees))+
    metric('Effective rate',log.volume?num(realPpm(log.fees,log.volume))+' ppm':'—');
   $('recordNote').textContent='Through '+ecoTime(log.until)+' · '+(forward?
    'Received time where available. Only adjacent peers are visible. Each settled part counts separately.':
    'Successful Zeus payments, including partial runs. Attempt time shown. ≈ indicates run time.')+
    (log.skipped?' Incomplete forward records skipped.':'')+(!log.count?' No matching records.':'');
   if(!log.count)return;
   const columns=forward?['Time','Incoming peer','Outgoing peer','Forwarded','Fees earned']:['Time','Mode','Sent via','Returned via','Rebalanced','Fees paid'];
   $('recordHead').innerHTML='<tr>'+[...columns,'Effective ppm','Map'].map(x=>'<th>'+x+'</th>').join('')+'</tr>';
   $('recordRows').innerHTML=log.rows.map((r,i)=>{
    const cells=[(r.approximate?'≈ ':'')+esc(ecoTime(r.at)),...(forward?[]:[esc(r.source)]),
     peer(r.path[0]),peer(r.path.at(-1)),amount(r.amount),amount(r.fee),num(realPpm(r.fee,r.amount)),
     r.path.length?'<button class="traceButton" data-record="'+i+'">'+(forward?'Show hops':'Show route')+'</button>':'—'];
    return '<tr>'+cells.map(c=>'<td>'+c+'</td>').join('')+'</tr>';
   }).join('');
   $('recordRows').onclick=e=>{
    const b=e.target.closest('[data-record]');
    if(!b||!current())return;
    const r=log.rows[Number(b.dataset.record)];
    switchTab('map');
    networkMap.open({...r,fromData:true,forward,outcome:'settled'});
    $('networkMap').scrollIntoView({block:'nearest'});
   };
  }
  sortableHistory(log.fields);
  guideHeaders($('recordHead').rows[0].cells,{...recordHelp,
   Offers:kind==='forecasts'?'Number of proposed rebalance offers.':marketHints.offers});
  $('recordScroll').hidden=false;$('recordScroll').scrollTop=0;
  $('recordPager').hidden=log.pages<=1;
  $('recordPage').textContent=recordPage+' / '+log.pages;
  $('recordPrev').disabled=recordPage<=1;$('recordNext').disabled=recordPage>=log.pages;
 }catch(e){if(current()){$('historyChart').hidden=true;$('recordNote').textContent=e.message;recordKey=''}}
}

async function loadAttempts(panel,page=1){
 const box=panel.querySelector('div'),outcome=panel.dataset.outcome;
 const seq=String(Number(panel.dataset.seq||0)+1);
 panel.dataset.seq=seq;
 try{
  const log=await call('rebalance_logs',{outcome,page});
  if(seq!==panel.dataset.seq)return;
  const pages=Math.max(1,Math.ceil(log.total/30));
  panel.dataset.page=log.page;
  const aliasFor=scid=>data.channels.find(c=>c.scid===scid)?.alias||scid;
  box.innerHTML='<small>'+num(log.total)+' attempts · '+(outcome==='unresolved'?'Awaiting node verification':'Last 7 days')+'</small>'+
   log.rows.map((x,index)=>{
    const route=aliasFor(x.path[0])+' → '+aliasFor(x.path.at(-1));
    const rate=outcome==='settled'?realPpm(x.fee,x.amount):null;
    const status=outcome==='settled'?amount(x.fee)+' fees':outcome==='failed'?(x.reason||'Failed')+(x.channel?' · '+x.channel+'/'+x.direction:''):'Pending';
    return '<article><div><b>'+esc(route)+'</b><small>'+esc(new Date(x.at*1000).toLocaleString())+' · Round '+num(x.cycle)+' · Pair '+num(x.pair)+'</small></div>'+
     '<div><b>'+amount(x.amount)+'</b><small>'+esc(status)+'</small>'+
     (rate==null?'':'<small class="realRate">'+num(rate)+' ppm</small>')+(x.path.length?'<button type="button" class="traceButton" data-trace="'+index+'">Show route</button>':'')+'</div><small>'+esc(x.path.join(' → '))+' · Run '+esc(x.run.slice(0,8))+'</small></article>'
   }).join('')+'<div class="pager"><button type="button" data-step="-1" '+(log.page<=1?'disabled':'')+'>Previous</button>'+
   '<span>'+log.page+' / '+pages+'</span><button type="button" data-step="1" '+(log.page>=pages?'disabled':'')+'>Next</button></div>';
  for(const button of box.querySelectorAll('[data-trace]'))button.onclick=()=>{
   if(!document.documentElement.classList.contains('advanced'))return;
   const row=log.rows[Number(button.dataset.trace)];
   switchTab('map');networkMap.open({...row,outcome});$('networkMap').scrollIntoView({block:'nearest'});
  };
 }catch(e){if(seq===panel.dataset.seq)box.textContent=e.message}
}
for(const panel of document.querySelectorAll('.runLog')){
 panel.ontoggle=()=>{if(panel.open)loadAttempts(panel)};
 panel.onclick=e=>{if(e.target.dataset.step)loadAttempts(panel,Number(panel.dataset.page)+Number(e.target.dataset.step))};
}
const autoDefaults={...routingDefaults,enabled:false,sequential:true,interval:15,low:25,high:75,target:50,autoTarget:true,max:100000,auto:true,margin:25,autoTime:true};
let profileDraft=null,profileRevision,profileNode,profileDirty=false,profileSaving=false;
function showBalanceBand(profile){
 const {low,high}=profile||autoDefaults;
 let inside=0,below=0,above=0,unknown=0;
 for(const {closure,owned,capacity} of data.channels){
  if(closure)continue;
  if(!Number.isFinite(owned)||!Number.isFinite(capacity)||capacity<=0||owned<0||owned>capacity){
   unknown++;
   continue;
  }
  if(owned*100<low*capacity)below++;
  else if(owned*100>high*capacity)above++;
  else inside++;
 }
 const outside=below+above,total=inside+outside;
 $('bandScope').textContent='Live · '+low+'–'+high+'% local · '+num(total)+' channels including offline'+
  (unknown?' · '+num(unknown)+' unavailable':'');
 $('bandBar').innerHTML=total?bars(100*inside/total,true):'';
 $('inBand').textContent=total?'In band · '+num(inside)+' of '+num(total)+' ('+fixed(100*inside/total)+')':'No channel balances available';
 $('outBand').textContent=total?'Outside · '+num(outside)+' ('+fixed(100*outside/total)+') · '+num(below)+' below / '+num(above)+' above':'';
}
let forceSaving=false;
function forceControl(){
 const saved=data?.rebalanceProfile;
 if(!saved)return;
 const b=$('forceRebalance'),queued=!!saved.queuedUntil;
 const stop=saved.running&&data.liveRun&&!saved.profile?.enabled;
 const blocked=data.pending||data.liveRun||data.isolated?.length||!data.sync;
 b.textContent=queued?'Cancel queued run':stop?'Stop after current payment':'Force rebalance now';
 b.disabled=forceSaving||profileSaving||(!queued&&!stop&&(!saved.profile||profileDirty||!!blocked||!!saved.running));
 $('forceRebalanceNote').textContent=forceSaving?'Sending request…':
  queued?'Queued on the server. You can close the browser. Start by '+new Date(saved.queuedUntil*1000).toLocaleTimeString()+'.':
  stop?'One-time run in progress. Recurring automation remains off.':
  saved.running?'A rebalance is already in progress or awaiting confirmation.':
  !saved.profile||profileDirty?'Save your settings before running once.':
  blocked?'Wait for synchronization and pending work.':'Run once on the server with the saved settings.';
}
$('forceRebalance').onclick=async()=>{
 const saved=data.rebalanceProfile,p=saved?.profile;
 if(!p||forceSaving||profileSaving||$('forceRebalance').disabled)return;
 if(saved.running&&data.liveRun&&!p.enabled){await saveSimple(false,true);return}
 const cancel=!!saved.queuedUntil,node=data.node,revision=saved.revision;
 const fees=p.auto?'The automatic fee limit is recalculated at execution without a fixed total ceiling.':'Maximum routing fees: '+amount(p.max)+'.';
 const timing=!p.enabled?'Recurring automation stays off.':p.sequential?'The next interval starts when this run finishes.':'Fixed execution times stay unchanged.';
 if(!confirm(cancel?'Cancel this queued run?':'Send real circular payments across eligible channels using saved settings? '+fees+' '+timing+' The server has five minutes to start.'))return;
 forceSaving=true;forceControl();$('enabled').disabled=true;
 let failure;
 try{
  ++generation;clearTimeout(quoteTimer);
  if(data.node!==node||data.rebalanceProfile.revision!==revision||(!cancel&&profileDirty))throw Error('Settings changed. Review again.');
  const result=await call(cancel?'cancel_rebalance':'force_rebalance',{node,revision,confirm:true});
  if(data.node===node){
   data.rebalanceProfile=result;
   profileRevision=result.revision;
   showProfile();
  }
 }catch(e){failure=e.message+' Refresh to check the run status.'}
 finally{
  forceSaving=false;$('enabled').disabled=profileSaving;forceControl();
  if(failure)$('forceRebalanceNote').textContent=failure;
 }
};
let peerSort='capacity',peerDescending=true;
function showRebalancePeers(){
 const chosen=new Set(profileDraft.excludedPeers||[]);
 const filter=$('rbSearch').value.trim().toLowerCase();
 const channels=data.channels.filter(c=>c.peer&&!c.closure);
 const known=new Set(channels.map(c=>c.peer));
 for(const peer of chosen)if(!known.has(peer))channels.push({peer,missing:true});
 const rows=channels.filter(c=>(!$('rbOnly').checked||chosen.has(c.peer))&&
  [alias(c),c.peer,c.scid,c.id].some(x=>x?.toLowerCase().includes(filter)));
 const value=c=>peerSort==='alias'?alias(c):peerSort==='excluded'?Number(chosen.has(c.peer)):
  peerSort==='uptime'?uptime(c):c[peerSort];
 rows.sort((a,b)=>{
  const x=value(a),y=value(b);
  if(x==null||y==null)return Number(x==null)-Number(y==null);
  return (peerDescending?-1:1)*(typeof x==='string'?x.localeCompare(y):x-y);
 });
 $('rbPeerCount').textContent=num(chosen.size)+' excluded';
 $('rbCapacity').textContent='Capacity · '+denomination;
 $('rbVolume').textContent='Forwarded · '+denomination;
 for(const b of $('rbTable').querySelectorAll('th button[data-key]')){
  if(b.dataset.key===peerSort)b.parentElement.setAttribute('aria-sort',peerDescending?'descending':'ascending');
  else b.parentElement.removeAttribute('aria-sort');
 }
 const body=$('rbPeerRows'),active=document.activeElement;
 const focus=body.contains(active)?active.dataset.channel:null;
 const html=rows.map(c=>{
  const label=alias(c),id=c.scid||c.id||'No current channel',checked=chosen.has(c.peer);
  return '<tr><td title="'+esc(c.peer)+'">'+esc(label)+'<small>'+esc(id)+'</small></td>'+
   '<td><input type="checkbox" aria-label="Exclude peer '+esc(label)+' · '+esc(id)+'" data-peer="'+esc(c.peer)+
   '" data-channel="'+esc(c.id||c.peer)+'" '+(checked?'checked':'')+'></td>'+
   '<td>'+uptimeCell(c,true)+'</td><td>'+sat(c.capacity)+'</td><td>'+
   (c.missing?'—':num(c.settled)+' / '+num(c.attempts))+'</td><td>'+sat(c.volume)+'</td></tr>';
 }).join('')||'<tr><td colspan="6">No matching peers</td></tr>';
 if(body.rbHTML!==html){
  body.innerHTML=html;body.rbHTML=html;
  if(focus)Array.from(body.querySelectorAll('input')).find(i=>i.dataset.channel===focus)?.focus({preventScroll:true});
 }
}
$('rbSearch').oninput=$('rbOnly').onchange=showRebalancePeers;
$('rbSearch').onkeydown=e=>{if(e.key==='Enter')e.preventDefault()};
$('rbTable').onclick=e=>{
 const b=e.target.closest('button[data-key]');
 if(!b)return;
 const key=b.dataset.key;
 peerDescending=peerSort===key?!peerDescending:key!=='alias';
 peerSort=key;showRebalancePeers();
};
$('rbPeerRows').onchange=e=>{
 const box=e.target,peer=box.dataset.peer;
 if(!peer)return;
 const chosen=new Set(profileDraft.excludedPeers||[]);
 if(box.checked)chosen.add(peer);else chosen.delete(peer);
 profileDraft.excludedPeers=[...chosen].sort();
 profileDirty=true;
 $('saveNote').textContent='Unsaved changes';
 $('saveProfile').disabled=profileSaving;
 showRebalancePeers();forceControl();scheduleEstimate();
};
function showProfile(reset=false){
 const saved=data.rebalanceProfile;
 if(!saved){$('saveNote').textContent='Reload to get the current settings.';return}
 showBalanceBand(saved.profile);
 const last=saved.last,active=!!saved.profile?.enabled;
 $('enabled').disabled=profileSaving||forceSaving;
 $('enabled').checked=active;
 $('enabled').nextElementSibling.textContent=active?'On':'Off';
 $('nextExecution').textContent=!active?'Off':
   saved.paused?'Paused · unresolved payment':
   saved.running&&!data.liveRun?'Awaiting payment confirmation':
   saved.running&&saved.profile.sequential?saved.profile.interval+' min after this run finishes':
   saved.next*1000>Date.now()?ecoTime(saved.next):
   saved.running?'Current run in progress · missed times are skipped':'Due · waiting for the next available check';
 $('lastCheck').textContent=last?(saved.running&&data.liveRun?'Current run · ':'Last run · ')+new Date(last.at*1000).toLocaleString()+' · '+last.status+
   (last.moved!=null?' · '+amount(last.moved)+' moved · '+amount(last.fee)+' fees':''):'';
 const fields=$('autoFields');
 if(profileNode!==data.node||!profileDirty&&profileRevision!==saved.revision){
  if(profileNode!==data.node){$('rbSearch').value='';$('rbOnly').checked=false}
  profileNode=data.node;profileRevision=saved.revision;
  profileDraft={...autoDefaults,...saved.profile};profileDirty=false;
  fields.replaceChildren();
 }
 if(reset){profileDraft={...autoDefaults,enabled:active,excludedPeers:profileDraft.excludedPeers||[]};profileDirty=true;fields.replaceChildren()}
 showRebalancePeers();
 forceControl();
 if(fields.childElementCount&&fields.dataset.unit===denomination)return;
 fields.dataset.unit=denomination;
 fields.innerHTML=balanceFields(profileDraft);
 describeFields(fields);
 const limits=document.createElement('div'),preview=document.createElement('div');
 limits.className='balanceLimits';preview.className='balancePreview';
 while(fields.firstElementChild.id!=='estimate')limits.append(fields.firstElementChild);
 preview.innerHTML='<h3>Route estimate</h3>';
 preview.append($('estimate'));
 describeSections(preview);describeSections(fields);
 fields.prepend(limits,preview);
 $('routingNote').remove();
 const actions=$('autoForm').querySelector('.autoActions');
 actions.querySelector('#resetRouting')?.remove();
 actions.prepend(fields.querySelector('#resetRouting'));
 $('resetRouting').textContent='Restore defaults';
 // Keep related fields and their hints together in a responsive grid.
 const routing=$('routingFields');
 const starts=['priority','verifySeconds','capChannel','capRate','excludeFailed','autoTime','rounds','minimum','memory'];
 const blocks=new Map();
 for(const id of starts){
  const start=$(id).parentElement;
  blocks.set(start,document.createElement('div'));
 }
 const retry=blocks.get($('excludeFailed').parentElement);
 let block;
 for(const el of [...routing.children]){
  if(blocks.has(el))block=blocks.get(el);
  block.append(el);
 }
 retry.append(retry.querySelector('small'));
 routing.append(...blocks.values());
 for(const [key,value] of Object.entries(profileDraft)){
  if(key==='excludedPeers')continue;
  const input=$(key);
  if(key==='sequential')$(value?'sequential':'fixed').checked=true;
  else if(input.type==='checkbox')input.checked=value;
  else if(placesFor(key))input.value=decimal(value,xbt()?placesFor(key):Number(input.dataset.satDigits));
  else input.value=value;
 }

 $('saveNote').textContent=profileDirty?'Unsaved changes':saved.profile?'Saved on this node':'Using defaults';
 $('saveProfile').disabled=!profileDirty||profileSaving;
 scheduleEstimate();
}
$('autoForm').oninput=e=>{
 const input=e.target,key=input.name==='timing'?'sequential':input.id;
 if(key==='enabled'||!Object.hasOwn(autoDefaults,key))return;
 const value=key==='sequential'?$('sequential').checked:input.type==='checkbox'?input.checked:key==='priority'?input.value:val(key);
 if(typeof value!=='number'||Number.isSafeInteger(value))profileDraft[key]=value;
 profileDirty=true;

 $('saveNote').textContent='Unsaved changes';
 $('saveProfile').disabled=profileSaving;forceControl();
 scheduleEstimate();
};
$('autoForm').onclick=e=>{if(e.target.id==='resetRouting')showProfile(true)};
$('autoForm').addEventListener('invalid',e=>{const panel=e.target.closest('details');if(panel)panel.open=true},true);
function expandSimple(open){
 $('simpleBody').hidden=!open;
 $('simpleFold').setAttribute('aria-expanded',String(open));
 if(open)scheduleEstimate();else{generation++;clearTimeout(quoteTimer)}
}
$('simpleFold').onclick=()=>expandSimple($('simpleBody').hidden);
$('enabled').onchange=()=>{
 const next=$('enabled').checked;
 $('enabled').checked=!next;
 if(next)expandSimple(true);
 saveSimple(next,!next);
};
$('autoForm').onsubmit=e=>{
 e.preventDefault();
 saveSimple(!!data.rebalanceProfile.profile?.enabled,false);
};
async function saveSimple(enabled,stop){
 if(profileSaving||forceSaving||!profileDraft)return;
 const node=profileNode,revision=profileRevision,profile={...profileDraft,enabled};
 if(!stop){
  if(!$('autoForm').reportValidity())return;
  if(enabled){
   const fee=profile.auto?'Auto fees are recalculated each run without a fixed total ceiling.':
    'Maximum routing fees per run: '+amount(profile.max)+'.';
   const timing=profile.sequential?'Wait '+profile.interval+' min after each run.':'Every '+profile.interval+' min, skipping missed runs.';
   if(!confirm('Authorize recurring circular payments on eligible channels? '+(profile.excludedPeers?.length||0)+' peers excluded. '+timing+' '+fee+
    ' Runs continue with this page closed until switched off.'))return;
  }
 }
 profileSaving=true;$('saveProfile').disabled=true;$('enabled').disabled=true;
 $('saveNote').textContent=stop?'Stopping…':'Saving…';
 try{
  ++generation;clearTimeout(quoteTimer);
  const saved=stop?await call('stop_rebalance',{node}):
   await call('save_rebalance_profile',{node,revision,profile,authorize_payments:enabled});
  if(node!==data.node)return;
  data.rebalanceProfile=saved;profileRevision=saved.revision;
  profileDraft.enabled=enabled;
  if(!stop)profileDirty=JSON.stringify(profileDraft)!==JSON.stringify(profile);
  $('saveNote').textContent=profileDirty?'Unsaved changes':'Saved on this node';
  if(tab==='automation'){showProfile();if(!stop)scheduleEstimate()}
 }catch(err){
  expandSimple(true);$('saveNote').textContent=err.message;
 }finally{
  profileSaving=false;$('enabled').disabled=false;$('saveProfile').disabled=!profileDirty;forceControl();
 }
}
const spliceCaution='Batch splicing · Beta. A peer can stall the entire group. If the result is uncertain, check Problems and wait for verification before retrying. Use individual splices for more predictable results.';
function showReview(q){
 const p=q.plan;
 const title={close:p.force?'Review force close':'Review channel close',splice:(p.replacements?'Review batch splice ':'Review splice ')+p.direction,fees:'Review fee changes',shift:'Review rebalance',balance:'Review batch rebalance',open:p.legs?.length===1?'Open channel':'Review batch'}[p.kind];
 let html='';
 if(p.kind==='open'){
  if(p.legs.length===1)html=line('Peer',esc(alias([...data.channels,...data.peers].find(c=>c.peer===p.legs[0].peer))))+'<code>'+esc(p.legs[0].peer)+'</code>';
  if(p.legs.length>1){
   html+=line('Connection limits',p.connect_seconds+' s per peer · '+p.window+' s total')+line('Funding rule',p.partial&&data?.caps?.lnd?'Connected peers · minimum 2':p.partial?'Any 1–'+p.legs.length+' accepting peers':'All '+p.legs.length+' required')+
    (data?.caps?.lnd?'<p>One atomic transaction. LND chooses confirmed inputs. A refusal cancels the entire batch.</p>':p.partial?'<p>Skip unreachable or refusing peers. One transaction, no substitutions. Final costs depend on the accepted set.</p>':'')+
    '<details><summary>Reviewed destinations</summary>'+p.legs.map(l=>line(esc(data.peers.find(c=>c.peer===l.peer)?.alias||short(l.peer)),principal(l.sat))+'<code>'+esc(l.peer)+'</code>').join('')+'</details>';
  }
  if(p.below_minimum?.length){
   html+='<h3>'+(p.override_minimum?'Override minimum · included':'Below minimum · excluded')+' ('+p.below_minimum.length+')</h3>'+
    p.below_minimum.map(d=>line(esc([...data.peers,...data.channels].find(c=>c.peer===d.peer)?.alias||short(d.peer)),principal(d.minimum_sat)+(d.usable?' usable':''))).join('')+
    (p.override_minimum?'<p>These peers may refuse the requested amount.</p>':'<p>These peers will not be contacted or funded.</p>');
  }
  if(p.dual_fund)html+='<p>Dual funding enabled. Each amount is your contribution. CLN negotiates with each peer, who may add funds. No liquidity lease is requested.</p>';
  html+=line(p.partial?'Maximum principal':'Total principal',principal(p.total_sat))+line(p.dual_fund?'Your estimated mining fee':p.partial?'Estimated fee · full selection':'Estimated mining fee',amount(p.fee));
 }else if(p.kind==='close'){
  const c=data.channels.find(c=>c.id===p.ids[0]);
  html=line('Peer',esc(c?alias(c):p.peer))+line('Channel',esc(p.scid))+
   line('Capacity',amount(p.capacity))+line('Your balance before fees',amount(p.owned))+
   '<details><summary>Channel and wallet details</summary><small>Channel ID</small><code>'+esc(p.ids[0])+
   '</code><small>Funding output</small><code>'+esc(p.output)+'</code><small>Wallet</small><code>'+esc(p.address)+'</code></details>'+
   (p.force?line('Latest commitment fee',amount(p.commitment_fee))+line('Local delay after confirmation',num(p.delay)+' blocks')+
   (p.transfer?line('Pending payment',amount(p.transfer.amount))+line('Expiry block',num(p.transfer.expiry)):'')+
   '<p class="channel-warning">Irreversible. CLN can broadcast a unilateral close after one second. This ends the channel and may lock funds for an extended period. Other operations may pause.</p>'+
   '<p>The wallet address above applies to a mutual close. CLN handles unilateral claims. Keep the node synced and online. Sweeps, fee bumps, dust and unresolved payments can reduce or delay recovery.</p>'+
   '<label class="field">Type FORCE CLOSE '+esc(p.scid)+' to confirm<input id="closeConfirm" required autocomplete="off" spellcheck="false"></label>':
   '<p>This permanently closes only this channel. Your node negotiates the mining fee with the peer. Fees and dust limits can reduce your payout.</p>'+
   '<p>There is no automatic force-close timeout. Other operations will wait for confirmation. An unresponsive peer can delay closure indefinitely.</p>'+
   '<label class="field">Type CLOSE to confirm<input id="closeConfirm" pattern="CLOSE" required autocomplete="off" spellcheck="false"></label>');
 }else if(p.kind==='splice'&&p.replacements){
  const incoming=p.direction==='in',delta=(incoming?1:-1)*p.sat*1000;
  html='<p class="channel-warning">'+spliceCaution+'</p>'+line('Channels',p.ids.length)+line('Per channel',principal(p.sat))+
   line('Total capacity change',(incoming?'+':'−')+principal(p.total_sat))+
   line('Estimated mining fee',amount(p.estimate))+line('Fee rate',num(p.rate)+' sat/kw')+
   line(incoming?'Estimated wallet debit':'Estimated wallet credit',amount(p.total_sat*1000+(incoming?1:-1)*p.estimate))+
   line('Estimated average fee per channel',amount(Math.round(p.estimate/p.ids.length)))+
   (p.minimum?line('CLN mitigation','Minimum '+p.minimum+' · Batch only')+
    line('Peer groups',p.cohorts.map((name,i)=>name+' × '+(p.groups?.[i]??p.ids.length)).join(' + ')):'')+
   (p.adaptive?line('Initial groups',p.groups.join(' + '))+line('Maximum funded transactions',p.max_transactions)+
    line('Individual fallback',p.fallback?'Enabled':'Disabled')+
    '<p>Only peers that did not refuse can retry once after a verified abort. No retry if the refusing peer is unknown. Uncertain outcomes pause the queue. No new channels or increased amounts.</p>'+
    '<p>Each transaction links its participants publicly. The queue runs with the browser closed for up to 24 hours or until reboot. You can cancel unsent groups.</p>'+
    (p.fallback?'<p>Groups of one use individual CLN splices. CLN determines the fee. On splice-out, the fee also reduces channel capacity.</p>':'<p>Groups below '+(p.minimum||2)+' channels are skipped.</p>'):
    p.groups?line('Transactions',p.groups.length)+line('Channels per transaction',p.groups.join(' + '))+
    '<p>Approve all groups once. Zeus sends one transaction at a time even if you close this page. After confirmation or a verified abort with no funds spent, Zeus continues to the next group. Cancel unsent groups from the dashboard. Approval expires in 24 hours or on server reboot.</p>'+
    '<p>Each transaction publicly links its channels. Fees are estimates without a hard ceiling. Uncertain outcomes pause the queue. Changed funding terms stop it. Failed groups are never retried. Confirmed groups stay final.</p>':
    '<p>One shared transaction links these channels publicly. If any included peer refuses, the entire splice can fail. The actual fee can vary. Other operations wait for confirmation.</p>')+
   (p.groups&&incoming?'<p>Once change is confirmed and spendable, the next group can start while earlier channels finish locking in.</p>':'')+
   (p.partial&&!p.adaptive?'<p>Zeus skips newly ineligible channels before sending. Groups with fewer than '+(p.minimum||2)+' remaining channels are skipped. No channels are added or moved between groups.</p>':'')+
   '<h3>Channel capacity</h3>'+p.replacements.map((leg,i)=>{
    const c=data.channels.find(c=>c.id===p.ids[i]);
    const start=p.groups?.findIndex((_,g)=>p.groups.slice(0,g).reduce((a,b)=>a+b,0)===i);
    return (start>=0?'<h4>Group '+(start+1)+'</h4>':'')+line(esc((c?alias(c):leg.peer)+' · '+leg.scid),amount(leg.capacity)+' → '+amount(leg.capacity+delta))
   }).join('');
 }else if(p.kind==='splice'){
  const incoming=p.direction==='in',c=data.channels.find(c=>c.id===p.ids[0]);
  html=(p.override_hold?line('Cooldown override',esc(holdText(p.override_hold))):'')+line('Peer',esc(c?alias(c):p.peer))+line('Channel',esc(p.scid))+'<code>'+esc(p.ids[0])+'</code>'+
    line('Direction',incoming?'Wallet to channel':'Channel to wallet')+
    line('Amount',principal(p.sat))+line('Current capacity',amount(p.capacity))+
    (p.quote?line('Estimated capacity',amount(p.quote.capacity))+line('Estimated mining fee',principal(p.quote.fee)):
    line(incoming?'New capacity':'Capacity before mining fee',amount(p.capacity+(incoming?1:-1)*p.sat*1000))+
    '<p>CLN chooses the mining fee at execution. It is paid from '+(incoming?'your wallet':'the channel')+
    ' in addition to the amount. This action has no user-set fee ceiling.</p>')+
    '<p>Other operations will wait for confirmation. A lost response may require manual verification.</p>';
 }else if(p.kind==='fees'){
  html=line('Base fee',feeAmount(p.base))+line('Proportional fee',num(p.ppm)+' ppm');
 }else{
  html=(p.auto_balance?line('Auto target balance',p.auto_balance.target+'% local')+
   line('Eligible local share',p.auto_balance.share+'%')+
   '<p>Target fixed for this batch. The plan reserves 5% of transferable liquidity per channel, including sending fees in the spending limit.</p>':'')+
   line('Maximum to move',principal(p.total_sat))+line('Estimated fees',amount(p.fee))+line(p.auto?'Auto maximum (+'+p.margin+'%)':'Maximum total',amount(p.maxfee))+
  line('Per outgoing channel',p.channel_limit==null?'Off':amount(p.channel_limit))+
  line('Per payment part',p.max_ppm==null?'Off':p.max_ppm+' ppm')+
  line('Payment verification',p.verify_seconds+' s')+
  line('Routing priority',p.routing.priority==='reliable'?'Most likely to succeed':'Cheapest')+
  line('Exclude failed directions',p.routing.exclude_failed?'On · retry up to '+p.routing.retry_pct+'%':'Off')+
  line(p.auto_time?'Auto execution time limit':'Execution time limit',p.seconds+' s')+line('Rounds per pair',p.rounds)+line('Minimum part',amount(p.minimum))+line('Route history',p.memory+' min')+
  '<p>Approval covers the listed pairs and amounts. Routes may change and payments may split. Only confirmed unpaid failures can be retried. The fee limit covers all parts.</p>';
  const peerName=id=>{const c=data.channels.find(c=>c.id===id);return c?alias(c)+' ('+c.scid+')':short(id)};
  const pair=m=>line(esc(peerName(m.source)+' → '+peerName(m.dest)),amount(m.amount));
  if(p.kind==='shift')html+=pair(p.moves[0]);
  const routes=p.moves.map(m=>{
   const parts=m.parts.map(part=>'<p class="routeQuote">'+amount(part.amount)+' · '+esc(part.route.map(x=>x.channel).join(' → '))+' · '+amount(part.fee)+'</p>');
   return p.kind==='balance'?pair(m)+parts.join(''):parts
  }).flat();
  if(p.kind==='shift'&&p.requested_sat>p.total_sat)html+='<p>Only part of the requested '+principal(p.requested_sat)+' fits this quote.</p>';
  if(p.surplus||p.shortfall)html+=line('Unmatched surplus / deficit',amount(p.surplus)+' / '+amount(p.shortfall));
  html+=breakdown(p.kind==='balance'?'Proposed pairs and routes':'Proposed routes',routes);
  if(p.kind==='balance'){
   const delta=new Map();
   for(const m of p.moves){
    delta.set(m.source,(delta.get(m.source)||0)-m.amount-m.fee);
    delta.set(m.dest,(delta.get(m.dest)||0)+m.amount);
   }
   html+=breakdown('Projected local balances',data.channels.filter(c=>delta.has(c.id)).map(c=>
    line(esc(peerName(c.id)),fixed(100*c.owned/c.capacity)+' → '+fixed(100*(c.owned+delta.get(c.id))/c.capacity))));
  }
  html+=breakdown('Excluded route candidates',p.skipped.map(reason=>'<p>'+esc(reason)+'</p>'));
 }
 if(p.kind==='balance'||p.kind==='fees'||(p.kind==='splice'&&p.partial)){
  const eligible=p.ids||p.eligible;
  const included=p.ids||[...new Set(p.moves.flatMap(m=>[m.source,m.dest]))];
  const describe=id=>{const c=data.channels.find(c=>c.id===id);return c?esc(alias(c)+' · '+(c.scid||id)):esc(id)};
  html=line('Eligible / selected',eligible.length+' / '+(eligible.length+p.omitted.length))+
   line('Included in this review',included.length)+
   (p.omitted.length?'<details><summary>Skipped · '+p.omitted.length+'</summary>'+p.omitted.map(x=>'<p>'+describe(x.id)+' · '+esc(x.reason)+'</p>').join('')+'</details>':'')+
   (p.kind==='splice'?(included.length===1?'<p>Only one channel qualifies. Review the single-channel fee terms below.</p>':''):
    p.ids?'<details><summary>Fee update recipients</summary>'+included.map(id=>'<p>'+describe(id)+'</p>').join('')+'</details>':'')+html;
 }
 if(p.adaptive&&p.kind==='splice')html+='<label class="choice"><input type="checkbox" id="extraFees" required> I approve additional mining fees for up to '+num(p.max_transactions)+' funded transactions. The initial estimate is not a fee cap.</label>';
 modal(title,html,()=>{},p.force?'Force close channel':p.kind==='close'?'Close channel':'Execute');review=q.id;
 if(p.groups){
  $('accept').textContent=p.adaptive?'Approve adaptive batch':'Approve '+p.groups.length+' transactions';
  configAction=()=>request('execute',{id:q.id,groups:p.groups,skip_verified:true,...(p.adaptive?{fallback:p.fallback,extra_fees:$('extraFees').checked}:{})});
 }
 if(p.kind==='close'){
  configAction=()=>{
   const phrase=p.force?'FORCE CLOSE '+p.scid:'CLOSE';
   if($('closeConfirm').value!==phrase){$('error').textContent='Type '+phrase+' exactly.';return}
   request('execute',{id:q.id,confirm:phrase});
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
 const status=$('dialog').open?$('error'):tab==='problems'?$('alert'):$('toolsError');
 status.hidden=false;
 status.textContent=action==='execute'?'Executing once. Waiting for native evidence…':action==='review'?'Checking terms…':'Connecting…';
 try{
  if(reading)await reading;
  if(quoting)await quoting.catch(()=>{});
  const stop=action==='execute'?watchProgress(payload.id,status):()=>{};
  const r=await call(action,payload).finally(stop);
  status.textContent='';
  if(action==='review')showReview(r);
  if(action==='connect'||action==='reconnect')status.textContent=r.message;
  if(action==='execute'){
   picked.clear();modal(r.groups?'Group '+r.group+' / '+r.groups+' · '+r.status:r.status==='settled'&&r.maxfee!=null?'Execution successful':r.status.toUpperCase(),'<p>'+esc(r.message)+'</p>'+line(r.funded_count?'Funded':['shift','balance'].includes(r.kind)?'Completed pairs':'Verified steps',num(r.funded_count||r.done||0)+' / '+num(r.count))+(r.moved?line('Moved',amount(r.moved)):'')+
   funded(r)+report(r)+(r.txid?'<code>'+esc(r.txid)+'</code>':'')+(r.status==='pending'&&(r.kind==='close'||r.kind==='splice'||r.kind==='open'&&r.change==null)?line('Mining fee','Pending') : r.fee!=null&&r.maxfee==null?line('Fees recorded',amount(r.fee)):'')+operationDetails(r),null);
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
 const override_minimum=$('overrideMinimum').checked;
 $('overrideMinimum').checked=false;
 request('review',{args:{kind:'open',override_minimum,connect_seconds:val('connectSeconds'),window:val('windowSeconds'),partial:peers.length>1&&$('partial').checked,legs:peers.map(peer=>({peer,sat:val('size')}))}});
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
function chooseBatch(){
 const keys=ids(),peers=Array.from(picked.values());
 if(!channels())return opening(peers);
 if(!$('size').reportValidity())return;
 const sat=val('size'),rows=keys.map(k=>data.channels.find(c=>c.id===k));
 const blocked=rows.filter(c=>c.splice_block||c.lease);
 const problem=keys.length>1&&!data.caps.batch_splice?'Native batch splicing unavailable.':
  keys.length===1&&blocked.length?blocked[0].splice_block||'Active lease':'';
 const duplicate=new Set(peers).size!==peers.length;
 const openReason=duplicate?'Select each peer once to open parallel channels.':
  rows.some(c=>['CHANNELD_AWAITING_LOCKIN','DUALOPEND_AWAITING_LOCKIN'].includes(c.state))?'Wait for channel lock-in before opening.':'';
 const option=(value,text,disabled)=>`<option value="${value}" ${disabled?'disabled':''}>${text}</option>`;
 modal('Review batch',line('Selected channels',keys.length)+line('Amount per channel',principal(sat))+
  (data.independentBatch?'<p>Funding confirmed. While lock-in is pending, splice in to at least two unrelated, eligible channels. Individual splices and splice-outs must wait.</p>':'')+
  '<label class="field">Operation<select id="batchKind"><option value="">Choose an operation</option>'+
  option('open','Open parallel channels',openReason)+option('in','Splice in · Add to existing channels'+(keys.length>1?' · Beta':''),problem||!data.caps.splicein)+
  option('out','Splice out · Return funds to wallet'+(keys.length>1?' · Beta':''),problem||data.independentBatch||!data.caps.spliceout)+'</select></label>'+
  '<p id="spliceBeta" class="channel-warning" hidden>'+spliceCaution+'</p>'+
  '<label class="choice" id="partialSpliceOption" hidden><input type="checkbox" id="partialSplice"> Allow partial splicing</label>'+
  '<label class="choice" id="adaptiveOption" hidden><input type="checkbox" id="adaptive" checked> Automatically retry eligible channels</label>'+
  '<p id="recoveryNotice" hidden>Automatic retries require a verified abort. Local Knots verification is unconfigured. An uncertain batch will pause for investigation.</p>'+
  '<label class="choice" id="mitigationOption" hidden><input type="checkbox" id="mitigation" checked> CLN mitigation</label>'+
  '<div id="mitigationSettings" hidden>'+
  '<label class="field">Peer policy<select id="batchPolicy"><option value="discover">Discovery · Separate untested peers</option><option value="proven">Maximum compatibility · Proven only</option></select></label>'+
  '<label class="field">Minimum channels per transaction<input id="batchMinimum" type="number" min="2" max="12" value="5" required></label>'+
  '<p>Batch only. Prior input refusals are excluded. Recent timeouts can reduce group size.</p>'+
  '<button type="button" id="preconnect" hidden>Connect offline peers</button><p id="connectionResult"></p></div>'+
  '<label class="choice" id="fallbackOption" hidden><input type="checkbox" id="fallback"> Fall back to individual splices</label>'+
  '<p id="batchHint"></p><div id="spliceIssues"></div>'+(openReason?'<p>'+openReason+'</p>':'')+(problem?'<p>'+esc(problem)+'</p>':''),()=>{},'Review');
 const select=$('batchKind'),partial=$('partialSplice');
 partial.checked=keys.length>1&&(!!data.independentBatch||rows.some(c=>c.splice_hold));
 select.required=true;
 const adaptive=$('adaptive'),fallback=$('fallback'),mitigation=$('mitigation');
 const minimum=$('batchMinimum'),policy=$('batchPolicy'),preconnect=$('preconnect');
 const mitigated=()=>keys.length>1&&mitigation.checked&&['in','out'].includes(select.value);
 const excluded=c=>c.batch_status==='incompatible'?'Prior batch input refusal':
  policy.value==='proven'&&c.batch_status!=='proven'?'No verified batch success':'';
 const offline=()=>[...new Set(rows.filter(c=>!c.online&&!excluded(c)&&!c.splice_hold&&
  c.state==='CHANNELD_NORMAL'&&!c.lease&&!c.closure&&!c.inflight&&!c.htlcs&&
  ![c.id,c.peer,c.output,c.scid].some(k=>data.excluded.includes(k))).map(c=>c.peer))];
 minimum.disabled=true;
 select.onchange=partial.onchange=adaptive.onchange=fallback.onchange=mitigation.onchange=policy.onchange=minimum.oninput=()=>{
  const splice=select.value==='in'||select.value==='out';
  $('spliceBeta').hidden=$('partialSpliceOption').hidden=!splice||keys.length<2;
  $('adaptiveOption').hidden=$('partialSpliceOption').hidden||!partial.checked;
  $('recoveryNotice').hidden=$('partialSpliceOption').hidden||!!data.recovery_configured;
  $('mitigationOption').hidden=$('partialSpliceOption').hidden;
  $('mitigationSettings').hidden=minimum.disabled=!mitigated();
  preconnect.hidden=!mitigated()||!data.caps.connect||!offline().length;
  $('fallbackOption').hidden=mitigated()||$('adaptiveOption').hidden||!adaptive.checked||!!data.independentBatch;
  if($('fallbackOption').hidden)fallback.checked=false;
  const independent=splice&&select.value==='in'&&data.independentBatch&&keys.length>1;
  const issues=splice?rows.map(c=>{
   const reason=(mitigated()&&excluded(c))||(independent?c.batch_in_block:c.splice_block)||(c.splice_hold&&holdText(c.splice_hold))||(c.lease?'Active lease':select.value==='out'&&!(c.spend>sat*1000)?'Insufficient spendable balance':'');
   return reason?line(esc(alias(c)),esc(reason)):'';
  }).filter(Boolean):[];
  const proven=rows.filter(c=>c.batch_status==='proven').length;
  const refused=rows.filter(c=>c.batch_status==='incompatible').length;
  $('spliceIssues').innerHTML=(mitigated()?'<p>Selected peers by channel · '+proven+' proven · '+(rows.length-proven-refused)+' unknown · '+refused+' input refusals</p>':'')+(issues.length?'<details><summary>Ineligible · '+issues.length+'</summary>'+issues.join('')+'</details>':'');
  const error=independent&&keys.length-issues.length<2?'Select at least two eligible channels outside the pending opening.':issues.length===keys.length?'No eligible channels.':issues.length&&!partial.checked?'Deselect ineligible channels or allow partial splicing.':'';
  select.setCustomValidity(error);
  $('batchHint').textContent=select.value==='open'?(keys.length>1&&$('partial').checked?'Partial openings allowed.':'All selected peers required.'):
   error||(splice?(partial.checked?(keys.length-issues.length)+' of '+keys.length+' eligible. Up to 12 per transaction. Newly ineligible channels are skipped. '+(adaptive.checked?'One retry for eligible peers after an identified refusal. Cooldowns apply across batches.':'No automatic retries.'):'All selected channels must participate.'):'');
 };
 preconnect.onclick=async()=>{
  if(busy||!mitigated())return;
  const targets=offline(),result=$('connectionResult');
  busy=true;
  const controls=[preconnect,select,partial,adaptive,mitigation,policy,minimum,$('accept')];
  controls.forEach(el=>el.disabled=true);
  try{
   if(reading)await reading;
   for(const [i,peer] of targets.entries()){
    if(!$('dialog').open||!preconnect.isConnected)break;
    result.textContent='Checking connection '+(i+1)+' of '+targets.length+'…';
    try{await call('connect',{peer})}catch{ /* Fresh channel state decides eligibility. */ }
   }
   const fresh=await call('view');
   const updated=keys.map(k=>fresh.channels.find(c=>c.id===k));
   if(fresh.node!==data.node||updated.some((c,i)=>!c||c.peer!==rows[i].peer))throw Error('Selection changed.');
   rows.splice(0,rows.length,...updated);
   data=fresh;
   result.textContent=targets.filter(peer=>rows.some(c=>c.peer===peer&&c.online)).length+' of '+targets.length+' connected. Review checks all channels again.';
   select.onchange();
  }catch(e){result.textContent=e.message+' Refresh before reviewing.'}
  finally{busy=false;controls.forEach(el=>el.disabled=false);buttons()}
 };
 configAction=()=>{
  const direction=select.value;
  if(direction==='open'){
   if(peers.length>1&&['connectSeconds','windowSeconds'].some(k=>!$(k).validity.valid)){
    $('dialog').close();
   }
   return opening(peers);
  }
  if(direction==='in'||direction==='out')request('review',{args:{kind:'splice',direction,sat,...(keys.length===1?{id:keys[0]}:{ids:keys,partial:partial.checked,...(mitigated()?{mitigation:{minimum:val('batchMinimum'),proven_only:policy.value==='proven'}}:{}),...(partial.checked&&adaptive.checked?{adaptive:true,fallback:fallback.checked}:{})})}});
 };
}
$('batch').onclick=chooseBatch;

$('refresh').onclick=async()=>{if(tab==='records'){recordUntil=null;recordPage=1;recordKey=''}await refresh();if(tab==='autoFees'){advancedFees.update(true);if(!feeEdited())showFees()}
 if(tab==='records'&&recordKind==='inventory'){decisionLoad(decisionBefore);if(!marketDirty)marketLoad('page',marketOffset)}
 if(tab==='records'&&recordKind==='inventory'&&$('liquidityRow').open){
  if(avRequest)avLoad(avRequest.offset,true);else if(!avDirty)avLoad();
 }};
$('search').oninput=()=>{page=0;table()};
function sortBy(k){descending=k===key?!descending:!['alias','state'].includes(k);key=k;page=0;table()}
$('sort').onchange=e=>sortBy(e.target.value);$('order').onclick=()=>sortBy(key);
$('prev').onclick=()=>{page--;table()};$('next').onclick=()=>{page++;table()};
$('grid').onchange=e=>{
 if(e.target.classList.contains('all'))return;
 const id=e.target.closest('tr').dataset.row,c=(channels()?data.channels:data.peers).find(x=>idOf(x)===id);
 if(e.target.checked)picked.set(id,c.peer);else picked.delete(id);table()
};
function connectPeer(c){
 if(!c||block())return;
 if(c.can_reconnect)request('reconnect',{peer:c.peer,channel:c.id});
 else if(!data.excluded.includes(c.peer))request('connect',{peer:c.peer});
}
$('grid').onclick=e=>{
 const b=e.target.closest('button');if(!b)return;
 if(b.dataset.sort)return sortBy(b.dataset.sort);
 const id=b.closest('tr').dataset.row,c=(channels()?data.channels:data.peers).find(x=>idOf(x)===id);
 switch(b.dataset.do){
 case 'expand':if(expanded.has(id))expanded.delete(id);else expanded.add(id);table();break;
 case 'reconnect':case 'connect':connectPeer(c);break;
 case 'close':request('review',{args:{kind:'close',id:c.id}});break;
 case 'splice':splice(c);break;
 case 'open':opening([c.peer]);break;
 case 'fees':editFees([c.id]);break;
 case 'shift':shift(c);break;
 }
};
// Both layouts share the same controls and reviewed state. No node requests on switch.
const compactRail=matchMedia('(max-width:1240px)');
function placeRail(){
 const compact=compactRail.matches&&document.documentElement.classList.contains('advanced');
 const drawer=$('drawer'),parent=compact?drawer:document.querySelector('.top');
 if(!compact&&drawer.open)drawer.close();
 if($('rail').parentNode!==parent)parent.append($('rail'));
}
function instanceTitle(){
 const mode=document.documentElement.classList.contains('advanced')?'Zeus Advanced':'Zeus Control';
 document.title=[mode+' (CLN + LND)',data?.alias,location.port].filter(Boolean).join(' · ');
}
function setLayout(advanced){
 if(!advanced&&['automation','autoFees','fullAuto','statistics','map','problems','records'].includes(tab))switchTab('channels');
 document.documentElement.classList.toggle('advanced',advanced);
 if(data)displayRun();
 $('modeName').textContent=advanced?'Advanced':'Control';
 instanceTitle();
 $('mode').title=advanced?'Return to Zeus Control':'Switch to Zeus Advanced';
 $('mode').setAttribute('aria-pressed',String(advanced));
 $('networkNav').open=true;
 placeRail();
}
let savedAdvanced=false;
try{savedAdvanced=localStorage.getItem('zeus.layout')==='advanced'}catch{}
setLayout(savedAdvanced);
$('donate').onclick=()=>{
 $('copyDonationOffer').textContent='Copy offer';
 $('copyDonationAddress').textContent='Copy address';
 for(const id of ['donationOffer','donationAddress']){
  const canvas=$(id+'QR'),panel=canvas.closest('details');
  panel.open=false;
  try{drawPaymentQR($(id).textContent,canvas)}catch{panel.hidden=true}
 }
 $('donation').showModal();
};
$('copyDonationOffer').onclick=()=>copyText('donationOffer','copyDonationOffer');
$('copyDonationAddress').onclick=()=>copyText('donationAddress','copyDonationAddress');
$('mode').onclick=()=>{
 const advanced=!document.documentElement.classList.contains('advanced');
 setLayout(advanced);
 try{localStorage.setItem('zeus.layout',advanced?'advanced':'manual')}catch{}
};
compactRail.addEventListener('change',placeRail);
$('menuOpen').onclick=()=>$('drawer').showModal();
$('menuClose').onclick=()=>$('drawer').close();
$('drawer').onclick=e=>{if(e.target===$('drawer')&&e.clientX>=$('drawer').getBoundingClientRect().right)$('drawer').close()};
const settingsNav=$('settingsNav'),settingsToggle=$('settingsToggle');
function closeSettings(restoreFocus=false){
 if(settingsToggle.getAttribute('aria-expanded')!=='true')return;
 settingsToggle.setAttribute('aria-expanded','false');
 if(restoreFocus)settingsToggle.focus();
}
settingsToggle.onclick=()=>{
 settingsToggle.setAttribute('aria-expanded',String(settingsToggle.getAttribute('aria-expanded')!=='true'));
};
settingsNav.addEventListener('keydown',e=>{
 if(e.key==='Escape')closeSettings(true);
 if(e.key==='ArrowDown'&&e.target===settingsToggle){
  e.preventDefault();
  settingsToggle.setAttribute('aria-expanded','true');
  $('settingsLinks').querySelector('button').focus();
 }
});
document.addEventListener('click',e=>{if(!settingsNav.contains(e.target))closeSettings()});
document.addEventListener('focusin',e=>{if(!settingsNav.contains(e.target))closeSettings()});
document.querySelectorAll('nav button[data-tab]').forEach(b=>b.onclick=()=>{
 closeSettings(settingsNav.contains(b));
 if($('drawer').open)$('drawer').close();
 switchTab(b.dataset.tab);
});
let configAction=null;
try{if(localStorage.getItem('zeus.unit')==='XBT')setUnit('XBT')}catch{}
refresh();setInterval(()=>{if(!document.hidden)refresh()},15000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});
function earningsHtml(){
 const e=data.earnings;
 if(!e)return '<div class="panel activity"><h3>Lightning earnings</h3><p>Native accounting data unavailable.</p></div>';
 const labels={revenue:'Routing revenue',opening:'Channel opening fees',splice:'Splice fees',closing:'Channel closing fees',rebalance:'Rebalancing fees',cost:'Total costs',net:'Net earnings',return:'Return on funded capital',capital:'Funded at opening',deployed:'Deployed principal',average:'Average deployed',deployedReturn:'Return on average deployed'};
 const partial=new Set(e.partial||[]);
 const stats=Object.entries(labels).map(([k,label])=>{
  const base=k==='return'?e.capital:e.average;
  let v='—';
  if(k==='return'||k==='deployedReturn'){
   if(!e.uncertain&&!partial.has('capital')&&base>0&&Number.isFinite(e.net))v=(100*e.net/base).toFixed(4)+'%';
  }else if(partial.has(k))v=e[k]?amount(e[k])+' known':'—';
  else if(Number.isFinite(e[k])&&!(e.uncertain&&['net','cost'].includes(k)))v=amount(e[k]);
  return `<div><small>${label}${explain(label)}</small><b>${v}</b></div>`
 }).join('');
 const estimated=e.uncertain&&!partial.has('revenue')&&e.known?.length;
 const rows=partial.has('revenue')?[]:estimated?e.known:e.history,first=rows[0]?.[0],last=rows.at(-1)?.[0];
 const max=Math.max(1,...rows.flatMap(r=>r.slice(1,e.uncertain&&!estimated?2:4).map(Math.abs)));
 const unit=Math.max(1,10**Math.floor(Math.log10(max/2)));
 const step=Math.ceil(max/(2*unit))*unit;
 const ticks=[2,1,0,-1,-2];
 const scale=ticks.map(n=>`<span>${amount(n*step)}</span>`).join('');
 const grid=ticks.map(n=>`<path d="M0 ${60-n*26}H800" stroke="${n?'var(--chart-grid,#dfebe6)':'var(--chart-zero,#b9cec6)'}"/>`).join('');
 const series=[['Revenue','var(--chart-revenue,#128362)'],['Costs','var(--chart-cost,#cc8730)'],['Net earnings','var(--chart-net,#477fc7)']];
 if(estimated){
  series[1][0]='Known costs';series[2][0]='Estimated net from known costs';
 }else if(e.uncertain)series.length=1;
 const legend=series.map(([label,color])=>`<span><i class="marker" style="background:${color}"></i>${label}</span>`).join('');
 const lines=series.map(([,color],j)=>{
  let d='M 0 60';
  for(const row of rows)d+=' H '+(10+780*(row[0]-first)/Math.max(1,last-first))+' V '+(60-row[j+1]*26/step);
  return `<path d="${d} H 800" fill="none" stroke="${color}" stroke-width="2" vector-effect="non-scaling-stroke"/>`
 }).join('');
 return `<div class="panel activity earnings"><div class="line"><h3>Lightning earnings</h3><button class="small" id="earningsPeriod">${e.since?'Since '+new Date(e.since*1000).toISOString().slice(0,10)+' UTC':'All retained history'} ▾</button></div><div class="metrics">${stats}</div>
 ${e.uncertain?'<p>Partial history. Known amounts are subtotals. Net earnings and returns require complete revenue and fee records.</p>':''}
 ${e.bookkeeperUnavailable?'<p>CLN Bookkeeper income unavailable.</p>':''}
 ${e.bookkeeperUnavailable?`<details><summary>${e.missing?.length?esc(e.missing.join(' and '))+' unavailable':'Check accounting plugins'} · How to restore fee history</summary><p>For full fee reporting, enable the bundled SQL and Bookkeeper plugins in the active CLN configuration. Remove their disable-plugin entries if present, then restart CLN during a maintenance window. Check pending payments first. No separate database server is required. Zeus leaves these settings unchanged. Missing historical records may remain unavailable.</p></details>`:''}
 ${e.recovered?`<p>Bookkeeper verified ${num(e.recovered)} self-payments without retained paid invoices.</p>`:''}
 ${e.unmatched?`<p>${num(e.unmatched)} self-payments lack invoice or amount evidence. Choose a later start date to check a shorter period.</p>`:''}
 ${estimated?`<p>Known costs · ${amount(rows.at(-1)?.[2]??e.known.at(-1)[2])} · Estimated net · ${amount(e.known.at(-1)[3])}. Missing expenses can overstate earnings.</p>`:''}
 ${rows.length?`<div class="earningsPlot"><div class="scale">${scale}</div><svg role="img" aria-label="Cumulative Lightning earnings" viewBox="0 0 800 120" preserveAspectRatio="none">${grid}${lines}</svg></div>
 <div class="line"><small>${new Date(first*1000).toLocaleString()}</small><small>${new Date(last*1000).toLocaleString()}</small></div>
 <p class="series">${legend}</p>`:''}
 <small>${e.since?"Period earnings · Opening capital is cumulative · Average deployed covers the selected period":"Retained node history"} · Returns exclude wallet balances and peer contributions · Not annualized · — means unavailable</small></div>`
}
const editableOption=x=>!x.locked&&['Live','Startup'].includes(x.mode);
const pendingOption=x=>['Live','Startup'].includes(x.mode)&&x.current!==x.saved;
const display=v=>v===''?'None':esc(v??'—');
const expandedSections=new Set();
const bundleLabels={
 'experimental-dual-fund':'Advertise dual funding',
 'funder-policy':'Contribution policy',
 'funder-policy-mod':'Contribution',
 'funder-min-their-funding':'Minimum peer contribution (sat)',
 'funder-max-their-funding':'Maximum peer contribution (sat)',
 'funder-per-channel-min':'Minimum we contribute (sat)',
 'funder-per-channel-max':'Maximum we contribute (sat)',
 'funder-reserve-tank':'Wallet reserve (sat)',
 'funder-fund-probability':'Requests considered (%)',
 'funder-fuzz-percent':'Random variation (%)',
 'funder-lease-requests-only':'Only fund lease requests'
};
function renderBundles(group,filter){
 const items=(data.bundled||[]).filter(p=>
  (['All settings','Bundled plugins','Advanced'].includes(group)||group==='Pending'&&p.pending||
   group==='Editable'&&!data.safe&&p.available||group==='Safe Mode locked'&&data.safe)&&
  [p.name,p.title,...Object.keys(p.fields),p.flag||'',p.name==='funder'?'dual funding matching percentage':''].join(' ').toLowerCase().includes(filter));
 const open=group!=='All settings'||filter||$('bundleList').firstChild?.open;
 $('bundleList').innerHTML=items.length?`<details class="settingSection" ${open?'open':''}><summary><b>Bundled plugins</b>${explain('Bundled plugins',sectionHelp)}<span>${data.safe?'Safe Mode locked':'Configure for next start'}</span><small>${items.length} plugins</small></summary>`+
 items.map(p=>`<article><div><b>${esc(p.title)}</b>${p.warning?guide(p.title,p.warning):''} <small>${esc(p.name)}</small><p>${esc(p.warning)}</p></div>
 <div><small>Current${explain('Current')}</small>${p.active?'Running':'Stopped'}</div><div><small>Installed${explain('Installed')}</small>${p.conflict?'Externally configured':p.available?'Yes':'No'}</div>
 <div><small>Saved${explain('Saved')}</small>${p.enabled?'Enabled':'Disabled'}${p.pending?' · Pending':''}</div>
 <div>${bundleButton(p.name)}</div></article>`).join('')+'</details>':'';
 return items.length;
}
function bundleButton(name){
 const p=data.bundled?.find(v=>v.name===name);
 return p?`<button data-bundle="${esc(name)}" ${data.safe||p.conflict||settingsBlocked()||(!p.available&&!p.enabled)?'disabled':''}>Configure</button>`:'';
}
function editBundle(name){
 const p=data.bundled?.find(v=>v.name===name);
 if(!p||data.safe||settingsBlocked())return;
 const fields=Object.entries(p.fields);
 const input=(key,spec)=>{
  const id='bundle-'+key,v=p.values[key],label=esc(bundleLabels[key]||key);
  const choices=Array.isArray(spec)&&typeof spec[0]==='string'?spec:typeof spec==='boolean'?['true','false']:null;
  let widget;
  if(choices)widget='<select id="'+id+'">'+choices.map(c=>'<option '+(String(v)===c?'selected':'')+'>'+esc(c)+'</option>').join('')+'</select>';
  else if(Array.isArray(spec))widget=`<input id="${id}" type="number" step="1" min="0" max="${spec[1]}" ${spec[0]===null?'placeholder="CLN default"':'required'} value="${v??''}">`;
  else if(spec==='lines')widget=`<textarea id="${id}" placeholder="One entry per line">${esc(v)}</textarea>`;
  else widget=`<input id="${id}" type="${spec==='password'?'password':'text'}" autocomplete="off" placeholder="${spec==='password'&&v?'Keep stored secret':'Enter value'}">`;
  const help=data.settings.find(r=>r.key===key)?.help;
  return `<label class="field"><span id="${id}-label">${label}</span>${widget}${help&&!bundleLabels[key]?'<small>'+esc(help)+'</small>':''}</label>`;
 };
 modal(p.title,'<p>'+esc(p.warning)+'</p><label class="field">Next CLN start<select id="bundleEnabled"><option value="yes">Enabled</option><option value="no">Disabled</option></select></label>'+
  '<div id="bundleFields">'+fields.filter(([k])=>!k.startsWith('lease-')&&!k.startsWith('channel-fee-')).map(([k,s])=>input(k,s)).join('')+
  (name==='funder'?'<details><summary>Optional lease rates</summary><p>Leave blank to avoid advertising lease rates.</p>'+
    fields.filter(([k])=>k.startsWith('lease-')||k.startsWith('channel-fee-')).map(([k,s])=>input(k,s)).join('')+'</details>':'')+
  '</div><p id="bundleHint"></p>',()=>{});
 $('bundleEnabled').value=p.enabled?'yes':'no';
 for(const [k,s] of fields)if(s==='text')$('bundle-'+k).value=p.values[k];
 const update=()=>{
  const enabled=$('bundleEnabled').value==='yes';
  $('bundleFields').hidden=!enabled;
  for(const [k] of fields)$('bundle-'+k).disabled=!enabled;
  $('bundleHint').textContent=enabled?'Changes apply after a separate CLN restart.':'Disabling removes the saved plugin settings.';
  if(name!=='funder'||!enabled)return;
  const policy=$('bundle-funder-policy').value;
  $('bundle-funder-policy-mod-label').textContent={match:'Match peer contribution (%)',fixed:'Fixed contribution (sat)',available:'Share of available wallet (%)'}[policy];
  $('bundle-funder-policy-mod').max={match:200,fixed:2100000000000000,available:100}[policy];
  $('bundleHint').textContent=$('bundle-experimental-dual-fund').value==='false'?'Matching requires dual funding.':
   $('bundle-funder-lease-requests-only').value==='true'?'Ordinary opens are excluded. Set Only fund lease requests to false to include them.':
   'CLN negotiates funding per peer. Automatic contributions use your wallet.';
 };
 $('bundleEnabled').onchange=update;
 $('bundleFields').onchange=update;
 update();
 configAction=()=>{
  const values={};
  for(const [k,s] of fields){
   const el=$('bundle-'+k);
   values[k]=typeof s==='boolean'?el.value==='true':el.type==='number'?(el.value===''?null:el.valueAsNumber):el.value;
  }
  configure('plugin',{name,enabled:$('bundleEnabled').value==='yes',fields:values});
 };
}
$('bundleList').onclick=e=>editBundle(e.target.dataset.bundle);

const settingsDialog=$('settingsDialog');
$('enableClnSettings').onclick=()=>{
 if(!data.settings_opt_in||data.manage_options||data.caps?.lnd)return;
 settingsDialog.dataset.node=data.node;
 $('settingsNode').textContent=data.alias+' · '+data.node;
 $('settingsEffect').textContent=data.settings_opt_in==='host'?
  'Reconnect the verified host service for settings and restart control. Saved values stay in place.':
  'Zeus will back up any existing CLN configuration and add an empty settings file. Restart control requires a linked service.';
 $('settingsError').textContent='';
 settingsDialog.showModal();
};
$('settingsCancel').onclick=()=>settingsDialog.close();
settingsDialog.onclose=()=>$('settingsForm').reset();
settingsDialog.oncancel=e=>{if($('settingsConfirm').disabled)e.preventDefault()};
$('settingsForm').onsubmit=async e=>{
 e.preventDefault();
 const node=settingsDialog.dataset.node, message=$('settingsError');
 if($('settingsConfirm').disabled)return;
 const current=$('settingsPassword').value;
 e.currentTarget.reset();
 $('settingsConfirm').disabled=$('settingsCancel').disabled=true;
 message.textContent='';
 try{
  const response=await account({enable_settings:token,current,node,confirm:true});
  if(response.status===401){
   clearSession();
   $('authHint').textContent='Sign in with your dashboard password to enable CLN settings.';
   if(!$('login').open)$('login').showModal();
   return;
  }
  if(response.status===403){
   message.textContent='Check your dashboard password and wait before retrying.';
   $('settingsPassword').focus();
   return;
  }
  if(!response.ok){
   message.textContent='Refresh Node Settings and retry when the dashboard is idle. If this persists, check the host service or open local Setup to review the configuration.';
   return;
  }
  settingsDialog.close();
  $('filter').value='';
  $('group').value='All settings';
  if(reading)await reading.catch(()=>{});
  await refresh();
 }catch{
  message.textContent='Connection interrupted. Refresh Node Settings to check whether editing is enabled.';
 }finally{
  $('settingsConfirm').disabled=$('settingsCancel').disabled=false;
 }
};

function preferences(){
 const lnd=data?.caps?.lnd;
 $('restart').textContent=lnd?'Restart LND':'Restart CLN';
 $('filter').closest('.toolbar').hidden=false;
 const opts=data.settings,filter=$('filter').value.toLowerCase(),group=$('group').value;
 const changes=opts.filter(pendingOption);
 const pluginChanges=(data.bundled||[]).filter(p=>p.pending).length;
 const bundles=renderBundles(group,filter);
 $('subtitle').textContent=opts.length+' options · '+opts.filter(x=>x.mode==='Live').length+' live · '+opts.filter(x=>x.mode==='Startup').length+' startup · '+opts.filter(x=>x.locked).length+' locked by Safe Mode · '+changes.length+' different from saved'+(pluginChanges?' · '+pluginChanges+' plugin changes pending':'');
 const list=opts.filter(x=>(x.key+' '+x.help+' '+x.section+' '+(x.reason||'')).toLowerCase().includes(filter)&&
 (group==='All settings'||group===x.mode||group==='Editable'&&editableOption(x)||group==='Safe Mode locked'&&x.locked||group==='Pending'&&pendingOption(x)||group==='Advanced'&&(x.advanced||[4,5,9,12].includes(x.position)||x.key.startsWith('experimental-'))||group==='Read only'&&!editableOption(x)));
 $('settingsHint').textContent=!data.manage_options?'CLN settings are read-only. For a writable local node, open Setup → Overview → Enable CLN settings to edit settings and configure bundled plugins.':list.length+' options · '+bundles+' plugins · Startup changes apply after restart. Advanced settings require Safe Mode off. Sensitive values are hidden.';
 const canEnable=!lnd&&!data.manage_options&&!!data.settings_opt_in;
 $('enableClnSettings').hidden=!canEnable;
 if(canEnable)$('settingsHint').textContent='CLN settings are read-only. Enable editing with your dashboard password to manage supported settings and bundled plugins.';
 if(data.settings_unavailable)$('settingsHint').textContent='CLN settings are read-only while the host settings service is unavailable. Check the service on the node host.';
 if(lnd)$('settingsHint').textContent=data.manage_options?'Edit the public alias and incoming channel limits here. Restart to apply saved settings. Other LND options remain in lnd.conf.':'LND settings are externally managed in lnd.conf.';
 if(canEnable&&data.settings_opt_in==='host')$('settingsHint').textContent+=' Enabling also restores restart control.';
 else if(!data.can_restart)$('settingsHint').textContent+=' Restart through the node host. No verified restart service is linked.';
 else if(data.safe&&(lnd||!data.sync||data.pending||data.activating))$('settingsHint').textContent+=lnd?' LND restart requires Safe Mode off and a warning review.':' Safe Mode requires sync and completed operations before restart. Check Problems.';
 else if(!data.safe)$('settingsHint').textContent+=' Pending payments do not prevent restart. Interruptions may trigger on-chain closes.';
 const sections=new Map();
 for(const x of list.sort((a,b)=>(a.position||99)-(b.position||99))){
  const title=x.section||'Other options';
  if(!sections.has(title))sections.set(title,[]);
  sections.get(title).push(x)
 }
 const card=x=>`<article><div><b>${esc(x.key)}</b>${x.help?guide(x.key,x.help):''} <small>${esc(x.mode)}${x.locked?' · Locked':x.advanced?' · Advanced':''}${pendingOption(x)?' · Saved differs':''}</small><p>${esc(x.help)}</p>${x.reason?'<small>'+esc(x.reason)+'</small>':''}</div>
 <div><small>Current${explain('Current')}</small>${display(x.current)}</div><div><small>Default${explain('Default')}</small>${display(x.default)}</div><div><small>Saved${explain('Saved')}</small>${display(x.saved)}</div>
 <div>${x.managed?bundleButton(x.managed):editableOption(x)?`<button data-edit="${esc(x.key)}" ${settingsBlocked()?'disabled':''}>Edit</button>`:''}</div></article>`;
 const filtered=filter||group!=='All settings';
 $('options').innerHTML=[...sections].map(([title,items])=>{
  const count=mode=>items.filter(x=>x.mode===mode).length;
  const live=count('Live'),startup=count('Startup'),pending=items.filter(pendingOption).length;
  const badges=[live&&live+' live',startup&&startup+' startup',pending&&pending+' pending'].filter(Boolean).join(' · ');
  const sorted=items.slice().sort((a,b)=>Number(editableOption(b))-Number(editableOption(a)));
  return `<details class="settingSection" ${filtered||expandedSections.has(title)?'open':''}>
   <summary><b>${esc(title)}</b>${guide(title,'Expand to compare the current, default and saved values. Live options can apply immediately. Startup changes take effect after restart.')}<span>${badges||'Read only'}</span><small>${items.length} options</small></summary>
   ${sorted.map(card).join('')}</details>`;
 }).join('')||(bundles?'':'<p class="empty">No matching settings</p>');
 if(!filtered)for(const d of $('options').querySelectorAll('details')){
  d.ontoggle=()=>{const title=d.querySelector('summary b').textContent;if(d.open)expandedSections.add(title);else expandedSections.delete(title)}
 }
}
$('filter').oninput=preferences;
$('group').onchange=preferences;
$('options').onclick=e=>{
 if(e.target.dataset.bundle)return editBundle(e.target.dataset.bundle);
 const x=data.settings.find(row=>row.key===e.target.dataset.edit);
 if(!x||!editableOption(x)||settingsBlocked())return;
 const wide=typeof x.bounds?.[1]==='string';
 const choices=x.choices||['true','false'];
 const control=x.choices||(!x.text&&!x.bounds)?
  '<label class="field">New value<select id="settingValue">'+choices.map(v=>'<option>'+esc(v)+'</option>').join('')+'</select></label>':
  x.text||wide?'<label class="field">New value<input id="settingValue" type="text" autocomplete="off" '+
   (wide?'required inputmode="numeric" pattern="[0-9]{1,20}"':'')+'></label>':
  field('settingValue','New value ('+x.bounds.join('–')+')',x.saved,x.bounds[0],x.bounds[1]);
 modal(x.key,'<p>'+esc(x.help)+'</p>'+line('Current',display(x.current))+
  (x.warning?'<p>'+esc(x.warning)+'</p>':'')+control+
  (x.key==='alias'?'<small id="aliasBytes"></small>':'')+
  '<button type="button" id="resetOption">Reset to default</button>',()=>{});
 const input=$('settingValue');
 input.value=String(x.saved);
 if(x.key==='alias'){
  input.oninput=()=>{
   const n=new TextEncoder().encode(input.value).length;
   $('aliasBytes').textContent=n+' / 32 UTF-8 bytes';
   input.setCustomValidity(!n||n>32?'Use 1–32 bytes.':'');
  };
  input.oninput();
 }
 const edit=reset=>configure('setting',{key:x.key,reset,value:reset?x.default:
  x.text||wide?input.value:x.bounds?val('settingValue'):input.value==='true'});
 $('resetOption').hidden=!!data.caps?.lnd;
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
    '<p>After funding is confirmed and verified, you can open independent channels, edit eligible fees before lock-in and rebalance operational channels. While only lock-in is pending, you can batch splice in to unrelated eligible channels.</p>'+
    '<p>Advanced settings become editable. Turning Safe Mode back on does not undo saved changes.</p>'+
    '<p>Uncertain transactions still block operations. Reviewed settings and restarts can proceed despite pending payments. You accept interruption and force-close risks. Switching modes cancels outstanding reviews.</p>',()=>{},'Turn off');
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
  const pluginPolicy=t.fields?.['funder-policy'];
  const pluginLabel=k=>k==='funder-policy-mod'?(pluginPolicy==='match'?'Peer match (%)':pluginPolicy==='available'?'Available funds (%)':'Fixed amount (sat)'):bundleLabels[k]||k;
  const alert=t.key==='experimental-dual-fund'?'CLN negotiates funding per peer. ':t.key?.startsWith('autoclean-')?'Cleanup can permanently remove history. ':'';
  const restartLabel=data.caps?.lnd?'Restart LND':'Restart CLN';
  modal(restart?restartLabel+'?':'Review setting',restart?
  '<p>All channels will disconnect temporarily. Pending startup settings will take effect. In-flight payments may time out or trigger an on-chain close. LND may require wallet unlock.</p>'+line('Changes',esc(t.changes.join(', ')||'None'))+
  (t.channel_warnings?.length?'<div role="alert" class="channel-warning"><strong>Channel activity detected. Waiting is safer.</strong>'+
    t.channel_warnings.map(c=>line(esc(c.name),esc(c.state)+(c.htlcs?' · '+num(c.htlcs)+' HTLCs':'')+(c.funding?' · funding in progress':''))).join('')+'</div>':'')+
  '<label class="field">Type RESTART<input id="confirmRestart" required pattern="RESTART" autocomplete="off"></label>':
  (t.action==='plugin'?line('Plugin',esc(t.key))+line('Next start',t.enabled?'Enabled':'Disabled')+
   Object.entries(t.fields).filter(([k,v])=>v!==null&&v!=='').map(([k,v])=>line(esc(pluginLabel(k)),display(v))).join(''):
   line('Setting',esc(t.key))+line('Current',display(t.current))+line('New',display(t.value)))+'<p>'+alert+esc(t.warning)+' '+(t.mode==='Live'?'Apply immediately and save.':'Save for next restart.')+'</p>'+
  (t.risky?'<label class="field">Type ENABLE to accept this risk<input id="confirmRisk" required pattern="ENABLE" autocomplete="off"></label>':''),
  ()=>{},restart?restartLabel:'Save');
  configAction=()=>configure(action,{...args,id:r.id,confirm:restart?$('confirmRestart').value:t.risky?$('confirmRisk').value:undefined});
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

// Both strategy editors stay local until the operator explicitly saves a draft.
;(()=>{
 const labels={hours:'Review interval (hours)',cooldown:'Channel cooldown (hours)',low:'Minimum base (msat)',high:'Maximum base (msat)',floor:'Minimum ppm',ceiling:'Maximum ppm',batch:'Channels per batch',amount:'Transfer cap (sat)',rate:'Maximum ppm',fee:'Fee cap per cycle (msat)',daily:'Rolling 24 h cap (msat)'};
 const btn=(key,text)=>`<button type="button" data-do="${key}">${text}</button>`;
 const block=(key,title,editable=false)=>`<div class="formulaBlock"><div class="formulaBar"><strong>${title}</strong>${btn('copy','Copy')}</div><textarea aria-label="${title}" spellcheck="false" data-key="${key}" ${editable?'':'readonly'}></textarea></div>`;
 const json=x=>JSON.stringify(x,null,2);
 const time=t=>t?ecoTime(t):'Off';
 async function copy(b,field){
  try{await navigator.clipboard.writeText(field.value);b.textContent='Copied'}
  catch{field.focus();field.select();b.textContent=document.execCommand('copy')?'Copied':'Press Ctrl+C'}
  setTimeout(()=>b.textContent='Copy',2000);
 }
 function mount(kind){
  const fees=kind==='fees', title=fees?'Fees':'Rebalance';
  const panel=document.createElement('details');
  panel.className='panel strategyPanel';
  panel.id='custom'+title;
  panel.innerHTML=`<summary>Custom ${title} (Advanced) <small>Beta · Open to check schedule</small></summary><p role="status"></p><div class="strategyWorkspace"></div>`;
  if(fees)$('autoFees').append(panel);else $('autoForm').after(panel);
  const workspace=panel.lastElementChild,msg=panel.querySelector('p');
  const get=k=>workspace.querySelector('[data-key="'+k+'"]');
  const button=k=>workspace.querySelector('[data-do="'+k+'"]');
  const expose=document.createElement('button');
  expose.type='button';expose.className='small';expose.textContent='Expose formula';
  $(fees?'feesBody':'simpleBody').prepend(expose);
  let node,state,review,pending=false,epoch=0;
  async function request(operation,extra={}){
   const owner=node;
   if(!owner||owner!==data?.node)throw Error('Node changed. Reopen this page.');
   const result=await call('strategy',{operation,node:owner,kind,...extra});
   if(owner!==data?.node)throw Error('Node changed.');
   return result;
  }
  function options(channels){
   return channels.map(c=>`<option value="${esc(c.id)}">${esc(c.alias||c.peer)} · ${esc(c.scid||c.id)}</option>`).join('');
  }
  function invalidate(){
   epoch++;review=null;
   button('run').disabled=button('enable').disabled=true;
   get('results').replaceChildren();
   get('analysis').value='';
   get('simulation').value='';
   msg.textContent='Draft only. Save and preview before running.';
  }
  function config(){
   const cfg={name:get('name').value.trim(),source:get('source').value,clock:get('clock').value,
    scope:get('all').checked?'all':Array.from(get('scope').selectedOptions,x=>x.value)};
   for(const k of Object.keys(state.fields))cfg[k]=get(k).valueAsNumber;
   return cfg;
  }
  function fill(cfg){
   for(const k of ['name','source','clock',...Object.keys(state.fields)])get(k).value=cfg[k]??'';
   get('all').checked=cfg.scope==='all';
   get('scope').disabled=get('all').checked;
   for(const o of get('scope').options)o.selected=Array.isArray(cfg.scope)&&cfg.scope.includes(o.value);
   get('saved').value=cfg.name;
   invalidate();
  }
  function render(z){
   state=z;review=null;
   const locked=z.enabled||z.queue;
   panel.querySelector('small').textContent='Beta · '+(locked?(z.enabled?'On':'Batch running'):'Off');
   workspace.innerHTML=`
    <div class="formulaBar"><strong>${esc(z.current||'No saved strategy')} · Next review ${time(z.due)} · ${z.queue} queued</strong>
    ${btn('reload','Reload saved')}${btn('pause','Pause and clear queue')}</div>
    <p>${fees?'Updates one eligible channel at a time. Simple Fees exclusions and zero-fee protection apply. Custom bounds are independent.':'One circular payment per review. Zeus reserves the full cycle fee cap for 24 hours, including failed attempts. A route is checked at execution.'} Fixed schedules skip missed intervals. Sequential schedules wait after completion.</p>
    <div class="strategyGrid"><div>
    <label class="field">Saved strategies<select data-key="saved"><option value="">New strategy</option>${Object.keys(z.library).map(n=>`<option value="${esc(n)}">${esc(n)}</option>`).join('')}</select></label>
    <div class="formulaBar"><label class="field">Strategy name<input maxlength="48" data-key="name"></label>${btn('copyName','Copy')}</div>
    ${block('source','Formula',true)}
    <div class="formulaBar">${btn('reset','Reset formula to default')}${btn('delete','Delete saved')}</div>
    <details><summary>Variables and AI instructions</summary>${block('guide','Instructions for AI')}${block('variables','Variable reference')}</details>
    <details><summary>Import or export</summary><p>Exports omit channel IDs. Import opens a draft with no channels selected.</p>
    ${block('transfer','Strategy JSON',true)}<div class="formulaBar">${btn('export','Export draft')}${btn('import','Import draft')}</div></details>
    </div><div>
    <div class="strategyFields"><label class="field">Schedule<select data-key="clock"><option value="sequential">Sequential</option><option value="fixed">Fixed</option></select></label>
    ${Object.entries(z.fields).map(([k,[,a,b]])=>`<label class="field">${labels[k]}<input data-key="${k}" type="number" min="${a}" max="${b}" step="1"></label>`).join('')}</div>
    <label><input type="checkbox" data-key="all"> All eligible channels, including future channels</label>
    <label class="field">Selected channels · Ctrl or Cmd for multiple<select multiple size="6" data-key="scope">${options(data.channels)}</select></label>
    </div></div>
    <div class="formulaBar">${btn('preview','Preview')}${btn('save','Save draft')}${btn('run','Run once')}${btn('enable','Enable schedule')}</div>
    <div data-key="results"></div>
    <details><summary>Calculation trace</summary>${block('analysis','Inputs, intermediate values and limits')}</details>
    <details><summary>Historical comparison</summary>
    <p>Hourly observations only. ${fees?'Reprices observed forwards in the remainder of each sampled hour at unchanged volume.':'Shows possible single-channel target gaps and fees at the cap without matching a route.'} Ignores cooldowns and behavioral changes. Missing observations are skipped. Amounts and costs in sat.</p>
    <div class="formulaBar"><label class="field">Channel<select data-key="channel">${options(data.channels)}</select></label>
    <label class="field">Days<input data-key="days" type="number" min="1" max="${maxInteger}" value="7"></label>${btn('replay','Compare draft and saved')}</div>
    ${block('simulation','Historical estimates')}</details>
    <details><summary>Recent activity</summary>${block('log','Strategy log')}</details>`;
   const reference=Object.entries({...z.variables,...z.series}).map(([k,v])=>k+' — '+v).join('\n');
   get('variables').value=reference;
   get('guide').value='Write a Zeus '+title+' formula. Return only plain assignments.\n'+z.guide+'\nExample\n'+z.defaults.source+'\n'+reference;
   get('log').value=z.log.map(([at,n,m,c,r])=>[time(at),n,m,r,c?c+' msat reserved':''].filter(Boolean).join(' · ')).join('\n')||'No recorded cycles.';
   fill(z.library[z.current]||z.defaults);
   button('pause').disabled=!locked;
   button('save').disabled=button('delete').disabled=!!locked;
   msg.textContent=locked?'Pause before changing the saved strategy.':'Automation off. Saving does not enable execution.';
  }
  function show(result){
   review=result;
   get('results').innerHTML=`<p>${result.actions.length} proposed · ${result.ready?'Node ready':'Node busy or unsynchronized'}</p><div class="strategyScroll"><table><thead><tr><th>Channel</th><th>${fees?'Base msat / ppm':'Room sat (+send, −receive) / ppm cap'}</th><th>Decision</th></tr></thead><tbody>${result.rows.map((r,i)=>{
    const selected=result.actions.some(a=>a.ids?.includes(r.id)||a.source===r.id||a.dest===r.id);
    return `<tr><td>${btn('trace'+i,esc(r.alias))}</td><td>${r.result?.join(' / ')||'—'}</td><td>${esc(r.reason||(selected?'Selected':'Standby'))}</td></tr>`;
   }).join('')}</tbody></table></div>`;
   get('analysis').value=json(result.actions);
   const saved=state.library[config().name];
   const same=saved&&Object.keys(saved).every(k=>json(saved[k])===json(config()[k]));
   button('enable').disabled=!!(state.enabled||state.queue||!result.ready||!same);
   button('run').disabled=button('enable').disabled||!result.actions.length;
   msg.textContent=same?'Preview only. Select a channel to inspect its calculation.':'Unsaved preview. Save and preview again to execute.';
  }
  async function act(key){
   if(pending){
    if(key==='pause'){try{await request('pause');msg.textContent='Paused. Reload saved settings to check the last operation.'}catch(e){msg.textContent=e.message}}
    return;
   }
   pending=true;
   try{
    if(key==='reload'){
     node=data.node;
     render(await request('status'));return;
    }
    const cfg=config();
    if(key==='reset'){get('source').value=state.defaults.source;invalidate();return}
    if(key==='export'){get('transfer').value=json({kind,config:{...cfg,scope:[]}});return}
    if(key==='import'){
     const x=JSON.parse(get('transfer').value);
     if(x.kind!==kind||typeof x.config?.source!=='string')throw Error('Check strategy type and formula.');
     fill({...state.defaults,...x.config,scope:[]});return;
    }
    if(key.startsWith('trace')){
     get('analysis').value=json(review.rows[Number(key.slice(5))]);
     get('analysis').closest('details').open=true;return;
    }
    if(key==='pause'){await request(key);render(await request('status'));return}
    if(key==='replay'){
     const params={channel:get('channel').value,days:get('days').valueAsNumber};
     const draft=await request(key,{...params,config:cfg});
     const saved=state.library[cfg.name];
     get('simulation').value=json({draft,saved:saved?await request(key,{...params,config:saved}):null});return;
    }
    if(key==='preview'){invalidate();const stamp=epoch,r=await request(key,{config:cfg});if(epoch===stamp)show(r);return}
    if(key==='delete'&&!confirm('Delete '+cfg.name+'?'))return;
    if(key==='save'&&Object.hasOwn(state.library,cfg.name)&&!confirm('Replace saved strategy '+cfg.name+'?'))return;
    const execute=['run','enable'].includes(key);
    if(execute&&!confirm((key==='run'?'Run once now?':'Enable recurring execution? First review after '+cfg.hours+' h.')+' '+(fees?'Publish real fees on up to '+cfg.batch+' channels per batch.':'Send a real circular payment up to '+cfg.amount+' sat per cycle. Fee cap '+cfg.fee+' msat, rolling cap '+cfg.daily+' msat.')+' '+(cfg.scope==='all'?'Includes future eligible channels.':cfg.scope.length+' selected channels.')))return;
    if(execute)button('pause').disabled=false;
    render(await request(key,{config:cfg,revision:state.revision,confirm:execute,token:review?.token,at:review?.at}));
    if(key==='run')msg.textContent=get('log').value.split('\n')[0];
   }catch(e){msg.textContent=e.message;if(review){review=null;button('run').disabled=button('enable').disabled=true}}
   finally{pending=false}
  }
  workspace.oninput=e=>{
   if(['channel','days','transfer'].includes(e.target.dataset.key))return;
   if(e.target===get('saved'))fill(state.library[e.target.value]||state.defaults);
   else{get('scope').disabled=get('all').checked;invalidate()}
  };
  workspace.onclick=e=>{
   const b=e.target.closest('button');if(!b)return;
   if(b.dataset.do==='copy')return copy(b,b.closest('.formulaBlock').querySelector('textarea'));
   if(b.dataset.do==='copyName')return copy(b,get('name'));
   act(b.dataset.do);
  };
  panel.ontoggle=()=>{if(panel.open&&(!state||node!==data.node))act('reload')};
  expose.onclick=async()=>{
   expose.disabled=true;
   try{
    node=data.node;
    const z=await request('status');
    const result=await request('preview',{config:{...z.defaults,scope:'all'}});
    const dialog=document.createElement('dialog');
    dialog.className='formulaDialog';
    dialog.innerHTML=`<div class="formulaBar"><strong>Simple ${title} · saved settings</strong>${btn('close','Close')}</div>
    <label class="field">Channel<select>${options(result.rows)}</select></label>
    ${block('steps','Calculation')}${block('values','Channel inputs and results')}${block('template','Custom starting formula')}
    ${btn('use','Open in Custom '+title)}`;
    document.body.append(dialog);
    dialog.onclose=()=>dialog.remove();
    const [steps,values,template]=dialog.querySelectorAll('textarea'),select=dialog.querySelector('select');
    steps.value=(fees?
     'Sizes = capacity × 0.1%, 1%, 10%, rounded down to sat. Compare other nodes forwarding into this peer.\nEffective ppm = (base_msat + floor(sat × ppm / 1000)) × 1000 / sat.\nWeight = (capacity − payment) / √capacity. Require 3 sources and 2 effective sources at two sizes.\nFit integer fees minimizing Σ((effective − target)/(1 + target))². P0 uses minima. P100 targets highest + 1 ppm. Compensation fits inside bounds. Otherwise clamp independently. Movement limits apply when enabled.':
     'Auto target = round(100 × eligible local / capacity), clamped inside the band. Manual uses the saved target.\nDelta = local − capacity × target. Room = min(abs(delta), spendable or receivable), reduced to 95% for auto target. At least one endpoint must be outside the band.\nAutomatic budget = ceil(estimated fee × (1 + margin / 100)). Custom uses separate hard limits and one pair per cycle.')+'\n'+json(result.explain);
    template.value=z.defaults.source;
    select.onchange=()=>values.value=json(result.rows[select.selectedIndex]||'No channels');
    select.onchange();dialog.showModal();
    dialog.onclick=e=>{
     const b=e.target.closest('button');if(!b)return;
     if(b.dataset.do==='copy')return copy(b,b.closest('.formulaBlock').querySelector('textarea'));
     if(b.dataset.do==='use'){
      if(state&&!confirm('Replace your current editor draft?'))return;
      render(z);fill(z.defaults);panel.open=true;panel.scrollIntoView();
     }
     dialog.close();
    };
   }catch(e){error(e.message)}
   finally{expose.disabled=false}
  };
 }
 mount('fees');mount('rebalance');
})();

// One in-memory evidence workspace per active profile.
let evidenceNode,profileSerial=0,decisionBefore=0;
function summary(name,text,tone=''){
 const el=$(name+'Summary');
 el.textContent=text;el.dataset.tone=tone;
}
function marketChecksCurrent(m){
 return m.running&&m.issue?.startsWith('optional detail suspended')&&m.feeds.length>0&&
  m.feeds.every(f=>['current','empty','updates'].includes(f.status));
}
function feedSummary(name,r,issues,earlier){
 const recording=r.running,missing=recording&&!r.feeds.length;
 const historical=(earlier&&['restart · in-flight evidence unknown','queue full'].includes(r.issue))||
  (name==='market'&&marketChecksCurrent(r));
 const problem=r.limited?'Read limit':issues.length?issues.slice(0,2).join(', ')+(issues.length>2?' +'+(issues.length-2):''):
  missing?'Feeds unavailable':r.queued?'Catching up':historical?'':r.issue;
 const state=recording?'Recording':r.enabled?'Paused':'Off';
 summary(name,[state,problem||(recording?'Feeds current':''),earlier].filter(Boolean).join(' · '),
  problem?'warn':recording?'ok':'');
}
function evidenceProfile(node){
 if(evidenceNode===node)return;
 $('deleteForecastArchive').hidden=true;
 evidenceNode=node;profileSerial++;decisionSerial++;marketSerial++;avSerial++;recordSerial++;
 clearTimeout(historyTimer);
 historyBusy=healthBusy=liveBusy=false;
 historyNode=liveNode=decisionNode=marketProfile=avNode=undefined;
 reviewToken=resumeToken=livePart=liveRev=marketRevision=decisionRevision=undefined;
 decisionEnabled=marketEnabled=false;
 marketOffset=marketAnchor=decisionBefore=decisionNext=flowPage=0;
 avDirty=marketDirty=false;
 for(const field of $('availability').querySelectorAll('[aria-invalid]'))field.removeAttribute('aria-invalid');
 flowSort='outgoing';flowDirection=-1;avRequest=noteContext=inspection=null;noteDirty=noteBusy=false;
 recordKey='';delete $('decisionBrief').dataset.node;delete $('obsResults').dataset.node;
 $('decisionBrief').textContent='Decisions · check collection';
 for(const el of document.querySelectorAll('#obsPanel details[open]'))el.open=false;
 for(const el of document.querySelectorAll('#obsPanel input')){
  el.value=el.defaultValue;el.checked=el.defaultChecked;el.disabled=false;
 }
 for(const el of document.querySelectorAll('#obsPanel select')){
  el.selectedIndex=Math.max(0,[...el.options].findIndex(o=>o.defaultSelected));el.disabled=false;
 }
 for(const id of ['healthStatus','healthInfo','liveStatus','liveParts','liveFeeds','liveChannels','liveDetail',
  'decisionRows','decisionSources','decisionStatus','decisionCoverage','obsResults','obsPreview','obsStatus',
  'histResults','histState','marketMetrics','marketStatus','marketEvidence','waitingResult','waitingFacts','marketCutoff',
  'replayCutoff','flowPanel','orderResult','orderSelection','proofResult','avResult','avSizes','avHistory','avJob','avPage','avStatus','noteTarget','noteStatus'])$(id).replaceChildren();
 $('avChannel').replaceChildren(new Option('First observed',''));
 $('avOther').replaceChildren(new Option('All counterparts',''));
 for(const id of ['healthAction','liveAction','liveSave','histImport','histStop','histResume','olderDecisions','avPages','avDates','obsPreview'])$(id).hidden=true;
 for(const id of ['avSave','avExport','marketConsent','decisionConsent','marketNext','marketBack'])$(id).disabled=true;
 for(const id of ['histPreview','histReset','obsRefresh','noteLoad'])$(id).disabled=false;
 $('marketConsent').textContent=$('decisionConsent').textContent='Checking…';
 $('storageScan').disabled=false;
 $('storageAt').textContent='';
 $('storageRows').replaceChildren();
 renderStorage(null,'Checking storage…');
 for(const name of ['health','live','market','decision','recovery'])summary(name,'Checking…');
 for(const name of ['flow','av','order','proof','replay'])summary(name,'Checking…');
 summary('inventory','Not scanned');summary('avNotes','Local edits');
 $('avKind').onchange();econMode();historyReset();
 const end=Date.now()-1000;
 $('avStart').value=$('avFrom').value=avISO(end-86400000);
 $('avEnd').value=$('avTo').value=avISO(end);
}
function focusEvidence(el){
 requestAnimationFrame(()=>{
  if(!el.getClientRects().length)return;
  el.focus({preventScroll:true});el.scrollIntoView({block:'start'});
 });
}
function openAnalysis(name,control){
 const row=$(name+'Row');
 row.open=true;
 focusEvidence(control||row.querySelector('summary'));
}
$('liquidityRow').ontoggle=()=>{
 if($('liquidityRow').open&&avNode!==data?.node&&!avDirty)avLoad();
};
$('availability').querySelector('[data-collapse]').onclick=()=>{
 $('availability').querySelectorAll('details').forEach(row=>row.open=false);
};
$('availability').querySelector('[data-inspector]').onclick=()=>openAnalysis('av',$('avChannel'));

// Remember nested, lazily rendered evidence by its position and label inside one result host.
function rememberDetails(root){
 const opened=new Map();
 function visit(parent,path,restore){
  const boxes=[...parent.querySelectorAll('details')].filter(el=>el.parentElement.closest('details')===parent.closest('details'));
  boxes.forEach((box,i)=>{
   const key=path+'/'+i, label=box.firstElementChild.textContent;
   if(restore){
    if(opened.get(key)!==label)return;
    box.open=true;
    if(box.ontoggle)box.ontoggle();
   }else{
    if(!box.open)return;
    opened.set(key,label);
   }
   visit(box,key,restore);
  });
 }
 visit(root,'',false);
 return ()=>visit(root,'',true);
}
function openEvidence(name,filter){
 setLayout(true);
 if(filter&&$('decisionFilter').value!==filter){
  $('decisionFilter').value=filter;decisionNode=undefined;
 }
 if(recordKind!=='inventory'){recordSort='at';recordDesc=true}
 recordKind='inventory';switchTab('records');
 const row=$(name==='avNotes'?name:name+'Row');
 row.open=true;
 if(name==='avNotes')useInspection();
 focusEvidence(row.querySelector('summary'));
}
$('obsCollapse').onclick=()=>document.querySelectorAll('#obsPanel .obsRow,#storageBreakdown').forEach(row=>row.open=false);
for(const b of document.querySelectorAll('#obsPanel [data-source]'))b.onclick=()=>openEvidence(b.dataset.source);
for(const b of document.querySelectorAll('[data-liquidity],[data-availability]'))b.onclick=()=>{
 openEvidence('liquidity');
 openAnalysis(b.hasAttribute('data-availability')?'av':b.closest('#avNotes,#liveRow')?'proof':'flow');
};
for(const b of document.querySelectorAll('[data-decisions]'))b.onclick=()=>openEvidence('decision',b.dataset.decisions);

$('obsTab').onclick=()=>chooseRecords('inventory');
$('obsRefresh').onclick=()=>inventoryScan(true,++recordSerial,data.node,Number($('obsDays').value));
$('obsDays').onchange=()=>{$('obsResults').replaceChildren();$('obsRefresh').click()};
let decisionNode,decisionRevision,decisionEnabled,decisionNext=0,decisionSerial=0;
const obsDate=t=>t?new Date(t*1000).toISOString().replace('T',' ').slice(0,19):'Unknown';
function obsMetrics(values){
 return '<dl class="obsMetrics">'+Object.entries(values).map(([k,v])=>'<div><dt>'+esc(k.replaceAll('_',' '))+'</dt><dd>'+esc(typeof v==='number'?v.toLocaleString():v)+'</dd></div>').join('')+'</dl>';
}
function inventoryResult(r){
 const names={forwards:'Forwarding',networkevents:'Network events',economic_events:'Zeus settled index',simple_attempts:'Simple log',jobs:'Job receipts',htlcs:'HTLC evidence',failures:'Retained failures'};
 const snap=r.snapshot;
 const active=new Set([...document.querySelectorAll('#obsResults details[open]')].map(e=>e.dataset.src));
 const by=Object.fromEntries(r.sources.map(s=>[s.name,s])),f=by.forwards.details;
 const value=(s,k)=>s.details[k]??'Unknown';
 const usable=s=>['available','empty'].includes(s.status)||s.count>0;
 const native=usable(by.forwards),fork=r.backend==='LND',partial=!['empty','available'].includes(by.forwards.status);
 const seen=k=>native?f[k]??'Unknown':'Unknown';
 let html='<h3>'+esc(r.backend)+' · Scan '+obsDate(r.start)+' to '+obsDate(r.end)+' UTC</h3>'+
 '<p>Retrospective by receipt time · outcomes may have resolved after cutoff'+(partial?' · Partial or unavailable':'')+'</p>'+
 obsMetrics({[fork?'Settlement parts only':'Total native parts']:native?by.forwards.count:'Unknown','Settled':seen('settled'),...(fork?{'Observed live failures (separate)':usable(by.failures)?by.failures.count:'Unavailable'}:{'Failed downstream':seen('failed'),'Failed locally':seen('local_failed'),'Pending':seen('offered'),'Unknown status':seen('unknown')}),'Zeus matches / native settlements':native&&usable(by.economic_events)?r.recovery['Already recorded · matching parts']+' / '+seen('settled'):'Unknown','Unresolved attempt groups':usable(by['Rebalance overlap'])?value(by['Rebalance overlap'],'unresolved'):'Unknown'})+
 '<p>'+r.gaps.length+' sources with gaps · '+esc(r.gaps.map(k=>names[k]||k.replaceAll('_',' ')).join(', ')||'None detected')+'</p>'+
 '<p class="feeNote">Check source availability and retention before interpreting partial counts. Undated attempts are scoped by run. Both overlap and job receipts share this gap. Unresolved history does not imply live payments. Raw counts include manual activity and excluded peers. First and last samples cannot establish continuous coverage.</p>';
 const groups={'Forwarding and attempts':['forwards','economic_events','failures','Rebalance overlap','jobs','simple_attempts'],'Channels and peers':['Open and pending','Open','Closed','Pending','Learned bounds','networkevents','network_maps','connection_cycles','peer_connections','network_availability','data_channels'],'Wallet and payments':['htlcs','payments','invoices','channelmoves','chainmoves','Chain transactions']};
 groups['Samples and settings']=Object.keys(by).filter(k=>!Object.values(groups).flat().includes(k));
 for(const [title,keys] of Object.entries(groups)){
 html+='<h3>'+title+'</h3>';
 for(const s of keys.map(k=>by[k]).filter(Boolean)){
  const name=names[s.name]||s.name.replaceAll('_',' ');
  const unit=s.count===1?s.unit.replace(/ies$/,'y').replace(/s$/,''):s.unit;
  const count=['available','empty','incomplete','conflicting'].includes(s.status)?s.count.toLocaleString()+' '+unit:'—';
  const scope=s.current?'Current reading':s.name==='htlcs'?'Retained across all dates':s.first!=null?'In period · '+obsDate(s.first)+' → '+obsDate(s.last)+' UTC':'No dated range';
  html+='<details data-src="'+esc(s.name)+'" '+(active.has(s.name)?'open':'')+'><summary><strong>'+esc(name)+'</strong><span>'+esc(count)+'</span><span class="'+(r.gaps.includes(s.name)?'obsIssue':'')+'">'+esc(s.truncated?'truncated':s.dependent?'shared gap':s.missing_time?'undated':s.status)+'</span></summary>'+
  '<p class="feeNote">'+scope+' · '+esc(s.precision)+'</p><p>'+esc(s.note)+'</p>'+(s.unit==='channels'?'<p>Channels with evidence out of '+s.count+' listed. HTLCs and peers counted separately.</p>':'')+obsMetrics(s.details);
  if(s.name==='forwards')html+='<h3>Settlement recovery</h3>'+obsMetrics(r.recovery)+
   '<p>Both channel IDs, shared UTC second, outgoing msat and actual fee must match. Repeated parts count separately. Stable matches use the original receipt reference. Richer records overlap matches. Ambiguous parts can overlap the surplus. Totals exclude missing match fields. The surplus is a comparison of observed rows, not a count of lost payments.</p>';
  html+='</details>';
 }
 }
 html+='<h3>One-time snapshot · '+esc(snap.status)+'</h3>';
 if(snap.counts)html+='<p>Saved '+obsDate(snap.at)+' UTC · '+snap.bytes.toLocaleString()+' bytes · digest verified. Completeness unknown. Peer and attempt references apply only within this snapshot and cannot establish matches to later scans.<br>Snapshot cutoff '+obsDate(snap.end)+' UTC · Original gaps '+esc(snap.gaps.join(', ')||'none detected')+'</p>'+obsMetrics({'Forward parts':snap.counts.forwards,'Non-ping transitions':snap.counts.network,'Ping summaries · peer-hours':snap.counts.pings,'Attempt records':snap.counts.attempts});
 $('obsResults').innerHTML=html;
}
async function inventoryScan(refresh,ticket,node,days){
 const current=()=>ticket===recordSerial&&node===data?.node;
 const button=$('obsRefresh'),status=$('obsStatus');
 button.disabled=true;
 summary('inventory','Scanning…');status.textContent='Checking retained history…';
 if($('obsResults').dataset.node!==node)$('obsResults').replaceChildren();
 $('obsResults').dataset.node=node;
 try{
  for(let i=0;i<180;i++){
   const answer=await call('history_inventory',{node,days,refresh:refresh&&i===0});
   if(!current())return;
   $('obsPreview').hidden=!answer.preview;
   $('obsPreview').textContent=answer.preview||'';
   if(answer.result&&(!i||!answer.running))inventoryResult(answer.result);
   status.textContent=answer.running?'Refreshing · previous scan remains visible':answer.message||
    (answer.result&&answer.result.end-answer.result.start!==days*86400?'Another period was scanned. Refresh for the selected period.':'Scan finished · expand any source for details.');
   if(!answer.running){
    const missing=answer.result?.sources.filter(f=>!['available','empty'].includes(f.status)).length;
    const issue=answer.message||missing==null;
    summary('inventory',issue?'Check scan status':missing?missing+' sources need review':'Scan complete',!issue&&!missing?'ok':'warn');
    return;
   }
   await new Promise(resolve=>setTimeout(resolve,700));
   if(!current())return;
  }
  summary('inventory','Still scanning','warn');status.textContent='Scan is taking longer than expected. Refresh to check progress.';
 }catch(e){if(current()){summary('inventory','Unavailable','warn');status.textContent=e.message}}
 finally{if(current())button.disabled=false}
}

let healthBusy=false;
async function collectionHealth(operation='status',revision){
 if(healthBusy||tab!=='records'||recordKind!=='inventory'||!data)return;
 const node=data.node,action=$('healthAction'),status=$('healthStatus'),info=$('healthInfo');
 if(info.dataset.node!==node){info.replaceChildren();info.dataset.node=node;action.hidden=true;status.textContent='Checking health…'}
 const epoch=profileSerial;healthBusy=true;action.disabled=true;
 try{
  const {health:h}=await call('collection_health',{node,operation,revision});
  if(epoch!==profileSerial||data?.node!==node)return;
  const healthy=h.status==='healthy';
  const warning=h.error||!['healthy','paused','disabled'].includes(h.status);
  const label=h.status[0].toUpperCase()+h.status.slice(1);
  summary('health',label+(h.error?' · Check failed':'')+(healthy&&h.age!=null?' · '+h.age+' s ago':'')+(h.downtime?' · '+h.downtime+' earlier gaps':''),warning?'warn':healthy?'ok':'');
  status.textContent=h.status.toUpperCase()+(h.error?' · Last error · '+h.error:'');
  const op={disabled:'start',paused:'resume',running:'pause',mismatch:'pause'}[h.mode];
  action.hidden=!op;action.textContent=op?op[0].toUpperCase()+op.slice(1)+' monitoring':'';
  action.onclick=()=>collectionHealth(op,h.revision);
  const fmt=(n,unit)=>n==null?'—':n.toLocaleString()+' '+unit;
  info.innerHTML=obsMetrics({'Service heartbeat · UTC':obsDate(h.heartbeat),'Successful contact · UTC':obsDate(h.success),'Contact age':fmt(h.age,'s'),'Last cadence':fmt(h.cadence,'s'),'First check · UTC':obsDate(h.first),'Session start · UTC':obsDate(h.start),'Stopped · UTC':obsDate(h.stop),'Check duration':fmt(h.duration,'ms'),'Height':h.height??'—','In sync':h.synced==null?'Unknown':h.synced?'Yes':'No','Contacts / checks':(h.contacts??0)+' / '+(h.checks??0),'Operator pauses':h.pauses??0,'Other gaps':h.downtime??0});
  if(h.gaps?.length)info.innerHTML+='<h3>Recent intervals · UTC</h3>'+h.gaps.map(g=>'<p>'+esc(g.reason)+' · '+obsDate(g.start)+' → '+(g.stop?obsDate(g.stop):g.raw_stop!=null?obsDate(g.raw_stop)+' · clock changed, duration unknown':'ongoing')+'</p>').join('');
 }catch(e){if(epoch===profileSerial){summary('health','Unavailable','warn');status.textContent=e.message;action.hidden=true;info.replaceChildren()}}
 finally{if(epoch===profileSerial){healthBusy=false;action.disabled=false}}
}
$('healthRefresh').onclick=()=>collectionHealth();
setInterval(()=>{if(!document.hidden&&token)collectionHealth()},15000);

const liveUTC=v=>v==null?'Unknown':new Date(Number(BigInt(v)/1000000n)).toISOString().slice(0,19).replace('T',' ')+'.'+String(v).slice(-9)+' UTC';
const liveAge=v=>v==null?'—':Number(v).toFixed(1)+' s';
const liveVal=v=>v==null?'Unknown':typeof v==='object'?JSON.stringify(v):String(v);
const liveFields=o=>obsMetrics(Object.fromEntries(Object.entries(o).map(([k,v])=>[k,liveVal(v)])));
let liveBusy=false,livePart,liveNode,liveRev;
function attemptPrice(x){
 return x?.base==null||x.ppm==null?'Unknown':num(x.base)+' msat + '+num(x.ppm)+' ppm';
}
function attemptPair(side,format){
 const a=format(side?.before),b=format(side?.after);
 return a===b?a:a+' → '+b;
}
function attemptDetails(f){
 const a=f.attempt;
 if(!a)return f.source==='CLN forwards'?'<p>No linked receipt samples. Historical base, ppm and liquidity are unknown.</p>':'';
 const price=a.outgoing,prior=attemptPrice(price?.before),later=attemptPrice(price?.after);
 const state=prior==='Unknown'||later==='Unknown'?'Incomplete policy':prior===later?'Same at both samples':'Policy changed between samples';
 const items={'Outgoing policy':state,'Before receipt':liveAge((Number(f.receipt)-Number(a.before))/1e9),
  'After receipt':liveAge((Number(a.after)-Number(f.receipt))/1e9),
  'Prior base and rate':prior,'Following base and rate':later};
 for(const [key,label] of [['incoming','Incoming channel'],['outgoing','Outgoing channel']]){
  for(const [field,title] of [['owned','our balance'],['spendable','spendable'],['receivable','receivable'],['capacity','capacity']]){
   items[label+' · '+title+' (msat)']=attemptPair(a[key],x=>x?.[field]==null?'Unknown':num(x[field]));
  }
 }
 return '<h3>Channel samples around receipt</h3><p>Before → after. Matching samples cannot prove which policy the node accepted or the exact balance at receipt.</p>'+liveFields(items);
}
function partTerms(c){
 const v=c.verified||{},items={'Comparison':c.refused||c.quality,'Prior sample UTC':liveUTC(c.before),'Sample age':liveAge(c.age),'Following sample UTC':liveUTC(c.after),'Following delay':liveAge(c.following_age)};
 for(const [side,label] of [['before','Prior'],['after','Following']]){
  items[label+' inbound room (msat)']=c.incoming?.[side];
  items[label+' outbound room (msat)']=c.outgoing?.[side];
  const sample=side==='before'?c.prior:c.following;
  for(const [field,name] of [['enforced','local enforcement'],['local','local policy'],['gossip_out','outgoing gossip']]){
   const price=sample?.[field];
   items[label+' '+name]=(price?.base??'Unknown')+' msat base · '+(price?.ppm??'Unknown')+' ppm';
  }
 }
 items['Prior Zeus verification']=v.reason||v.source||c.quality;
 items['Verified at']=liveUTC(v.at);
 items['Recorded at']=liveUTC(v.available);
 items['Verification age']=liveAge(v.age);
 items['Verified base (msat)']=v.base;
 items['Verified rate (ppm)']=v.ppm;
 return liveFields(items)+'<p>These separate periodic and activity samples cannot establish the exact policy at receipt. A temporary failure alone cannot prove depleted liquidity.</p>';
}
const storageSize=bytes=>bytes>=1048576?num(Math.round(bytes/1048576*100)/100)+' MiB':
 bytes>=1024?num(Math.round(bytes/1024*10)/10)+' KiB':num(bytes)+' B';
function storageLine(label,bytes,total,tag='div'){
 const share=total?bytes*100/total:0;
 const line=document.createElement(tag);
 line.className='storageLine';
 const name=document.createElement('span'),size=document.createElement('b'),pct=document.createElement('span');
 name.textContent=label;
 size.textContent=storageSize(bytes);
 size.title=num(bytes)+' bytes';
 pct.textContent=share>0&&share<0.1?'<0.1%':num(Math.round(share*10)/10)+'%';
 line.append(name,size,pct);
 return line;
}
async function scanStorage(){
 const button=$('storageScan'),results=$('storageRows'),note=$('storageAt');
 if(button.disabled||!data||tab!=='records'||recordKind!=='inventory')return;
 const node=data.node,epoch=profileSerial;
 button.disabled=true;
 note.textContent='Measuring storage…';
 results.replaceChildren();
 try{
  const {health:r}=await call('collection_health',{operation:'storage',node});
  if(epoch!==profileSerial||node!==data?.node)return;
  if(!r.rows.length){note.textContent='No observation data stored.';return}
  note.textContent=storageSize(r.total)+' · '+new Date(r.at*1000).toLocaleString()+
   (r.limited?' · Scan time limit reached. Some subcategories are unavailable.':'');
  for(const row of r.rows){
   if(!row.parts.length){
    results.append(storageLine(row.label,row.size,r.total));
    continue;
   }
   const detail=document.createElement('details');
   detail.append(storageLine(row.label,row.size,r.total,'summary'));
   const parts=document.createElement('div');
   parts.className='storageParts';
   for(const [label,size,count] of row.parts){
    const text=count==null?label:label+' · '+num(count)+(count===1?' record':' records');
    parts.append(storageLine(text,size,r.total));
   }
   detail.append(parts);
   results.append(detail);
  }
 }catch(e){if(epoch===profileSerial)note.textContent=e.message}
 finally{if(epoch===profileSerial)button.disabled=false}
}
$('storageScan').onclick=scanStorage;
$('storageBreakdown').ontoggle=()=>{
 if($('storageBreakdown').open&&!$('storageRows').childElementCount)scanStorage();
};
function renderStorage(r,unavailable='Storage unavailable'){
 const meter=$('storageMeter'),warning=$('storageWarning'),controls=$('storageControls');
 const valid=Number.isFinite(r?.bytes)&&r.bytes>=0&&r.budget>0;
 meter.hidden=controls.hidden=!valid;
 if(!valid){
  $('storageSummary').textContent=unavailable;
  warning.hidden=true;
  $('storageNotice').textContent='';
  return false;
 }
 const reusable=Math.min(r.bytes,r.reusable||0)/1048576;
 const used=r.bytes/1048576-reusable,limit=r.budget,pct=100*used/limit;
 const free=Number.isFinite(r.free)?r.free/1048576:null;
 const mib=n=>num(Math.round(n*100)/100)+' MiB';
 $('storageSummary').innerHTML=obsMetrics({
  'Used':mib(used)+' · '+num(Math.round(pct*10)/10)+'%',
  [r.mode==='disabled'?'Default limit':'Saved limit']:mib(limit),
  [used>limit?'Over limit':'Remaining']:mib(Math.abs(limit-used)),
  ...(reusable?{'Files on disk':mib(r.bytes/1048576),'Reusable in files':mib(reusable)}:{}),
  'Free on disk':free==null?'Unknown':num(Math.floor(free))+' MiB'
 });
 meter.firstElementChild.style.width=Math.min(100,pct)+'%';
 meter.setAttribute('aria-valuenow',Math.min(100,pct).toFixed(1));
 meter.setAttribute('aria-valuetext',mib(used)+' used of '+mib(limit));
 // Mirror the existing collection thresholds in live.py and market.py.
 const warnings=[];
 if(used+4>=limit||free!=null&&free<512)
  warnings.push('Live recording needs more than 4 MiB remaining and at least 512 MiB free on disk.');
 if(pct>=85||free!=null&&free<640)
  warnings.push('Market detail pauses at 85% usage or below 640 MiB free on disk. At 85%, route diagnostics also pause to reserve space for forwarding, fees and liquidity.');
 if(!warnings.length&&(pct>=80||free!=null&&free<768))
  warnings.push('Storage is approaching the threshold for pausing optional market detail.');
 warning.textContent=warnings.join(' ');
 warning.hidden=!warnings.length;
 meter.classList.toggle('warn',!!warnings.length);
 return !!warnings.length;
}
function liveRender(r,operation='status'){
 const mode=r.mode,op={disabled:'start',running:'pause',paused:'resume'}[mode];
 const action=$('liveAction'),budget=$('liveBudget'),low=renderStorage(r);
 $('liveStatus').textContent=[mode.toUpperCase(),r.since?'Activated '+liveUTC(r.since):'',r.boundary?(mode==='paused'?'Last interval began ':'Enabled since ')+liveUTC(r.boundary):'',low?'Storage warning · check free space and limit':'',...r.problems].filter(Boolean).join(' · ');
 if(liveRev!==r.rev&&r.budget){
  budget.defaultValue=r.budget;
  budget.value=r.budget;
  $('storageNotice').textContent=mode==='disabled'?'Applies when you start live observations.':
   operation==='budget'?'Limit saved.':'';
 }
 liveRev=r.rev;
 action.hidden=!op;
 action.textContent=op?op[0].toUpperCase()+op.slice(1)+' live observations':'';
 $('liveSave').hidden=mode==='disabled'||r.rev==null;
 action.onclick=()=>liveLoad(op);$('liveSave').onclick=()=>liveLoad('budget');
 const feeds=r.feeds||[];
 const failed=feeds.filter(f=>!f.status.startsWith('healthy'));
 const gaps=feeds.reduce((n,f)=>n+f.gaps,0);
 const issue=low?'Storage warning':r.problems?.length?'Feed issue':mode==='running'?
  !feeds.length?'Feeds unavailable':failed.map(f=>f.name+' '+f.status).join(', '):'';
 summary('live',[mode==='running'?'Recording':mode[0].toUpperCase()+mode.slice(1),issue||(mode==='running'?'Feeds current':''),gaps?gaps+' recorded gaps':''].filter(Boolean).join(' · '),
  issue||mode==='unavailable'?'warn':mode==='running'?'ok':'');
 const progress=r.progress||{};
 $('liveFeeds').innerHTML=(r.coverage?obsMetrics({'Forward coverage':r.coverage,'Earlier boundary':r.boundary_issue||'No legacy warning','Confirmed pending':r.pending,...(r.backend==='CLN'?Object.fromEntries(['created','updated'].map(k=>[k+' scanned / observed',(progress[k]??'—')+' / '+(progress[k+'_high']??'—')+(progress[k+'_hole']?' · unresolved from '+progress[k+'_hole']:'')])):{'History through':progress.through?liveUTC(BigInt(progress.through)*1000000000n):'Unknown'})}):'')+feeds.map(f=>'<h3>'+esc(({forwards:'Forward history',liquidity:'Channel liquidity',policy:'Policy exposure',stream:'HTLC stream'})[f.name])+' · '+esc(f.status)+'</h3>'+obsMetrics({'Activated':liveUTC(r.since),'Last check':liveUTC(f.ok),'Last change':liveUTC(f.event),'Target':f.target?f.target+' s':'Event driven','Check interval':liveAge(f.cadence),'Check age':liveAge(f.lag),'Gaps including pauses':f.gaps,[f.target===60?'Retained samples':'Retained parts']:f.count})).join('')+
 (r.gaps||[]).map(g=>'<p class="feeNote">'+esc(g.feed+' · '+g.reason+' · '+liveUTC(g.start)+' → '+(g.stop?liveUTC(g.stop):'ongoing'))+'</p>').join('')+
 (r.backend==='LND'?'<p>Settlement history and live stream are separate. Associations may be unknown. Do not sum them. History cannot prove stream continuity.</p>':'');
 const parts=r.parts||[];
 $('liveParts').innerHTML=parts.length?'<table><thead><tr><th>Source</th><th>First seen UTC</th><th>In → out</th><th>Out msat</th><th>Earned msat</th><th>Offered msat</th><th>Sampled base + ppm</th><th>Outcome</th><th></th></tr></thead><tbody>'+parts.map(f=>'<tr><td>'+esc(f.source)+'</td><td>'+liveUTC(f.first).slice(0,19)+'</td><td>'+esc((f.incoming??'?')+' → '+(f.outgoing??'?'))+'</td><td>'+esc(String(f.out_msat??'—'))+
   '</td><td>'+esc(String(f.status==='settled'?f.fee_msat??'Unknown':'—'))+'</td><td>'+esc(String(f.quote_msat??'—'))+
   '</td><td>'+esc(f.attempt?attemptPair(f.attempt.outgoing,attemptPrice):'—')+'</td><td>'+esc(f.status==='interrupted'?'Unknown after interruption':f.status)+(f.in_flight?' · already in flight':'')+'</td><td><button class="small" data-part="'+f.id+'">Inspect</button></td></tr>').join('')+'</tbody></table>':'No recorded parts.';
 const f=parts.find(x=>x.id===livePart);
 $('liveDetail').innerHTML=f?.context?'<h3>Part evidence</h3>'+liveFields({'Source':f.origin,'Receipt':liveUTC(f.receipt),'Native time':liveUTC(f.native),'Resolved':liveUTC(f.resolution),'First seen':liveUTC(f.first),'Outcome known':liveUTC(f.known),'Last change':liveUTC(f.seen),'In HTLC':f.in_id,'Out HTLC':f.out_id,'In msat':f.in_msat,'Out msat':f.out_msat,'Quote msat':f.quote_msat,'Earned msat':f.status==='settled'?f.fee_msat:'None','Reporting side':f.side,'Reason code':f.code,'Failure detail':f.detail,'Previously observed':f.last_status,'Continuity':f.continuity,'Out of order':!!f.out_of_order,'Late observation':f.late,'Spans pause':!!f.across_pause})+attemptDetails(f)+'<h3>Additional observations</h3>'+partTerms(f.context)+f.history.map(x=>'<p>'+liveUTC(x.at)+' · '+esc(x.status)+'</p>').join(''):'';
 const s=r.sample,box=$('liveChannels'),opened=new Set([...box.querySelectorAll('details[open]')].map(e=>e.dataset.key));
 box.innerHTML=(s?'<p>'+liveUTC(s.at)+' · '+liveAge(Date.now()/1000-Number(s.at)/1e9)+' ago · '+esc(s.reason)+(s.delay!=null?' · '+liveAge(s.delay)+(s.delay>1?' · exceeded 1 s target':''):'')+'</p>':'No channel samples.')+
 (r.ended||[]).map(c=>'<p>Generation no longer observed · '+esc(c.scid||'Unknown')+' · '+esc(c.generation||'Unknown')+' · '+liveUTC(c.at)+'</p>').join('')+
 (r.verified||[]).map(v=>'<p>Verified by Zeus · '+liveUTC(v.at)+' · '+esc(v.channel)+' · '+v.base+' msat · '+v.ppm+' ppm</p>').join('')+
 (r.channels||[]).map((c,i)=>{
  const key=(c.generation||i)+'-'+c.start;
  return '<details data-key="'+esc(key)+'" '+(opened.has(key)?'open':'')+'><summary>'+esc(c.scid||'Uncertain mapping')+' · '+esc(c.state)+'<span>'+esc(liveVal(c.owned))+' msat owned · '+(c.stop?'Earlier':'Latest')+'</span></summary>'+liveFields({'Funding generation':c.generation,'Peer':c.peer,'Channel ID':c.channel_id,'Aliases':c.aliases,'Private':c.private,'First observed':liveUTC(c.start),'Superseded or absent':c.stop?liveUTC(c.stop):'—','Last prior sample':liveUTC(c.previous),'Previous values':c.changes,'Method':c.method,'Capacity':c.capacity,'Local':c.owned,'Remote':c.remote,'Outbound':c.outbound,'Inbound':c.inbound,'Connected / active':c.connected,'Reserves local / remote':c.reserves,'Slots':c.slots,'In-flight limits':c.limits,'Pending count':c.locks?.length,'Pending HTLCs':c.locks,'Local enforcement':c.enforced,'Local advertisement':c.local,'Remote advertisement':c.remote_policy,'Gossip outgoing':c.gossip_out,'Gossip incoming':c.gossip_in})+'</details>'
 }).join('');
}
async function liveLoad(operation='status'){
 if(liveBusy||!data||tab!=='records'||recordKind!=='inventory')return;
 const node=data.node;
 if(liveNode!==node){liveNode=node;livePart=liveRev=undefined;for(const id of ['liveDetail','liveFeeds','liveParts','liveChannels'])$(id).replaceChildren()}
 const args={operation,node};
 if(operation==='status')args.detail=livePart;
 else{
  if(operation==='resume'&&$('liveBudget').value!==$('liveBudget').defaultValue){
   $('liveStatus').textContent='Save or discard the edited storage limit before resuming.';
   $('liveBudget').focus();return;
  }
  if(operation!=='pause'&&!$('liveBudget').reportValidity())return;
  args.revision=liveRev;args.budget=operation==='pause'?1024:$('liveBudget').valueAsNumber;
 }
 const epoch=profileSerial;liveBusy=true;
 $('liveSave').disabled=true;
 if(operation==='budget'){$('storageNotice').textContent='Saving…';$('liveBudget').disabled=true}
 try{
  const {live}=await call('live_observations',args);
  if(epoch===profileSerial&&data?.node===node)liveRender(live,operation);
 }catch(e){if(epoch===profileSerial){
  summary('live','Unavailable','warn');$('liveStatus').textContent=e.message;
  renderStorage(null,e.message);$('liveAction').hidden=$('liveSave').hidden=true;
 }}
 finally{if(epoch===profileSerial){liveBusy=false;$('liveSave').disabled=$('liveBudget').disabled=false}}
}
$('liveParts').onclick=e=>{if(e.target.dataset.part){livePart=Number(e.target.dataset.part);liveLoad()}};
$('liveRefresh').onclick=()=>liveLoad();
$('liveBudget').oninput=()=>{if(!$('liveSave').hidden)$('storageNotice').textContent=$('liveBudget').value===$('liveBudget').defaultValue?'':'Unsaved limit.'};
setInterval(()=>{if(!document.hidden&&token&&!$('liveSection').contains(document.activeElement))liveLoad()},15000);

let historyBusy=false,reviewToken,resumeToken,historyTimer,historyNode;
const historyInputs=()=>[...$('histRecovery').querySelectorAll('input')];
function historyReset(now=Date.now()){
 const end=Math.floor(now/1000)-2;
 $('histUntil').valueAsNumber=end*1000;
 $('histFrom').valueAsNumber=(end-180*86400)*1000;
}
function historyClear(){
 if(!resumeToken)summary('recovery','Preview required');
 reviewToken=null;$('histImport').hidden=true;$('histResults').replaceChildren();$('histState').textContent='Preview the selected window before importing.';
}
function historyFields(s){
 let html='';
 if(s.pings)html+=obsMetrics({'Selected pings':s.pings.selected,'New indexed pings':s.pings.additional});
 if(s.legacyHourUncertain)html+='<p>Older hourly summaries have unknown overlap. Do not add them to indexed pings.</p>';
 for(const [size,fields] of Object.entries(s.fields||{})){
  if(!Object.keys(fields).length)continue;
  html+='<details><summary>'+esc(size==='all'?'Source fields':size+' sat')+'</summary><div style="overflow:auto"><table><thead><tr><th>Field</th><th>Available</th><th>Preserved</th><th>Excluded</th><th>Missing</th></tr></thead><tbody>';
  for(const [key,c] of Object.entries(fields))html+='<tr><th>'+esc(key)+'</th>'+[c.available,c.preserved,c.excluded,c.missing].map(n=>'<td>'+esc(String(n))+'</td>').join('')+'</tr>';
  html+='</tbody></table></div></details>';
 }
 return html;
}
function historySummary(r){
 const mib=x=>(x/1048576).toFixed(2)+' MiB';
 const metrics={'From UTC':obsDate(r.start),'Until UTC':obsDate(r.end),'Native parts':r.native,'New forwarding identities':r.newparts,'Supported by prior records':r.supported,'Ambiguous prior overlap':r.ambiguous,'Linked live parts':r.liveMatches,'New facts':r.facts,'New evidence links':r.links,'New detail':r.detail,'Projected increase (estimate)':mib(r.projected),'Shared storage':mib(r.used)+' / '+r.budget+' MiB','Free disk':mib(r.free),'Available after reserves':mib(r.room),'Preview duration':r.seconds+' s','Snapshot':r.snapshot.status,'Snapshot cutoff UTC':obsDate(r.snapshot.end),'Settled attempts':r.attempts.settled||0,'Failed attempts':r.attempts.failed||0,'Unresolved attempts':r.attempts.unresolved||0,'Disputed attempts':r.attempts.disputed||0,'Known attempt costs (msat)':r.paid,'Unknown settled costs':r.unknown};
 if(r.high.created!=null)Object.assign(metrics,{'CLN created / updated':r.high.created+' / '+r.high.updated,'Index changes during scan':r.after.created+' / '+r.after.updated});
 $('histResults').innerHTML=obsMetrics(metrics)+'<p>Retained records only. Read limits, pruning and missing timestamps can leave gaps. Subtotals overlap across sources. Do not sum them. Settlement history cannot establish past failure coverage. Payment and invoice evidence stays separate. Recovered outcomes do not show what was known at event time.</p>'+
 Object.entries(r.sources).map(([name,s])=>'<details><summary>'+esc(name.replaceAll('_',' '))+' · '+s.examined.toLocaleString()+' · '+esc(s.status)+'</summary><p>'+esc(s.note)+'</p>'+obsMetrics({'Read watermark or rows':s.watermark??'—','Precision':s.precision,'First':liveUTC(s.first),'Last':liveUTC(s.last),...s.counts,...s.states,...Object.fromEntries(Object.entries(s.missing||{}).map(([k,v])=>['Unknown '+k,v])),...(s.volume!=null?{'Known settled msat':s.volume,'Known fees (msat)':s.fee}:{})})+historyFields(s)+'<button class="small" data-history="'+esc(name)+'">Inspect groups</button><div class="histRows"></div></details>').join('');
}
async function historyRequest(operation='status'){
 if(historyBusy||!data?.node)return;
 const epoch=profileSerial;historyBusy=true;clearTimeout(historyTimer);
 const node=data.node;
 try{
  const args={operation,node};
  if(operation==='preview'){
   historyClear();args.start=$('histFrom').valueAsNumber/1000;args.end=$('histUntil').valueAsNumber/1000;
   args.groups=historyInputs().filter(x=>x.checked).map(x=>x.value);
  }
  if(operation==='import'||operation==='resume'){
   args.token=operation==='resume'?resumeToken:reviewToken;
   if(!args.token||!confirm('Store the reviewed evidence locally? This does not change financial totals.'))return;
  }
  const {recovery:x}=await call('history_recovery',args);
  if(epoch!==profileSerial||data?.node!==node)return;
  const pending=x.resume?'Resume pending':x.repreview?'New preview required':x.review?.eligible?'Ready for review':'';
  const state=x.busy?x.status+(x.total?' · '+x.done+' / '+x.total:''):pending||x.status.split(' · ')[0];
  summary('recovery',state[0].toUpperCase()+state.slice(1),pending||x.busy||!/^(idle|complete|review)/.test(state)?'warn':'');
  if(!historyNode&&!x.review)historyReset(x.serverTime*1000);historyNode=node;
  $('histState').textContent=x.status+(x.total?' · '+x.done+' / '+x.total:'');
  $('histPreview').disabled=$('histReset').disabled=x.busy;
  historyInputs().forEach(e=>e.disabled=x.busy);
  $('histStop').hidden=!x.busy;
  if(x.repreview)$('histState').textContent+=' · Earlier checkpoint retained. Preview '+obsDate(x.repreview.start)+' to '+obsDate(x.repreview.end)+' ('+x.repreview.groups.join(', ')+') again before continuing. Committed evidence is preserved.';
  $('histResume').hidden=!x.resume;resumeToken=x.resume;
  $('histImport').hidden=!x.review?.eligible;
  if(x.review){
   const r=x.review;
   $('histFrom').valueAsNumber=r.start*1000;$('histUntil').valueAsNumber=r.end*1000;
   historyInputs().filter(e=>e.type==='checkbox').forEach(e=>e.checked=r.groups.includes(e.value));
   reviewToken=r.token;historySummary(r);
   if(!r.eligible)$('histState').textContent+=r.links?' · Insufficient storage headroom':' · No new evidence';
  }else $('histResults').replaceChildren();
  if(x.busy)historyTimer=setTimeout(()=>historyRequest(),1200);
 }catch(e){if(epoch===profileSerial){summary('recovery','Unavailable','warn');$('histState').textContent=e.message;$('histPreview').disabled=false;$('histImport').hidden=true}}
 finally{if(epoch===profileSerial)historyBusy=false}
}
$('histResults').onclick=async e=>{
 const b=e.target,name=b.dataset.history;if(!name)return;
 const offset=Number(b.dataset.offset||0),epoch=profileSerial;
 try{
  const {recovery:r}=await call('history_recovery',{node:data.node,operation:'detail',source:name,offset,token:reviewToken});
  if(epoch!==profileSerial||!b.isConnected)return;
  b.nextElementSibling.innerHTML=r.total?'<table><thead><tr>'+['UTC day','Pair','Status','Reason','Basis','Rows','Known settled msat','Known fees msat','Missing terms'].map(x=>'<th>'+x+'</th>').join('')+'</tr></thead><tbody>'+r.rows.map(row=>'<tr>'+row.map(x=>'<td>'+esc(String(x))+'</td>').join('')+'</tr>').join('')+'</tbody></table>':'No eligible groups';
  b.dataset.offset=offset+50<r.total?offset+50:0;
  b.textContent=(Number(b.dataset.offset)?'Next':'First')+' · '+Math.min(offset+50,r.total)+' / '+r.total;
 }catch(err){if(epoch===profileSerial&&b.isConnected)$('histState').textContent=err.message}
};
historyReset();historyInputs().forEach(e=>e.oninput=historyClear);
$('histReset').onclick=()=>{historyReset();historyClear()};
for(const op of ['Preview','Import','Stop','Resume'])$('hist'+op).onclick=()=>historyRequest(op.toLowerCase());

// Operator-only evidence. No command, settings or replay-execution endpoint.
async function decisionBriefStatus(){
 const node=data?.node,epoch=profileSerial;
 if(!node||document.documentElement.classList.contains('advanced')||$('decisionBrief').dataset.node===node)return;
 $('decisionBrief').dataset.node=node;
 $('decisionBrief').textContent='Decisions · checking';
 try{
  const {decisions:d}=await call('decision_history',{node,operation:'status'});
  if(epoch===profileSerial&&data?.node===node)$('decisionBrief').textContent='Decisions · '+(d.running?'Recording':d.enabled?'Paused':'Off');
 }catch{if(epoch===profileSerial&&data?.node===node)$('decisionBrief').textContent='Decisions · unavailable'}
}
function decisionDetail(title,body){
 const box=document.createElement('details'),head=document.createElement('summary');
 head.textContent=title;box.append(head);
 box.ontoggle=()=>{
  if(!box.open||box.children.length>1)return;
  const list=document.createElement('dl');
  for(const [k,v] of Object.entries(body)){
   if(v&&typeof v==='object'){
    list.append(decisionDetail(k+' · '+Object.keys(v).length,v));
   }else{
    const dt=document.createElement('dt'),dd=document.createElement('dd');
    dt.textContent=k;dd.textContent=v??'Unknown';list.append(dt,dd);
   }
  }
  box.append(list);
 };
 return box;
}
async function decisionLoad(before=0,operation='page'){
 if(!data?.node)return;
 const node=data.node,seq=++decisionSerial;
 if(operation==='page'){
  $('olderDecisions').hidden=true;
  $('decisionRows').replaceChildren();$('decisionSources').replaceChildren();
  $('decisionCoverage').replaceChildren();
 }
 const amount=Number($('decisionAmount').value)*1000;
 const args={operation,node};
 if(operation==='page'){
  if(!Number.isSafeInteger(amount)||amount<=0||amount%1000){$('decisionStatus').textContent='Enter a positive amount in whole sat.';return}
  Object.assign(args,{before,amount,filter:$('decisionFilter').value});
 }else{
  args.revision=decisionRevision;
  if(operation==='enable')args.confirm=true;
 }
 $('decisionConsent').disabled=true;
 $('decisionStatus').textContent='Checking decision evidence…';
 try{
  const {decisions:d}=await call('decision_history',args);
  if(seq!==decisionSerial||node!==data?.node)return;
  if(operation!=='page')return decisionLoad();
  const archive=$('deleteForecastArchive');
  archive.hidden=d.archiveRevision==null;
  archive.onclick=async()=>{
   if(node!==data?.node||seq!==decisionSerial||!confirm('Delete saved forecasts for this profile? Collected observations and financial history will remain.'))return;
   archive.disabled=true;
   try{
    await call('decision_history',{node,operation:'delete_archive',revision:d.revision,archiveRevision:d.archiveRevision,confirm:true});
    if(node===data?.node)await decisionLoad();
   }catch(e){if(node===data?.node)$('decisionStatus').textContent=e.message}
   finally{archive.disabled=false}
  };
  decisionBefore=before;decisionNode=node;decisionRevision=d.revision;decisionEnabled=d.enabled;
  const state=d.running?'Recording':d.enabled?'Paused with live observations':'Off';
  $('decisionBrief').textContent='Decisions · '+state;
  $('decisionConsent').textContent=d.enabled?'Stop collection':'Review collection';
  $('decisionConsent').disabled=!d.live&&!d.enabled;
  $('decisionStatus').textContent=state+' · '+(d.issue||(!d.live?'Start live observations first.':'Historical decisions are never inferred.'));
  const stale=d.feeds.filter(f=>f.issue||f.backlog||Date.now()-Number(f.checked)/1e6>({payments:15000,invoices:15000,journal:600000}[f.name]||120000));
  feedSummary('decision',d,stale.map(f=>f.name+' '+(f.issue||(f.backlog?'catching up':'stale'))),d.lost?d.lost+' lifetime gaps / losses':'');
  $('decisionCoverage').innerHTML=obsMetrics({'Continuity':d.lost?d.lost+' lifetime gaps / losses':state,
   'Reconciliation':d.limited?'Over local read limit':!d.running?'Paused or off':!d.feeds.length?'No evidence':stale.length?stale.length+' feeds need review':'Feeds current',
   'Decision completeness':d.events.length?d.events.filter(e=>e.replay.status==='exact').length+' exact on page':'No events',
   'Known paid fees · msat':d.costs?.totals?.gross??'Unknown','Pending / unresolved':d.costs?.totals?.provisional??'Unknown'});
  const rows=$('decisionRows');rows.replaceChildren();
  for(const e of d.events){
   const el=document.createElement('article');
   const {kind,reason,at,replay}=e;
   const stamp=obsDate(Number(at)/1e9);
   const detail=decisionDetail('Inspect inputs & evidence',e);
   const line=document.createElement('p');
   const price=e.after?.msat!=null?' · '+(e.before?.msat??'?')+' → '+e.after.msat+' msat':'';
   const review=kind==='fee review'?' · '+e.strategy+' · '+num(e.evaluated)+' evaluated · '+num(e.due)+' due · '+num(e.unchanged)+' unchanged':'';
   const routes=kind==='route summary'?' · '+num(e.candidates)+' candidates · '+num(e.quoted)+' quoted':'';
   line.textContent=reason+review+routes+price+(e.limits?.length?' · '+e.limits.join(', '):'')+(e.cost?' · '+e.cost.cost+' msat paid':'')+(replay.missing?' · Missing '+replay.missing:'');
   el.innerHTML='<header><b>'+esc(kind)+'</b><span>'+esc(replay.status)+'</span></header><small>'+esc(stamp+' UTC · '+e.actor+' · '+e.mode)+'</small>';
   el.append(line,detail);rows.append(el);
  }
  if(!d.events.length)rows.textContent='No recorded decisions in this selection.';
  decisionNext=d.events.at(-1)?.id||0;
  $('olderDecisions').hidden=d.events.length<12;
  const sources=$('decisionSources');sources.replaceChildren();
  if(d.gaps?.length)sources.append(decisionDetail('Decision gaps & fresh sample times',d.gaps));
  for(const f of d.feeds){
   sources.append(decisionDetail(f.name+' · '+(f.issue||(f.backlog?'catching up':'checked'))+' · '+obsDate(Number(f.checked)/1e9)+' UTC · '+(f.cadence==null?'first check':(Number(f.cadence)/1e9).toFixed(1)+' s'),f));
  }
  if(d.costs)sources.append(decisionDetail('Reconciliation · '+(d.limited?'report limit reached':d.costs.incomplete?'partial totals':'known costs')+' · transfers exclude principal',d.costs));
  if(d.activity)sources.append(decisionDetail('Recent own activity · test status unknown',d.activity));
  for(const q of d.quotes)sources.append(decisionDetail('Forward · '+(q.actual??'?')+' msat · '+(q.difference==null?q.reason:'difference '+q.difference+' msat')+' · payer knowledge unknown',q));
 }catch(e){if(seq===decisionSerial){summary('decision','Unavailable','warn');$('decisionStatus').textContent=e.message;$('decisionRows').replaceChildren();$('decisionSources').replaceChildren();$('decisionCoverage').replaceChildren()}}
}
$('decisionRefresh').onclick=$('decisionApply').onclick=$('decisionFilter').onchange=()=>decisionLoad();
$('olderDecisions').onclick=()=>decisionLoad(decisionNext);
$('decisionConsent').onclick=()=>{
 if(!decisionEnabled&&!confirm('Record sensitive decision inputs, routes, job outcomes and own activity including external payments in this profile’s local observation database? Reads continue with the browser closed. Retention target 180 days within the shared storage budget.'))return;
 decisionLoad(0,decisionEnabled?'disable':'enable');
};
let marketDirty=false,marketSerial=0,marketProfile,marketRevision,marketEnabled,marketOffset=0,marketAnchor=0;
function observationAmounts(){
 for(const el of document.querySelectorAll('#obsPanel [data-msat]')){
  const n=el.dataset.msat;
  el.textContent=Number.isSafeInteger(Number(n))?amount(Number(n)):BigInt(n).toLocaleString()+' msat';
 }
}
function clearReplay(message){
 summary('replay',message,message.startsWith('Checking')?'':'warn');
 for(const id of ['marketMetrics','marketEvidence','waitingFacts','waitingResult'])$(id).replaceChildren();
 $('marketBack').disabled=$('marketNext').disabled=true;
 $('marketCutoff').textContent=$('replayCutoff').textContent=message;
}
$('marketAt').oninput=()=>{
 marketDirty=true;marketSerial++;marketOffset=marketAnchor=0;
 clearReplay('Select Inspect to apply the UTC cutoff.');
};
async function marketLoad(operation='page',offset=0){
 if(!data?.node)return;
 const seq=++marketSerial,node=data.node;
 const restore=rememberDetails($('waitingFacts'));marketDirty=false;
 const status=$('marketStatus'),button=$('marketConsent');
 const evidence=$('marketEvidence'),facts=$('waitingFacts');
 if(marketProfile!==node){marketProfile=node;status.textContent='Checking this profile…'}
 clearReplay('Checking retained evidence…');
 const stamp=$('marketAt').value;
 const at=stamp?Date.parse(stamp+'Z'):offset?marketAnchor:0;
 if(operation==='page'&&(!$('marketAt').validity.valid||!Number.isSafeInteger(at)||at<0)){clearReplay('Check the UTC time.');return}
 const args=operation==='page'?{operation,node,at,offset}:{operation,node,revision:marketRevision};
 if(operation==='enable')args.confirm=true;
 button.disabled=true;
 try{
  const {market:m}=await call('market_history',args);
  if(seq!==marketSerial||node!==data?.node)return;
  if(operation!=='page')return marketLoad();
  marketRevision=m.revision;marketEnabled=m.enabled;marketOffset=offset;
  marketAnchor=Math.floor(Number(m.at)/1e6)||0;
  button.textContent=m.enabled?'Stop market collection':'Review market collection';
  button.disabled=!m.live&&!m.enabled;
  const state=m.running?'Recording':m.enabled?'Paused':'Off';
  status.textContent=state+' · '+(marketChecksCurrent(m)?'Latest feed checks passed · Last warning · '+m.issue:m.issue||(!m.live?'Live observations must be running.':'Feed status shows the latest check. History uses local observation time.'));
  const bytes=n=>n==null?'Pending':(Number(n)/1048576).toFixed(2)+' MiB';
  $('marketMetrics').innerHTML=obsMetrics({'Directions':m.directions??'Unknown','Graph evidence':m.quality||'Unknown','Feed gaps':m.feeds.reduce((n,f)=>n+f.gaps,0),'Encoded writes':bytes(m.bytes),'180-day estimate':'No settled growth baseline'});
  const issues=m.feeds.filter(f=>!['current','empty','updates'].includes(f.status));
  const gaps=m.feeds.reduce((n,f)=>n+f.gaps,0);
  feedSummary('market',m,issues.map(f=>f.name+' '+f.status),gaps?gaps+' earlier gaps':'');
  const r=m.refill;
  $('marketCutoff').textContent='Market evidence through '+liveUTC(m.at);
  $('replayCutoff').textContent=r.cutoff?'Replay through '+liveUTC(r.cutoff):
   m.at?'Evidence requested through '+liveUTC(m.at)+' · Replay cutoff unavailable':'Replay cutoff unavailable';

  $('waitingResult').textContent=r.stop+(r.estimate?.side?' · '+r.estimate.side:'');
  const cutoff=r.cutoff?new Date(Number(r.cutoff)/1e6).toISOString().slice(0,19).replace('T',' ')+' UTC':'Cutoff unknown';
  const warning=issues[0]?issues[0].name+' '+issues[0].status:m.issue||(!m.running?state:'');
  summary('replay',[r.stop||'Unavailable',cutoff,warning].filter(Boolean).join(' · '),warning||!r.cutoff||!r.estimate?'warn':'ok');
  facts.replaceChildren();
  if(r.facts){
   const values={'Forward amount':r.estimate?.size,'Fee exposed':r.estimate?.fee,'Recorded refill fee':r.facts.cost};
   facts.innerHTML=obsMetrics(Object.fromEntries(Object.keys(values).map(k=>[k,'Unknown'])));
   const cells=facts.querySelectorAll('dd');
   Object.values(values).forEach((value,i)=>{if(value!=null)cells[i].dataset.msat=value});
   observationAmounts();
  }
  if(r.facts)facts.append(decisionDetail('Recorded refill & pre-state',{facts:r.facts,prior:r.prior,ageNs:r.ageNs}),decisionDetail('Replay estimate & stopping point',{estimate:r.estimate,steps:r.steps,assumptions:r.assumptions,cutoff:r.cutoff}));
  restore();
  evidence.replaceChildren();
  for(const f of m.feeds)evidence.append(decisionDetail(f.name+' · '+f.status+' · lag '+f.lagSeconds+' s · '+(f.cadence==null?'first check':(Number(f.cadence)/1e9).toFixed(1)+' s cadence'),f));
  for(const [title,values] of [['Advertised directions',m.edges],['Peer visibility',m.peers],['Events & five-minute ping buckets',m.reliability],['Learned estimates',m.learned],['Quote and attempt links',m.routes],['Source gaps',m.gaps],['Transaction history',m.transactionChanges],['Cost corrections',m.corrections]]){
   if(values)evidence.append(decisionDetail(title,values));
  }
  $('marketBack').disabled=!offset;$('marketNext').disabled=!(offset+12<m.directions);
 }catch(e){if(seq===marketSerial){status.textContent=e.message;clearReplay(e.message);summary('market','Unavailable','warn')}}
}
$('marketRefresh').onclick=$('marketInspect').onclick=()=>marketLoad();
$('marketNow').onclick=()=>{$('marketAt').value='';marketLoad()};
$('marketNext').onclick=()=>marketLoad('page',marketOffset+12);
$('marketBack').onclick=()=>marketLoad('page',Math.max(0,marketOffset-12));
$('marketConsent').onclick=()=>{
 if(!marketEnabled&&!confirm('Store sensitive local market history, channel directions, peer reliability, learned routing evidence and transaction links for this profile? Collection continues with the browser closed. Target 180 days within the shared storage budget.'))return;
 marketLoad(marketEnabled?'disable':'enable');
};

// Private, profile-scoped availability. No financial or collection action.
let avNode,avRequest,avSerial=0,flowPage=0,avDirty=false;
function clearInspection(message,tone='warn'){
 inspection=null;noteReady();
 for(const name of ['flow','av','order','proof'])summary(name,message,tone);
 for(const id of ['flowPanel','avResult','orderResult','proofResult','orderSelection','avPage'])$(id).replaceChildren();
 $('avPages').hidden=$('avExport').disabled=$('avSave').disabled=true;
 $('avStatus').textContent=message;
 if(tone==='warn'){
  for(const id of ['flowPanel','orderResult','proofResult'])avText($(id),'small',message);
 }
}
function inspectionSummary(r){
 const s=r.selection,c=r.comparison,strict=Number(r.elapsed.unknown)>0;
 const name=r.options[s.channel]||'Unknown channel',amount=flowSat(s.amount)+' sat';
 const selection=name+' · '+amount+' · '+(s.side==='out'?'outgoing':'incoming');
 const missing=strict||r.counts.gaps||r.unresolvedOutcomes||r.unaligned||r.expenses.net==null||r.sources.some(f=>Number(f.unknownNs)>0);
 const coverage=Number(r.coverage.numerator)*100/Number(r.coverage.denominator);
 summary('av',selection+' · '+(coverage>0&&coverage<0.01?'<0.01':coverage.toFixed(2))+'% strict'+(strict?' · partial':''),strict?'warn':'ok');
 const starts=c?.selected;
 const reason=s.side==='in'?'Requires outgoing flow':'Comparison unavailable';
 summary('order',starts?starts.n+' eligible starts · '+starts.counts.unresolved+' unresolved'+(c.mainUnknown?' · '+c.mainUnknown:''):reason,
  !starts||!starts.n||starts.counts.unresolved||c.mainUnknown?'warn':'ok');
 $('orderSelection').textContent=selection;
 if(!c)avText($('orderResult'),'p',reason+'. Choose an outgoing channel in Availability by amount.');
 summary('proof',selection+' · '+(missing?'Incomplete evidence':'Covered'),missing?'warn':'ok');
}

const avISO=ms=>new Date(ms).toISOString().slice(0,19);
const avNS=id=>String(BigInt(Date.parse($(id).value+'Z'))*1000000n);
const avDuration=v=>(Number(v)/1e9).toLocaleString(undefined,{maximumFractionDigits:3})+' s';
const avRatio=(r,scale=1)=>r&&Number(r.denominator)?(Number(r.numerator)*scale/Number(r.denominator)).toLocaleString(undefined,{maximumFractionDigits:4}):'Insufficient data';
function avText(parent,tag,text){
 const el=document.createElement(tag);el.textContent=text;parent.append(el);return el;
}
function waitingView(root,r){
 const c=r.comparison;if(!c)return;
 const box=document.createElement('section');box.id='econWaiting';root.append(box);
 const msat=n=>n==null?'unknown':BigInt(n).toLocaleString()+' msat';
 const pct=q=>q?avRatio(q,100)+'%':'Insufficient data';
 const bounds=p=>p.n?p.lower.numerator+'/'+p.n+' to '+p.upper.numerator+'/'+p.n+' · '+pct(p.lower)+' – '+pct(p.upper):'Insufficient data';
 avText(box,'h3','Did sending room return before the next attempt?');
 avText(box,'small','One hour from first short sample · unchanged fees · '+msat(r.selection.amount)+' threshold · '+(c.low===c.high?'attempts at '+msat(c.low):'attempts from '+msat(c.low)+' through '+msat(c.high)));
 const room=document.createElement('div');room.className='avBar';
 for(const [name,style] of [['sufficient','feasible'],['short','blocked'],['unknown','unknown']]){
  const el=document.createElement('span');el.className=style;el.style.width=(100*Number(c.room[name])/Number(r.coverage.denominator))+'%';room.append(el);
 }
 box.append(room);
 const stats=document.createElement('div');
 stats.innerHTML=obsMetrics({'Sufficient room':avDuration(c.room.sufficient),'Short':avDuration(c.room.short),'Unknown':avDuration(c.room.unknown),'Sufficient / observed':pct(c.observedFraction),'Strict coverage':pct(r.coverage)});
 box.append(stats);
 avText(box,'small',avDuration(c.room.sufficient)+' sufficient / '+avDuration(BigInt(c.room.short)+BigInt(c.room.sufficient))+' observed. Room alone cannot prove service.'+(c.mainUnknown?' Main gap · '+c.mainUnknown+'.':''));
 for(const [name,p] of [['All starts',c.full],['Filtered starts',c.selected]]){
  if(name==='Filtered starts'&&r.selection.filter==='all')continue;
  const n=p.counts;
  avText(box,'h4',name+' · restored first · '+bounds(p));
  const grid=document.createElement('div');grid.className='econCounts';
  for(const [label,k] of [['Restored','restored'],['Attempt','attempt'],['Intervention','intervention'],['Neither','neither'],['Unresolved','unresolved']]){
   const cell=document.createElement('div');avText(cell,'strong',n[k]);avText(cell,'small',label);grid.append(cell);
  }
  box.append(grid);
  avText(box,'small',p.n+' eligible starts · '+p.leftCensored+' already short or missing baseline. Bounds describe observed behavior.');
 }
 const e=r.episodes[0];
 if(e){
  const card=document.createElement('div');card.className='econCase';box.append(card);
  avText(card,'b','Episode '+e.number+' · '+e.first+' · '+e.reason);
  avText(card,'p',msat(e.deficit)+' short at '+liveUTC(e.firstShort)+(e.restored?' · room returned after '+liveUTC(e.lastShort)+' and by '+liveUTC(e.restored):' · '+e.stop));
  if(e.maximumWaitNs!=null)avText(card,'p','Shortage duration · '+avDuration(e.minimumWaitNs)+' to '+avDuration(e.maximumWaitNs));
  avText(card,'p',e.simultaneousAttempts?e.simultaneousAttempts+' simultaneous receipts · see individual size checks':e.nextAttempt?(e.nextAttempt.amount==null?'Receipt with unknown amount':'Next relevant receipt · '+msat(e.nextAttempt.amount))+' at '+liveUTC(e.nextAttempt.at)+' · prior room '+msat(e.nextAttempt.roomBefore):'No confirmed relevant receipt in follow-up.');
  if(e.signals)avText(card,'p',e.signals.join(' · ')+' · '+e.reverseParts+' reverse settlements · '+msat(e.reverseKnownMsat)+' known inflow. Cause unproven.');
 }
 avText(box,'p',c.inBand+' in band · '+c.receipts+' receipts across sizes · '+c.unknownAmounts+' unknown amount'+(c.unknownAmounts===1?'':'s')+' · '+c.ties+' tied parts · '+c.timingUnknown+' uncertain times · '+c.unlinkedOwn+' unlinked own records · '+c.ambiguous+' ambiguous forward links · '+c.retryAttempts+' repeat own payment groups');
 const costs=r.expenses;
 if(costs.timingUncertain){
  const u=costs.uncertainties[0];
  avText(box,'p','Known node charges · '+msat(costs.nodeGross)+' · net withheld. Settlement timing is incomplete.');
  if(u)avText(box,'small','Possible settlement · '+(u.earliest?liveUTC(u.earliest):'unknown start')+' through '+liveUTC(u.latest)+' · '+u.reason+'. See Charges and attribution for all records.');
  if(costs.possibleOverlapCount)avText(box,'p','Possible overlap · '+msat(costs.possibleOverlapMsat)+' in separate observations. Excluded from the subtotal. No exact payment link.');
 }
 const w=r.waiting;
 avText(box,'p','Fixed replay · '+w.stop+(w.estimate?.side?' · '+w.estimate.side+' after '+avDuration(w.elapsedNs)+' · '+msat(w.estimate.fee)+' exposed':'')+(w.facts?' · '+msat(w.facts.cost)+' actual cost once':'')+'. Exposure does not measure incremental profit.');
 for(const [title,key] of [['Shortage order and sample changes','episodes'],['Attempts by actual size','attempts'],['Settlements, exit quotes and parallel channels','movements'],['Linked interventions','interventions']]){
  const rows=key==='movements'?r[key].map(m=>({...m,exit:r.options[m.exit]||'Earlier generation',parallel:m.parallel.map(x=>({...x,generation:r.options[x.generation]||'Earlier generation'}))})):r[key];
  box.append(decisionDetail(title+' · '+r.counts[key],rows));
 }
 avText(box,'small','UTC ns and integer msat in details. Forward parts can include retries. Compare one threshold at a time. Never add replay exposure to earnings.');
}
function avShow(r){
 let root=$('avResult');
 const e=r.elapsed,g=r.gross,c=r.expenses,block=r.firstBlock,w=r.waiting;
 waitingView($('orderResult'),r);
 if(r.comparison)avText(root,'h3','Strict local availability · exact size');
 const timeline=document.createElement('div');timeline.className='avBar';
 for(const key of ['feasible','blocked','unknown']){
  const segment=document.createElement('span');segment.className=key;
  segment.style.width=(100*Number(e[key])/Number(r.coverage.denominator))+'%';timeline.append(segment);
 }
 root.append(timeline);
 const stats=document.createElement('div');
 stats.innerHTML=obsMetrics({'Locally feasible':avDuration(e.feasible),'Blocked':avDuration(e.blocked),'Unknown':avDuration(e.unknown),'Coverage':avRatio(r.coverage,100)+'%'});
 root.append(stats);
 const box=document.createElement('div');box.className='avStory';root.append(box);
 avText(box,'b',block?'First block · '+liveUTC(block.start):'No supported block in this interval');
 if(block){
  avText(box,'p',block.why.join(' · ')+' · '+avDuration(block.duration)+' observed'+(block.leftCensored||block.rightCensored?' (bounded)':''));
  avText(box,'p',block.nextFeasible?'Next feasible sample · '+liveUTC(block.nextFeasible):'Full feasibility unproven');
 }
 const episode=r.firstShortage,i=r.intensity;
 if(episode){
  avText(box,'b',(episode.side==='out'?'Sending':'Receiving')+' room short by '+BigInt(episode.shortfall).toLocaleString()+' msat · '+liveUTC(episode.observed));
  avText(box,'p',BigInt(episode.room).toLocaleString()+' / '+BigInt(episode.required).toLocaleString()+' msat available · evidence age '+avDuration(episode.ageNs));
  avText(box,'p',episode.restoredAt?'Room restored between last short sample '+liveUTC(episode.lastShort)+' and first sufficient sample '+liveUTC(episode.restoredAt)+' · '+BigInt(episode.restoredRoom).toLocaleString()+' msat available':'Restoration unknown · '+episode.stop+' at '+liveUTC(episode.end));
  avText(box,'p',episode.reverseParts+' channel reverse settlement'+(episode.reverseParts===1?'':'s')+' ('+episode.pairParts+' within selection) · '+BigInt(episode.knownMsat).toLocaleString()+' known msat · '+episode.missingAmounts+' missing amounts · '+episode.unresolvedTiming+' unresolved times · '+episode.linkedRefills+' linked refills ('+episode.pairRefills+' within selection)');
  avText(box,'p','Window total · '+r.reverseParts+' channel reverse settlements. Episode evidence · '+episode.activity.join(', ')+'. Sequence alone cannot establish cause.');
 }else avText(box,'p','No supported room shortage. Check interval evidence for missing samples or prices.');
 root=$('proofResult');
 const rates=document.createElement('div');
 rates.innerHTML=obsMetrics({'Parts / eligible h':avRatio(r.rate),'Realized ppm':avRatio(r.ppm),'Known earned · msat':g.fees,'Linked paid · msat':c.linkedCost??'Unknown','Observed net · sat/day':avRatio(c.net)});
 root.append(rates);
 avText(root,'p','Eligible time · '+avDuration(i.grossEligibleNs)+' → '+avDuration(i.eligibleNs)+' · counted parts '+i.grossCount+' → '+i.count+' · selected feasible '+avDuration(i.selectedNs)+' · missing forward time '+avDuration(i.missingNs)+(i.reason?' · '+i.reason:''));
 if(c.timingUncertain&&!r.comparison)avText(root,'p','Settlement timing is incomplete. Net withheld. See Charges and attribution.');
 if(r.sources.some(f=>f.compressedCutoff))avText(root,'p','Compressed poll history crosses the cutoff. Only guaranteed coverage is counted. Exact intermediate check times are unavailable.');
 if(r.unresolvedOutcomes)avText(root,'p','Net withheld · '+r.unresolvedOutcomes+' pending or unknown forward outcomes. Earnings are a known subtotal.');
 if(!r.comparison)avText(box,'p','Waiting comparison · '+w.stop+(w.estimate?.side?' · '+w.estimate.side+' after '+avDuration(w.elapsedNs)+' · '+w.estimate.size+' msat · '+w.estimate.fee+' msat exposed':'')+(w.facts?' · actual cost '+w.facts.cost+' msat · through '+liveUTC(w.cutoff):''));
 avText(root,'p',r.aligned+' aligned after filtering · '+r.unaligned+' unaligned gross · '+(r.outcomes.failed||0)+' failed · '+(r.outcomes.local_failed||0)+' local failures · '+r.unresolvedScope+' unresolved in node evidence');
 avText(root,'p','Gross → filtered · '+g.parts+' → '+(g.selected||0)+' settled · '+g.msat+' → '+(g.selectedMsat||0)+' msat sent · '+g.fees+' → '+(g.selectedFees||0)+' msat earned · '+(c.linkedCost??'unknown')+' → '+(c.filteredCost??'unknown')+' msat paid');
 avText(root,'small',c.status+' · Exact outgoing size. Rates use filtered parts. Expenses cover linked refills across sizes for this direction. Gross includes tests. Exposure is never added to earnings.');
 for(const [title,values] of [
  ['Availability intervals',Object.fromEntries(r.intervals.map(v=>[liveUTC(v.start)+' · '+v.state+' · '+avDuration(BigInt(v.end)-BigInt(v.start)),v]))],['Room shortages',r.shortages],['Rate evidence',i],['Part evidence',Object.fromEntries(r.events.map((v,i)=>[(i+1)+' · '+liveUTC(v.at)+' · '+v.outcome+(v.aligned?' · aligned':''),v]))],['Source continuity',Object.fromEntries(r.sources.map(f=>[f.source+' · '+f.status+' · '+avDuration(f.coveredNs)+' / '+avDuration(f.elapsedNs),f]))],['Coverage gaps',r.gaps],['Settlement reconciliation',r.reconciliation],['Missing evidence · first reason and independent counts',{first:r.firstMissing,independent:r.independentMissing,reasonNs:r.reasonNs}],['Recovery and waiting evidence',{first:block,comparison:w,reverseParts:r.reverseParts}],['Charges and attribution',c],['Backfill and market provenance',{backfill:r.backfill,market:r.market,lateOrStream:r.lateOrStream,knowledge:r.known,selection:r.selection}],['Storage and budget',{...r.disk,budgetMiB:r.budget}]
 ])root.append(decisionDetail(title,values));
 const help=document.createElement('details');root.append(help);
 avText(help,'summary','Definitions & limits');
 avText(help,'p','Time is UTC, start included and end excluded. Local evidence expires after 90 s at most. Missing constraints remain unknown. Fork balances are reserve-adjusted estimates. All amounts use integer msat. Timestamps in details use ns.');
 avText(help,'p','Source continuity measures checked time. Reconciliation counts retained facts independently of alignment. First missing counts each part once. Independent reasons can overlap. A native CLN sample lacks the outgoing slot limit, so local feasibility can remain unknown even with ample room.');
 avText(help,'p','Coverage = (feasible + blocked) / elapsed. Rate = selected aligned settlements during verified forward coverage / selected feasible hours with that coverage. Channel and ownership exclusions remove matching time. Job tags affect charges only. Ppm = earned × 1,000,000 / outgoing. Net = (earned − attributable costs) / 1,000 / elapsed days. Net uses gross earnings and requires complete cost evidence. Paid costs require all settled parts for this direction to match the selected size. This is observed performance under one policy. No lost revenue or incremental gain is inferred.');
}
function avHistory(r){
 const box=$('avHistory');box.replaceChildren();
 avText(box,'small','Local revision '+r.revision+' · changes affect analysis only');
 for(const n of r.history||[]){
  const el=avText(box,'p','#'+n.revision+' · '+n.type+' '+n.key.slice(0,10)+' · '+n.purpose+' · '+n.origin+' · '+n.confidence+(n.exclude?' · excluded':'')+' · '+liveUTC(n.start)+' to '+liveUTC(n.end)+' · saved '+liveUTC(n.evaluated));
  if(n.active&&r.activeRevisions?.includes(n.revision)){
   const b=avText(el,'button','Remove');b.className='small';
   b.onclick=()=>{const {revision,evaluated,...note}=n;avEdit({...note,start:String(n.start),end:String(n.end),active:false})};
  }else el.append(n.active?' · superseded':' · removed');
 }
}
let flowSort='outgoing',flowDirection=-1;
function flowSat(n,signed=false){
 if(n==null)return 'unknown';
 const v=BigInt(n),a=v<0n?-v:v;
 return (v<0n?'−':signed&&a?'+':'')+(a/1000n).toLocaleString('en-US')+'.'+String(a%1000n).padStart(3,'0');
}
function flowView(r){
 const root=$('flowPanel'),f=r.flow;
 root.replaceChildren();
 if(!f||f.limited){
  const message=f?'Narrow the UTC interval to inspect flow.':r.status||'No flow evidence';
  summary('flow',message,'warn');avText(root,'small',message);return;
 }
 const status=f.parts+(f.parts===1?' settled part':' settled parts')+' · '+f.unlinked+' unlinked · '+(f.partial?'Partial coverage':'Covered');
 summary('flow',status,f.partial||f.unlinked?'warn':'ok');
 const sat=flowSat,selected=r.selection?.channel;
 const channel=k=>r.options[k]||'unlinked';
 const percent=x=>x.share?(Number(x.offset)*100/Number(x.eligible)).toFixed(2)+'%':'—';
 avText(root,'small',$('avFilter').selectedOptions[0].text+' · '+liveUTC(r.range[0])+' → '+liveUTC(r.range[1])+' exclusive · known by '+liveUTC(r.known));
 avText(root,'p',status);
 avText(root,'p','Channel-attributed volume · '+sat(f.incoming)+' sat in · '+sat(f.outgoing)+' sat out');
 avText(root,'p','Node fees · '+sat(f.fees)+' sat · Residual · '+sat(f.residual,true)+' sat');
 avText(root,'small',(f.partial?'Partial evidence · known subtotals':'Covered interval')+' · forward checks '+avDuration(f.forwardNs)+' · with samples '+avDuration(f.coveredNs)+' of '+avDuration(BigInt(r.range[1])-BigInt(r.range[0]))+' · '+f.carry+' carry-in');
 const scroll=avText(root,'div','');scroll.className='flowScroll';scroll.tabIndex=0;
 const table=avText(scroll,'table','');table.setAttribute('aria-label','Settled flow in satoshis by funding generation');
 const columns={label:'Generation',incoming:'In · sat',outgoing:'Out · sat',net:'Net · sat',inParts:'In parts',outParts:'Out parts',share:'Offset',remaining:'Left · sat'};
 const tools=avText(root,'div','');tools.className='flowMobile';root.insertBefore(tools,scroll);
 const picker=avText(tools,'select',''),direction=avText(tools,'button','');
 picker.setAttribute('aria-label','Sort flow by');direction.className='small';
 for(const [k,v] of Object.entries(columns))picker.add(new Option(v,k));
 picker.onchange=()=>{flowSort=picker.value;sort()};
 direction.onclick=()=>{flowDirection*=-1;sort()};
 function sort(){
  picker.value=flowSort;direction.textContent=flowDirection===1?'Ascending ↑':'Descending ↓';
  table.replaceChildren();
  const head=table.createTHead().insertRow(),body=table.createTBody();
  for(const [key,name] of Object.entries(columns)){
   const th=avText(head,'th',''),current=flowSort===key;
   th.scope='col';
   if(current)th.setAttribute('aria-sort',flowDirection===1?'ascending':'descending');
   const btn=avText(th,'button',name+(current?(flowDirection===1?' ↑':' ↓'):''));
   btn.onclick=()=>{flowDirection=current?-flowDirection:key==='label'?1:-1;flowSort=key;sort();scroll.scrollTop=0;headAt(key).focus()};
  }
  function headAt(key){return table.tHead.rows[0].cells[Object.keys(columns).indexOf(key)].firstChild}
  const rows=[...f.rows].sort((a,b)=>{
   if(flowSort==='label')return flowDirection*a.label.localeCompare(b.label);
   const ratio=flowSort==='share';
   if(ratio&&(!a.share||!b.share))return Number(!!b.share)-Number(!!a.share);
   const d=ratio?BigInt(a.offset)*BigInt(b.eligible)-BigInt(b.offset)*BigInt(a.eligible):BigInt(a[flowSort])-BigInt(b[flowSort]);
   return flowDirection*(d>0n?1:d<0n?-1:0);
  });
  for(const row of rows){
   const tr=body.insertRow(),first=tr.insertCell();
   tr.setAttribute('aria-current',String(row.key===selected));
   const btn=avText(first,'button',row.label);
   btn.title='Open amount inspector for this generation';
   if(row.partial)avText(first,'small','Partial');
   btn.onclick=async()=>{
    if(!avRequest)return;
    $('avSide').value='out';econMode();$('avChannel').value=row.key;$('avOther').value='';
    avRequest={...avRequest,channel:row.key,side:'out',other:''};
    openAnalysis('av',$('avChannel'));
    await avLoad(0,true,0);
   };
   for(const k of ['incoming','outgoing','net','inParts','outParts','share','remaining']){
    const td=tr.insertCell();td.dataset.label=columns[k];
    td.textContent=k==='share'?percent(row):k.endsWith('Parts')?row[k]:sat(row[k],k==='net');
    if(k==='share'&&row.share)avText(td,'small',sat(row.offset)+' / '+sat(row.eligible));
   }
  }
 }
 sort();
 avText(root,'small','Select a generation for the amount inspector. Offset uses later inflow against eligible outflow, oldest first (FIFO). Gaps, ties, uncertainty and interventions break matches. Left includes unmatched eligible volume. — means no eligible outflow. 0.00% with eligible outflow means no measured offset at the displayed precision.');
 avText(root,'p','Operator origin unknown. An observed offset does not predict organic refill or measure profit. Parts may belong to one payment.');
 const notes=avText(root,'details','');notes.id='flowReconciliation';
 avText(notes,'summary','Reconciliation and limits');
 avText(notes,'p',f.unlinked+' unlinked parts · '+f.filtered+' filtered legs · '+f.missing+' missing amounts · '+f.unknownFees+' unknown fees · '+f.untimed+' unknown settlement times · '+f.conflicts+' conflicts · '+f.overlaps+' overlapping records');
 avText(notes,'p','Residual = channel-attributed incoming − channel-attributed outgoing − node fees. Node fees count each known settlement fee once before leg filters, including settlements whose channel generation cannot be verified. Missing amounts, unlinked legs and filters can all affect this difference. Neither the residual nor one ledger page establishes unlinked fees. Partial zero means none observed. Unknown settlement times are excluded. Principal, paid refill fees and unallocated costs stay separate in the amount evidence.');
 avText(notes,'p','Sample changes bracket events. A lock amount and time cannot identify an HTLC. Recovery marks a crossing of the selected sending threshold. It does not resolve attempt order or prove route feasibility.');
 function sample(x){return 'owned '+sat(x.owned)+' · spendable '+sat(x.spendable)+' · outgoing locks '+sat(x.outstanding)}
 function details(id,title,list,count){
  const box=avText(root,'details','');box.id=id;
  avText(box,'summary',title+' · '+count+' records');
  for(const x of list){
   const card=avText(box,'article',''),line=text=>avText(card,'small',text);
   const label=({failed:'failure after forwarding',local_failed:'local failure',offered:'unresolved offer'})[x.kind]||x.kind;
   avText(card,'b',liveUTC(x.at)+' · '+label+(x.recovered?' · sending room returned':''));
   if(x.delta){
    line('From '+liveUTC(x.start)+' · '+sample(x.before));
    line('To '+sample(x)+' · '+x.signals.join(' + '));
    line('Locks added '+sat(x.added)+' · removed '+sat(x.removed)+' · owned change '+sat(x.delta.owned,true)+' · after forwards '+sat(x.residual,true));
    if(x.constraints.length)line('Changed constraints · '+x.constraints.join(', '));
   }else if(x.kind==='sample')line(sample(x));
   else if(x.keys){
    line(x.state+' · '+(x.keys.length?x.keys.map(channel).join(' → '):'scope uncertain')+' · principal '+sat(x.principal)+' · paid fee '+sat(x.paid));
   }else{
    line(x.source+' · local receipt '+liveUTC(x.receipt)+' · resolution '+liveUTC(x.resolution));
    line(channel(x.inKey)+(x.inHidden?' (filtered)':'')+' → '+channel(x.outKey)+(x.outHidden?' (filtered)':''));
    line('Incoming '+sat(x.in)+' · '+(x.kind==='settled'?'forwarded ':'outgoing amount ')+sat(x.forwarded)+(x.kind==='settled'?' · fee '+sat(x.fee)+(x.verified?' · verified sum':' · unverified'):''));
    if(x.inReason||x.outReason)line([x.inReason&&'In · '+x.inReason,x.outReason&&'Out · '+x.outReason].filter(Boolean).join(' / '));
    if(x.matches){
     line('Offset '+sat(x.matched)+' across '+x.matchedLots+' earlier parts · '+x.elapsedRange.map(avDuration).join(' – '));
     for(const m of x.matches)line(sat(m.msat)+' against '+liveUTC(m.outAt)+' after '+avDuration(m.elapsed));
     if(x.matchedLots>x.matches.length)line('First '+x.matches.length+' matches shown');
    }
   }
  }
  if(!list.length)avText(box,'small','No records on this page.');
 }
 details('flowHistory','Timeline · '+channel(selected)+' · sat',f.timeline,f.count);
 details('flowLedger','Node part ledger · sat',f.ledger,f.records);
 const max=Math.max(f.count,f.records);
 if(max>40){
  const tools=avText(root,'div','');tools.className='recordTools';
  avText(tools,'small','Timeline and ledger · page '+(1+f.offset/40)+' of '+Math.ceil(max/40));
  for(const [name,step] of [['Previous',-40],['Next',40]]){
   const b=avText(tools,'button',name);b.className='small';b.disabled=f.offset+step<0||f.offset+step>=max;
   b.onclick=()=>avLoad(avRequest?.offset||0,true,f.offset+step);
  }
 }
}
async function avLoad(offset=0,reuse=false,flowOffset=reuse?flowPage:0){
 const restore=['flowPanel','avResult','orderResult','proofResult'].map(id=>rememberDetails($(id)));
 const scroll=$('flowPanel').querySelector('.flowScroll');
 const position=scroll&&reuse?[scroll.scrollLeft,scroll.scrollTop]:null;
 const node=data?.node;
 if(!node)return;
 const seq=++avSerial,stamp=Date.now()-1000;
 avNode=node;avDirty=false;
 clearInspection('Checking retained evidence…','');
 function invalid(id,message){
  const field=$(id),row=field.closest('.historyRow');
  if(tab==='records'&&recordKind==='inventory'&&$('liquidityRow').open){
   if(row)row.open=true;
   field.setAttribute('aria-invalid','true');focusEvidence(field);
  }
  throw Error(message);
 }
 for(const field of $('availability').querySelectorAll('[aria-invalid]'))field.removeAttribute('aria-invalid');
 try{
  const days=Number($('avPeriod').value),end=BigInt(stamp)*1000000n;
  if(!reuse&&!days){
   for(const id of ['avFrom','avTo'])if(!$(id).value||!$(id).validity.valid)invalid(id,'Enter both UTC dates.');
   if(BigInt(avNS('avFrom'))>=BigInt(avNS('avTo')))invalid('avTo','End must be after start.');
   if(Date.parse($('avTo').value+'Z')>Date.now())invalid('avTo','Choose an end in the past.');
  }
  const args=reuse?{...avRequest,offset}:{operation:'page',node,revision:0,offset,known:'0',channel:$('avChannel').value,other:$('avOther').value,side:$('avSide').value,filter:$('avFilter').value,amount:$('avAmount').value,start:days?String(end-BigInt(days)*86400000000000n):avNS('avFrom'),end:days?String(end):avNS('avTo')};
  const valid=n=>/^[1-9][0-9]{0,18}$/.test(n)&&BigInt(n)<=2100000000000000000n;
  if(!valid(args.amount))invalid('avAmount','Enter a positive whole msat amount within range.');
  if(args.channel&&args.channel===args.other)invalid('avOther','Choose a different opposite channel.');
  if(!reuse&&args.side==='out'&&$('econMode').value==='band'){
   args.low=$('econLow').value;args.high=$('econHigh').value;
   if(!valid(args.low))invalid('econLow','Enter a positive lower bound in msat.');
   if(!valid(args.high)||BigInt(args.low)>BigInt(args.high))invalid('econHigh','Enter an upper bound at least as large as the lower bound.');
  }
  const {analysis:r}=await call('availability',{...args,flowOffset});
  if(seq!==avSerial||node!==data?.node)return;
  if(r.limited||r.revision==null)throw Error(r.status);
  inspection={node,start:args.start,end:args.end,offset,revision:r.revision,channel:r.selection?.channel,
   label:r.options?.[r.selection?.channel],jobs:r.expenses?.jobs||[],history:r.history,activeRevisions:r.activeRevisions};
  if(noteContext&&['node','channel','start','end','revision','offset'].every(k=>noteContext[k]===inspection[k])&&
     JSON.stringify(noteContext.jobs)===JSON.stringify(inspection.jobs))inspection=noteContext;
  if($('avNotes').open&&!noteDirty)useInspection();
  noteReady();
  flowPage=flowOffset;
  flowView(r);
  if(!r.elapsed){
   avRequest=null;$('avSizes').replaceChildren();$('avStatus').textContent=r.status;
   for(const name of ['av','order','proof'])summary(name,r.status||'No retained evidence','warn');
   return;
  }
  avRequest={...args,known:String(r.known),revision:r.selection.revision,channel:r.selection.channel};
  for(const id of ['avChannel','avOther']){
   const select=$(id);select.replaceChildren();
   if(id==='avOther')select.add(new Option('All counterparts',''));
   for(const [value,name] of Object.entries(r.options))select.add(new Option(name,value));
   select.value=id==='avOther'?args.other:r.selection.channel;
  }
  const sizes=$('avSizes');sizes.replaceChildren();
  for(const n of r.simpleSizes||[])sizes.append(new Option('Simple · '+String(BigInt(n)/1000n)+' sat',String(n)));
  for(const n of r.amounts)sizes.append(new Option('Observed part',String(n)));
  $('avStatus').textContent=obsDate(Number(args.start)/1e9)+' – '+obsDate(Number(args.end)/1e9)+' UTC · '+args.amount+' msat · revision '+r.selection.revision;
  const equivalent=avText($('avStatus'),'span','');
  equivalent.dataset.msat=args.amount;observationAmounts();
  inspectionSummary(r);avShow(r);
  for(const reopen of restore)reopen();
  if(position)$('flowPanel').querySelector('.flowScroll')?.scrollTo(...position);
  const max=Math.max(...Object.values(r.counts));$('avPages').hidden=max<=25;
  $('avPage').textContent='Evidence page '+(offset/25+1)+' of '+Math.ceil(max/25)+' · 25 per list';
  $('avPrev').disabled=!offset;$('avNext').disabled=offset+25>=max;
  $('avExport').disabled=false;
 }catch(e){if(seq===avSerial&&node===data?.node){avRequest=null;clearInspection(e.message||'Analysis unavailable.')}}
}
// A draft belongs to the reviewed page, never to the current value of a hidden select.
let inspection,noteContext,noteDirty=false,noteBusy=false;
function noteReady(){
 const match=noteContext&&noteContext===inspection&&noteContext.node===data?.node;
 const type=$('avKind').value;
 const target=type==='channel'?noteContext?.channel:type==='job'?$('avJob').value:$('avOwner').value.trim();
 $('avSave').disabled=noteBusy||!match||!target;
 $('noteLoad').disabled=noteBusy;
 for(const b of $('avHistory').querySelectorAll('button'))b.disabled=noteBusy||!match;
 if(noteContext)$('noteStatus').textContent=match?'Review the target and effective dates before saving.':
  'Selection changed. Load the new context and review the target before saving.';
 summary('avNotes',noteDirty?'Unsaved edits':noteContext&&!match?'Review target':match?'Revision '+noteContext.revision:'Local edits',noteContext&&!match?'warn':'');
}
function useInspection(replace=false){
 if(!inspection||noteBusy||(!replace&&noteDirty&&noteContext)){noteReady();return}
 if(noteContext===inspection&&!replace)return;
 const oldJob=$('avJob').value;
 noteContext=inspection;
 const {channel,label,start,end,offset,revision,jobs}=noteContext;
 $('noteTarget').textContent=(channel?label:'No selected generation')+' · '+liveUTC(start)+' – '+liveUTC(end)+' · page '+(1+offset/25)+' · revision '+revision;
 $('avJob').replaceChildren(new Option('Choose a job',''));
 for(const j of jobs)$('avJob').add(new Option(liveUTC(j.at)+' · '+j.job.slice(0,8),j.job));
 if(jobs.some(j=>j.job===oldJob))$('avJob').value=oldJob;
 if(!noteDirty){
  $('avStart').value=avISO(Number(start)/1e6);
  $('avEnd').value=avISO(Number(end)/1e6);
 }
 avHistory(noteContext);noteReady();
}
$('noteLoad').onclick=async()=>{
 const epoch=profileSerial;
 if(noteDirty&&noteContext&&noteContext!==inspection&&!confirm('Use the new target with the current draft? Review the effective dates before saving.'))return;
 if(!inspection){
  $('noteStatus').textContent='Loading context…';
  await avLoad();
 }
 if(epoch!==profileSerial)return;
 if(inspection)useInspection(true);
 else $('noteStatus').textContent=$('avStatus').textContent;
};
$('avNotes').addEventListener('input',()=>{noteDirty=true;noteReady()});
async function avEdit(note){
 const ctx=noteContext,epoch=profileSerial;
 if(tab!=='records'||recordKind!=='inventory'||!$('avNotes').open||noteBusy||
    !ctx||ctx!==inspection||ctx.node!==data?.node)return;
 if(note.active&&(note.type==='channel'&&(!ctx.channel||note.key!==ctx.channel)||
    note.type==='job'&&!ctx.jobs.some(j=>j.job===note.key)))return;
 noteBusy=true;noteReady();
 const fields=[...$('avNotes').querySelectorAll('input,select')];
 fields.forEach(el=>el.disabled=true);
 try{
  await call('availability',{node:ctx.node,operation:'edit',revision:ctx.revision,note});
  if(epoch!==profileSerial)return;
  if(note.active){noteDirty=false;$('avOwner').value=''}
  noteContext=null;
  if(ctx===inspection){
   const page=avRequest;
   if(page)avRequest={...page,known:'0',revision:0};
   await avLoad(ctx.offset,!!page);
  }
  if(epoch===profileSerial)$('noteStatus').textContent='Saved locally. Reload the context before another edit.';
 }catch{
  if(epoch===profileSerial){
   inspection=noteContext=null;
   $('noteStatus').textContent='Annotation was not saved. Reload the context and check the profile, dates and revision.';
  }
 }finally{
  if(epoch===profileSerial){
   noteBusy=false;fields.forEach(el=>el.disabled=false);noteReady();
   if(!noteContext&&inspection&&!noteDirty)useInspection();
  }
 }
}
$('avKind').onchange=()=>{
 $('avOwnerLabel').hidden=$('avKind').value!=='owner';$('avJobLabel').hidden=$('avKind').value!=='job';
 noteReady();
};
$('avSave').onclick=()=>{
 const type=$('avKind').value;
 if(!$('avStart').value||!$('avEnd').value||$('avSave').disabled)return;
 const key=type==='channel'?noteContext.channel:$(type==='owner'?'avOwner':'avJob').value;
 avEdit({type,key,start:avNS('avStart'),end:avNS('avEnd'),origin:$('avOrigin').value,purpose:$('avPurpose').value,confidence:$('avConfidence').value,exclude:$('avExclude').checked,active:true});
};
function invalidateInspection(event){
 if(event?.target?.closest('#flowPanel'))return;
 event?.target?.removeAttribute('aria-invalid');
 avDirty=true;avSerial++;avRequest=null;flowPage=0;
 clearInspection('Inspect the changed selection.');
}
$('availability').addEventListener('input',invalidateInspection);
$('avPeriod').onchange=()=>{$('avDates').hidden=!!$('avPeriod').value};
function econMode(){
 $('econFields').hidden=$('avSide').value!=='out';
 $('econMin').hidden=$('econMax').hidden=$('econMode').value!=='band';
}
$('econMode').onchange=$('avSide').onchange=econMode;
$('avRun').onclick=()=>avLoad();
$('avNext').onclick=()=>avLoad(avRequest.offset+25,true);
$('avPrev').onclick=()=>avLoad(avRequest.offset-25,true);
$('avExport').onclick=async()=>{
 const seq=avSerial;
 if(!avRequest||avRequest.node!==data?.node)return;
 try{
  const {analysis}=await call('availability',{...avRequest,operation:'support'});
  if(seq!==avSerial)return;
  if(!analysis.elapsed)throw Error();
  const url=URL.createObjectURL(new Blob([JSON.stringify(analysis,null,2)],{type:'application/json'}));
  const a=document.createElement('a');a.href=url;a.download='availability-aggregate.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
 }catch{if(seq===avSerial)$('avStatus').textContent='Aggregate unavailable. Refresh the interval.'}
};
