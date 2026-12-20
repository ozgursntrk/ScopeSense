const $=id=>document.getElementById(id), val=id=>$(id)?.value??'', esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])), fmt=n=>n==null?'—':Number(n.toPrecision(5)).toString(), units={dc:'V',vpp:'V',offset:'V',rms:'V',frequency:'Hz',period:'s',phase:'°',gain:'dB',noise:'V',thd:'%',vdiv:'V/div',sdiv:'s/div'};
const brand=`<svg viewBox="0 0 40 40" aria-hidden="true"><rect width="40" height="40" rx="12" fill="#008475"/><path d="M5 21h7l4-12 7 22 5-15 2 5h5" fill="none" stroke="white" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/></svg>ScopeSense`;
let user=JSON.parse(sessionStorage.getItem('account')||'null'), lab,items,tab=0,timer,waiting=0,azure=false;
function toast(s){$('toast').textContent=s;clearTimeout(timer);timer=setTimeout(()=>$('toast').textContent='',5000)}
window.onunhandledrejection=e=>toast(e.reason?.message||'Request failed');
async function api(route,body,blob=false){
 let form=body instanceof FormData,headers=user?{Authorization:'Bearer '+user.token}:{};
 if(!form)headers['Content-Type']='application/json';
 let late=false,t=setTimeout(()=>{late=true;waiting++;$('busy').hidden=false},350);
 try{
  let res=await fetch('/api/'+route+'/',{method:body?'POST':'GET',headers,body:form?body:JSON.stringify(body)});
  if(res.status===401&&user){logout();throw Error('Session expired. Please sign in again.')}
  if(res.ok&&blob)return await res.blob();
  let data=await res.json().catch(()=>({detail:'Could not process the request. Check the file and retry.'}));
  if(!res.ok)throw Error(data.detail||'Request failed');return data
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
 $('header').innerHTML='';
 $('main').innerHTML=`<section class="login"><div class="screen"><div class="brand">${brand}</div><div><div class="tag">Analog electronics lab</div><h1>From circuit to signal.</h1><p>Simulate your circuit, check a measurement and investigate the difference.</p></div><canvas id="hero"></canvas><div class="spread"><small>RC low-pass · 1 kHz</small><div class="row"><span class="legend">Output</span><span class="legend orange">Input</span></div></div></div>
 <form id="signin"><h1>Sign in</h1><p>Choose a workspace to get started.</p><div class="switch"><button type="button" id="student" onclick="selectWorkspace('student')" class="active">Student</button><button type="button" id="instructor" onclick="selectWorkspace('instructor')">Instructor</button></div>
 ${field('Username','username','student','text','autocomplete="username" required')}${field('Password','password','','password','autocomplete="current-password" required')}<button>Open workspace →</button><div class="note"><b>Local demo</b><br>Use <code>Scope471!</code> with either role. All experiment data stays on this computer by default.</div></form></section>`;
 $('signin').onsubmit=async e=>{e.preventDefault();user=await api('login',{username:val('username'),password:val('password')});sessionStorage.setItem('account',JSON.stringify(user));await start()};
 const line=(a,p)=>Array.from({length:501},(_,i)=>[.003*i/500,a*Math.sin(6*Math.PI*i/500+p)]);
 plot('hero',line(.84673,-.561),line(1,0))
}
function selectWorkspace(r){$('username').value=r;for(let n of ['student','instructor'])$(n).classList.toggle('active',n===r)}
function logout(){clearImportSession();currentAssignment=null;sessionStorage.removeItem('account');user=null;lab=null;login()}
async function start(){
 if(!user)return login();
 $('header').innerHTML=`<div class="top"><div class="spread"><button class="brand" onclick="currentAssignment=null;home()">${brand}</button><div class="row"><span class="sub">${esc(user.name)}</span><span class="pill">${user.staff?'Instructor':'Student'}</span><button class="alt small" onclick="logout()">Sign out</button></div></div></div>`;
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
}
async function home(){
 const res=await api('labs');items=res.items;azure=res.azure;lab=null;currentAssignment=null;clearTransientState();
 $('main').innerHTML=`<div class="spread"><div><div class="tag">EE 471 &nbsp; / &nbsp; Analog electronics</div><h1>${user.staff?'Teaching workspace':'My experiments'}</h1><p>${user.staff?esc(res.weekly):'Choose an experiment to open your lab bench.'}</p></div>${user.staff?'<button onclick="studio()">＋ New experiment</button>':''}</div><div class="row filters gap"><input aria-label="Filter experiments" placeholder="Search topics or courses" oninput="filterLibrary()" id="findLab"><select id="labGroup" aria-label="Course" onchange="filterLibrary()"><option value="">All courses</option><option value="İYTE">İYTE EE315</option><option value="MIT">MIT</option><option value="UC Berkeley">UC Berkeley</option><option value="CU Boulder">CU Boulder</option><option value="Kansas">Kansas</option><option value="_">Other labs</option></select><small id="showing"></small><button class="alt small" onclick="validation()">Validation results</button></div><div class="grid gap">${items.map((o,i)=>{const isGroup=o.kind==='assignment';const total=Math.max(1,o.count||0);const pct=o.count?Math.round(100*(o.done||0)/total):0;const locked=!user.staff&&isExpectedHidden(o);return `<section class="card experiment" data-idx="${i}"><div class="spread"><div class="tag">${esc(o.course||'Lab '+String(i+1).padStart(2,'0'))}${isGroup?' · '+o.section_count+' sections':''}</div><div class="row" style="gap:6px">${o.mode==='exam'?modeBadge(o):''}<span class="pill">${user.staff?(o.published?'Published':(o.archived?'Archived':'Draft')):o.submitted_at?'Submitted':(o.count&&o.done>=o.count)?'Complete':o.done?'In progress':'Ready'}</span></div></div><div class="miniwrap">${locked?'<div class="sm" style="color:#b5cbd7;padding:28px 6px;text-align:center">Exam mode · Reference hidden</div>':'<canvas class="mini" id="mini'+i+'" aria-label="Reference waveform"></canvas>'}</div><h2>${esc(o.title)}</h2><p>${esc(o.summary)}</p>${user.staff?`<small>${o.stats.students.length} students · ${o.stats.hints} help steps${isGroup?' · '+o.approved_count+'/'+o.section_count+' approved':''}</small>`:`<div><small>${isGroup?(o.done_sections||0)+'/'+o.section_count+' sections · ':''}${o.done||0} / ${o.count||0} measurements ${o.fault?' · '+esc(o.fault):''}</small><div class="stripe"><div style="width:${pct}%"></div></div></div>`}<button onclick="${isGroup?'openAssignment('+o.id+')':'openLab('+o.id+')'}">${user.staff?(isGroup?'Manage lab':'View results'):o.done?'Resume lab':'Open lab'} →</button></section>`}).join('')}</div>${items.length?'':'<p>No published labs yet.</p>'}`;
 items.forEach((o,i)=>{if(o.mini?.length)plot('mini'+i,o.mini,[],false,true)});filterLibrary()
}
function filterLibrary(){
 const text=val('findLab').trim().toLowerCase(),grp=val('labGroup');let count=0;
 for(let card of document.querySelectorAll('.experiment')){
 const o=items[card.dataset.idx];let match=(grp==='_'?!o.course:(o.course||'').startsWith(grp))&&[o.course,o.title,o.summary].join(' ').toLowerCase().includes(text);
 card.style.display=match?'':'none';if(match){count++;card.querySelector('canvas')?.redraw?.()}
 }
 $('showing').textContent=count+' of '+items.length+' experiments'
}
async function openLab(id,next=0){clearTransientState();lab=await api('labs/'+id);tab=next;bench();window.scrollTo(0,0)}
function bench(){
 if(typeof recorder!=='undefined' && recorder?.state==='recording')recorder.stop();
 const names=user.staff?['Class results','Review & edit']:['Measurements','Pre-lab','Oscilloscope','Circuit & Bode','Lab assistant','Report'];
 const examNote=!user.staff&&isExamLocked(lab)?`<div class="note warn gap"><b>Exam mode active</b> · ${lab.policy.hide_expected?'Expected values, error percentages, and reference plots are hidden until your instructor releases results. ':''}${lab.policy.ai_mode==='disabled'?'AI assistant and hints are disabled.':`Conceptual hints only (max ${lab.policy.max_hints}).`}${lab.policy.max_attempts?` Attempt limit: ${lab.policy.max_attempts} per item.`:''}${lab.submitted_at?' <b>Submitted.</b>':''}</div>`:'';
 $('main').innerHTML=`<button class="text" onclick="home()">← All experiments</button><div class="spread"><h1>${esc(lab.title)}</h1><div class="row">${modeBadge(lab)}<span class="pill">${fmt(lab.simulation.frequency)} Hz · ${esc(lab.simulation.output)}</span></div></div><p>${esc(lab.summary)}</p>${examNote}${lab.course?'<details><summary>'+esc(lab.course)+' · Model assumptions</summary><p>'+esc(lab.source)+'</p></details>':''}<div class="tabs">${names.map((n,i)=>`<button class="${tab===i?'active':''}" onclick="tab=${i};bench()">${n}</button>`).join('')}</div><div id="content"></div>`;
 document.querySelector('.tabs .active')?.scrollIntoView({block:'nearest',inline:'nearest'});
 (user.staff?[results,()=>studio(lab)]:[measure,prelab,scopePanel,circuitPanel,chat,report])[tab]()
}
