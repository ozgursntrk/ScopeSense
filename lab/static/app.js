const $=id=>document.getElementById(id), val=id=>$(id)?.value??'', esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])), fmt=n=>n==null?'—':Number(n.toPrecision(5)).toString(), units={dc:'V',vpp:'V',offset:'V',rms:'V',frequency:'Hz',period:'s',phase:'°',gain:'dB',noise:'V',thd:'%',vdiv:'V/div',sdiv:'s/div'};
const brand=`<svg viewBox="0 0 40 40" aria-hidden="true"><rect width="40" height="40" rx="12" fill="#008475"/><path d="M5 21h7l4-12 7 22 5-15 2 5h5" fill="none" stroke="white" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/></svg>ScopeSense`;
let user=JSON.parse(sessionStorage.getItem('account')||'null'), lab,items,tab=0,timer,waiting=0,azure=false;
function toast(s){$('toast').textContent=s;clearTimeout(timer);timer=setTimeout(()=>$('toast').textContent='',5000)}
window.onunhandledrejection=e=>toast(e.reason?.message||'Request failed');
async function api(route,body,blob=false){
 let form=body instanceof FormData,headers=user?{Authorization:'Bearer '+user.token}:{};
 if(!form)headers['Content-Type']='application/json';
 let late=false,t=setTimeout(()=>{late=true;waiting++;$('busy').hidden=false},250);
 try{
  let res;
  try{
   res=await fetch('/api/'+route+'/',{method:body?'POST':'GET',headers,body:form?body:JSON.stringify(body)});
  }catch(networkError){
   throw Error('Cannot reach the local ScopeSense server. Check that it is running on this computer and try again.');
  }
  if(res.status===401&&user){logout();throw Error('Session expired. Please sign in again.')}
  if(res.ok&&blob)return await res.blob();
  let data=await res.json().catch(()=>null);
  if(!data)data={detail:res.status===403?'You do not have permission to perform this action.':res.status===404?'This item was not found. It may have been archived or unpublished.':res.status>=500?'The local server could not complete the request. Check the server window for details and try again.':'Could not process the request. Check the selected file and values, then retry.'};
  if(!res.ok){const error=Error(data.detail||'Request failed');error.status=res.status;throw error}
  return data
 }finally{clearTimeout(t);if(late)waiting=Math.max(0,waiting-1);if(!waiting)$('busy').hidden=true}
}
const act=(action,body={},blob=false)=>api('labs/'+lab.id+'/'+action,body,blob);
function formData(file,extras={}){if(!file)throw Error('Select a file first.');let f=new FormData();f.append('file',file);for(let k in extras)f.append(k,extras[k]);return f}
async function download(ext,action=ext,data={}){const url=URL.createObjectURL(await act(action,data,true));let a=document.createElement('a');a.href=url;a.download='ScopeSense-'+lab.id+'.'+ext;a.click();setTimeout(()=>URL.revokeObjectURL(url),5000)}
function field(label,id,v='',type='text',extra=''){return `<label>${esc(label)}<input id="${id}" type="${type}" value="${esc(v)}" ${extra}></label>`}
function plot(id,base,overlay=[],log=false,mini=false,transfer=false){
 const el=$(id);if(!el||!base?.length)return;
 const draw=()=>{
 const w=el.clientWidth,h=el.clientHeight,dpr=devicePixelRatio||1;if(w<10)return;
 el.width=w*dpr;el.height=h*dpr;let c=el.getContext('2d');c.scale(dpr,dpr);
 const xy=arr=>arr.map(([x,y])=>[log?Math.log10(x):x,y]),a=xy(base),b=xy(overlay),all=a.concat(b),xs=all.map(p=>p[0]),ys=all.map(p=>p[1]);
 const lo=Math.min(...xs),hi=Math.max(...xs),min=Math.min(...ys),max=Math.max(...ys),span=Math.max(.01,max-min);
 const l=mini?0:48,t=12,r=w-(mini?0:18),bot=h-(mini?10:28);
 let X=x=>l+(r-l)*(x-lo)/(hi-lo||1),Y=y=>bot-(bot-t)*(y-min+.08*span)/(span*1.16);
 const line=(x,y,u,v)=>{c.beginPath();c.moveTo(x,y);c.lineTo(u,v);c.stroke()};
 c.strokeStyle='#244459';c.font='11px Consolas,monospace';c.fillStyle='#aac3d0';c.lineWidth=1;
 const fmtHz=f=>f>=1e6?Number((f/1e6).toPrecision(2))+' MHz':f>=1e3?Number((f/1e3).toPrecision(2))+' kHz':Number(f.toPrecision(2))+' Hz';
 for(let i=0;i<=12;i++){let x=l+i*(r-l)/12;line(x,t,x,bot);if(!mini&&i%(w>430?2:4)===0){let n=lo+(hi-lo)*i/12;c.textAlign=i===12?'right':'center';c.fillText(log?fmtHz(10**n):transfer?Number(n.toPrecision(3))+' V':Number((n*1000).toPrecision(3))+' ms',x,bot+18)}}
 for(let i=0;i<=6;i++){let y=t+i*(bot-t)/6;line(l,y,r,y);if(!mini&&i%2===1){c.textAlign='right';c.fillText(Number((max+.08*span-i*span*1.16/6).toPrecision(3)),l-8,y+4)}}
 for(const [arr,col] of [[a,'#4fe0c4'],[b,'#ffb45c']]){c.strokeStyle=c.fillStyle=col;c.lineWidth=mini?1.8:2.4;c.lineJoin='round';c.beginPath();arr.forEach(([x,y])=>c.lineTo(X(x),Y(y)));c.stroke();if(log&&arr===b&&arr.length<100)for(let [x,y] of b){c.beginPath();c.arc(X(x),Y(y),4,0,7);c.fill()}}
 }; draw(); el.redraw=draw
}
window.onresize=()=>document.querySelectorAll('canvas').forEach(c=>c.redraw?.());
function screen(id='wave',title='Output waveform',other='Measured',log=false){return `<div class="screen"><div class="spread"><div><div class="tag">${log?'AC sweep · dB':'Transient · V'}</div><h2>${title}</h2></div><div class="row"><span class="legend">ngspice</span>${other?'<span class="legend orange">'+other+'</span>':''}</div></div><canvas id="${id}"></canvas></div>`}
function tiles(obj,keys=Object.keys(obj)){return `<div class="quad gap">${keys.map(k=>{
 const note=(k==='gain'&&Number(obj[k])<-60&&Number(obj.vpp)>0.5)?'<small class="sm">DC cutoff · see Vpp</small>':'';
 return `<div class="tile"><small>${esc(k.toUpperCase())}</small><b>${fmt(obj[k])} <small>${units[k]||''}</small></b>${note}</div>`;
}).join('')}</div>`}
function login(){
 window.S1Home?.reset?.();
 document.body?.classList.remove('s1-student-body');
 $('header').className='';
 $('header').innerHTML='';
 $('main').classList.remove('s1-main');
 $('main').innerHTML=`<section class="login"><div class="screen"><div class="brand">${brand}</div><div><div class="tag">Analog electronics lab</div><h1>From circuit to signal.</h1><p>Simulate your circuit, check a measurement and investigate the difference.</p></div><canvas id="hero"></canvas><div class="spread"><small>RC low-pass · 1 kHz</small><div class="row"><span class="legend">Output</span><span class="legend orange">Input</span></div></div></div>
 <form id="signin"><h1>Sign in</h1><p>Choose a workspace to get started.</p><div class="switch"><button type="button" id="student" onclick="selectWorkspace('student')" class="active">Student</button><button type="button" id="instructor" onclick="selectWorkspace('instructor')">Instructor</button></div>
 ${field('Username','username','student','text','autocomplete="username" required')}${field('Password','password','','password','autocomplete="current-password" required')}<button>Open workspace →</button><div class="note"><b>Local demo</b><br>Use <code>Scope471!</code> with either role. All experiment data stays on this computer by default.</div></form></section>`;
 $('signin').onsubmit=async e=>{e.preventDefault();user=await api('login',{username:val('username'),password:val('password')});sessionStorage.setItem('account',JSON.stringify(user));await start()};
 const line=(a,p)=>Array.from({length:501},(_,i)=>[.003*i/500,a*Math.sin(6*Math.PI*i/500+p)]);
 plot('hero',line(.84673,-.561),line(1,0))
}
function selectWorkspace(r){$('username').value=r;for(let n of ['student','instructor'])$(n).classList.toggle('active',n===r)}
function logout(){window.S1Home?.reset?.();labLoadToken++;if(typeof assignmentLoadToken!=='undefined')assignmentLoadToken++;clearImportSession();currentAssignment=null;sessionStorage.removeItem('account');user=null;lab=null;login()}
function legacyHeaderHtml(){
 return `<div class="top"><div class="spread"><button class="brand" onclick="currentAssignment=null;home()">${brand}</button><div class="row"><span class="sub">${esc(user.name)}</span><span class="pill">${user.staff?'Instructor':'Student'}</span><button class="alt small" onclick="logout()">Sign out</button></div></div></div>`;
}
async function start(){
 if(!user)return login();
 if(!user.staff&&window.S1Home){window.S1Home.mountHeader();}
 else{window.S1Home?.clearChrome?.();$('header').className='';$('header').innerHTML=legacyHeaderHtml();}
 await home()
}
function isExamLocked(o){return o?.mode==='exam'&&!o?.policy?.results_released}
function isExpectedHidden(o){return isExamLocked(o)&&o?.policy?.hide_expected!==false}
function modeBadge(o){
 if(!o)return '';
 if(o.mode==='exam')return `<span class="pill ${o.policy?.results_released?'inside':'borderline'}">${o.policy?.results_released?'Exam · Released':'Exam mode'}</span>`;
 return '<span class="pill">Practice</span>';
}
function clearTransientState(){
 if(typeof reply!=='undefined')reply='';
 if(typeof scopeReadings!=='undefined')scopeReadings={};
 if(typeof pictureFile!=='undefined')pictureFile=null;
 if(typeof sweepRuns!=='undefined')sweepRuns=[];
 if(typeof toleranceRun!=='undefined')toleranceRun=null;
 if(typeof formDrafts!=='undefined')formDrafts={};
 if(typeof closeSchematicFullscreen==='function')closeSchematicFullscreen();
 document.body?.classList.remove('schematic-fullscreen-open');
}
async function home(){
 if(user&&!user.staff&&window.S1Home)return window.S1Home.showHome();
 return legacyHome();
}
function libraryCardHtml(o,i,assignmentHandler='openAssignment'){
 const isGroup=o.kind==='assignment';
 const id=Number(o.id),safeId=Number.isInteger(id)&&id>0?id:0;
 const done=Number.isFinite(Number(o.done))?Math.max(0,Number(o.done)):0;
 const count=Number.isFinite(Number(o.count))?Math.max(0,Number(o.count)):0;
 const total=Math.max(1,count);
 const pct=count?Math.round(100*Math.min(done,count)/total):0;
 const locked=!user.staff&&isExpectedHidden(o);
 const handler=isGroup?assignmentHandler:'openLab';
 const status=user.staff?(o.published?'Published':(o.archived?'Archived':'Draft')):o.submitted_at?'Submitted':(count&&done>=count)?'Complete':done?'In progress':'Ready';
 const action=isGroup?(user.staff?'Manage lab':'Open lab'):(user.staff?'View results':done?'Resume lab':'Open lab');
 const studentMeta=`<div><small>${isGroup?esc(o.done_sections||0)+'/'+esc(o.section_count||0)+' sections · ':''}${done} / ${count} measurements ${o.fault?' · '+esc(o.fault):''}</small><div class="stripe"><div style="width:${pct}%"></div></div></div>`;
 const staffMeta=`<small>${Array.isArray(o.stats?.students)?o.stats.students.length:0} students · ${Number.isFinite(Number(o.stats?.hints))?Number(o.stats.hints):0} help steps${isGroup?' · '+esc(o.approved_count??0)+'/'+esc(o.section_count??0)+' approved':''}</small>`;
 return `<section class="card experiment" data-idx="${Number(i)}"><div class="spread"><div class="tag">${esc(o.course||'Lab '+String(Number(i)+1).padStart(2,'0'))}${isGroup?' · '+esc(o.section_count??0)+' sections':''}</div><div class="row" style="gap:6px">${o.mode==='exam'?modeBadge(o):''}<span class="pill">${status}</span></div></div><div class="miniwrap">${locked?'<div class="sm" style="color:#b5cbd7;padding:28px 6px;text-align:center">Exam mode · Reference hidden</div>':'<canvas class="mini" id="mini'+Number(i)+'" aria-label="Reference waveform"></canvas>'}</div><h2>${esc(o.title)}</h2><p>${esc(o.summary)}</p>${user.staff?staffMeta:studentMeta}<button type="button" onclick="${handler}(${safeId})">${action} →</button></section>`;
}
async function legacyHome(){
 $('main')?.classList.remove('s1-main');
 if($('main'))$('main').innerHTML=loadingCard('Loading your experiments…');
 let res;
 try{res=await api('labs')}catch(e){
  if($('main'))$('main').innerHTML=errorCard(e.message,'start()','Could not load the experiment library');
  throw e;
 }
 items=res.items;azure=res.azure;lab=null;currentAssignment=null;clearTransientState();
 $('main').innerHTML=`<div class="spread"><div><div class="tag">EE 471 &nbsp; / &nbsp; Analog electronics</div><h1>${user.staff?'Teaching workspace':'My experiments'}</h1><p>${user.staff?esc(res.weekly):'Choose an experiment to open your lab bench.'}</p></div>${user.staff?'<button onclick="studio()">＋ New experiment</button>':''}</div><div class="row filters gap"><input aria-label="Filter experiments" placeholder="Search topics or courses" oninput="filterLibrary()" id="findLab"><select id="labGroup" aria-label="Course" onchange="filterLibrary()"><option value="">All courses</option><option value="İYTE">İYTE EE315</option><option value="MIT">MIT</option><option value="UC Berkeley">UC Berkeley</option><option value="CU Boulder">CU Boulder</option><option value="Kansas">Kansas</option><option value="_">Other labs</option></select><small id="showing"></small><button class="alt small" onclick="validation()">Validation results</button></div><div class="grid gap">${items.map((o,i)=>libraryCardHtml(o,i,'openAssignment')).join('')}</div>${items.length?'':'<p>No published labs yet.</p>'}`;
 items.forEach((o,i)=>{if(o.mini?.length)plot('mini'+i,o.mini,[],false,true)});filterLibrary()
}
function filterLibrary(){
 const find=$('findLab');if(!find)return;
 const text=val('findLab').trim().toLowerCase(),grp=val('labGroup');let count=0;
 for(let card of document.querySelectorAll('.experiment')){
  const o=items[Number(card.dataset.idx)];if(!o){card.style.display='none';continue}
  const course=String(o.course||'');
  const match=(grp==='_'?!course:course.startsWith(grp))&&[course,o.title,o.summary].join(' ').toLowerCase().includes(text);
  card.style.display=match?'':'none';if(match){count++;card.querySelector('canvas')?.redraw?.()}
 }
 document.querySelectorAll('[data-s1-group]').forEach(group=>{
  const any=[...group.querySelectorAll('.experiment')].some(card=>card.style.display!=='none');
  group.hidden=!any;
 });
 const empty=$('s1-no-results');if(empty)empty.hidden=count>0;
 const showing=$('showing');if(showing)showing.textContent=count+' of '+items.length+' experiments';
}
let labLoadToken=0;
async function openLab(id,next=0){
 window.S1Home?.prepareLegacyRoute?.();
 const token=++labLoadToken;
 clearTransientState();
 $('main').innerHTML=loadingCard('Loading experiment…');
 try{
  const data=await api('labs/'+id);
  if(token!==labLoadToken)return;
  lab=data;tab=next;bench();window.scrollTo(0,0);
 }catch(e){
  if(token!==labLoadToken)return;
  $('main').innerHTML=errorCard(e.message,`openLab(${Number(id)},${Number(next)||0})`,'Could not open this experiment');
  toast(e.message);
 }
}
function bench(){
 if(typeof recorder!=='undefined' && recorder?.state==='recording')recorder.stop();
 const names=user.staff?['Class results','Review & edit']:['Measurements','Pre-lab','Oscilloscope','Circuit & Bode','Lab assistant','Report'];
 const examNote=!user.staff&&isExamLocked(lab)?`<div class="note warn gap"><b>Exam mode active</b> · ${lab.policy.hide_expected?'Expected values, error percentages, and reference plots are hidden until your instructor releases results. ':''}${lab.policy.ai_mode==='disabled'?'AI assistant and hints are disabled.':`Conceptual hints only (max ${lab.policy.max_hints}).`}${lab.policy.max_attempts?` Attempt limit: ${lab.policy.max_attempts} per item.`:''}${lab.submitted_at?' <b>Submitted.</b>':''}</div>`:'';
 $('main').innerHTML=`<button class="text" onclick="home()">← All experiments</button><div class="spread"><h1>${esc(lab.title)}</h1><div class="row">${modeBadge(lab)}<span class="pill">${fmt(lab.simulation.frequency)} Hz · ${esc(lab.simulation.output)}</span></div></div><p>${esc(lab.summary)}</p>${examNote}${lab.course?'<details><summary>'+esc(lab.course)+' · Model assumptions</summary><p>'+esc(lab.source)+'</p></details>':''}<div class="tabs">${names.map((n,i)=>`<button class="${tab===i?'active':''}" onclick="tab=${i};bench()">${n}</button>`).join('')}</div><div id="content"></div>`;
 document.querySelector('.tabs .active')?.scrollIntoView({block:'nearest',inline:'nearest'});
 (user.staff?[results,()=>studio(lab)]:[measure,prelab,scopePanel,circuitPanel,chat,report])[tab]()
}

