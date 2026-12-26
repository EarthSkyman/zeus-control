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
  resetReview();
  page=id;
  for(const section of document.querySelectorAll('main section'))section.hidden=section.id!==page;
  for(const tab of document.querySelectorAll('nav button'))tab.setAttribute('aria-current',tab.dataset.page===id);
  message();
  window.scrollTo(0,0);
  if(id==='remote')request('remote');
}
let remote;
function sshCommand(){
  const host=$('sshHost').value.trim(),user=$('sshUser').value.trim(),port=$('sshPort');
  const both=$('sshScope').value==='both';
  const ok=remote && /^[a-z0-9][a-z0-9._-]*$/i.test(host) && /^[a-z_][a-z0-9._-]*$/i.test(user)
    && port.validity.valid && (!port.value || Number.isInteger(port.valueAsNumber));
  show('copySsh',ok);
  if(!ok){
    text('sshCommand','Enter a valid SSH host, username and optional port.');
    text('sshNext','');
    return;
  }
  const {dashboard,setup,relay}=remote;
  if(relay&&(!/^\/run\/[a-zA-Z0-9._/-]+$/.test(relay.socket)||!Number.isSafeInteger(relay.uid)||
      !/^[a-z_][a-z0-9._-]*$/i.test(remote.operator))){
    text('sshCommand','Check the host relay configuration.');show('copySsh',false);return;
  }
  const target=relay?.socket||'127.0.0.1:'+dashboard;
  const args=['ssh',both?'-t':'-N','-o','ExitOnForwardFailure=yes'];
  if(port.value)args.push('-p',String(port.valueAsNumber));
  args.push('-L','127.0.0.1:'+dashboard+':'+target);
  if(both)args.push('-L','127.0.0.1:'+setup+':127.0.0.1:'+setup);
  args.push(user+'@'+host);
  if(both){
    if(relay)args.push('sudo','-Hu',remote.operator,'env','XDG_RUNTIME_DIR=/run/user/'+relay.uid);
    args.push('zeus-setup','--no-browser','--keep-tunnel');
  }
  text('sshCommand',args.join(' '));
  text('sshNext',(both?'Open the private Setup link printed in the terminal. Keep it secret. ':'')+
    'Dashboard · http://127.0.0.1:'+dashboard+'/ · Close the terminal to disconnect.');
}
for(const id of ['sshHost','sshUser','sshPort','sshScope'])$(id).oninput=sshCommand;
for(const btn of document.querySelectorAll('[data-copy]'))btn.onclick=async()=>{
  const el=$(btn.dataset.copy);
  try{await navigator.clipboard.writeText(el.textContent);message('Copied.')}
  catch{
    const range=document.createRange(),selection=getSelection();
    range.selectNodeContents(el);selection.removeAllRanges();selection.addRange(range);
    message('Copy the selected text.');
  }
};
function drawRemote(s){
  if(!remote){
    $('sshUser').value=s.relay?.user||s.operator;
    $('sshHost').value=s.relay?.host||s.hostname;
    if(!s.node)$('sshScope').value='both';
  }
  remote=s;
  sshCommand();
  show('relayInfo',!!s.relay);
  if(s.relay)text('relayInfo','Host-managed dashboard · '+s.relay.url+' · The controls below manage a separate link and leave host access unchanged.');
  const canEdit=s.ready&&s.node&&s.password;
  show('tailOff',s.enabled);
  show('tailPicker',canEdit&&s.peers.length);
  show('tailLink',s.active);
  if(s.active){
    $('tailAddress').href=s.url;
    text('tailAddress',s.url);
  }
  const status=s.active?'Enabled · '+s.count+(s.count===1?' approved device.':' approved devices.'):
    s.enabled?'Saved. Start the dashboard or check the Tailscale interface and port, then refresh.':
    (s.relay?'Additional Tailscale link is off.':'Dashboard sharing is off.');
  const reason=s.warning||(!s.node?'Finish installing the dashboard first.':!s.password?
    'Set your dashboard password in Overview first.':!s.peers.length?
    'Connect an untagged device to the same tailnet, then refresh.':'');
  text('tailState',status+' '+reason);
  text('tailSave',s.enabled?'Save approved devices':s.relay?'Enable additional Tailscale link':'Enable Tailscale access');
  text('tailOff',s.relay?'Disable additional link':'Disable Tailscale access');
  $('tailDevices').replaceChildren(...s.peers.map((peer,i)=>{
    const label=document.createElement('label'),box=document.createElement('input'),detail=document.createElement('small');
    box.type='checkbox';box.value=i;box.checked=peer.selected;
    detail.textContent=peer.ip+' · '+(peer.online?'Online':'Offline');
    label.append(box,' '+peer.name,detail);
    return label;
  }));
}
$('tailRefresh').onclick=()=>request('remote');
function saveRemote(disable){
  const devices=disable?[]:[...$('tailDevices').querySelectorAll('input:checked')].map(box=>{
    const p=remote.peers[box.value];return [p.ip,p.id,p.user];
  });
  if(!disable&&!devices.length){message('Select at least one device.',true);return}
  if(!confirm(disable?'Disable the Zeus Tailscale link for this dashboard?':
    'Allow dashboard sign-in from these devices via '+remote.url+'? Verify the addresses before continuing.\n'+devices.map(d=>d[0]).join('\n')))return;
  request('remote_save',{node:remote.node,port:remote.dashboard,identity:remote.identity,host:remote.host,
    revision:remote.revision,devices,confirm:true});
}
$('tailSave').onclick=()=>saveRemote(false);
$('tailOff').onclick=()=>saveRemote(true);
function options(id,values){
  const el=$(id),current=el.value;
  el.replaceChildren(new Option('Choose a folder manually',''),...values.map(v=>new Option(v,v)));
  if(current && !values.includes(current))el.add(new Option('Disconnected · '+current,current));
  el.value=current;
  el.onchange();
}
function backendFields(){
  const local=$('backend').value==='local',remote=$('backend').value==='remote';
  $('existing').disabled=!remote&&!local;
  show('existing',remote||local);
  show('localDir',local);show('remoteHost',remote);
  const fields=$('createForm').elements;
  fields.host.required=remote;
  fields.rpcpassword.required=fields.rpcuser.required=remote;
  text('authNote',remote?'Enter the remote Knots RPC credentials. Never enter your SSH password.':'Leave both fields empty to use the local authentication cookie.');
  text('storage',state.free+' GiB free · '+(remote||local?'Existing blockchain. No second sync.':'Allow room for the entire blockchain and future growth. The 20 GiB startup check covers only initial setup. Sync can take days.'));
}
$('backend').onchange=()=>{
  const fields=$('createForm').elements;
  fields.rpcpassword.value=fields.rpcuser.value='';
  backendFields();
};
$('datadir').oninput=()=>{
  const match=state.backends.find(b=>b.path===$('datadir').value);
  if(match)$('rpcport').value=match.port;
};
for(const name of ['target','keys']){
  $(name+'Drive').onchange=()=>{
    const manual=!$(name+'Drive').value;
    show(name+'Path',manual);
    $('backupForm').elements[name].required=manual;
  };
}
$('linger').onchange=()=>{
  if(confirm('Change startup before login for all user services?'))request('startup',{enabled:$('linger').checked});
  else $('linger').checked=state.linger;
};
function draw(s){
  state=s;
  show('appCheck',s.trusted);
  if(s.expires)text('sessionInfo',s.version+' · CLN + LND · Setup ends '+new Date(s.expires*1000).toLocaleTimeString());
  if(s.migration){
    document.querySelector('nav').hidden=true;
    $('automatic').parentElement.hidden=true;
    document.querySelector('[data-action=latest]').hidden=true;
    navigate('updates');
  }
  text('instance',s.operator+' · Setup '+location.port+' · Dashboard '+s.dashboardPort);
  document.title='Zeus Setup · '+s.operator+' · '+location.port;
  if(document.activeElement!==$('dashboardPort'))$('dashboardPort').value=s.dashboardPort;
  show('portForm',!s.running);
  text('portHint',s.running?'Stop this dashboard before changing its port.':'Change the setup port with zeus-setup --port from the terminal.');
  show('openDashboard',s.running);
  if(s.running)$('openDashboard').href='http://127.0.0.1:'+s.dashboardPort+'/';
  else $('openDashboard').removeAttribute('href');
  text('welcome',s.installed?'Your node':s.managed?'Node setup':'Set up your node');
  text('summary',s.installed?'Bound to '+s.socket:s.choices.length+' local node paths found · '+s.free+' GiB free');
  show('dash',s.installed);
  text('dashState',s.installed+' · '+(s.running?'Dashboard running':'Service stopped'));
  show('choices',!s.installed&&!s.managed);
  show('new',!s.choices.length);
  show('progress',s.managed);
  show('resume',!s.installed);
  text('sync',s.starting?'Waiting for Knots. If startup stalls, check free space and user service logs.':
    'Chain height '+s.blocks+' / '+s.headers+' headers · '+(s.choices.length?'CLN socket detected':'Waiting for CLN'));
  text('found',s.backends.length?'Found '+s.backends.length+' possible Knots folders. Confirm the RPC port.':'No standard local Knots folder detected. You can enter a custom location.');
  $('folders').replaceChildren(...s.backends.map(b=>new Option(b.path,b.path)));
  if(!$('backend').dataset.ready && s.backends.length){
    $('backend').value='local';
    $('datadir').value=s.backends[0].path;
    $('datadir').oninput();
  }
  $('backend').dataset.ready='yes';
  backendFields();
  for(const name of ['target','keys'])options(name+'Drive',s.drives);
  $('linger').checked=!!s.linger;
  text('bootState',s.linger==null?'Startup policy unavailable. Check your user session.':s.linger?'Enabled services start at boot.':'Enabled services start when you sign in.');
  show('hostSettingsInfo',!!s.hostSettings);
  show('localSettingsInfo',!s.hostSettings);
  show('clnSettings',s.installed && s.offerSettings && !s.migration);
  show('credentials',s.installed);
  text('loginMode',s.password?'Sign in with your dashboard password.':'Existing token access. Upgrade to Beta 4 to set a password below.');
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
  text('versions','Installed dashboard · '+(s.installed||'None')+'   /   Setup · '+s.version+
    (s.latest.checked?'   /   GitHub · '+(s.latest.version||'No newer release')+' as of '+new Date(s.latest.checked*1000).toLocaleString():''));
  text('trust',s.trusted?'GitHub packages require a valid signature.':'No release verification key installed. Signed GitHub updates are disabled. You can apply the local system package version.');
  $('automatic').checked=s.automatic;
  const local=s.installed&&s.installed.localeCompare(s.version,undefined,{numeric:true})<0;
  const update=local?s.version:(s.trusted&&s.latest.version);
  show('apply',s.installed&&update&&(!s.migration||local));
  $('apply').dataset.version=update;
  text('apply','Review '+update+(local?' from this package':' from GitHub'));
}
async function request(action,args={}){
  if(busy)return;
  busy=true;
  resetReview();
  const controls=[...document.querySelectorAll('button,input,select')].filter(el=>!el.disabled);
  for(const el of controls)el.disabled=true;
  message(action==='create'?'Downloading and verifying node software. Keep this window open…':'Checking…');
  try{
    const r=await fetch('/api',{method:'POST',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:JSON.stringify({action,...args})});
    if(!r.ok)throw Error('Reopen Zeus Control to start a new session.');
    const result=await r.json();
    if(result.error)throw Error(result.error);
    message();
    if(action==='remote'||action==='remote_save'){
      drawRemote(result);
      if(action==='remote_save'){
        message(result.enabled?'Device list saved. Checking access…':'Tailscale sharing disabled for this dashboard.');
        if(result.enabled)setTimeout(()=>{if(page==='remote')request('remote')},1600);
      }
      return;
    }
    if(action==='review'||action==='pause'){displayReview(result);return}
    if(action==='probe'){
      node={...result,socket:args.socket};
      const lnd=node.backend==='lnd';
      show('lndRecovery',lnd);
      show('clnRecovery',!lnd);
      const settings=document.querySelector('[name=settings]');
      settings.checked=!lnd && node.managedCLN===true;
      show('settingsChoice',!lnd);
      text('alias',node.alias||'Unnamed node');
      text('pin',node.node);
      text('review',node.alias+' · '+node.node);
      text('details',node.version+' · Block '+node.height+' · '+node.peers+' peers · Advertised connectivity '+(node.addresses.join(', ')||'none')+' · '+(node.synced?'Synchronized':'Waiting for synchronization. Check again before installing.'));
      show('skip',!state.managed&&!state.installed&&node.synced);
      show('identity',true);
      draw(state);
    }else if(action==='recover'){
      text('recovered','Verified '+result.node+' · Extracted to '+result.directory+'. Keep the old node offline. Follow the recovery guide for your node. LND also needs the original seed.');
    }else{
      draw(result);
      if(action==='create_lnd'){
        $('socket').value=state.home+'/.lnd';
        $('socket').oninput();
        message('Service started. Complete wallet setup below before checking identity.');
      }
      if(action==='update')message('Update installed. Reload the dashboard. Close setup and reopen it to use the updated wizard.');
      if(action==='port')message('Dashboard port saved for this account.');
      if(action==='enable_settings')message('CLN settings enabled. Refresh Node Settings in the dashboard.');
      if(action==='password')message('Password saved. Sign in again on the dashboard.');
      if(['create','install','dashboard'].includes(action))navigate('home');
      if(result.installNote)message('Zeus Control '+result.installed+' · '+result.installNote);
      if(action==='configure')message('Verified. Disconnect the recovery key device and keep it offline.');
      if(action==='backup')message('Encrypted copy saved.');
    }
  }catch(e){if(action==='startup')$('linger').checked=state.linger;message(e instanceof TypeError ?
    (state.expires&&Date.now()>=state.expires*1000?'Setup session expired. ':'Setup connection lost. ')+
    'Reopen Zeus Setup or rerun the SSH command and use the new private link. Check the installed version before retrying.'
    :e.message,true)}
  finally{for(const el of controls)el.disabled=false;busy=false;
    if(review)$('installUpdate').disabled=!!review.warnings.length}
}
for(const btn of document.querySelectorAll('[data-page]'))btn.onclick=()=>navigate(btn.dataset.page);
for(const btn of document.querySelectorAll('[data-action]'))btn.onclick=()=>request(btn.dataset.action);
$('socket').oninput=()=>{node=null;show('identity',false);draw(state)};
$('portForm').onsubmit=e=>{
  e.preventDefault();
  request('port',{port:$('dashboardPort').valueAsNumber});
};
$('enableSettings').onclick=()=>{
  const detail=state.hostSettings?'Zeus will reconnect the linked host service.':'Zeus will add an include to the local CLN configuration.';
  if(confirm('Enable settings and bundled plugins for '+state.pin+'? '+detail+' No services will restart.'))
    request('enable_settings',{node:state.pin,confirm:true});
};
$('automatic').onchange=()=>request('automatic',{enabled:$('automatic').checked});
let review=null;
function resetReview(){
  review=null;
  $('acceptRisk').checked=false;
  show('reviewPanel',false);
}
function displayReview(r){
  resetReview();
  review=r;
  text('reviewTitle','Update readiness · '+r.target);
  text('reviewNode','Node · '+r.node);
  const findings=$('findings');
  findings.replaceChildren();
  function line(value){
    const p=document.createElement('p');
    p.textContent=value;
    findings.append(p);
  }
  for(const entry of r.blocks)line('Blocked · '+entry);
  for(const entry of r.warnings)line('Pending · '+entry);
  if(r.schedules.length)line('Active schedules · '+r.schedules.join(', ')+'. Pausing cancels queued rebalances and fee batches. Schedules stay off until restarted.');
  if(r.offline.length)line('Disconnected · '+r.offline.join(', ')+'. Disconnection alone does not block installation.');
  const ready=!r.blocks.length&&!r.schedules.length;
  const risk=!!r.warnings.length;
  if(ready&&!risk)line('Ready to install. Only the dashboard will restart.');
  if(r.schedules.length&&!r.blocks.length)line('To install this update, pause active schedules. You’ll confirm installation in the next step.');
  show('pause',r.schedules.length);
  text('pause',r.blocks.length?'Pause active schedules':'Pause active schedules to install');
  show('riskLabel',ready&&risk);
  show('riskText',risk);
  show('installUpdate',ready);
  text('installUpdate',risk?'Install anyway':'Install update');
  show('reviewPanel',true);
}
$('apply').onclick=()=>request('review',{version:$('apply').dataset.version});
$('cancelReview').onclick=resetReview;
$('pause').onclick=()=>{
  if(review&&confirm('Pause active schedules, cancel queued rebalance and fee work, and continue the update review? You’ll confirm installation separately. Paused schedules stay off until you enable them again.'))
    request('pause',{version:review.target,node:review.node,confirm:true});
};
$('acceptRisk').onchange=()=>{$('installUpdate').disabled=!$('acceptRisk').checked};
$('installUpdate').onclick=()=>{
  if(!review||review.blocks.length||review.schedules.length||(review.warnings.length&&!$('acceptRisk').checked))return;
  if(confirm('Install '+review.target+' and restart only the dashboard?'))
    request('update',{version:review.target,digest:review.digest,acceptRisk:$('acceptRisk').checked,confirm:true});
};
for(const [id,action] of Object.entries({lndForm:'create_lnd',passwordForm:'password',createForm:'create',checkForm:'probe',backupForm:'configure',finishForm:'install',recoverForm:'recover'})){
  $(id).onsubmit=e=>{
    e.preventDefault();
    const args=Object.fromEntries(new FormData(e.target));
    for(const input of e.target.querySelectorAll('[type=checkbox]'))args[input.name]=input.checked;
    if(action==='probe')args.socket=$('socket').value;
    if(['configure','install'].includes(action)){args.socket=node.socket;args.node=node.node}
    for(const input of e.target.querySelectorAll('input[type=password]'))input.value='';
    request(action,args);
  };
}
navigate('home');
request('status');
setInterval(()=>{if(!busy&&page==='home'&&state.managed&&!state.installed&&!$('notice').classList.contains('error'))request('status')},15000);
