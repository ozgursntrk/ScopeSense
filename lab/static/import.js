let imported, importSource, importToken=0;
const jobStorage='scope-import-job';
function clearImportSession(){
 importToken++;imported=null;importSource=null;sessionStorage.removeItem(jobStorage);
}
function writeStatus(message,warning=false){
 const el=$('importStatus');
 if(el){el.className='note gap'+(warning?' warn':'');el.textContent=message}
}
async function importHandout(file){
 if(!file)return;
 const rawProvider=val('batchProvider'),fresh=$('freshImport').checked;
 const [provider,quality='accurate']=rawProvider.split(':');
 const input=$('batchUpload');input.value='';
 if(provider==='gemini'&&!confirm('Send the entire file, including all pages and diagrams, to Google Gemini? Large PDFs are split into sections for higher accuracy and may use your API quota.'))return;
 if(provider==='openai_compat'&&!confirm('Send the rendered handout pages to the configured external OpenAI-compatible vision API?'))return;
 imported=null;importSource=file;sessionStorage.removeItem(jobStorage);
 const token=++importToken;
 input.disabled=true;
 writeStatus('Opening '+file.name+'…');
 try{
  const job=await api('studio/import-start',formData(file,{provider,quality,refresh:fresh?'1':'0'}));
  if(token!==importToken)return;
  const info={...job,name:file.name,owner:user.name};
  sessionStorage.setItem(jobStorage,JSON.stringify(info));
  await followImport(info,token)
 }catch(e){writeStatus(e.message,true)}
 finally{input.disabled=false}
}
async function followImport(info,token){
 const start=Date.now();
 while(token===importToken&&user?.staff&&user.name===info.owner){
  const job=await api('studio/import-status',{id:info.id});
  if(token!==importToken||!user?.staff)return;
  if(job.error){
   sessionStorage.removeItem(jobStorage);
   throw Error(job.error)
  }
  if(job.result){
   imported={...job.result,name:info.name,elapsed:job.seconds,cached:info.cached,importKey:info.id||('imp-'+Date.now()),labTitle:(info.name||'Imported lab').replace(/\.pdf$/i,'').slice(0,120)};
   if($('importStatus'))showImport();
   else toast('Handout ready. Open New experiment to review it.');
   return
  }
  writeStatus(job.stage+' · '+Math.floor(job.seconds)+' s elapsed. You can return to this import from New experiment.');
  if(Date.now()-start>600000)throw Error('Still processing. Use Resume to check again.');
  await new Promise(resolve=>setTimeout(resolve,850))
 }
}
function offerResume(){
 const info=JSON.parse(sessionStorage.getItem(jobStorage)||'null');
 if(!info||info.owner!==user?.name||!$('importStatus'))return;
 const resume=document.createElement('button');
 resume.className='text';resume.textContent='Resume · '+info.name;
 resume.onclick=async()=>{
  if(imported&&imported.name===info.name)return showImport();
  try{await followImport(info,++importToken)}catch(e){writeStatus(e.message,true)}
 };
 $('importStatus').append(resume)
}
async function inspectPage(n){
 if(!importSource)return toast('Select the same document again to preview pages.');
 const current=imported;
 const data=await api('studio/preview',formData(importSource,{page:n}));
 if(current===imported&&$('batchCount'))expandSource(data.preview)
}
async function compareWiring(i){
 const item=imported.circuits[i],source=importSource;
 if(!source||!item.svg)return;
 const box=document.createElement('dialog');
 box.className='wire-compare';
 box.setAttribute('aria-label','Compare wiring with source');
 box.innerHTML=`<div class="spread"><strong>${esc(item.title)} · p. ${Number(item.page)}</strong>
  <button class="alt small" type="button" data-close>Close</button></div>
  <div class="pair gap"><div><div class="spread"><b>Handout</b><button type="button" class="text" data-zoom>Zoom in</button></div>
  <div class="wire-page"><p>Rendering locally…</p></div></div>
  <div><b>Extracted wiring</b><div class="schematic">${item.svg}</div>
  ${item.wiring_issues?.length?`<div class="note warn">${item.wiring_issues.map(esc).join('<br>')}</div>`:''}
  <p class="wire-pin" aria-live="polite">Select a symbol to check its connections.</p>
  <small>Check feedback endpoints, ground, supply polarity and the selected output. A successful simulation does not verify wiring.</small>
  ${item.saved?'':'<button class="text" data-edit type="button">Edit wiring</button>'}</div></div>`;
 box.querySelector('[data-close]').onclick=()=>box.close();
 const edit=box.querySelector('[data-edit]');
 if(edit)edit.onclick=()=>{
  box.close();
  const field=$('wiring'+i);
  if(field){field.closest('details').open=true;field.focus()}
 };
 box.querySelectorAll('[data-element][data-nodes]').forEach(el=>{
  const name=el.dataset.element,pins=el.dataset.nodes.split(' ');
  const labels=({Q:['Collector','Base','Emitter'],M:['Drain','Gate','Source','Body'],E:['Output','Reference','+','−'],D:['Anode','Cathode']})[name[0]]||[];
  const description=name+' · '+pins.map((n,j)=>(labels[j]?labels[j]+' ':'')+(n==='0'?'GND':n)).join(' · ');
  el.setAttribute('tabindex','0');el.setAttribute('role','button');el.setAttribute('aria-label',description);
  el.onclick=()=>{
   box.querySelector('.wire-pin').textContent=description;
   box.querySelectorAll('[data-element]').forEach(g=>g.classList.toggle('wire-selected',g===el))
  };
  el.onkeydown=event=>{if(['Enter',' '].includes(event.key)){event.preventDefault();el.onclick()}}
 });
 document.body.append(box);box.onclose=()=>box.remove();box.showModal();
 const page=box.querySelector('.wire-page'),zoom=box.querySelector('[data-zoom]');
 zoom.onclick=()=>{zoom.textContent=page.classList.toggle('zoomed')?'Fit page':'Zoom in'};
 try{
  const data=await api('studio/preview',formData(source,{page:item.page}));
  if(!box.open)return;
  const img=new Image();img.src='data:image/png;base64,'+data.preview;img.alt='Handout page '+item.page;
  page.replaceChildren(img)
 }catch(e){page.textContent=e.message}
}
function pageButton(page){
 return importSource&&Number.isInteger(page)&&page>0&&page<=Math.max(imported.pages.length,1)
  ?'<button type="button" class="text small" onclick="inspectPage('+page+')">View p. '+page+'</button>'
  :esc(page||'—')
}
function missingControl(d,i,key,j){
 const id='miss'+i+'_'+j;
 const options=d.choices?.[key.slice(1)];
 if(key.startsWith('@')&&options?.length){
  return '<label>'+esc(key==='@source'?'Drive source':'Output node')+'<select id="'+id+'"><option value="">Select from the diagram</option>'+options.map(n=>'<option>'+esc(n)+'</option>').join('')+'</select></label>'
 }
 return field(key==='@frequency'?'Drive frequency (Hz)':key==='@amplitude'?'Peak amplitude (V)':key,id,d.values?.[key]||'')
}
function reviewCard(d,i){
 const missing=d.missing||[], opts=d.config||{};
 const title=esc(d.title||d.figure||'Circuit');
 const status=d.saved?'Saved':missing.length?'Values needed':!d.ok?'Incomplete':d.check?'Check wiring':'Simulated';
 const variants=(d.comparisons||[]).map(v=>'<tr><td>'+esc(v.label)+'</td><td>'+fmt(v.dc)+'</td><td>'+fmt(v.vpp)+'</td><td>'+fmt(v.gain)+'</td></tr>').join('');
 const warnings=(d.warnings||[]).map(String);
 return section((i+1)+' · '+title,`<div id="review${i}" class="spread">
 <label class="row"><input type="checkbox" id="pick${i}" ${d.saved?'disabled':d.excluded?'':'checked'}>Include in lab</label>
 <div class="row">
  <button type="button" class="alt small" ${i===0?'disabled':''} onclick="reorderImport(${i},-1)">↑</button>
  <button type="button" class="alt small" ${i===imported.circuits.length-1?'disabled':''} onclick="reorderImport(${i},1)">↓</button>
  <span class="pill ${d.ok&&!d.check?'inside':!d.ok?'outside':'borderline'}">${status}</span>
 </div></div>
 <small>${esc(d.figure)}${d.page?' · '+pageButton(d.page):''} · ${d.readings.length} readings · ${d.questions.length} graded · ${opts.discussion?.length||0} discussion</small>
 ${d.ok?tiles(d.simulation,['dc','vpp','gain','phase'])+eeSummaryHtml(d.simulation):''}
 <div class="cols"><div class="schematic">${d.svg?`${d.svg}<button type="button" class="text" onclick="enlargeCircuit(imported.circuits[${i}].svg)">Enlarge diagram</button>${importSource&&Number.isInteger(d.page)&&d.page>0?`<button type="button" class="text" onclick="compareWiring(${i})">Compare with PDF</button>`:''}<small>${d.ok?"Verify wiring against the handout.":"Wiring preview only. ? marks an unknown value."}</small>`:'<p>Verify missing values and connections before simulating. Incomplete sections can still be saved inside the lab draft for later editing.</p>'}</div>
 <div><pre>${esc(d.netlist)}</pre>
 ${missing.length?`<div class="pair">${missing.map((name,j)=>missingControl(d,i,name,j)).join('')}</div>
 <div class="row"><button class="small" onclick="resolveCard(${i})">Apply & simulate locally</button>${hasSharedMissing(i)?`<button type="button" class="alt small" onclick="resolveCard(${i},false,true)">Apply to all matching sections</button>`:''}</div>`:''}</div></div>
 ${!d.saved&&d.input?`<details><summary>Correct wiring and drive</summary>
 <label>Component rows · use ? for unknown values<textarea id="wiring${i}" rows="8" spellcheck="false">${esc(d.netlist)}</textarea></label>
 <div class="pair">${field('Drive source','drive'+i,opts.source??'V1')}${field('Output node','output'+i,opts.output??'out')}
 ${field('Drive frequency (Hz)','freq'+i,opts.frequency??1000)}${field('Peak amplitude (V)','peak'+i,opts.amplitude??1)}</div>
 <button class="small" onclick="resolveCard(${i},true)">Recheck locally</button></details>`:''}
 ${d.original_wiring?`<details><summary>Compare original wiring before AI repair</summary><pre>${esc(d.original_wiring)}</pre></details>`:''}
 ${variants?`<div class="table"><table><tr><th>Setting</th><th>DC (V)</th><th>Vpp</th><th>Gain (dB)</th></tr>${variants}</table></div>`:''}
 ${opts.discussion?.length?'<details><summary>Discussion questions</summary>'+list(opts.discussion)+'</details>':''}
 ${warnings.length?'<div class="note warn">'+list(warnings)+'</div>':''}
 <button class="text small" onclick="editImported(${i})">Open in single editor</button>`)
}
function reorderImport(i,delta){
 const next=i+delta;
 if(next<0||next>=imported.circuits.length)return;
 const listArr=imported.circuits;
 for(const step of imported.steps||[]){
  if(step.circuit===i+1)step.circuit=next+1;
  else if(step.circuit===next+1)step.circuit=i+1
 }
 [listArr[i],listArr[next]]=[listArr[next],listArr[i]];
 showImport();
}
function showImport(){
 const c=imported.circuits,steps=imported.steps||[];
 const ready=c.filter(d=>d.ok).length;
 const unresolved=c.filter(d=>!d.ok||d.check).length;
 const plan=steps.map(s=>`<tr><td>${pageButton(s.page)}</td><td>${esc(s.title)}</td><td>${s.circuit?'<a href="#review'+(Number(s.circuit)-1)+'">Section '+Number(s.circuit)+'</a>':'Needs review'}</td></tr>`).join('');
 $('main').innerHTML=`<button class="text" onclick="home()">← All experiments</button>
 <h1>Review handout · ${esc(imported.name)}</h1><p id="batchCount">${esc(imported.method)} · ${imported.cached?'Recent result · ':''}${imported.elapsed} s · ${ready} of ${c.length} simulated${unresolved?' · '+unresolved+' need attention':''}</p>
 <p>Default: one handout creates one multi-section lab draft. You can reorder, rename, split, merge, and approve each section separately inside the saved lab.</p>
 <div class="card gap">${field('Lab title','importLabTitle',imported.labTitle||imported.name.replace(/\.pdf$/i,''))}</div>
 ${plan?section('Lab steps',`<div class="table"><table><tr><th>Page</th><th>Task</th><th>Review</th></tr>${plan}</table></div>`):''}
 ${imported.warnings.length?'<div class="note warn">'+list(imported.warnings)+'</div>':''}
 <div class="gap">${c.map((d,i)=>'<div id="wrap'+i+'">'+reviewCard(d,i)+'</div>').join('')}</div>
 <div class="actions"><button id="createBatch" onclick="createLabDraft()">Create lab draft</button><button class="alt" onclick="createSeparateDrafts()">Save as separate experiments</button><button class="alt" onclick="clearImportSession();home()">Close review</button></div>`;
 window.scrollTo(0,0)
}
function hasSharedMissing(i){
 const parts=(imported?.circuits?.[i]?.missing||[]).filter(k=>!k.startsWith('@'));
 if(!parts.length)return false;
 return imported.circuits.some((other,n)=>n!==i&&(other.missing||[]).some(k=>parts.includes(k)));
}
async function resolveCard(i,recheck=false,propagate=false){
 const d=imported.circuits[i];
 const values=recheck?{}:Object.fromEntries(d.missing.map((k,j)=>[k,val('miss'+i+'_'+j).trim()]));
 if(Object.values(values).some(v=>!v))return toast('Fill in each missing value. Use 1k for 1000 and 10u for 10 micro.');
 const input=recheck?{...d.input,netlist:val('wiring'+i),config:{...d.config,source:val('drive'+i).trim(),output:val('output'+i).trim(),frequency:val('freq'+i),amplitude:val('peak'+i)}}:d.input;
 const result=await api('studio/resolve',{input,values,recheck});
 if(imported?.circuits[i]!==d||!$('wrap'+i))return;
 imported.circuits[i]=result;
 $('wrap'+i).innerHTML=reviewCard(result,i);
 let propagated=0;
 const sharedParts=Object.fromEntries(Object.entries(values).filter(([k])=>!k.startsWith('@')));
 if(propagate&&Object.keys(sharedParts).length){
  for(let n=0;n<imported.circuits.length;n++){
   if(n===i)continue;
   const other=imported.circuits[n];
   if(!other?.missing?.length)continue;
   const overlap=other.missing.filter(k=>k in sharedParts);
   if(!overlap.length)continue;
   // If every missing key on the sibling section is covered by sharedParts, simulate it right away;
   // otherwise pre-fill its matching input boxes so the instructor only fills the remaining ones.
   const canAuto=other.missing.every(k=>k in sharedParts);
   if(canAuto){
    try{
     const subRes=await api('studio/resolve',{input:other.input,values:Object.fromEntries(other.missing.map(k=>[k,sharedParts[k]])),recheck:false});
     if(imported?.circuits[n]===other&&$('wrap'+n)){
      imported.circuits[n]=subRes;
      $('wrap'+n).innerHTML=reviewCard(subRes,n);
      propagated++;
     }
    }catch(_){}
   }else{
    overlap.forEach(k=>{
     const j=other.missing.indexOf(k);
     if(j>=0&&$('miss'+n+'_'+j))$('miss'+n+'_'+j).value=sharedParts[k];
    });
    propagated++;
   }
  }
 }else{
  for(const [name,value] of Object.entries(sharedParts)){
   imported.circuits.forEach((other,n)=>{
    const j=other.missing?.indexOf(name);
    if(j>=0&&n!==i&&$('miss'+n+'_'+j))$('miss'+n+'_'+j).placeholder='Previous '+name+' = '+value
   })
  }
 }
 $('batchCount').textContent=imported.method+' · '+imported.circuits.filter(c=>c.ok).length+' of '+imported.circuits.length+' simulated';
 toast(propagated?`Applied shared values to ${propagated+1} sections.`:result.ok?'Simulation complete. Review the new settings.':result.missing?.length?'Fill in the missing values.':'Check the wiring and drive settings.')
}
function editImported(i){
 const c=imported.circuits[i];
 studio({...c,svg:null,source:imported.source,pages:imported.pages,method:imported.method});
 $('main').insertAdjacentHTML('afterbegin','<button class="text" onclick="showImport()">← Return to handout review</button>');
 if(c.ok)simulate()
}
async function createLabDraft(){
 const submit=$('createBatch');
 if(submit.disabled)return;
 const picked=imported.circuits.filter((d,i)=>!d.saved&&$('pick'+i)?.checked);
 if(!picked.length)return toast('Include at least one section.');
 const title=(val('importLabTitle')||imported.name||'Imported lab').trim().slice(0,160);
 imported.labTitle=title;
 submit.disabled=true;
 try{
  const payload={
   title,
   summary:`${picked.length} section(s) imported from ${imported.name}.`,
   source:imported.source,
   pages:imported.pages,
   steps:imported.steps||[],
   import_key:imported.importKey,
   sections:picked.map((d,idx)=>({
    title:(d.title||d.figure||'Section '+(idx+1)).slice(0,160),
    figure:d.figure||'',
    page:d.page||null,
    summary:d.summary||'',
    netlist:d.netlist||'',
    config:d.config||{},
    readings:d.readings||[],
    questions:d.questions||[],
    incomplete_reason:!d.ok?(d.warnings||['Needs wiring or value review.']).join(' '):'',
   })),
  };
  const created=await api('assignments/create',payload);
  sessionStorage.removeItem(jobStorage);
  await openAssignment(created.id);
  toast(created.duplicate?'Opened existing lab draft.':'Lab draft created with '+created.sections.length+' sections.');
 }catch(e){
  submit.disabled=false;
  toast(e.message);
 }
}
async function createSeparateDrafts(){
 const selected=imported.circuits.filter((d,i)=>!d.saved&&d.ok&&$('pick'+i)?.checked);
 if(!selected.length)return toast('Select at least one simulated circuit.');
 let made=0,failed=[];
 for(const d of selected){
  try{
   await api('studio/save',{netlist:d.netlist,config:d.config,title:(d.title||d.figure||'Imported circuit').slice(0,120),summary:d.summary,source:imported.source,pages:imported.pages,readings:d.readings,questions:d.questions,published:false});
   made++;d.saved=true
  }catch(e){failed.push((d.title||d.figure)+': '+e.message)}
 }
 if(!user?.staff||!$('createBatch'))return;
 showImport();
 if(imported.circuits.every(d=>d.saved))sessionStorage.removeItem(jobStorage);
 const notice=document.createElement('div');
 notice.className=failed.length?'note warn':'note';
 notice.textContent=made+' separate draft(s) saved to All experiments. '+failed.join(' • ');
 $('main').querySelector('h1').after(notice)
}
