(function(){
'use strict';
let audio=null,enabled=false;
const workspaceButtons=Array.from(document.querySelectorAll('[data-workspace]'));
const workspace=document.getElementById('crWorkspace');
const commandWorkspace=document.getElementById('crCommandWorkspace');
const workspaceTitle=document.getElementById('crWorkspaceTitle');
const workspaceBody=document.getElementById('crWorkspaceBody');
let activeWorkspace='command';
function beep(kind){if(!enabled)return;try{const AC=window.AudioContext||window.webkitAudioContext;if(!AC)return;if(!audio)audio=new AC();if(audio.state==='suspended')audio.resume();const seq={enable:[660,880],send:[440,660],receive:[523,784,988],error:[220,165],'module-command':[392,587],'module-research':[330,494,659],'module-discovery':[740,880,1175],'module-sangh':[440,554,659,880]}[kind]||[440],t=audio.currentTime;seq.forEach((f,i)=>{const o=audio.createOscillator(),g=audio.createGain();o.type=kind==='error'?'triangle':'sine';o.frequency.setValueAtTime(f,t+i*.07);g.gain.setValueAtTime(.0001,t+i*.07);g.gain.exponentialRampToValueAtTime(.045,t+i*.07+.02);g.gain.exponentialRampToValueAtTime(.0001,t+i*.07+.14);o.connect(g);g.connect(audio.destination);o.start(t+i*.07);o.stop(t+i*.07+.16);});}catch(_){}}
const toggle=document.getElementById('crSound');if(toggle)toggle.addEventListener('click',()=>{enabled=!enabled;toggle.textContent=enabled?'♫ SFX ON':'♫ SFX OFF';toggle.setAttribute('aria-pressed',String(enabled));if(enabled)beep('enable');});
const send=document.getElementById('sendBtn');if(send)send.addEventListener('click',()=>beep('send'),true);
const log=document.getElementById('chatLog');if(log&&window.MutationObserver){let last=0;new MutationObserver(records=>records.forEach(r=>r.addedNodes.forEach(n=>{if(n.nodeType!==1||!n.classList.contains('msg')||n.id==='typing'||n.classList.contains('user'))return;const t=(n.textContent||'').toLowerCase();beep(t.includes('server rejected')||t.includes("couldn't reach")?'error':'receive');}))).observe(log,{childList:true});}
function safe(value){const d=document.createElement('div');d.textContent=value==null?'—':String(value);return d.innerHTML;}
function card(title,value,detail){return '<article class="cr-module-card"><span>'+safe(title)+'</span><strong>'+safe(value)+'</strong><small>'+safe(detail||'Live endpoint response')+'</small></article>';}
function listCard(title,items,empty){return '<article class="cr-module-card cr-module-wide"><span>'+safe(title)+'</span>'+(items&&items.length?'<ul>'+items.map(x=>'<li>'+safe(x)+'</li>').join('')+'</ul>':'<small>'+safe(empty||'No entries reported by this endpoint.')+'</small>')+'</article>';}
async function renderWorkspace(name){
 activeWorkspace=name;workspace.dataset.module=name;workspace.hidden=name==='command';commandWorkspace.hidden=name!=='command';
 workspaceButtons.forEach(b=>{const active=b.dataset.workspace===name;b.classList.toggle('active',active);if(active)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current');});
 if(name==='command')return;
 workspaceTitle.textContent=name.toUpperCase();workspaceBody.innerHTML='<p class="cr-module-loading">CONTACTING VERIFIED RUNTIME ENDPOINTS…</p>';
 try{
  if(name==='research'){
   const d=await get('/api/capabilities');const skills=(d.skills||[]).filter(s=>String(s.category||'').toLowerCase().includes('research')||String(s.name||'').toLowerCase().includes('research'));
   workspaceBody.innerHTML=card('Research skill modules',skills.length,'/api/capabilities · live registry')+card('Independent verification','Not inferred','No live experiment or verification result is claimed by this view.')+listCard('Registered research skills',skills.map(s=>s.name+' · runnable '+(s.runnable_tools||[]).length+' · unavailable '+(s.unavailable_tools||[]).length),'No research-category skill is currently registered.')+listCard('Runtime limits',Object.entries(d.limits||{}).map(([k,v])=>k+': '+(v==null?'unavailable':v)),'No runtime limits were reported.')+listCard('Runtime notes',Array.isArray(d.notes)?d.notes:[],'No runtime notes were returned.');
  }else if(name==='discovery'){
   const d=await get('/api/capabilities');const tools=d.tools||[];const skills=d.skills||[];
   workspaceBody.innerHTML=card('Available tools',tools.length,'Reported by the live capability registry')+card('Registered skills',skills.length,'Skill registry count')+card('Background autonomy',d.background_autonomy?'Enabled':'Disabled','Caller-driven execution only when disabled')+listCard('Available tools',tools.map(x=>typeof x==='string'?x:(x.name||JSON.stringify(x))),'No tools reported.')+listCard('Unavailable provider integrations',(d.providers_unavailable||[]).map(p=>typeof p==='string'?p:(p.name||'Provider')+' · '+(p.reason||'unavailable')),'No unavailable providers reported.');
  }else if(name==='sangh'){
   const [coord,agents]=await Promise.all([get('/api/coordination/status'),get('/api/agents')]);
   const agentRows=(agents.agents||[]).map(a=>(a.name||a.id||'Agent')+' · '+(a.trust&&a.trust.level||a.trust_level||'trust unreported'));
   workspaceBody.innerHTML=card('Registered agents',agents.count==null?agentRows.length:agents.count,'Owner-gated identity registry')+card('Coordination status','Available','/api/coordination/status responded successfully')+listCard('Coordination snapshot',Object.entries(coord).map(([k,v])=>k+': '+(typeof v==='object'?JSON.stringify(v):v)),'No coordination details returned.')+listCard('Agent identities & trust',agentRows,'No agent identities registered.');
  }
 }catch(e){workspaceBody.innerHTML='<article class="cr-module-card cr-module-wide cr-module-warning"><strong>MODULE DATA UNAVAILABLE</strong><p>'+safe(e.message==='403'?'This module is owner-restricted. Sign in with the configured owner account to view its data.':e.message==='401'?'Your session has expired. Sign in again.':'The runtime endpoint did not return verified data. No placeholder telemetry is shown.')+'</p></article>';}
}
workspaceButtons.forEach(b=>b.addEventListener('click',()=>{beep('module-'+b.dataset.workspace);renderWorkspace(b.dataset.workspace);}));
const workspaceRefresh=document.getElementById('crWorkspaceRefresh');if(workspaceRefresh)workspaceRefresh.addEventListener('click',()=>renderWorkspace(activeWorkspace));
function uptime(s){s=Math.floor(s||0);const d=Math.floor(s/86400),h=Math.floor(s%86400/3600),m=Math.floor(s%3600/60);return d?d+'d '+h+'h':h?h+'h '+m+'m':m+'m';}
async function get(u){const r=await fetch(u,{headers:{Accept:'application/json'},cache:'no-store'});if(!r.ok)throw Error(r.status);return r.json();}
async function refresh(){try{const s=await get('/api/status'),m=s.metrics||{};document.getElementById('crUptime').textContent=uptime(m.uptime_seconds);document.getElementById('crRequests').textContent=m.request_count==null?'—':Number(m.request_count).toLocaleString();document.getElementById('crErrors').textContent=m.error_count==null?'—':Number(m.error_count).toLocaleString();}catch(_){document.getElementById('crUptime').textContent='UNAVAILABLE';}
try{const v=await get('/api/version');document.getElementById('crVersion').textContent=v.version||'—';}catch(_){document.getElementById('crVersion').textContent='UNAVAILABLE';}
try{const d=await get('/api/identity'),p=d.providers||[],a=p.filter(x=>x.available);document.getElementById('crProviders').textContent=a.length+' / '+p.length;document.getElementById('crRoute').textContent=d.default_provider||'AUTO';document.getElementById('crLiveText').textContent=a.length?'RUNTIME CONNECTED · '+a.length+' PROVIDER(S) AVAILABLE':'RUNTIME REACHED · NO PROVIDER AVAILABLE';document.getElementById('crCoreState').textContent=a.length?'CORE // ONLINE':'CORE // DEGRADED';document.getElementById('crCoreStateVisual').textContent=a.length?'ONLINE':'DEGRADED';}catch(_){document.getElementById('crLiveText').textContent='RUNTIME STATUS UNAVAILABLE';document.getElementById('crCoreState').textContent='CORE // UNVERIFIED';document.getElementById('crCoreStateVisual').textContent='UNVERIFIED';}
try{const c=await get('/api/capabilities');document.getElementById('crMemory').textContent=c.persistent_memory?'AVAILABLE':'UNAVAILABLE';document.getElementById('crAutonomy').textContent=c.background_autonomy?'AVAILABLE':'UNAVAILABLE';}catch(_){document.getElementById('crMemory').textContent='UNKNOWN';document.getElementById('crAutonomy').textContent='UNKNOWN';}}
function clock(){document.getElementById('crClock').textContent=new Date().toLocaleTimeString('en-IN',{hour12:false});}clock();setInterval(clock,1000);refresh();setInterval(refresh,30000);
})();