let formDrafts={};
function loadingCard(message='Loading…'){
 return `<div class="card inline-state" role="status" aria-live="polite"><span class="spinner" aria-hidden="true"></span><span>${esc(message)}</span></div>`;
}
function inlineLoadingHtml(message='Loading…'){
 return `<div class="inline-loading" role="status" aria-live="polite"><span class="spinner" aria-hidden="true"></span><span>${esc(message)}</span></div>`;
}
function errorCard(message,retry='',title='Could not load this view'){
 return `<div class="card inline-state note warn" role="alert"><div><b>${esc(title)}</b><p>${esc(message||'Something went wrong. Please try again.')}</p>${retry?`<button type="button" class="alt small" onclick="${retry}">Try again</button>`:'<button type="button" class="alt small" onclick="home()">Back to experiments</button>'}</div></div>`;
}
function setButtonBusy(button,busy,label='Working…'){
 if(!button||!button.isConnected)return;
 if(busy){
  if(button.dataset.busy==='1')return;
  button.dataset.busy='1';
  button.dataset.wasDisabled=button.disabled?'1':'0';
  button._idleHtml=button.innerHTML;
  button.disabled=true;
  button.classList.add('is-loading');
  button.setAttribute('aria-busy','true');
  button.innerHTML=`<span class="spinner" aria-hidden="true"></span>${esc(label)}`;
 }else if(button.dataset.busy==='1'){
  button.dataset.busy='0';
  button.disabled=button.dataset.wasDisabled==='1';
  button.classList.remove('is-loading');
  button.removeAttribute('aria-busy');
  if(button._idleHtml!=null)button.innerHTML=button._idleHtml;
  delete button._idleHtml;
 }
}
async function withButton(button,label,fn){
 if(button?.dataset?.busy==='1')return;
 setButtonBusy(button,true,label);
 try{return await fn()}finally{setButtonBusy(button,false)}
}
function captureFormDrafts(scope,key){
 if(!scope)return;
 const data={};
 scope.querySelectorAll('input[id],textarea[id],select[id]').forEach(el=>{
  if(['file','checkbox','radio','password'].includes(el.type)||el.disabled)return;
  data[el.id]=el.value;
 });
 formDrafts[key]={...(formDrafts[key]||{}),...data};
}
function restoreFormDrafts(scope,key){
 const data=formDrafts[key];
 if(!scope||!data)return false;
 let restored=false;
 scope.querySelectorAll('input[id],textarea[id],select[id]').forEach(el=>{
  if(['file','checkbox','radio','password'].includes(el.type)||el.disabled)return;
  if(Object.prototype.hasOwnProperty.call(data,el.id)&&el.value!==data[el.id]){
   el.value=data[el.id];restored=true;
  }
 });
 return restored;
}
function clearFormDrafts(prefix=''){
 if(!prefix){formDrafts={};return}
 for(const key of Object.keys(formDrafts))if(key.startsWith(prefix))delete formDrafts[key];
}

