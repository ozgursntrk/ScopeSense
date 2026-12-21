const show=html=>$('content').innerHTML=html;
const section=(title,body)=>`<div class="card"><h2>${title}</h2>${body}</div>`;
const list=arr=>`<ol>${arr.map(v=>'<li>'+esc(v)+'</li>').join('')}</ol>`;
const badge=r=>r?(r.status==='recorded'?'<span class="pill">Recorded</span>':`<span class="${r.status}">${r.status}${r.error==null?'':' · '+fmt(r.error)+'%'}</span>`):'<small>Pending</small>';
function measure(){
 const a=lab.analysis,ref=lab.simulation,hide=isExpectedHidden(lab),locked=isExamLocked(lab);
 const canExplore=!locked||lab.policy?.allow_exploration;
 show(`<div class="cols"><div>${section('Measurement log',`<p>Type a reading, then press Enter or Check. SI prefixes such as mV and kHz are accepted.${locked&&lab.policy?.max_attempts?' Max '+lab.policy.max_attempts+' attempts per reading.':''}</p><div class="table"><table><tr><th>Quantity</th>${hide?'':'<th>Expected</th>'}<th>Reading</th><th>Result</th></tr>${lab.readings.map((r,i)=>`<tr><td><b>${esc(r.label)}</b><br><small>${hide?(r.frequency?'at '+fmt(r.frequency)+' Hz':units[r.metric]):`±${r.tolerance}%${r.absolute?' or '+r.absolute+' '+units[r.metric]:''}${r.frequency?' · at '+fmt(r.frequency)+' Hz':''}`}</small></td>${hide?'':`<td>${fmt(r.expected??ref[r.metric])} ${units[r.metric]}</td>`}<td><input aria-label="${esc(r.label)}" id="v${i}" placeholder="${units[r.metric]}" value="${lab.values[i]?.value??''}" onkeydown="if(event.key==='Enter')check(${i})"><button type="button" class="text small" id="checkBtn${i}" onclick="check(${i},this)">Check</button></td><td id="badge${i}">${badge(lab.values[i])}</td></tr>`).join('')}</table></div><div id="advice"></div><details><summary>Recent attempts</summary><div id="hist"></div></details>`)}</div>
 <div>${hide?(a.wave?.length?screen('wave','Recorded waveform','').replace('ngspice','Recorded'):''):screen('wave','Output waveform',a.wave?.length?'Measured':ref.drive?'Input':'')}${section('Circuit under test',`${schematicViewerHtml(lab.svg,{label:'Circuit under test'})}<small>Matching labels are connected. Node 0 is ground. Use Fullscreen for a larger view.</small><div class="actions"><button type="button" class="alt small" onclick="download('png','diagram')">Download PNG</button></div><pre>${esc(lab.netlist)}</pre>${canExplore?`<button class="alt small" onclick="tab=3;currentAssignment?switchAssignmentTab(3):bench()">Explore circuit →</button>`:''}`)}</div></div>`);
 bindSchematicViewers($('content'),labSchematicContext());
 if(!hide)plot('wave',ref.wave,a.wave?.length?a.wave:ref.drive||[]);else if(a.wave?.length)plot('wave',a.wave,[]);
 historyList()
}
function historyList(){$('hist').innerHTML=lab.history.map(m=>`<p class="sm">${esc(lab.readings[m.idx].label)} · ${fmt(m.value)} ${badge(m)} <small>${new Date(m.created).toLocaleString()}</small></p>`).join('')||'<p>No readings yet.</p>'}
async function check(i,btn){
 const badgeEl=$('badge'+i);
 try{
  if(badgeEl)badgeEl.innerHTML='<small>Checking…</small>';
  setButtonBusy(btn,true,'Checking…');
  let r=await act('measure',{idx:i,value:val('v'+i)});lab.values[i]=r;
  if($('badge'+i))$('badge'+i).innerHTML=badge(r);
  lab.history.unshift({...r,idx:i,created:new Date()});if($('hist'))historyList();
  if(typeof currentAssignment!=='undefined'&&currentAssignment){
   const s=currentAssignment.sections.find(x=>x.id===currentAssignment.active_section_id);
   if(s){
    s.done=Object.keys(lab.values).length;s.completed=s.count>0&&s.done>=s.count;
    const pill=$('secPill'+s.id);
    if(pill){pill.textContent=s.done+'/'+s.count;pill.className='pill'+(s.completed?' inside':'')}
    const bar=$('assignProgress');
    if(bar){
     const td=currentAssignment.sections.reduce((acc,x)=>acc+(x.done||0),0);
     const tc=Math.max(1,currentAssignment.sections.reduce((acc,x)=>acc+(x.count||0),0));
     bar.style.width=Math.round(100*td/tc)+'%'
    }
   }
  }
  if(r.status==='recorded'){
   if($('advice'))$('advice').innerHTML=`<div class="note gap">${esc(lab.readings[i].label)} · reading recorded (${r.attempts}${r.max_attempts?' / '+r.max_attempts:''} attempts). Results will be shown once released.</div>`;
   return;
  }
  if($('advice'))$('advice').innerHTML=`<div class="note gap ${r.advice.length?'warn':''}">${esc(lab.readings[i].label)} · acceptable range ${fmt(r.expected-r.limit)} to ${fmt(r.expected+r.limit)} ${units[lab.readings[i].metric]}${r.advice.length?list(r.advice):''}</div>`
 }catch(e){
  if($('badge'+i))$('badge'+i).innerHTML=`<small class="outside">${esc(e.message)}</small>`;else toast(e.message);
 }finally{
  setButtonBusy(btn,false);
 }
}
function prelab(){
 const plan=(lab.config.steps||[]).map(s=>(s.page?'p. '+s.page+' · ':'')+s.title);
 const locked=isExamLocked(lab),aiOff=locked&&lab.policy?.ai_mode==='disabled';
 const maxH=locked?Math.min(lab.policy?.max_hints??1,2):3;
 show(`${plan.length?section('Lab procedure',list(plan)):''}${lab.config.discussion?.length?section('Discussion · ungraded',list(lab.config.discussion)):''}<div class="cols"><div>${lab.questions.map((q,i)=>{let p=lab.progress[i]||{};const hintAllowed=!aiOff&&maxH>0&&(locked?(p.level||0)<maxH:(p.value!=null&&!p.correct&&(p.level||0)<3));return section((i+1)+'. '+esc(q.text),`<div class="row"><div class="grow">${field('Answer ('+q.unit+')','answer'+i,p.value??'')}</div><button type="button" class="gap" onclick="answer(${i},'answer',this)">Submit</button></div>${locked?(p.submitted?'<span class="pill">Recorded'+(p.attempts?' · '+p.attempts+(lab.policy?.max_attempts?'/'+lab.policy.max_attempts:''):'')+'</span>':''):(p.correct?'<span class="inside">Correct</span>':p.value!=null?'<span class="outside">Try again</span>':'')}${(p.help||[]).map((s,j)=>`<div class="note gap"><b>${locked?'Conceptual hint '+(j+1):['Concept','Method','Solution'][j]}</b><br>${esc(s)}</div>`).join('')}${hintAllowed?`<button type="button" class="alt gap" onclick="answer(${i},'hint',this)">${locked?'Conceptual hint ('+(p.level||0)+'/'+maxH+')':['Concept hint','Method hint','Show solution'][p.level||0]}</button>`:''}<div id="prelabMsg${i}" role="alert"></div>`)}).join('')||'<p>No pre-lab questions for this experiment.</p>'}</div>${section('Lab notes',`<p class="wrap">${esc(lab.source||lab.summary)}</p><pre>${esc(lab.netlist)}</pre>`)}</div>`)
}
async function answer(i,a,btn){
 try{
  setButtonBusy(btn,true,a==='hint'?'Loading hint…':'Checking…');
  lab.progress[i]=await act(a,{idx:i,value:val('answer'+i)});prelab();
 }catch(e){
  const msg=$('prelabMsg'+i);
  if(msg)msg.innerHTML=`<div class="note warn sm">${esc(e.message)}</div>`;else toast(e.message);
 }finally{setButtonBusy(btn,false)}
}
let pictureFile;
function scopePanel(){
 const hide=isExpectedHidden(lab);
 show(`<div class="cols"><div>${hide?screen('wave','Recorded waveform','').replace('ngspice','Recorded'):screen('wave')}<div id="analysis"></div></div> <div>
 ${section('Capture a trace',`<p>${isExamLocked(lab)&&!lab.policy?.allow_photo_metrics?'Exam capture-only mode: upload a photo as evidence and enter your own oscilloscope readings manually.':'Use a straight-on photo, a scope PNG, or a CSV with seconds and volts in the first two columns.'}</p><input type="file" id="photo" accept="image/*,.csv" onchange="loadScope(this.files[0])"><div id="review"></div>`)}${typeof bodeStudioLauncherHtml==='function'?bodeStudioLauncherHtml():''}</div></div>`);
 analysis(lab.analysis)
}
function analysis(a){
 const hide=isExpectedHidden(lab);
 if(!hide&&lab.simulation?.wave)plot('wave',lab.simulation.wave,a.wave||[]);else if(a.wave?.length)plot('wave',a.wave,[]);
 $('analysis').innerHTML=a.capture_only?`<div class="card gap"><div class="tag">${esc(a.origin||'Capture')} · Exam evidence</div><h2>Capture recorded</h2><p>Automatic trace metrics and reference comparison are hidden in Exam mode.</p></div>`:a.label?`<div class="card gap"><div class="tag">${esc(a.origin||'Preview')} · Signal check</div><h2>${esc(a.label)}</h2>${a.warning?'<div class="note warn">'+esc(a.warning)+'</div>':''}${a.capture?`<p>${esc(a.capture.channel)} · ${esc(a.capture.style)} · ${Math.round(a.capture.coverage*100)}% coverage${a.capture.quality?` · <span class="pill ${a.capture.quality==='High'?'inside':a.capture.quality==='Medium'?'borderline':'outside'}">${esc(a.capture.quality)} confidence (${Math.round((a.capture.confidence||0)*100)}%)</span>`:''}</p>${a.capture.suggestions?.length?'<div class="note warn sm">'+list(a.capture.suggestions)+'</div>':''}`:''}${tiles(a.metrics)}${list(a.advice)}<small>Phase refers to a sine at capture start. THD uses up to 10 harmonics. Noise is residual RMS.</small>${a.model?`<p class="sm">Synthetic CNN · ${esc(a.model.label)} · ${Math.round(a.model.confidence*100)}% confidence</p>`:''}${a.grid?'<p>Estimated horizontal divisions: '+a.grid+'</p>':''}</div>`:a.status==='recorded'&&a.metrics?`<div class="card gap"><div class="tag">${esc(a.origin||'Capture')} · Recorded</div><h2>Capture recorded</h2>${tiles(a.metrics)}</div>`:'<div class="card gap"><p>Upload a capture to record your trace.</p></div>'
}
let scopeReadings={};
function applyChannel(){
 const c=val('channel'),s=scopeReadings;
 for(let k of ['vdiv','vpp','frequency','offset','rms'])$('s'+k).value=(c==='yellow'?s[k]:c==='cyan'?s[k+'2']:null)??'';
 $('grounded').checked=false
}
async function loadScope(file){
 if(!file)return;
 if(file.name.toLowerCase().endsWith('.csv')){
  if($('review'))$('review').innerHTML=inlineLoadingHtml('Reading waveform CSV…');
  try{lab.analysis=await act('csv',formData(file));if($('review'))$('review').innerHTML='';analysis(lab.analysis);}
  catch(e){if($('review'))$('review').innerHTML=`<div class="note warn">${esc(e.message)}</div>`;else toast(e.message)}
  return;
 }
 scopeReadings={};pictureFile=file;
 if(isExamLocked(lab)&&!lab.policy?.allow_photo_metrics){
  $('review').innerHTML=`<img class="gap" alt="Scope capture" src="${URL.createObjectURL(file)}"><div id="panel"></div><p class="sm" id="readstatus">Exam capture-only mode: enter the oscilloscope values you read yourself.</p><div class="pair">${['vdiv','sdiv','vpp','frequency','rms','offset'].map(k=>field(k+' ('+units[k]+')','s'+k,'','number','step="any"')).join('')}</div><button type="button" onclick="confirmScreen(false,this)">Record manual readings</button>`;
  try{const d=await act('read',formData(file));if(pictureFile!==file||!$('readstatus'))return;$('readstatus').textContent=d.message;$('panel').innerHTML='<details open><summary>Captured screen · '+esc(d.style)+'</summary><img alt="Instrument display" src="data:image/png;base64,'+d.preview+'"></details>'}catch(e){}
  return;
 }
 $('review').innerHTML=`<img class="gap" alt="Scope capture" src="${URL.createObjectURL(file)}"><div id="panel"></div><label>Trace color<select id="channel" onchange="applyChannel()"><option>yellow</option><option>cyan</option><option>green</option><option>magenta</option></select></label><p class="sm" id="readstatus">Reading display locally…</p><div class="pair">${['vdiv','sdiv','vpp','frequency','rms','offset'].map(k=>field(k+' ('+units[k]+')','s'+k,'','number','step="any"')).join('')}</div><button type="button" onclick="confirmScreen(false,this)">Confirm readings</button><details open><summary>Extract waveform</summary><div class="pair">${field('Horizontal div','divx',10)}${field('Vertical div','divy',8)}</div>${field('Zero line from top (%)','zero',50)}<label class="row"><input id="grounded" type="checkbox">I verified the zero line for DC and RMS</label>${field('Optional crop · left, top, right, bottom (%)','crop','','text','placeholder="0, 0, 100, 100"')}<button type="button" class="alt" onclick="confirmScreen(true,this)">Extract &amp; compare</button></details><details><summary>Two-channel gain and phase</summary><p class="sm">Use the same timebase and crop as above. Supports any two distinct trace colors (yellow, cyan, green, magenta). This check runs without saving.</p><div class="pair"><label>Input channel<select id="signalInput"><option value="yellow" selected>yellow</option><option value="cyan">cyan</option><option value="green">green</option><option value="magenta">magenta</option></select></label><label>Output channel<select id="signalOutput"><option value="yellow">yellow</option><option value="cyan" selected>cyan</option><option value="green">green</option><option value="magenta">magenta</option></select></label>${field('Input V/div','ch1V','','number','step="any"')}${field('Output V/div','ch2V','','number','step="any"')}${field("Input Vpp · optional","yellowPP","","number",'step="any"')}${field("Output Vpp · optional","cyanPP","","number",'step="any"')}</div><button type="button" onclick="transferPair(this)">Measure transfer</button><div id="dualResult"></div></details>`;
 try{const d=await act('read',formData(file));if(pictureFile!==file||!$('readstatus'))return;scopeReadings=d;applyChannel();$('ch1V').value=d.vdiv??'';$('ch2V').value=d.vdiv2??'';$('yellowPP').value=d.vpp??'';$('cyanPP').value=d.vpp2??'';$('ssdiv').value=d.sdiv??'';$('divx').value=d.divx;$('divy').value=d.divy;$('readstatus').textContent=d.message;$('readstatus').className=d.message.includes('curve')||d.message.includes('conflict')?'note warn':'sm';$('panel').innerHTML='<details open><summary>Detected panel · '+esc(d.style)+'</summary><img alt="Corrected instrument display" src="data:image/png;base64,'+d.preview+'"><small>Manual crop uses the original photo.</small></details>'}catch(e){if($('readstatus'))$('readstatus').textContent='Readout unavailable. Enter the displayed values manually.'}
}
async function transferPair(btn){
 const opts={input:val('signalInput'),output:val('signalOutput'),vdiv:val('ch1V'),vdiv2:val('ch2V'),vpp:val('yellowPP'),vpp2:val('cyanPP'),sdiv:val('ssdiv'),divx:val('divx'),divy:val('divy')};
 if(val('crop'))opts.crop=val('crop').split(',').map(Number);
 if($('dualResult'))$('dualResult').innerHTML=inlineLoadingHtml('Measuring transfer response…');
 const file=pictureFile;
 try{
 setButtonBusy(btn,true,'Measuring…');
 let r=await act('transfer',formData(file,{options:JSON.stringify(opts)}));
 if(file!==pictureFile||!$('dualResult'))return;
 $('dualResult').innerHTML=tiles(r,['gain','phase','frequency','period'])+'<p>'+esc(r.input.channel)+' '+fmt(r.input_vpp)+' Vpp → '+esc(r.output.channel)+' '+fmt(r.output_vpp)+' Vpp · Confidence '+Math.round((r.confidence||0)*100)+'%</p>'+(r.warning?'<p class="note warn">'+esc(r.warning)+'</p>':'')+screen('pairWave','Aligned traces','Output').replace('ngspice','Input').replace('Transient · V','AC · normalized')+'<small>Shared time axis. Each trace is centered and divided by its own Vpp. Gain and phase refer to the shared fundamental.</small>';
 plot('pairWave',r.samples.map(([t,x])=>[t,x/r.input_vpp]),r.samples.map(([t,x,y])=>[t,y/r.output_vpp]))
 }catch(e){if($('dualResult'))$('dualResult').innerHTML=`<div class="note warn">${esc(e.message)}</div>`}
 finally{setButtonBusy(btn,false)}
}
async function confirmScreen(trace,btn){
 let opt={grounded:$('grounded').checked};for(let k of ['vdiv','sdiv','frequency','vpp','rms','offset'])if(val('s'+k)!=='')opt[k]=Number(val('s'+k));
 for(let k of ['divx','divy','zero','channel'])opt[k]=val(k);if(val('crop'))opt.crop=val('crop').split(',').map(Number);
 try{
  setButtonBusy(btn,true,trace?'Extracting…':'Saving…');
  let a=trace?await act('trace',formData(pictureFile,{options:JSON.stringify(opt)})):await act('confirm',opt);
  if(!a.warning)lab.analysis=a;analysis(a);toast(a.warning||'Capture saved')
 }catch(e){
  if($('readstatus')){$('readstatus').textContent=e.message;$('readstatus').className='note warn'}
  else toast(e.message);
 }finally{setButtonBusy(btn,false)}
}
function enlargeCircuit(drawing=lab.svg){
 const dlg=document.createElement('dialog');document.body.append(dlg);
 dlg.innerHTML='<button class="alt small" onclick="this.closest(\'dialog\').close()">Close</button><div class="schematic">'+drawing+'</div>';dlg.onclose=()=>dlg.remove();dlg.showModal()
}
function circuitPanel(){positions=lab.config.positions||{};
 const sim=lab.simulation,locked=isExamLocked(lab);
 if(locked&&!lab.policy?.allow_exploration){
  show(`<div class="cols"><div>${section('Measured Bode points',`<p>Reference AC curves and simulator exploration are disabled in Exam mode. You may still log your measured frequency response points.</p><div class="row"><div class="grow">${field('Frequency (Hz)','freq',lab.frequency,'number')}</div><div class="grow">${field('Measured gain (dB)','gain','','number','step="any"')}</div><button type="button" class="gap" onclick="addPoint(this)">Add point</button></div><div id="points" class="sm gap"></div>`)}</div><div>${section('Circuit under test',`${schematicViewerHtml(lab.svg,{label:'Circuit under test'})}<pre>${esc(lab.netlist)}</pre>`)}</div></div>${typeof bodeStudioHtml==='function'?bodeStudioHtml():''}`);
  if(typeof initBodeStudio==='function')initBodeStudio();
  bindSchematicViewers($('content'),labSchematicContext());
  $('points').textContent=(lab.bode||[]).map(([f,g])=>f+' Hz / '+g+' dB').join(' · ');
  return;
 }
 const band=sim.band,part=lab.netlist.match(/^R\w+/m)?.[0]||'V1',cur=lab.netlist.split('\n').find(l=>l.startsWith(part+' '))?.split(' ').at(-1);
 const experiments=`<div class="actions"><button class="text" onclick="displayResponse('time')">Time</button><button class="text" onclick="displayResponse('transfer')">X–Y transfer</button><button class="text" onclick="displayResponse('phase')">Phase</button></div><div id="signalView"></div>`;
 const bias=sim.nodes?section('DC operating point',`<div class="quad">${Object.entries(sim.nodes).map(([n,v])=>'<div class="tile"><small>'+esc(n)+'</small><b>'+fmt(v)+' V</b></div>').join('')}</div>`+eeSummaryHtml(sim)):'';
 const edges=band?`<p class="sm">Peak ${fmt(band.peak_db)} dB · −3 dB crossings in sweep: ${[band.low_hz,band.high_hz].filter(Boolean).map(f=>fmt(f)+' Hz').join(' / ')||'none'}</p>`:'';
 show(`<div class="cols"><div>${screen('ac','Bode magnitude','Measured',true)}${section('Frequency response',`${edges}<div class="row"><div class="grow">${field('Frequency (Hz)','freq',lab.frequency,'number')}</div><div class="grow">${field('Measured gain (dB)','gain','','number','step="any"')}</div><button type="button" class="gap" onclick="addPoint(this)">Add point</button></div><div id="points" class="sm"></div>`)}
 ${sim.drive?experiments:''}${screen('what','What-if response','Modified')}<div id="whatinfo"></div></div>
 <div>${bias}${section('What if…',`<p>Run a temporary change without updating the approved reference.</p><pre>${esc(lab.netlist)}</pre><div class="pair">${field('Component','part',part)}${field('SPICE value','newVal',cur)}</div><div class="actions"><button type="button" onclick="whatif(this)">Run ngspice</button>${lab.netlist.includes('VCM ')?'<button type="button" class="alt" onclick="cmrr(this)">Compare common mode</button>':''}</div><div id="cmrr"></div><label>Sweep values · use commas<input id="sweep" placeholder="1k, 2.2k, 4.7k"></label><button type="button" class="alt" onclick="runSweep(this)">Sweep component</button><div id="sweepList"></div>`)}
 ${section('Monte Carlo analysis',`<p>Estimate component spread for the approved circuit. Each resistor and BJT forward beta varies independently within a uniform range.</p>
 <div class="pair">${field('Resistance ± %','mcR',5,'number','min="0" max="50"')}${field('BJT beta ± %','mcB',20,'number','min="0" max="70"')}${field('Trials','mcN',32,'number','min="4" max="64"')}${field('Random seed','mcSeed',471,'number')}</div>
 <button type="button" onclick="runStudy(this)">Run tolerance study</button><div id="mcResult"></div>`)}
 ${section('LTspice exchange',`<div class="actions"><button class="alt" onclick="download('asc')">↓ ASC</button><button class="alt" onclick="download('cir')">↓ CIR</button></div><label>Import drawing or circuit photo<input type="file" accept=".asc,.net,.cir,image/*" onchange="newCircuit(this.files[0])"></label><div id="uncertain"></div><label>Temporary netlist<textarea class="code" rows="6" id="newnet">${esc(lab.netlist)}</textarea></label><div id="rebuild" class="schematic"></div><div class="actions"><button type="button" onclick="redraw(this)">Check & simulate</button><button type="button" class="alt" onclick="compareLT(this)">Run LTspice</button><button type="button" class="alt" onclick="download('asc','drawing',{netlist:val('newnet'),positions:positions,export:'yes'})">Export ASC</button></div>`)}</div></div>${typeof bodeStudioHtml==='function'?bodeStudioHtml():''}`);
 bindSchematicViewers($('content'),labSchematicContext());
 bode();plot('what',lab.simulation.wave);if(sim.drive)displayResponse('time');
 if(typeof initBodeStudio==='function')initBodeStudio()
}
let toleranceRun;
async function runStudy(btn){
 const dest=$('mcResult');
 try{
  setButtonBusy(btn,true,'Running study…');
  if(dest)dest.innerHTML=inlineLoadingHtml('Running tolerance study…');
  const params={resistors:Number(val('mcR')),beta:Number(val('mcB')),count:Number(val('mcN')),seed:Number(val('mcSeed'))};
  const data=await act('tolerances',params);
  if(dest!==$('mcResult'))return;
  toleranceRun=data;
  dest.innerHTML=`<div class="line"></div><div class="tag">${data.count} trials · ${data.parts} varied parts · seed ${data.seed}</div>
  <label>Distribution<select id="distribution" onchange="drawStudy()"><option value="vpp">Output swing (Vpp)</option><option value="dc">DC operating point (V)</option><option value="gain">Small-signal gain (dB)</option></select></label><div id="studyValues"></div>`;
  drawStudy()
 }catch(e){
  if(dest)dest.innerHTML=`<div class="note warn">${esc(e.message)}</div>`;else toast(e.message);
 }finally{setButtonBusy(btn,false)}
}
function drawStudy(){
 const key=val('distribution'),m=toleranceRun.metrics[key],unit=units[key],max=Math.max(...m.hist);
 $('studyValues').innerHTML=`<p>Nominal <b>${fmt(lab.simulation[key])} ${unit}</b> · Mean ${fmt(m.mean)} ${unit} · SD ${fmt(m.std)} ${unit}</p>
 <div class="histBars">${m.hist.map((n,i)=>'<div title="'+fmt(m.edges[i])+' to '+fmt(m.edges[i+1])+': '+n+' trials"><small>'+n+'</small><i style="height:'+Math.round(100*n/max)+'px"></i></div>').join('')}</div>
 <div class="spread"><small>${fmt(m.edges[0])} ${unit}</small><small>${fmt(m.edges.at(-1))} ${unit}</small></div>
 <div class="note gap">5th–95th percentile · ${fmt(m.quantiles[0])} to ${fmt(m.quantiles[2])} ${unit}<br>Median · ${fmt(m.quantiles[1])} ${unit}</div>
 <p class="sm">Sample percentiles describe this model. The approved measurement limits stay unchanged.</p>`;
}
let sweepRuns=[];
function displayResponse(mode){
 const s=lab.simulation,phase=mode==='phase',xy=mode==='transfer';
 $('signalView').innerHTML=screen('response',phase?'Phase response':xy?'Output vs input':'Input and output',phase||xy?'':'Input',phase).replace('AC sweep · dB','AC sweep · degrees').replace('Transient · V',xy?'Transfer · V':'Transient · V');
 if(phase)plot('response',s.ac.map(p=>[p[0],p[2]]),[],true);
 else if(xy)plot('response',s.wave.map(([x,y],i)=>[s.drive[i][1],y]),[],false,false,true);
 else plot('response',s.wave,s.drive)
}
async function cmrr(btn){
 const dest=$('cmrr');
 try{
  setButtonBusy(btn,true,'Computing…');
  if(dest)dest.innerHTML=inlineLoadingHtml('Comparing common-mode response…');
  const r=await act('sweep',{mode:'common',name:''});
  if(dest)dest.innerHTML='<div class="note gap">Single-ended gain at '+fmt(lab.frequency)+' Hz<br>Differential '+fmt(r.diff)+' dB · Common '+fmt(r.common)+' dB<br><b>CMRR '+fmt(r.cmrr)+' dB</b></div>'
 }catch(e){if(dest)dest.innerHTML=`<div class="note warn">${esc(e.message)}</div>`;else toast(e.message)}
 finally{setButtonBusy(btn,false)}
}
async function runSweep(btn){
 const dest=$('sweepList');
 const values=val('sweep').split(',').map(s=>s.trim()).filter(Boolean);
 if(!values.length){if(dest)dest.innerHTML='<div class="note warn sm">Enter one or more values separated by commas.</div>';return}
 try{
  setButtonBusy(btn,true,'Sweeping…');
  if(dest)dest.innerHTML=inlineLoadingHtml('Running component sweep…');
  sweepRuns=await act('sweep',{name:val('part'),values});
  if(dest)dest.innerHTML='<p>Select a value to compare with the approved response.</p><div class="table"><table><tr><th>Value</th><th>Vpp</th><th>dB</th><th>Phase</th></tr>'+sweepRuns.map((s,i)=>'<tr><td><button type="button" class="text" onclick="modified(sweepRuns['+i+'])">'+esc(s.value)+'</button></td><td>'+fmt(s.vpp)+'</td><td>'+fmt(s.gain)+'</td><td>'+fmt(s.phase)+'°</td></tr>').join('')+'</table></div>';modified(sweepRuns[0])
 }catch(e){if(dest)dest.innerHTML=`<div class="note warn">${esc(e.message)}</div>`;else toast(e.message)}
 finally{setButtonBusy(btn,false)}
}
let positions={};
async function newCircuit(file){
 if(!file)return;
 const dest=$('uncertain');
 try{
  if(dest)dest.innerHTML=inlineLoadingHtml('Reading circuit file…');
  const d=await act(/\.(asc|net|cir)$/i.test(file.name)?'uploadasc':'rebuild',formData(file));
  if($('newnet'))$('newnet').value=d.netlist||'';
  positions=d.positions||{};
  if(dest)dest.innerHTML=d.warnings?.length?list(d.warnings):'<div class="note sm">Circuit file loaded. Review the netlist and run the simulation.</div>';
  if(d.svg&&$('rebuild'))$('rebuild').innerHTML=d.svg;
  if(d.simulation)modified(d.simulation);
 }catch(e){if(dest)dest.innerHTML=`<div class="note warn">${esc(e.message)}</div>`;else toast(e.message)}
}
async function redraw(btn){
 const dest=$('rebuild');
 try{
  setButtonBusy(btn,true,'Simulating…');
  if(dest)dest.innerHTML=inlineLoadingHtml('Checking netlist and running ngspice…');
  const r=await act('drawing',{netlist:val('newnet')});
  if(dest)dest.innerHTML=r.svg;modified(r.simulation);
 }catch(e){if(dest)dest.innerHTML=`<div class="note warn">${esc(e.message)}</div>`;else toast(e.message)}
 finally{setButtonBusy(btn,false)}
}
async function compareLT(btn){
 const dest=$('whatinfo');
 try{
  setButtonBusy(btn,true,'Running LTspice…');
  if(dest)dest.innerHTML=inlineLoadingHtml('Running LTspice engine…');
  const r=await act('ltspice',{netlist:val('newnet')});
  plot('what',lab.simulation.wave,r.wave);
  if(dest)dest.innerHTML='<div class="note gap">LTspice · '+fmt(r.vpp)+' Vpp · RMS difference from ngspice on the same netlist: '+fmt(r.difference)+' V</div>';
 }catch(e){if(dest)dest.innerHTML=`<div class="note warn">${esc(e.message)}</div>`;else toast(e.message)}
 finally{setButtonBusy(btn,false)}
}
function modified(r){if(r.ac){$('ac').previousElementSibling.querySelector('.orange').textContent='Modified';plot('ac',lab.simulation.ac,r.ac,true)}plot('what',lab.simulation.wave,r.wave);$('whatinfo').innerHTML=tiles(r,['dc','gain','vpp','rms'])}
async function whatif(btn){
 const dest=$('whatinfo');
 try{
  setButtonBusy(btn,true,'Running ngspice…');
  if(dest)dest.innerHTML=inlineLoadingHtml('Running temporary ngspice simulation…');
  modified(await act('whatif',{name:val('part'),value:val('newVal')}));
 }catch(e){if(dest)dest.innerHTML=`<div class="note warn">${esc(e.message)}</div>`;else toast(e.message)}
 finally{setButtonBusy(btn,false)}
}
function bode(){if(isExpectedHidden(lab)){$('points').textContent=lab.bode.map(([f,g])=>f+' Hz / '+g+' dB').join(' · ');return}$('ac').previousElementSibling.querySelector('.orange').textContent='Measured';plot('ac',lab.simulation.ac,lab.bode,true);$('points').textContent=lab.bode.map(([f,g])=>f+' Hz / '+g+' dB').join(' · ')}
async function addPoint(btn){
 try{
  setButtonBusy(btn,true,'Saving…');
  lab.bode=await act('bode',{frequency:val('freq'),gain:val('gain')});
  if($('points'))bode();
 }catch(e){if($('points'))$('points').innerHTML=`<div class="note warn sm">${esc(e.message)}</div>`;else toast(e.message)}
 finally{setButtonBusy(btn,false)}
}
let recorder,stream,reply='';
function chat(){reply="";
 const locked=isExamLocked(lab);
 if(locked&&lab.policy?.ai_mode==='disabled'){
  show(section('Lab assistant disabled','<div class="note warn">Your instructor has disabled AI assistance for this exam.</div>'));
  return;
 }
 show(`<div class="cols">${section('Ask about this experiment',`<p>${locked?`Exam mode: conceptual hints only (max ${lab.policy?.max_hints??1}). Direct answers and what-if simulations are disabled. All help requests are logged.`:'Answers use the handout, ngspice results and your recent readings. For a new simulation try “What if R1 = 2.2k?”'}</p><textarea id="query" placeholder="${locked?'Ask a conceptual question…':'Why is the output clipping?'}"></textarea><div class="actions"><button type="button" onclick="ask(this)">${locked?'Request conceptual hint':'Ask assistant'}</button><button type="button" class="alt" id="mic" onclick="voice()">Record question</button><button type="button" class="alt" onclick="speak()">Read aloud</button></div><div id="reply" class="gap"></div>`)}${section('Available evidence',`<div class="note">${esc(locked?'Exam mode':(lab.analysis.label||'No scope capture yet'))} · ${Object.keys(lab.values).length} readings</div><pre>${esc(lab.netlist)}</pre><p>${esc(lab.source.slice(0,750))}</p>`)}</div>`)
}
async function ask(btn){
 const dest=$('reply');
 try{
  setButtonBusy(btn,true,'Thinking…');
  if(dest)dest.innerHTML=inlineLoadingHtml('Preparing an answer from the lab notes…');
  const d=await act('ask',{text:val('query')});reply=d.answer;
  if(dest)dest.innerHTML=`<div class="note wrap">${esc(reply)}</div><p class="sm">${esc(d.source)}</p>${(d.citations||[]).map(c=>`<details><summary>Lab notes · page ${c.page}</summary>${esc(c.quote)}</details>`).join('')}`;
 }catch(e){if(dest)dest.innerHTML=`<div class="note warn">${esc(e.message)}</div>`;else toast(e.message)}
 finally{setButtonBusy(btn,false)}
}
async function speak(){if(!reply)return toast('Ask a question first.');if(azure){let a=new Audio(URL.createObjectURL(await act('speak',{text:reply},true)));return a.play()}let u=new SpeechSynthesisUtterance(reply);u.lang='en-US';let v=speechSynthesis.getVoices().find(v=>v.localService&&v.lang.startsWith('en'));if(!v)return toast('No local English voice installed.');u.voice=v;speechSynthesis.speak(u)}
async function voice(){
 if(recorder?.state==='recording'){recorder.stop();return}
 stream=await navigator.mediaDevices.getUserMedia({audio:true});recorder=new MediaRecorder(stream);let chunks=[];
 recorder.ondataavailable=e=>chunks.push(e.data);$('mic').textContent='Stop recording';
 recorder.onstop=async()=>{stream.getTracks().forEach(t=>t.stop());if(!$('mic'))return;$('mic').textContent='Record question';
 const ctx=new AudioContext(),a=await ctx.decodeAudioData(await new Blob(chunks).arrayBuffer());await ctx.close();let off=new OfflineAudioContext(1,Math.ceil(a.duration*16000),16000),src=off.createBufferSource();src.buffer=a;src.connect(off.destination);src.start();
 let y=(await off.startRendering()).getChannelData(0),b=new ArrayBuffer(44+y.length*2),dv=new DataView(b);
 const put=(i,s)=>[...s].forEach((c,j)=>dv.setUint8(i+j,c.charCodeAt(0)));
 put(0,'RIFF');put(8,'WAVEfmt ');put(36,'data');for(let [i,n] of [[4,b.byteLength-8],[16,16],[24,16000],[28,32000],[40,b.byteLength-44]])dv.setUint32(i,n,true);
 for(let [i,n] of [[20,1],[22,1],[32,2],[34,16]])dv.setUint16(i,n,true);
 y.forEach((v,i)=>dv.setInt16(44+2*i,Math.max(-1,Math.min(1,v))*32767,true));
 $('query').value=(await act('voice',formData(new File([b],'question.wav')))).text};
 recorder.start();const rec=recorder;setTimeout(()=>{if(rec.state==='recording')rec.stop()},40000)
}
function report(){
 const locked=isExamLocked(lab),aiOff=locked&&lab.policy?.ai_mode==='disabled';
 show(`<div class="cols">${section('Your interpretation',`<p>Discuss the largest deviation and what you would check next. Feedback is kept separate from your writing.</p><textarea id="notes" rows="10">${esc(lab.notes)}</textarea><div class="actions"><button type="button" onclick="saveNotes(false,false,this)">Save notes</button>${aiOff?'':'<button type="button" class="alt" onclick="saveNotes(true,false,this)">Get feedback</button>'}${locked?`<button type="button" class="alt" onclick="submitStandaloneExam(this)" ${lab.submitted_at?'disabled':''}>${lab.submitted_at?'Exam submitted':'Submit exam'}</button>`:''}</div><p class="wrap" id="feedback"></p>`)}${section(locked?'Exam submission PDF':'Report draft',`<p>${Object.keys(lab.values).length} / ${lab.readings.length} measurements · ${lab.bode.length} Bode points</p><p>${locked?'Contains only your recorded readings and interpretation. Expected values stay hidden until released.':'Includes the reference, available traces, errors, diagnostics and your own interpretation.'}</p><button type="button" onclick="saveNotes(false,true,this)">Save &amp; download PDF</button>`)}</div>`)
}
async function submitStandaloneExam(btn){
 try{
  setButtonBusy(btn,true,'Submitting…');
  const r=await act('submit',{});lab.submitted_at=r.submitted_at;toast('Exam submitted.');report()
 }catch(e){toast(e.message)}finally{setButtonBusy(btn,false)}
}
async function saveNotes(feedback=false,pdf=false,btn){
 try{
  setButtonBusy(btn,true,feedback?'Getting feedback…':pdf?'Preparing PDF…':'Saving…');
  const text=val('notes'),r=await act(feedback?'feedback':'notes',{text});lab.notes=text;
  if(pdf){await download('pdf','report');return}
  if($('feedback'))$('feedback').textContent=r.answer||'Notes saved.';
 }catch(e){
  if($('feedback'))$('feedback').innerHTML=`<span class="note warn">${esc(e.message)}</span>`;else toast(e.message);
 }finally{setButtonBusy(btn,false)}
}
