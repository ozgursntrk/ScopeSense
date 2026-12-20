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
function circuitIssues(d){
 if(Array.isArray(d?.graph_issues))return d.graph_issues.map(x=>typeof x==='string'?{message:x}:x).filter(x=>x&&x.message);
 const out=[];
 const g=d?.graph;
 if(g){
  for(const u of g.unknowns||[])if(u?.message)out.push({kind:u.kind||'unknown',message:String(u.message),component:u.component,points:u.points});
  for(const j of g.junctions||[])if(j?.kind==='inferred-crossing'||j?.verified===false)out.push({kind:'inferred_crossing',message:j.message||'Inferred wire crossing; verify the junction dot.',points:j.point?[j.point]:[]});
  for(const w of g.warnings||[])if(String(w||'').trim())out.push({kind:'warning',message:String(w)});
 }
 return out;
}
function availableCircuitViews(d){
 const v=d?.views||{};
 const reconstructed=!!v.reconstructed||(!v.optimized&&!!d?.svg);
 const optimized=!!v.optimized;
 const page=Number(d?.page);
 return {reconstructed,optimized,original:Number.isInteger(page)&&page>0};
}
function activeCircuitView(d){
 const av=availableCircuitViews(d);
 if(d?.view==='original'&&av.original)return 'original';
 if(d?.view==='reconstructed'&&av.reconstructed)return 'reconstructed';
 if(d?.view==='optimized'&&av.optimized)return 'optimized';
 return av.reconstructed?'reconstructed':av.optimized?'optimized':av.original?'original':'reconstructed';
}
function currentCircuitSvg(d){
 const view=activeCircuitView(d);
 if(view==='optimized')return d?.views?.optimized||'';
 if(view==='reconstructed')return d?.views?.reconstructed||d?.svg||'';
 return d?.svg||d?.views?.reconstructed||d?.views?.optimized||'';
}
function circuitViewHtml(d,i){
 const view=activeCircuitView(d);
 if(view==='original'){
  const page=Number(d.page);
  const preview=imported?.pagePreviews?.[page];
  if(preview)return `<div class="wire-page circuit-original"><img src="data:image/png;base64,${preview}" alt="Original handout page ${page}"></div>`;
  if(!importSource)return '<div class="note warn">Select the same PDF document again to load the original page preview.</div>';
  return '<div class="wire-page circuit-original" data-original-loading><p>Rendering original page…</p></div>';
 }
 const svg=currentCircuitSvg(d);
 return svg||'<p>No schematic view is available for this circuit yet.</p>';
}
function viewToggleHtml(d,i){
 const av=availableCircuitViews(d),view=activeCircuitView(d);
 const button=(id,label,available,why)=>`<button type="button" class="small ${view===id?'active':''}" data-view-for="${i}" data-view="${id}" aria-pressed="${view===id}" onclick="setCircuitView(${i},'${id}')" ${available?'':`disabled title="${why}"`}>${label}</button>`;
 return `<div class="view-toggle" role="group" aria-label="Circuit view">${button('original','Original (PDF)',av.original,'No source page linked')}${button('reconstructed','Reconstructed',av.reconstructed,'Not available for this draft')}${button('optimized','Optimized',av.optimized,'Not available for this draft')}</div>`;
}
function graphIssueHtml(d,i){
 const issues=circuitIssues(d);
 if(!issues.length)return '';
 const rows=issues.map((issue,j)=>{
  const component=issue.component||issue.components?.[0]||'';
  const action=component?'Fix row':'Open wiring';
  return `<li class="issue-item"><span>${esc(issue.message)}</span><button type="button" class="text small" onclick="fixCircuitIssue(${i},${j})">${action}</button></li>`;
 });
 return `<div class="note warn graph-issues"><div class="spread"><b>Review graph warnings (${issues.length})</b><small>Yellow marks show low-confidence or inferred connections.</small></div><ul class="issue-list">${rows.join('')}</ul></div>`;
}
function markGraphIssues(root,d){
 if(!root||!d)return;
 const flagged=new Set();
 for(const issue of circuitIssues(d)){
  if(issue.component)flagged.add(issue.component);
  (issue.components||[]).forEach(c=>flagged.add(c));
 }
 root.querySelectorAll('[data-element]').forEach(el=>{
  el.classList.toggle('graph-flag-target',flagged.has(el.dataset.element));
 });
}
function afterCardRender(i){
 const d=imported?.circuits?.[i],host=$('circuitView'+i);
 if(!d||!host)return;
 markGraphIssues(host,d);
 if(activeCircuitView(d)==='original')loadOriginalPreview(i);
}
function setCircuitView(i,view){
 const d=imported?.circuits?.[i];
 if(!d)return;
 const av=availableCircuitViews(d);
 if((view==='original'&&!av.original)||(view==='reconstructed'&&!av.reconstructed)||(view==='optimized'&&!av.optimized))return;
 d.view=view;
 syncCircuitView(i);
}
function syncCircuitView(i){
 const d=imported?.circuits?.[i],host=$('circuitView'+i);
 if(!d||!host)return;
 const view=activeCircuitView(d);
 host.dataset.view=view;
 host.innerHTML=circuitViewHtml(d,i);
 const wrap=$('wrap'+i);
 wrap?.querySelectorAll(`[data-view-for="${i}"]`).forEach(btn=>{
  const on=btn.dataset.view===view;
  btn.classList.toggle('active',on);
  btn.setAttribute('aria-pressed',on?'true':'false');
 });
 markGraphIssues(host,d);
 if(view==='original')loadOriginalPreview(i);
}
async function loadOriginalPreview(i){
 const d=imported?.circuits?.[i],host=$('circuitView'+i);
 if(!d||!host||activeCircuitView(d)!=='original')return;
 const page=Number(d.page);
 if(!Number.isInteger(page)||page<=0||imported?.pagePreviews?.[page])return;
 if(!importSource){
  if(host.querySelector('[data-original-loading]'))host.innerHTML='<div class="note warn">Select the same PDF document again to load the original page preview.</div>';
  return;
 }
 const source=importSource;
 try{
  const data=await api('studio/preview',formData(source,{page}));
  if(!imported)return;
  imported.pagePreviews=imported.pagePreviews||{};
  imported.pagePreviews[page]=data.preview;
  if(imported.circuits[i]===d&&activeCircuitView(d)==='original'&&$('circuitView'+i)){
   $('circuitView'+i).innerHTML=`<div class="wire-page circuit-original"><img src="data:image/png;base64,${data.preview}" alt="Original handout page ${page}"></div>`;
  }
 }catch(e){
  if(imported?.circuits[i]===d&&activeCircuitView(d)==='original'){
   const hostNow=$('circuitView'+i);
   if(hostNow)hostNow.innerHTML='<div class="note warn">'+esc(e.message)+'</div>';
  }
 }
}
function enlargeCircuitView(i){
 const d=imported?.circuits?.[i];
 if(!d)return;
 if(activeCircuitView(d)==='original'){
  const page=Number(d.page),preview=imported.pagePreviews?.[page];
  if(!preview)return toast('Select the same document again to preview pages.');
  const box=document.createElement('dialog');
  box.className='wire-compare';
  box.innerHTML=`<div class="spread"><strong>${esc(d.title||d.figure||'Circuit')} · original p. ${page}</strong><button class="alt small" type="button" data-close>Close</button></div><div class="wire-page"><img src="data:image/png;base64,${preview}" alt="Original handout page ${page}"></div>`;
  box.querySelector('[data-close]').onclick=()=>box.close();
  document.body.append(box);box.onclose=()=>box.remove();box.showModal();
  return;
 }
 const svg=currentCircuitSvg(d);
 if(svg)enlargeCircuit(svg);
}
function pinLabels(kind,count){
 const map={Q:['Collector','Base','Emitter'],M:['Drain','Gate','Source','Body'],E:['Non-inverting (+)','Inverting (−)','Output'],D:['Anode','Cathode'],V:['Positive','Negative'],I:['Source','Return'],R:['Terminal A','Terminal B'],C:['Plate A','Plate B'],L:['Terminal A','Terminal B']};
 const names=map[kind]||[];
 return Array.from({length:count},(_,j)=>names[j]||('Pin '+(j+1)));
}
function pinFieldIndexes(kind,count){
 if(kind==='E')return count>=3?[3,4,1]:[1,2,3];
 if(kind==='Q')return [1,2,3];
 if(kind==='M')return [1,2,3,4];
 return [1,2];
}
function netlistRows(netlist,id){
 return String(netlist||'').split('\n').map((line,index)=>({line,index,fields:line.trim().split(/\s+/)}))
  .filter(row=>row.fields[0]&&row.fields[0].toUpperCase()===String(id).toUpperCase());
}
function focusNetlistRow(i,component='',message=''){
 const d=imported?.circuits?.[i],field=$('wiring'+i);
 if(!d)return;
 const hint=$('wireIssue'+i);
 if(hint&&message){hint.textContent=message;hint.hidden=false}
 if(!field){
  toast(d.saved?'This section is saved. Open it in the single editor to change wiring.':'Use the wiring editor to change this connection.');
  return;
 }
 const details=field.closest('details');
 if(details)details.open=true;
 field.scrollIntoView({block:'center'});
 field.focus();
 if(!component)return field.setSelectionRange(0,0);
 const lines=field.value.split('\n');
 const index=lines.findIndex(line=>{
  const fields=line.trim().split(/\s+/);
  return fields[0]&&fields[0].toUpperCase()===String(component).toUpperCase();
 });
 if(index<0)return;
 let start=0;
 for(let n=0;n<index;n++)start+=lines[n].length+1;
 field.setSelectionRange(start,start+lines[index].length);
}
function fixCircuitIssue(i,j){
 const d=imported?.circuits?.[i],issue=circuitIssues(d)[j];
 if(!issue)return;
 document.querySelectorAll('dialog.wire-compare').forEach(box=>box.close());
 const component=issue.component||issue.components?.[0]||'';
 const missing=(d?.missing||[]).indexOf(component);
 if(component&&missing>=0&&$('miss'+i+'_'+missing)){
  const input=$('miss'+i+'_'+missing);
  const details=input.closest('details');
  if(details)details.open=true;
  input.scrollIntoView({block:'center'});input.focus();
  return;
 }
 focusNetlistRow(i,component,issue.message);
}
async function applyPinFix(i,elementId,kind,values,box){
 const d=imported?.circuits?.[i];
 if(!d||d.saved)return toast('Saved sections can only be edited in the single editor.');
 const rows=netlistRows(d.netlist,elementId);
 if(!rows.length)return toast('Netlist row not found for '+elementId+'. Use Edit wiring instead.');
 const row=rows[0],fields=[...row.fields],indexes=pinFieldIndexes(kind,values.length);
 values.forEach((value,j)=>{
  const idx=indexes[j],clean=String(value||'').trim();
  if(idx!==undefined&&clean)fields[idx]=clean.replace(/\s+/g,'_');
 });
 const newLine=fields.join(' ');
 const netlist=String(d.netlist).split('\n').map((line,idx)=>idx===row.index?newLine:line).join('\n');
 const field=$('wiring'+i);
 if(field)field.value=netlist;
 box?.close();
 await resolveCard(i,true);
 const hint=$('wireIssue'+i);
 if(hint){
  hint.textContent='Applied pin fix to '+newLine+' and simulated locally.';
  hint.hidden=false;
  const details=hint.closest('details');
  if(details)details.open=true;
 }
}
async function compareWiring(i){
 const item=imported.circuits[i],source=importSource;
 const drawing=item.views?.reconstructed||item.svg||item.views?.optimized||'';
 const page=Number(item.page);
 if(!drawing&&!(Number.isInteger(page)&&page>0))return;
 const box=document.createElement('dialog');
 box.className='wire-compare';
 box.setAttribute('aria-label','Compare wiring with source');
 box.innerHTML=`<div class="spread"><strong>${esc(item.title)} · p. ${Number(item.page)}</strong>
  <button class="alt small" type="button" data-close>Close</button></div>
  <div class="pair gap"><div><div class="spread"><b>Handout</b><button type="button" class="text" data-zoom>Zoom in</button></div>
  <div class="wire-page"><p>Rendering locally…</p></div></div>
  <div><b>Extracted wiring</b><div class="schematic wire-schematic">${drawing}</div>
  ${item.wiring_issues?.length?`<div class="note warn">${item.wiring_issues.map(esc).join('<br>')}</div>`:''}
  ${graphIssueHtml(item,i)}
  <p class="wire-pin" aria-live="polite">Select a symbol to inspect its pins, check graph warnings and fix a suspect connection.</p>
  <div id="wirePinEditor" class="wire-pin-editor" hidden></div>
  <small>Check feedback endpoints, ground, supply polarity and the selected output. A successful simulation does not verify wiring.</small>
  ${item.saved?'':'<button class="text" data-edit type="button">Edit wiring</button>'}</div></div>`;
 box.querySelector('[data-close]').onclick=()=>box.close();
 const edit=box.querySelector('[data-edit]');
 if(edit)edit.onclick=()=>{
  box.close();
  focusNetlistRow(i);
 };
 markGraphIssues(box.querySelector('.wire-schematic'),item);
 box.querySelectorAll('[data-element][data-nodes]').forEach(el=>{
  const name=el.dataset.element,pins=el.dataset.nodes.split(' '),kind=el.dataset.kind||name[0];
  const labels=pinLabels(kind,pins.length);
  const description=name+' · '+pins.map((n,j)=>(labels[j]?labels[j]+' ':'')+(n==='0'?'GND':n)).join(' · ');
  el.setAttribute('tabindex','0');el.setAttribute('role','button');el.setAttribute('aria-label',description);
  el.onclick=()=>{
   box.querySelector('.wire-pin').textContent=description;
   box.querySelectorAll('[data-element]').forEach(g=>g.classList.toggle('wire-selected',g===el));
   const editor=box.querySelector('#wirePinEditor');
   const rows=netlistRows(item.netlist,name);
   const allIssues=circuitIssues(item);
   const related=allIssues.filter(issue=>issue.component===name||(issue.components||[]).includes(name));
   const row=rows[0];
   const fieldIndexes=pinFieldIndexes(kind,pins.length);
   const pinInputs=pins.map((net,j)=>{
    const token=row?.fields?.[fieldIndexes[j]];
    const current=token??net;
    return `<label>${esc(labels[j])}<input data-pin-index="${j}" value="${esc(current==='0'?'0':current)}" ${item.saved?'disabled':''}></label>`;
   }).join('');
   const issueBox=related.length?`<div class="note warn sm">${related.map(issue=>`<div class="spread"><span>${esc(issue.message)}</span><button type="button" class="text small" data-fix-issue="${allIssues.indexOf(issue)}">Fix row</button></div>`).join('')}</div>`:'<small>No graph warning is attached to this symbol.</small>';
   editor.hidden=false;
   editor.innerHTML=`<div class="pin-fix"><div class="spread"><b>${esc(name)} pins</b><button type="button" class="alt small" data-focus-row>Focus netlist row</button></div>
    <div class="pin-grid">${pinInputs}</div>${issueBox}
    ${item.saved?'':'<div class="actions"><button type="button" class="small" data-apply-pin>Apply pin fix &amp; re-simulate locally</button></div>'}</div>`;
   editor.querySelectorAll('[data-fix-issue]').forEach(btn=>{btn.onclick=()=>{box.close();fixCircuitIssue(i,Number(btn.dataset.fixIssue))}});
   editor.querySelector('[data-focus-row]').onclick=()=>{box.close();focusNetlistRow(i,name)};
   const apply=editor.querySelector('[data-apply-pin]');
   if(apply)apply.onclick=()=>applyPinFix(i,name,kind,[...editor.querySelectorAll('[data-pin-index]')].map(input=>input.value),box).catch(e=>toast(e.message));
  };
  el.onkeydown=event=>{if(['Enter',' '].includes(event.key)){event.preventDefault();el.onclick()}}
 });
 document.body.append(box);box.onclose=()=>box.remove();box.showModal();
 const pageEl=box.querySelector('.wire-page'),zoom=box.querySelector('[data-zoom]');
 zoom.onclick=()=>{zoom.textContent=pageEl.classList.toggle('zoomed')?'Fit page':'Zoom in'};
 if(!source||!Number.isInteger(page)||page<=0){pageEl.innerHTML='<div class="note warn">Select the same PDF document again to preview the original page. Pin inspection and local re-simulation still work.</div>';return}
 const cached=imported?.pagePreviews?.[page];
 const showPreview=preview=>{
  if(!box.open)return;
  imported.pagePreviews=imported.pagePreviews||{};
  imported.pagePreviews[page]=preview;
  const img=new Image();img.src='data:image/png;base64,'+preview;img.alt='Handout page '+page;
  pageEl.replaceChildren(img);
 };
 if(cached)return showPreview(cached);
 try{
  const data=await api('studio/preview',formData(source,{page}));
  showPreview(data.preview);
 }catch(e){pageEl.textContent=e.message}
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
 <div class="cols"><div>
  ${viewToggleHtml(d,i)}
  <div id="circuitView${i}" class="schematic circuit-view" data-circuit="${i}" data-view="${activeCircuitView(d)}">${circuitViewHtml(d,i)}</div>
  ${(availableCircuitViews(d).reconstructed||availableCircuitViews(d).optimized||availableCircuitViews(d).original)?`<div class="row circuit-actions"><button type="button" class="text" onclick="enlargeCircuitView(${i})">Enlarge diagram</button>${availableCircuitViews(d).original?`<button type="button" class="text" onclick="compareWiring(${i})">Compare with PDF</button>`:''}</div>`:''}
  ${d.svg||d.views?.reconstructed||d.views?.optimized?`<small>${d.ok?"Verify wiring against the handout.":"Wiring preview only. ? marks an unknown value."}</small>`:'<p>Verify missing values and connections before simulating. Incomplete sections can still be saved inside the lab draft for later editing.</p>'}
  ${graphIssueHtml(d,i)}
 </div>
 <div><pre>${esc(d.netlist)}</pre>
 ${missing.length?`<div class="pair">${missing.map((name,j)=>missingControl(d,i,name,j)).join('')}</div>
 <div class="row"><button class="small" onclick="resolveCard(${i})">Apply & simulate locally</button>${hasSharedMissing(i)?`<button type="button" class="alt small" onclick="resolveCard(${i},false,true)">Apply to all matching sections</button>`:''}</div>`:''}</div></div>
 ${!d.saved&&d.input?`<details><summary>Correct wiring and drive</summary>
 <div id="wireIssue${i}" class="note warn sm" hidden></div>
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
 c.forEach((d,i)=>afterCardRender(i));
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
 if(d.view)result.view=d.view;
 imported.circuits[i]=result;
 $('wrap'+i).innerHTML=reviewCard(result,i);
 afterCardRender(i);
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
      if(other.view)subRes.view=other.view;
      imported.circuits[n]=subRes;
      $('wrap'+n).innerHTML=reviewCard(subRes,n);
      afterCardRender(n);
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
