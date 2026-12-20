let draft,approvedNet,sourceFile;
function results(){
 const a=lab.stats;
 const releaseBtn=lab.mode==='exam'?`<button class="${lab.policy?.results_released?'alt':''}" onclick="toggleLabRelease(${!lab.policy?.results_released})">${lab.policy?.results_released?'Lock exam results':'Release exam results'}</button>`:'';
 show(`<div class="cols"><div>${section('Outside tolerance',`<p>Latest reading per student. Borderline results are excluded from the numerator.</p>${a.fields.map(f=>`<div class="spread gap"><b>${esc(f.label)}</b><span>${f.total?Math.round(f.outside/f.total*100)+'%':'—'} · ${f.outside}/${f.total}</span></div><div class="stripe"><div style="width:${f.total?f.outside*100/f.total:0}%;background:#cb654a"></div></div>`).join('')}`)}
 ${section('Student progress & help audit',`<div class="table"><table><tr><th>Student</th><th>Readings</th><th>Outside</th><th>Help</th><th>Submitted</th></tr>${a.students.map(s=>`<tr><td>${esc(s.name)}</td><td>${s.count}/${lab.count}</td><td>${s.outside}</td><td>${s.hints}${s.help_log?.length?' <details><summary>Log</summary>'+list(s.help_log.map(e=>e.kind+': '+e.detail))+'</details>':''}</td><td>${s.submitted_at?new Date(s.submitted_at).toLocaleString():'—'}</td></tr>`).join('')}</table></div>`)}</div>
 <div>${section('Signal checks',`<p>${a.hints} help steps requested</p>${Object.entries(a.faults).map(([k,n])=>`<div class="spread"><span>${esc(k)}</span><b>${n}</b></div>`).join('')||'<small>No captures yet.</small>'}`)}
 ${screen('classref','Expected waveform','')}<div class="actions">${releaseBtn}<button class="alt" onclick="download('asc')">↓ ASC</button><button class="alt" onclick="download('cir')">↓ CIR</button>${lab.published?'<button class="alt" onclick="archive()">Archive</button>':''}</div></div></div>`);
 plot('classref',lab.simulation.wave)
}
async function toggleLabRelease(released){await api('studio/release',{id:lab.id,released});await openLab(lab.id,0);toast(released?'Exam results released to students.':'Exam results locked again.')}
function policyEditorHtml(prefix,mode='practice',pol={}){
 const isExam=mode==='exam';
 const ai=pol.ai_mode||(isExam?'hints_only':'full');
 const maxHints=pol.max_hints??(isExam?1:3);
 const maxAttempts=pol.max_attempts??(isExam?3:0);
 const hideExp=pol.hide_expected??isExam;
 const allowPhoto=pol.allow_photo_metrics??!isExam;
 const allowExplore=pol.allow_exploration??!isExam;
 const hintsText=(pol.approved_hints||[]).join('\n');
 return `<div class="pair">
  <label>Lab mode<select id="${prefix}Mode" onchange="onModeChange('${prefix}')"><option value="practice" ${!isExam?'selected':''}>Practice (guided)</option><option value="exam" ${isExam?'selected':''}>Exam (assessed)</option></select></label>
  <label>AI assistance<select id="${prefix}Ai"><option value="full" ${ai==='full'?'selected':''} ${isExam?'disabled':''}>Full guidance (Practice)</option><option value="hints_only" ${ai==='hints_only'?'selected':''}>Conceptual hints only</option><option value="disabled" ${ai==='disabled'?'selected':''}>Disabled</option></select></label>
  ${field('Max hints (0 = none)',prefix+'MaxHints',maxHints,'number','min="0" max="3"')}
  ${field('Max attempts (0 = unlimited)',prefix+'MaxAttempts',maxAttempts,'number','min="0" max="50"')}
 </div>
 <label class="row"><input type="checkbox" id="${prefix}HideExp" ${hideExp?'checked':''}>Hide expected values, error %, and reference plots until released</label>
 <label class="row"><input type="checkbox" id="${prefix}PhotoMetrics" ${allowPhoto?'checked':''}>Allow automatic oscilloscope photo numbers (uncheck for capture-only)</label>
 <label class="row"><input type="checkbox" id="${prefix}Explore" ${allowExplore?'checked':''}>Allow simulator tools (What-if, Sweep, Monte Carlo, ASC/CIR export)</label>
 <label>Instructor-approved conceptual hints (optional, one per line)<textarea id="${prefix}Hints" rows="2" placeholder="How does frequency relate to period? Check your units.">${esc(hintsText)}</textarea></label>`;
}
function onModeChange(prefix){
 const exam=val(prefix+'Mode')==='exam';
 const aiSel=$(prefix+'Ai');
 aiSel.querySelector('option[value="full"]').disabled=exam;
 if(exam&&aiSel.value==='full')aiSel.value='hints_only';
 if(!exam&&aiSel.value==='hints_only')aiSel.value='full';
 $(prefix+'MaxHints').value=exam?1:3;
 $(prefix+'MaxAttempts').value=exam?3:0;
 $(prefix+'HideExp').checked=exam;
 $(prefix+'PhotoMetrics').checked=!exam;
 $(prefix+'Explore').checked=!exam;
}
function readPolicyEditor(prefix){
 const mode=val(prefix+'Mode')||'practice';
 return {
  mode,
  policy:{
   ai_mode:val(prefix+'Ai'),
   max_hints:Number(val(prefix+'MaxHints')||0),
   max_attempts:Number(val(prefix+'MaxAttempts')||0),
   hide_expected:$(prefix+'HideExp').checked,
   allow_photo_metrics:$(prefix+'PhotoMetrics').checked,
   allow_exploration:$(prefix+'Explore').checked,
   approved_hints:val(prefix+'Hints').split('\n').map(s=>s.trim()).filter(Boolean),
  }
 };
}
async function archive(){if(confirm('Hide this lab from students? Existing readings will be retained.')){await api('studio/archive',{id:lab.id});home()}}
function studio(d={}){
 draft=structuredClone(d);approvedNet=null;
 const cfg=d.config||{},newlab=!d.id;
 const html=`<div class="pair"><div>${section('1 · Source material',`<p>Upload a handout or a diagram. Leave the page blank for a reviewed match or page 1. Choose a different page to examine another figure.</p><div class="pair">${field('PDF page','sourcePage',d.page||'','number','min="1" max="50"')}<label>Extraction<select id="method"><option value="0">Match references · local</option><option value="1" ${d.method?.startsWith('Automatic draft')?'selected':''}>Automatic only · local</option><option value="gemini">Gemini · send page to Google</option></select></label></div><p></p><input type="file" accept=".pdf,image/*" onchange="extract(this.files[0])">${d.preview&&sourceFile?'<button class="text" onclick="extract(sourceFile)">Read selected page again</button>':''}<div id="preview"></div>
 <details open><summary>Import whole handout</summary><small>Multi-page PDF</small><p class="sm">Review the steps, fill missing values and compare settings before you save.</p><label>Processing<select id="batchProvider"><option value="gemini:accurate">Gemini Flash · high accuracy (auto-chunked PDF)</option><option value="gemini:pro">Gemini Pro · maximum accuracy (if enabled)</option><option value="gemini:fast">Gemini Flash-Lite · fast / lower quota</option><option value="openai_compat">External Vision API · OpenAI-compatible (if configured)</option><option value="local">Offline · printed values and netlists</option><option value="vision">Local vision · up to six figure pages</option><option value="reviewed">Reviewed examples · exact editions only</option></select></label><input class="gap" id="batchUpload" type="file" accept=".pdf,image/*" onchange="importHandout(this.files[0])"><label class="row"><input id="freshImport" type="checkbox">Read again instead of using a recent result</label><div id="importStatus" role="status" aria-live="polite"></div></details><details><summary>Attach course notes</summary><input class="gap" type="file" accept=".pdf" onchange="notesPDF(this.files[0])"></details>${field('Title','title',d.title||'')}<label>Overview<textarea id="summary">${esc(d.summary)}</textarea></label><details><summary>Source text</summary><textarea id="source" rows="6">${esc(d.source)}</textarea></details>`)}
 ${section('3 · Measurement form',`<p>Choose the simulated metric, relative tolerance (%) and minimum absolute tolerance. Set a frequency to read gain, phase, Vpp or RMS from the AC sweep at that frequency.</p><div class="formrow sm"><b>Label</b><b>Metric</b><b>± %</b><b>± abs.</b><b>f (Hz)</b></div><div id="fields"></div><button class="text" onclick="addField()">＋ Add reading</button><details><summary>Add a frequency table</summary><p class="sm">Append paired gain and phase readings. Existing readings stay in place. You can have up to 30 readings.</p><label>Frequencies in Hz, separated by commas<input id="freqList" value="50, 100, 200, 400, 800, 1600, 3200, 6400, 12800"></label><button class="alt small" onclick="addSweep()">Add gain and phase</button></details><div class="line"></div><h3>Pre-lab questions</h3><div id="questions"></div><button class="text" onclick="addQuestion()">＋ Add question</button>`)}</div>
 <div>${section('2 · Circuit review',`<label>Component netlist<textarea rows="6" class="code" id="net">${esc(d.netlist||'')}</textarea></label>
 <details><summary>Syntax & LTspice import</summary><p class="sm">One component per line. Node 0 is ground. Use a numeric DC value for the source. Models: D1N4148, DGEN, DRECT, QNPN, QPNP, Q200, Q300, MN, MP, MEE, MSW. Use 1meg for 1 MΩ.</p><pre>V1 in 0 0\nR1 in out 1k\nC1 out 0 100n</pre><input type="file" accept=".asc,.net,.cir" onchange="ascFile(this.files[0])"></details>
 <div class="pair">${field('AC source','src',cfg.source||'V1')}${field('Output node','out',cfg.output||'out')}${field('Drive frequency (Hz)','frequency',cfg.frequency??1000)}${field('Peak amplitude (V)','amp',cfg.amplitude??1)}</div><label>Transient waveform<select id="shape">${['sine','square','triangle'].map(w=>'<option '+(cfg.waveform===w?'selected':'')+'>'+w+'</option>').join('')}</select></label><button onclick="simulate()">Run ngspice & redraw</button><div id="drawing" class="schematic"></div><div id="simres"></div>`)}
 <div id="simplot"></div>${section('4 · Assessment mode & approval',`<p>Choose Practice or Exam policy, then confirm the labels, polarity, simulation and pre-lab answers before publishing.</p>${policyEditorHtml('labPol',d.mode||'practice',d.policy||{})}<div class="line"></div><label class="row"><input type="checkbox" id="approved">I reviewed this circuit and its answers.</label><div class="actions"><button onclick="saveLab(true)">Publish${d.stats?.students.length?' as new version':''}</button><button class="alt" onclick="saveLab(false)">Save draft</button></div>`)}</div></div>`;
 if(newlab)$('main').innerHTML='<button class="text" onclick="home()">← All experiments</button><h1>New experiment</h1><div class="gap">'+html+'</div>';else show(html);
 for(let r of d.readings||[{metric:'vpp',label:'Output swing'}])addField(r);for(let q of d.questions||[])addQuestion(q);
 if(d.preview){$('preview').innerHTML=`<button class="text" onclick="expandSource()">Enlarge page</button><div class="shot gap"><div><img src="data:image/png;base64,${d.preview}" alt="Original handout">${d.detections.map(m=>{let [x,y,u,v]=m.box;return `<span class="mark" title="${esc(m.method||'YOLO')} · ${esc(m.class)}" style="left:${100*x}%;top:${100*y}%;width:${100*(u-x)}%;height:${100*(v-y)}%">${esc(m.class)}</span>`}).join('')}</div></div><small>${esc(d.method)} · p. ${d.page} ${d.detections.length?'· '+d.detections.length+' symbol proposals':''}</small><div class="note warn">${list(d.warnings||[])}</div>`}
 if(d.wire_netlist)$('preview').insertAdjacentHTML('beforeend','<details><summary>Compare OpenCV wire reconstruction</summary><p class="sm">Detected symbols and connected wire segments. Values come from the transcript. Verify polarity and ground.</p><pre>'+esc(d.wire_netlist)+'</pre><button class="alt small" onclick="useWireDraft()">Use wire draft</button></details>');
 if(d.config?.discussion?.length)$('questions').insertAdjacentHTML('beforebegin',section('Discussion · ungraded',list(d.config.discussion)));
 if(d.config?.variants?.length)$('simres').insertAdjacentHTML('beforebegin',section('Other component settings',list(d.config.variants.map(v=>v.label))));
 if(!d.id)offerResume();
 if(d.svg)renderSim(d);else if(d.netlist&&d.method==='Reviewed template')simulate()
}
async function useWireDraft(){$('net').value=draft.wire_netlist;$('src').value=draft.wire_netlist.split(' ')[0];$('out').value='out';await simulate()}
function addField(r={}){$('fields').insertAdjacentHTML('beforeend',`<div class="formrow" data-setting="${Number(r.setting)||0}"><input aria-label="Label" value="${esc(r.label||'Reading')}"><select aria-label="Metric">${['vpp','rms','offset','frequency','dc','gain','phase'].map(k=>`<option ${r.metric===k?'selected':''}>${k}</option>`).join('')}</select><input aria-label="Percent" value="${esc(r.tolerance??5)}"><input aria-label="Absolute" value="${esc(r.absolute??0)}"><input aria-label="Frequency in hertz" placeholder="drive" value="${esc(r.frequency??'')}"><button class="alt small" aria-label="Remove" onclick="this.parentNode.remove()">×</button></div>`)}
function addSweep(){
 const freqs=val('freqList').split(',').map(s=>Number(s.trim()));
 if(freqs.some(f=>!Number.isFinite(f)||f<0.001||f>1e9)||new Set(freqs).size!==freqs.length)return toast('Enter unique positive frequencies in Hz.');
 if($('fields').children.length+2*freqs.length>30)return toast('This table would exceed 30 readings.');
 for(const frequency of freqs){
  addField({label:'Gain',metric:'gain',frequency,absolute:0.5});
  addField({label:'Phase',metric:'phase',frequency,absolute:3})
 }
 toast('Added '+(freqs.length*2)+' readings')
}
function addQuestion(q={}){$('questions').insertAdjacentHTML('beforeend',`<details open><summary>Question ${$('questions').children.length+1}</summary>${['text','answer','unit','metric','frequency','hint1','hint2','solution'].map(k=>`<label>${k}${k==='metric'?' <small>(optional: simulated answer)</small>':''}<input data-key="${k}" value="${esc(q[k]??'')}"></label>`).join('')}<button class="alt small" onclick="this.parentNode.remove()">Remove</button></details>`)}
function expandSource(preview=draft.preview){
 const box=document.createElement('dialog');document.body.append(box);
 const close=document.createElement('button');close.textContent='Close';close.onclick=()=>box.close();
 let page=new Image();page.src='data:image/png;base64,'+preview;page.alt='Original page';page.style.width='100%';
 box.append(close,page);box.onclose=()=>box.remove();box.showModal()
}
async function extract(file){
 if(!file)return;
 const mode=val('method'),cloud=mode==='gemini';
 if(cloud&&!confirm('Send the selected page and its text to Google Gemini for analysis?'))return;
 sourceFile=file;
 const r=await api('studio/extract',formData(file,{page:val('sourcePage'),automatic:mode==='0'?'0':'1',provider:cloud?'gemini':'local'}));
 if(sourceFile===file)studio(r)
}
async function notesPDF(file){const r=await api('studio/notes',formData(file));draft.pages=[...(draft.pages||[]),...r.pages];$('source').value+='\n'+r.pages.join('\n');toast('Notes attached')}
async function ascFile(file){if(!file)return;let r=await api('studio/asc',formData(file));$('net').value=r.netlist;for(let [k,id] of Object.entries({source:'src',frequency:'frequency',amplitude:'amp',waveform:'shape'}))if(r.config[k]!=null)$(id).value=r.config[k];$('preview').innerHTML='<div class="note">Check the output node and source. '+esc((r.warnings||[]).join(' '))+'</div>';await simulate()}
function netData(){return {netlist:val('net'),config:{variants:draft.config?.variants||[],steps:draft.config?.steps||[],discussion:draft.config?.discussion||[],waveform:val('shape'),source:val('src'),output:val('out'),frequency:Number(val('frequency')),amplitude:Number(val('amp'))}}}
function eeSummaryHtml(sim){
 const ee=sim?.ee;if(!ee||(!ee.devices?.length&&!ee.notes?.length))return '';
 const devs=(ee.devices||[]).map(d=>`<div class="tile"><small>${esc(d.name)} (${esc(d.model)})</small><b>${esc(d.region)}</b><small>${d.vbe!=null?`Vbe ${fmt(d.vbe)} V · Vce ${fmt(d.vce)} V`:`Vgs ${fmt(d.vgs)} V · Vds ${fmt(d.vds)} V`}</small></div>`).join('');
 const warns=(ee.notes||[]).length?`<div class="note warn gap">${list(ee.notes)}</div>`:'';
 return (devs?`<div class="quad gap">${devs}</div>`:'')+warns;
}
function renderSim(d){$('drawing').innerHTML=d.svg+'<small>Equal node names are connected.</small>';$('simres').innerHTML=tiles(d.simulation,['dc','vpp','gain','phase'])+eeSummaryHtml(d.simulation);$('simplot').innerHTML='<div class="gap">'+screen('test','Simulation','Input')+'</div>';plot('test',d.simulation.wave,d.simulation.drive||[]);approvedNet=JSON.stringify(netData());$('approved').checked=false}
async function simulate(){let data=netData(),d=await api('studio/simulate',data);if(JSON.stringify(data)===JSON.stringify(netData()))renderSim(d)}
async function saveLab(published){
 if(published&&approvedNet!==JSON.stringify(netData()))throw Error('Run the current circuit first.');
 let readings=Array.from($('fields').children,row=>{let [label,metric,tolerance,absolute,frequency]=[...row.querySelectorAll('input,select')].map(e=>e.value);return{label,metric,tolerance,absolute,frequency,setting:Number(row.dataset.setting)||0}}),
 questions=Array.from($('questions').children,row=>Object.fromEntries([...row.querySelectorAll('input')].map(e=>[e.dataset.key,e.value])));
 let d=await api('studio/save',{...netData(),...readPolicyEditor('labPol'),id:draft.stats?.students.length?null:draft.id,title:val('title'),summary:val('summary'),source:val('source'),pages:draft.pages||[],positions:draft.positions||draft.config?.positions||{},readings,questions,published,confirmed:$('approved').checked});
 await openLab(d.id);toast(published?'Published to student workspace':'Draft saved')
}