function schematicPinLabels(name,count,kind){
 const key=String(kind||String(name||'')[0]||'').toUpperCase();
 const maps={
  R:['Terminal A','Terminal B'],C:['Plate A','Plate B'],L:['Terminal A','Terminal B'],
  D:['Anode','Cathode'],V:['Positive (+)','Negative (−)'],I:['Source','Return'],
  Q:['Collector','Base','Emitter'],M:['Drain','Gate','Source','Body'],
  E:['Output','Reference','Non-inverting (+)','Inverting (−)']
 };
 const names=maps[key]||[];
 return Array.from({length:count},(_,i)=>names[i]||('Pin '+(i+1)));
}
function elementKindLabel(kind){
 return {R:'Resistor',C:'Capacitor',L:'Inductor',D:'Diode',V:'Voltage source',I:'Current source',Q:'Bipolar transistor',M:'MOSFET',E:'Op-amp / controlled source'}[String(kind||'').toUpperCase()]||'Component';
}
function netlistElementInfo(netlist){
 const map={};
 for(const raw of String(netlist||'').split(/\r?\n/)){
  const line=raw.trim();
  if(!line||line.startsWith('*')||line.startsWith('.'))continue;
  const tokens=line.split(/\s+/);
  const name=tokens[0];
  if(!name)continue;
  const kind=name[0].toUpperCase();
  const count=({R:2,C:2,L:2,V:2,I:2,D:2,Q:3,M:4,E:4})[kind]||2;
  if(tokens.length<1+count)continue;
  map[name.toUpperCase()]={name,kind,nodes:tokens.slice(1,1+count),value:tokens.slice(1+count).join(' ')};
 }
 return map;
}
function labSchematicContext(){
 const examLocked=!user?.staff&&((typeof currentAssignment!=='undefined'&&isExamLocked(currentAssignment))||isExamLocked(lab));
 return {netlist:lab?.netlist||'',simulation:lab?.simulation||null,locked:examLocked};
}
function schematicViewerHtml(drawing,opts={}){
 if(!drawing||!String(drawing).trim())return '<div class="note warn">No schematic drawing is available for this circuit yet.</div>';
 const label=opts.label||'Circuit schematic';
 return `<div class="schematic-viewer" aria-label="${esc(label)}" data-schematic-viewer>
  <div class="schematic-toolbar" role="toolbar" aria-label="Schematic zoom controls">
   <span class="schematic-toolbar-title">${esc(label)}</span>
   <div class="schematic-tools">
    <button type="button" class="small alt" data-schematic-action="out" aria-label="Zoom out" title="Zoom out">−</button>
    <button type="button" class="small alt" data-schematic-action="in" aria-label="Zoom in" title="Zoom in">+</button>
    <button type="button" class="small alt" data-schematic-action="fit" aria-label="Fit schematic to width" title="Fit schematic to width">Fit</button>
    <span class="schematic-zoom" aria-live="polite" aria-label="Current zoom">100%</span>
    <button type="button" class="small alt" data-schematic-action="fullscreen" aria-label="Fullscreen" aria-pressed="false" title="Fullscreen">Fullscreen</button>
   </div>
  </div>
  <div class="schematic-stage" data-schematic-stage tabindex="0" aria-label="Scrollable circuit schematic">
   <div class="schematic-canvas">${drawing}</div>
  </div>
  <div class="schematic-info" data-schematic-info role="status" aria-live="polite">
   <p class="schematic-hint">Select a component or node label to inspect its connections. Use + / − to zoom, then scroll to pan.</p>
  </div>
 </div>`;
}
function schematicContextLocked(ctx){
 if(ctx?.locked)return true;
 if(user?.staff)return false;
 return isExamLocked(lab);
}
function schematicNodeInfo(ctx,node){
 const locked=schematicContextLocked(ctx),sim=ctx?.simulation,hideValues=locked||!!sim?.redacted;
 const elements=ctx?._elements||{};
 const connections=[];
 Object.values(elements).forEach(el=>{
  const labels=schematicPinLabels(el.name,el.nodes.length,el.kind);
  el.nodes.forEach((n,i)=>{if(n===node)connections.push(`${el.name} · ${labels[i]||'Pin '+(i+1)}`)});
 });
 let valueHtml;
 if(hideValues){
  valueHtml='<p class="sm schematic-hidden-note">Exam mode: DC operating point values are hidden.</p>';
 }else{
  let value=null;
  if(node==='0')value=0;
  else if(sim?.nodes&&Object.prototype.hasOwnProperty.call(sim.nodes,node))value=sim.nodes[node];
  valueHtml=value!=null?`<div class="schematic-node-value"><span>DC operating point</span><b>${fmt(value)} V</b></div>`:'<p class="sm">No DC operating point value is available for this node.</p>';
 }
 return `<div class="schematic-info-head"><b>Node ${esc(node==='0'?'0 (GND)':node)}</b><button type="button" class="text small" data-schematic-dismiss>Clear</button></div>${valueHtml}${connections.length?`<div class="schematic-connections"><small>Connected pins</small><div class="pin-list">${connections.map(c=>`<span class="pin-chip static">${esc(c)}</span>`).join('')}</div></div>`:''}`;
}
function schematicElementInfo(ctx,name,nodes,kindHint){
 const locked=schematicContextLocked(ctx),sim=ctx?.simulation,hideValues=locked||!!sim?.redacted;
 const info=ctx?._elements?.[String(name).toUpperCase()]||null;
 const nodeList=nodes?.length?nodes:(info?.nodes||[]);
 const kind=info?.kind||kindHint||String(name)[0];
 const labels=schematicPinLabels(name,nodeList.length,kind);
 const pinsHtml=nodeList.map((node,i)=>{
  const label=labels[i]||('Pin '+(i+1));
  const nodeLabel=node==='0'?'0 (GND)':node;
  let voltage='';
  if(!hideValues){
   let value=null;
   if(node==='0')value=0;
   else if(sim?.nodes&&Object.prototype.hasOwnProperty.call(sim.nodes,node))value=sim.nodes[node];
   if(value!=null)voltage=`<span class="pin-voltage">${fmt(value)} V DC</span>`;
  }
  return `<div class="pin-row"><span class="pin-name">${esc(label)}</span><button type="button" class="pin-chip" data-schematic-node="${esc(node)}">${esc(nodeLabel)}</button>${voltage}</div>`;
 }).join('');
 let meta='';
 if(!hideValues){
  meta=`<span class="pill">${esc(elementKindLabel(kind))}</span>`;
  if(info?.value)meta+=`<span class="sm schematic-value">${esc(info.value)}</span>`;
 }
 let extra='';
 if(hideValues){
  extra='<p class="sm schematic-hidden-note">Exam mode: operating-point values and device regions are hidden.</p>';
 }else{
  const device=Array.isArray(sim?.ee?.devices)?sim.ee.devices.find(d=>String(d.name).toUpperCase()===String(name).toUpperCase()):null;
  if(device){
   const region=String(device.region||'Unknown');
   const regionClass=/active/i.test(region)&&!/reverse/i.test(region)?'inside':/cutoff/i.test(region)?'outside':'borderline';
   const values=[];
   if(device.vbe!=null)values.push('Vbe '+fmt(device.vbe)+' V');
   if(device.vce!=null)values.push('Vce '+fmt(device.vce)+' V');
   if(device.vgs!=null)values.push('Vgs '+fmt(device.vgs)+' V');
   if(device.vds!=null)values.push('Vds '+fmt(device.vds)+' V');
   extra=`<div class="schematic-region"><span class="sm">DC operating region</span><span class="pill ${regionClass}">${esc(region)}</span>${values.length?`<span class="sm">${values.map(esc).join(' · ')}</span>`:''}</div>`;
  }else if(kind==='Q'||kind==='M'){
   extra='<p class="sm">No active-device operating region was reported for this component.</p>';
  }
 }
 return `<div class="schematic-info-head"><b>${esc(name)}</b><div class="row schematic-info-meta">${meta}<button type="button" class="text small" data-schematic-dismiss>Clear</button></div></div>${extra}<div class="schematic-connections"><small>Pin connections</small><div class="pin-list">${pinsHtml}</div></div>`;
}
function closeSchematicFullscreen(except=null){
 document.querySelectorAll('.schematic-viewer.is-fullscreen').forEach(viewer=>{
  if(viewer===except)return;
  viewer.classList.remove('is-fullscreen');
  const btn=viewer.querySelector('[data-schematic-action="fullscreen"]');
  if(btn){btn.textContent='Fullscreen';btn.setAttribute('aria-pressed','false');btn.setAttribute('aria-label','Fullscreen')}
 });
 if(!document.querySelector('.schematic-viewer.is-fullscreen'))document.body?.classList.remove('schematic-fullscreen-open');
}
function toggleSchematicFullscreen(viewer){
 const open=!viewer.classList.contains('is-fullscreen');
 if(open)closeSchematicFullscreen(viewer);
 viewer.classList.toggle('is-fullscreen',open);
 if(open)document.body?.classList.add('schematic-fullscreen-open');
 else if(!document.querySelector('.schematic-viewer.is-fullscreen'))document.body?.classList.remove('schematic-fullscreen-open');
 const btn=viewer.querySelector('[data-schematic-action="fullscreen"]');
 if(btn){
  btn.textContent=open?'Exit fullscreen':'Fullscreen';
  btn.setAttribute('aria-pressed',open?'true':'false');
  btn.setAttribute('aria-label',open?'Exit fullscreen':'Fullscreen');
 }
 if(open){
  const stage=viewer.querySelector('[data-schematic-stage]');
  if(stage){stage.scrollLeft=0;stage.scrollTop=0;stage.focus?.()}
 }
}
document.addEventListener('keydown',event=>{
 if(event.key!=='Escape')return;
 const open=document.querySelector('.schematic-viewer.is-fullscreen');
 if(!open)return;
 closeSchematicFullscreen();
});
function bindSchematicViewers(root,context={}){
 const scope=root||document;
 if(!scope?.querySelectorAll)return;
 scope.querySelectorAll('.schematic-viewer').forEach(viewer=>{
  if(viewer.dataset.schematicBound==='1')return;
  viewer.dataset.schematicBound='1';
  const netlist=context.netlist??lab?.netlist??'';
  const simulation=context.simulation??lab?.simulation??null;
  const baseCtx={netlist,simulation,locked:!!context.locked,_elements:netlistElementInfo(netlist)};
  const stage=viewer.querySelector('[data-schematic-stage]');
  const canvas=viewer.querySelector('.schematic-canvas');
  const zoomLabel=viewer.querySelector('.schematic-zoom');
  const info=viewer.querySelector('[data-schematic-info]');
  const defaultHint=info?.innerHTML||'';
  let zoom=100;
  const applyZoom=next=>{
   if(!stage||!canvas)return;
   const previous=zoom;
   zoom=Math.max(50,Math.min(400,Math.round(next)));
   if(zoom===previous)return;
   const ratioX=stage.scrollWidth>stage.clientWidth?(stage.scrollLeft+stage.clientWidth/2)/stage.scrollWidth:.5;
   const ratioY=stage.scrollHeight>stage.clientHeight?(stage.scrollTop+stage.clientHeight/2)/stage.scrollHeight:.5;
   canvas.style.width=zoom+'%';
   if(zoomLabel)zoomLabel.textContent=zoom+'%';
   requestAnimationFrame(()=>{
    if(!stage.isConnected)return;
    if(stage.scrollWidth>stage.clientWidth)stage.scrollLeft=Math.max(0,ratioX*stage.scrollWidth-stage.clientWidth/2);
    if(stage.scrollHeight>stage.clientHeight)stage.scrollTop=Math.max(0,ratioY*stage.scrollHeight-stage.clientHeight/2);
   });
  };
  const resetZoom=()=>{
   zoom=100;if(canvas)canvas.style.width='100%';if(zoomLabel)zoomLabel.textContent='100%';
   if(stage){stage.scrollLeft=0;stage.scrollTop=0}
  };
  if(canvas)canvas.style.width='100%';
  viewer.querySelectorAll('[data-schematic-action]').forEach(btn=>{
   btn.addEventListener('click',event=>{
    event.preventDefault();
    const action=btn.dataset.schematicAction;
    if(action==='in')applyZoom(zoom+25);
    else if(action==='out')applyZoom(zoom-25);
    else if(action==='fit')resetZoom();
    else if(action==='fullscreen')toggleSchematicFullscreen(viewer);
   });
  });
  const clearSelection=()=>{
   viewer.querySelectorAll('.schematic-selected').forEach(x=>x.classList.remove('schematic-selected'));
   viewer.querySelectorAll('.schematic-node-selected').forEach(x=>x.classList.remove('schematic-node-selected'));
  };
  const showElementInfo=el=>{
   clearSelection();
   el.classList.add('schematic-selected');
   const name=el.dataset.element||'Component';
   const nodes=(el.dataset.nodes||'').trim().split(/\s+/).filter(Boolean);
   if(info)info.innerHTML=schematicElementInfo(baseCtx,name,nodes,el.dataset.kind||String(name)[0]);
  };
  const showNodeInfo=node=>{
   clearSelection();
   viewer.querySelectorAll('.schematic-node-label').forEach(t=>{if(t.dataset.schematicNode===node)t.classList.add('schematic-node-selected')});
   if(info)info.innerHTML=schematicNodeInfo(baseCtx,node);
  };
  const nodeNames=new Set();
  Object.values(baseCtx._elements).forEach(el=>el.nodes.forEach(n=>nodeNames.add(n)));
  viewer.querySelectorAll('[data-element]').forEach(el=>{
   const name=el.dataset.element||'';
   const nodes=(el.dataset.nodes||'').trim().split(/\s+/).filter(Boolean);
   nodes.forEach(n=>nodeNames.add(n));
   el.classList.add('schematic-part');
   if(!el.getAttribute('tabindex'))el.setAttribute('tabindex','0');
   if(!el.getAttribute('role'))el.setAttribute('role','button');
   const labels=schematicPinLabels(name,nodes.length,el.dataset.kind||String(name)[0]);
   if(!el.getAttribute('aria-label'))el.setAttribute('aria-label',name+': '+nodes.map((n,i)=>(labels[i]||'Pin '+(i+1))+' '+n).join(', '));
   el.addEventListener('keydown',event=>{
    if(event.key==='Enter'||event.key===' '){event.preventDefault();showElementInfo(el)}
   });
  });
  if(canvas){
   canvas.querySelectorAll('svg text').forEach(text=>{
    const raw=(text.textContent||'').trim();
    if(!raw||!nodeNames.has(raw)||text.closest('[data-element]'))return;
    text.classList.add('schematic-node-label');
    text.dataset.schematicNode=raw;
    text.setAttribute('tabindex','0');
    text.setAttribute('role','button');
    text.setAttribute('aria-label','Node '+raw);
    text.addEventListener('keydown',event=>{
     if(event.key==='Enter'||event.key===' '){event.preventDefault();showNodeInfo(raw)}
    });
   });
  }
  viewer.addEventListener('click',event=>{
   const target=event.target;
   if(!target?.closest)return;
   if(target.closest('[data-schematic-dismiss]')){
    event.preventDefault();clearSelection();if(info)info.innerHTML=defaultHint;return;
   }
   const nodeLabel=target.closest('.schematic-node-label');
   if(nodeLabel){event.preventDefault();showNodeInfo(nodeLabel.dataset.schematicNode);return;}
   const nodeButton=target.closest('[data-schematic-node]');
   if(nodeButton){event.preventDefault();showNodeInfo(nodeButton.dataset.schematicNode);return;}
   const part=target.closest('[data-element]');
   if(part){event.preventDefault();showElementInfo(part);}
  });
 });
}
