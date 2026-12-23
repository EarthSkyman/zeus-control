'use strict';
const $=id=>document.getElementById(id);
const token=location.hash.slice(1)||sessionStorage.getItem('setup');
history.replaceState(null,'','/');
if(token) sessionStorage.setItem('setup',token);
let state={}, node=null, busy=false, page='home';
const show=(id,on)=>$(id).hidden=!on;
const text=(id,value)=>$(id).textContent=value;
function message(value='',error=false){
  text('notice',value);
  $('notice').classList.toggle('error',error);
  show('notice',value);
}
function navigate(id){
  page=id;
  for(const section of document.querySelectorAll('main section'))section.hidden=section.id!==page;
  for(const tab of document.querySelectorAll('nav button'))tab.setAttribute('aria-current',tab.dataset.page===id);
  message();
  window.scrollTo(0,0);
}
function draw(s){
  state=s;
  text('welcome',s.installed?'Your node':s.managed?'Node setup':'Set up your node');
  text('summary',s.installed?'Bound to '+s.socket:s.choices.length+' local CLN sockets found · '+s.free+' GiB free');
  show('dash',s.installed);
  text('dashState',s.installed+' · '+(s.running?'Dashboard running':'Service stopped'));
  show('choices',!s.installed&&!s.managed);
  show('new',!s.choices.length);
  show('progress',s.managed);
  show('resume',!s.installed);
  text('sync',s.starting?'Waiting for Knots. If startup stalls, check free space and user service logs.':
    'Chain height '+s.blocks+' / '+s.headers+' headers · '+(s.choices.length?'CLN socket detected':'Waiting for CLN'));
  text('storage',s.free+' GiB available. Keep enough space for the full XBT blockchain and its growth. The 20 GiB startup check does not guarantee sufficient space.');
  $('sockets').replaceChildren(...s.choices.map(value=>new Option(value,value)));
  if(!$('socket').value&&document.activeElement!==$('socket'))$('socket').value=s.socket||s.choices[0]||'';
  const b=s.backup;
  text('health',!b?'No recovery kit configured.':b.error?'Verification failed. Check the original volume and backup files.':
    (b.watching?'Automatic checks on':'Automatic checks inactive. Use Back up now to enable')+' · '+(b.current?'Current':'Changes waiting')+' · '+b.destination+'/'+b.filename+' · Saved '+new Date(b.saved*1000).toLocaleString()+
    ' · Initial decryption verified '+new Date(b.verified*1000).toLocaleString());
  show('now',b&&!b.error);
  show('backupForm',node&&!b);
  show('verify',!b&&!node);
  show('next',node&&b?.current&&b.node===node.node&&!s.installed);
  text('versions','Installed dashboard · '+(s.installed||'None')+'   /   Package · '+s.version+
    (s.latest.checked?'   /   GitHub · '+(s.latest.version||'No newer release')+' as of '+new Date(s.latest.checked*1000).toLocaleString():''));
  text('trust',s.trusted?'GitHub packages require a valid signature.':'No release verification key installed. Signed GitHub updates are disabled. You can apply the local Debian package version.');
  $('automatic').checked=s.automatic;
  const local=s.installed&&s.installed.localeCompare(s.version,undefined,{numeric:true})<0;
  const update=local?s.version:(s.trusted&&s.latest.version);
  show('apply',s.installed&&update);
  $('apply').dataset.version=update;
  text('apply','Install '+update+(local?' from this package':' from GitHub'));
}
async function request(action,args={}){
  if(busy)return;
  busy=true;
  const controls=[...document.querySelectorAll('button,input')].filter(el=>!el.disabled);
  for(const el of controls)el.disabled=true;
  message(action==='create'?'Downloading and verifying node software. Keep this window open…':'Checking…');
  try{
    const r=await fetch('/api',{method:'POST',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:JSON.stringify({action,...args})});
    if(!r.ok)throw Error('Reopen Zeus Control to start a new session.');
    const result=await r.json();
    if(result.error)throw Error(result.error);
    message();
    if(action==='probe'){
      node={...result,socket:args.socket};
      text('alias',node.alias||'Unnamed node');
      text('pin',node.node);
      text('review',node.alias+' · '+node.node);
      text('details',node.version+' · Block '+node.height+' · '+node.peers+' peers · Advertised connectivity '+(node.addresses.join(', ')||'none')+' · '+(node.synced?'Synchronized':'Waiting for synchronization. Check again before installing.'));
      show('skip',!state.managed&&!state.installed&&node.synced);
      show('identity',true);
      draw(state);
    }else if(action==='recover'){
      text('recovered','Verified '+result.node+' · Extracted to '+result.directory+'. Keep the old node offline. Follow CLN emergency recovery instructions before starting any replacement.');
    }else{
      draw(result);
      if(['create','install','dashboard'].includes(action))navigate('home');
      if(action==='configure')message('Verified. Disconnect the recovery key device and keep it offline.');
      if(action==='backup')message('Encrypted copy saved.');
    }
  }catch(e){message(e.message,true)}
  finally{for(const el of controls)el.disabled=false;busy=false}
}
for(const btn of document.querySelectorAll('[data-page]'))btn.onclick=()=>navigate(btn.dataset.page);
for(const btn of document.querySelectorAll('[data-action]'))btn.onclick=()=>request(btn.dataset.action);
$('socket').oninput=()=>{node=null;show('identity',false);draw(state)};
$('automatic').onchange=()=>request('automatic',{enabled:$('automatic').checked});
$('apply').onclick=()=>{if(confirm('Install this version and restart the dashboard?'))request('update',{version:$('apply').dataset.version,confirm:true})};
for(const [id,action] of Object.entries({createForm:'create',checkForm:'probe',backupForm:'configure',finishForm:'install',recoverForm:'recover'})){
  $(id).onsubmit=e=>{
    e.preventDefault();
    const args=Object.fromEntries(new FormData(e.target));
    for(const input of e.target.querySelectorAll('[type=checkbox]'))args[input.name]=input.checked;
    if(action==='probe')args.socket=$('socket').value;
    if(['configure','install'].includes(action)){args.socket=node.socket;args.node=node.node}
    request(action,args);
  };
}
navigate('home');
request('status');
setInterval(()=>{if(!busy&&page==='home'&&state.managed&&!state.installed&&!$('notice').classList.contains('error'))request('status')},15000);
