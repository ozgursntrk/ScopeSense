let imported, importSource, importToken=0;
const jobStorage='scope-import-job';
let reviewSession=0;
const reviewStates=new WeakMap();
let reviewFocusMemory=null;
let reviewReturnScroll=0;

function reviewState(d){
 if(!d||typeof d!=='object')return null;
 let state=reviewStates.get(d);
 if(!state){
  state={resolveToken:0,previewToken:0,resolve:null,preview:null,status:null,ui:null,picked:undefined,activeIssue:null,previewState:null};
  reviewStates.set(d,state);
 }
 return state;
}
function cancelPendingReviewWork(){
 if(!imported?.circuits)return;
 for(const d of imported.circuits){
  const state=reviewState(d);
  if(!state)continue;
  state.resolveToken++;
  state.previewToken++;
  state.resolve=null;
  state.preview=null;
  state.pinCtrl=null;
  state.status=null;
  state.previewState=null;
 }
}
function closeReviewDialogs(){
 document.querySelectorAll('dialog.wire-compare').forEach(box=>{try{box.close()}catch(_){}});
}
function clearImportSession(){
 importToken++;reviewSession++;cancelPendingReviewWork();closeReviewDialogs();
 if(typeof rasterReviewClearSession==='function')rasterReviewClearSession();
 imported=null;importSource=null;reviewFocusMemory=null;reviewReturnScroll=0;
 sessionStorage.removeItem(jobStorage);
}
function hasUnsavedReviewRaster(){
 return typeof hasUnsavedRasterDrafts==='function'&&hasUnsavedRasterDrafts();
}
function confirmLeaveReview(){
 if(!hasUnsavedReviewRaster())return true;
 return confirm('You have unsaved local raster draft changes. Leave this review and discard those local edits?');
}
function leaveReviewHome(){
 if(!confirmLeaveReview())return;
 home();
}
function closeReviewWithConfirm(){
 if(!confirmLeaveReview())return;
 clearImportSession();home();
}
function setPreviewSourceFile(file){
 if(!file)return false;
 if(imported?.name&&file.name&&file.name!==imported.name)imported.pagePreviews={};
 importSource=file;
 return true;
}
function writeStatus(message,warning=false){
 const el=$('importStatus');
 if(el){el.className='note gap'+(warning?' warn':'');el.textContent=message}
}
async function importHandout(file){
 if(!file)return;
 const rawProvider=val('batchProvider'),fresh=$('freshImport')?.checked;
 const [provider,quality='accurate']=rawProvider.split(':');
 const input=$('batchUpload');if(input)input.value='';
 if(provider==='gemini'&&!confirm('Send the entire file, including all pages and diagrams, to Google Gemini? Large PDFs are split into sections for higher accuracy and may use your API quota.'))return;
 if(provider==='openai_compat'&&!confirm('Send the rendered handout pages to the configured external OpenAI-compatible vision API?'))return;
 reviewSession++;cancelPendingReviewWork();closeReviewDialogs();
 if(typeof rasterReviewClearSession==='function')rasterReviewClearSession();
 imported=null;importSource=file;reviewFocusMemory=null;sessionStorage.removeItem(jobStorage);
 const token=++importToken;
 if(input)input.disabled=true;
 writeStatus('Opening '+file.name+'…');
 try{
  const job=await api('studio/import-start',formData(file,{provider,quality,refresh:fresh?'1':'0'}));
  if(token!==importToken)return;
  const info={...job,name:file.name,owner:user.name};
  sessionStorage.setItem(jobStorage,JSON.stringify(info));
  await followImport(info,token)
 }catch(e){writeStatus(e.message,true)}
 finally{if(input)input.disabled=false}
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
  writeStatus((job.stage||'Processing')+' · '+Math.floor(job.seconds||0)+' s elapsed. You can return to this import from New experiment.');
  if(Date.now()-start>600000)throw Error('Still processing. Use Resume to check again.');
  await new Promise(resolve=>setTimeout(resolve,850))
 }
}
function offerResume(){
 let info=null;
 try{info=JSON.parse(sessionStorage.getItem(jobStorage)||'null')}catch(_){return}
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
 const current=imported,session=reviewSession;
 try{
  const data=await api('studio/preview',formData(importSource,{page:n}));
  if(current===imported&&session===reviewSession&&$('batchCount'))expandSource(data.preview)
 }catch(e){toast(e.message)}
}

/* ---------- Review evidence and issue model ---------- */
function normalizeIssue(issue){
 if(typeof issue==='string'){
  const message=issue.trim();
  return message?{kind:'review',message}:null;
 }
 if(!issue||typeof issue!=='object')return null;
 const message=String(issue.message??'').trim();
 if(!message)return null;
 const components=[];
 const add=value=>{const text=String(value??'').trim();if(text&&!components.includes(text))components.push(text)};
 add(issue.component);
 if(Array.isArray(issue.components))issue.components.forEach(add);
 const points=Array.isArray(issue.points)?issue.points.filter(point=>Array.isArray(point)&&point.length>=2).map(point=>point.slice(0,2)):[];
 const out={...issue,kind:String(issue.kind||'review'),message,components};
 if(components.length)out.component=components[0];
 else delete out.component;
 if(points.length)out.points=points;
 else delete out.points;
 return out;
}
function circuitIssues(d){
 if(Array.isArray(d?.graph_issues))return d.graph_issues.map(normalizeIssue).filter(Boolean);
 const out=[];
 const g=d?.graph;
 if(g&&typeof g==='object'){
  for(const u of g.unknowns||[]){
   const issue=normalizeIssue({kind:u?.kind||'unknown',message:u?.message,component:u?.component,points:u?.points});
   if(issue)out.push(issue);
  }
  for(const j of g.junctions||[]){
   if(j?.kind==='inferred-crossing'||j?.verified===false){
    const issue=normalizeIssue({kind:j.kind==='inferred-crossing'?'inferred_crossing':'unverified_junction',message:j.message||'Inferred wire crossing; verify the junction dot.',points:j.point?[j.point]:[]});
    if(issue)out.push(issue);
   }
  }
  for(const w of g.warnings||[]){
   const issue=normalizeIssue({kind:'warning',message:String(w??'')});
   if(issue)out.push(issue);
  }
 }
 return out;
}
function issueComponent(issue){
 if(!issue)return '';
 if(issue.component)return String(issue.component);
 (issue.components||[]).some(c=>String(c||'').trim());
 return String((issue.components||[]).find(c=>String(c||'').trim())||'');
}
function issueKindLabel(kind){
 const labels={
  missing_value:'Missing value',unknown_value:'Unknown value',unknown:'Unknown',
  inferred_junction:'Inferred junction',inferred_crossing:'Inferred crossing',unverified_junction:'Unverified junction',
  inferred_wire_gap:'Bridged wire gap',low_confidence_wire:'Low-confidence wire',
  low_confidence_component:'Low-confidence symbol',inferred_component:'Inferred symbol',
  warning:'Note',review:'Review note'
 };
 const key=String(kind||'review').toLowerCase();
 if(labels[key])return labels[key];
 return key.replace(/[_-]+/g,' ').replace(/^./,c=>c.toUpperCase())||'Review note';
}
function graphEvidenceAvailable(d){
 return Array.isArray(d?.graph_issues)||!!(d?.graph&&typeof d.graph==='object');
}
function reviewStatusLabel(d){
 const missing=Array.isArray(d?.missing)?d.missing:[];
 return d?.saved?'Saved':missing.length?'Values needed':!d?.ok?'Not simulated':d?.check?'Check wiring':'Simulated';
}
function reviewEvidenceHtml(d){
 const issues=circuitIssues(d),hasEvidence=graphEvidenceAvailable(d);
 const hasSim=!!d?.ok&&!!d?.simulation;
 const simText=d?.saved?'Saved section · simulation results were stored earlier and does not verify the wiring.'
  :hasSim?'Simulated locally with ngspice · simulation does not verify the wiring.'
  :(Array.isArray(d?.missing)&&d.missing.length?'Not simulated yet · enter the missing values and run a local recheck.':'Not simulated · check the wiring and drive settings, then recheck locally.');
 let graphText,cls='review-evidence';
 if(hasEvidence){
  cls+=issues.length?' has-issues':' no-issues';
  graphText=issues.length
   ?`Graph review reported ${issues.length} warning${issues.length===1?'':'s'}. Review each cue below; a warning is not proof of an error.`
   :'Graph review reported no warnings. No warning is not verification; compare the wiring with the handout.';
 }else{
  cls+=' missing-evidence';
  graphText='No graph inspection evidence was supplied for this section. Check the original handout and wiring manually.';
 }
 return `<div class="${cls}">
  <div class="review-evidence-row"><span class="review-tag">Simulation</span><span>${esc(simText)}</span></div>
  <div class="review-evidence-row"><span class="review-tag">Wiring evidence</span><span>${esc(graphText)}</span></div>
 </div>`;
}

/* ---------- Circuit views ---------- */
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
function originalImageHtml(page,preview){
 return `<div class="wire-page circuit-original" data-review-scroll="original-page"><img src="data:image/png;base64,${esc(preview)}" alt="${esc('Original handout page '+page)}"></div>`;
}
function originalLoadingHtml(i,page){
 return `<div class="wire-page circuit-original" data-original-state="loading"><div class="inline-state"><span class="spinner" aria-hidden="true"></span><span>Rendering original page ${esc(page)}…</span><button type="button" class="alt small review-cancel" onclick="cancelOriginalPreview(${i})">Cancel</button></div></div>`;
}
function originalMissingHtml(i,opts={}){
 const mismatch=importSource&&imported?.name&&importSource.name&&importSource.name!==imported.name;
 const title=opts.error?'Original page preview failed':'Original page preview unavailable';
 const message=opts.message||'Select the same PDF document again to load the original page preview.';
 return `<div class="note warn review-missing" data-original-state="${opts.error?'error':'missing'}" role="${opts.error?'alert':'status'}">
  <b>${esc(title)}</b><p>${esc(message)}</p>
  <div class="row review-missing-actions">
   ${importSource?`<button type="button" class="alt small" onclick="loadOriginalPreview(${i},{force:true})">Try again</button>`:''}
   <label class="review-file-label">Choose the same PDF<input class="review-file-input" type="file" accept=".pdf,image/*" aria-label="Choose the same handout PDF to preview the original page" onchange="attachOriginalFile(${i},this)"></label>
  </div>
  ${mismatch?`<small>Preview source ${esc(importSource.name)} differs from the imported file ${esc(imported.name)}.</small>`:''}
 </div>`;
}
function originalContentHtml(d,i){
 const page=Number(d?.page);
 if(!Number.isInteger(page)||page<=0)return '<div class="note warn review-missing"><b>No source page linked</b><p>This draft has no linked handout page. Check the wiring and netlist rows instead.</p></div>';
 const preview=imported?.pagePreviews?.[page];
 if(preview)return originalImageHtml(page,preview);
 const state=reviewState(d);
 if(state?.previewState?.status==='error')return originalMissingHtml(i,{error:true,message:state.previewState.message});
 if(state?.previewState?.status==='cancelled')return originalMissingHtml(i,{message:state.previewState.message||'Preview loading cancelled. Your place in the review was kept.'});
 if(!importSource)return originalMissingHtml(i);
 return originalLoadingHtml(i,page);
}
function circuitViewHtml(d,i){
 const view=activeCircuitView(d);
 if(view==='original')return originalContentHtml(d,i);
 const svg=currentCircuitSvg(d);
 return svg||'<p class="review-missing-inline">No schematic view is available for this circuit yet. Check the netlist rows or compare with the handout page.</p>';
}
function viewToggleHtml(d,i){
 const av=availableCircuitViews(d),view=activeCircuitView(d);
 const button=(id,label,available,why)=>`<button type="button" class="small ${view===id?'active':''}" data-view-for="${i}" data-view="${id}" aria-pressed="${view===id}" onclick="setCircuitView(${i},'${id}')" ${available?'':`disabled title="${esc(why)}"`}>${esc(label)}</button>`;
 return `<div class="view-toggle" role="group" aria-label="Circuit view">${button('original','Original (PDF)',av.original,'No source page linked')}${button('reconstructed','Reconstructed',av.reconstructed,'Not available for this draft')}${button('optimized','Optimized',av.optimized,'Not available for this draft')}</div>`;
}
function setPick(i,checked){
 const d=imported?.circuits?.[i];
 if(!d)return;
 const state=reviewState(d);
 if(state)state.picked=!!checked;
}
function markGraphIssues(root,d){
 if(!root||!d)return;
 const flagged=new Set();
 for(const issue of circuitIssues(d)){
  for(const c of [issue.component,...(issue.components||[])])if(c)flagged.add(String(c).toUpperCase());
 }
 root.querySelectorAll('[data-element]').forEach(el=>{
  const name=String(el.dataset.element||'').toUpperCase();
  el.classList.toggle('graph-flag-target',flagged.has(name));
 });
}
function afterCardRender(i){
 const d=imported?.circuits?.[i],host=$('circuitView'+i);
 if(!d||!host)return;
 markGraphIssues(host,d);
 restoreActiveIssue(i,{focus:false,scroll:false});
 const state=reviewState(d);
 if(activeCircuitView(d)==='original'&&!imported?.pagePreviews?.[Number(d.page)]&&state?.previewState?.status!=='error'&&state?.previewState?.status!=='cancelled')loadOriginalPreview(i);
}
function setCircuitView(i,view){
 const d=imported?.circuits?.[i];
 if(!d)return;
 const av=availableCircuitViews(d);
 if((view==='original'&&!av.original)||(view==='reconstructed'&&!av.reconstructed)||(view==='optimized'&&!av.optimized))return;
 const state=reviewState(d);
 if(view!=='original'&&state){state.previewToken++;state.preview=null;}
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
 restoreActiveIssue(i,{focus:false,scroll:false});
 if(view==='original'&&!imported?.pagePreviews?.[Number(d.page)]){
  const state=reviewState(d);
  if(state?.previewState?.status!=='error'&&state?.previewState?.status!=='cancelled')loadOriginalPreview(i);
 }
}
function cancelOriginalPreview(i){
 const d=imported?.circuits?.[i];
 if(!d)return;
 const state=reviewState(d);
 if(!state)return;
 state.previewToken++;
 state.preview=null;
 state.previewState={status:'cancelled',message:'Preview loading cancelled. Your place in the review was kept.'};
 const host=$('circuitView'+i);
 if(host&&activeCircuitView(d)==='original'){host.innerHTML=originalMissingHtml(i,{message:state.previewState.message});markGraphIssues(host,d);}
}
async function loadOriginalPreview(i,opts={}){
 const d=imported?.circuits?.[i],host=$('circuitView'+i);
 if(!d||!host||activeCircuitView(d)!=='original')return;
 const page=Number(d.page);
 if(!Number.isInteger(page)||page<=0)return;
 if(imported?.pagePreviews?.[page]){
  host.innerHTML=originalImageHtml(page,imported.pagePreviews[page]);
  markGraphIssues(host,d);
  return;
 }
 const state=reviewState(d);
 if(!opts.force&&(state?.previewState?.status==='error'||state?.previewState?.status==='cancelled')){
  host.innerHTML=originalContentHtml(d,i);
  return;
 }
 if(!importSource){
  if(state)state.previewState={status:'missing'};
  host.innerHTML=originalMissingHtml(i);
  return;
 }
 const source=importSource,session=reviewSession,token=++state.previewToken;
 state.previewState={status:'loading',page};
 state.preview={cancel:()=>{}};
 host.innerHTML=originalLoadingHtml(i,page);
 try{
  const data=await api('studio/preview',formData(source,{page}));
  if(token!==state.previewToken||session!==reviewSession||imported?.circuits?.[i]!==d||activeCircuitView(d)!=='original')return;
  imported.pagePreviews=imported.pagePreviews||{};
  imported.pagePreviews[page]=data.preview;
  state.previewState=null;state.preview=null;
  const hostNow=$('circuitView'+i);
  if(hostNow&&activeCircuitView(d)==='original'&&imported?.circuits?.[i]===d){hostNow.innerHTML=originalImageHtml(page,data.preview);markGraphIssues(hostNow,d);}
 }catch(e){
  if(token!==state.previewToken||session!==reviewSession||imported?.circuits?.[i]!==d||activeCircuitView(d)!=='original')return;
  state.previewState={status:'error',message:e?.message||'Could not render the original page.'};
  state.preview=null;
  const hostNow=$('circuitView'+i);
  if(hostNow&&imported?.circuits?.[i]===d)hostNow.innerHTML=originalMissingHtml(i,{error:true,message:state.previewState.message});
 }
}
function attachOriginalFile(i,input){
 const file=input?.files?.[0];
 if(!file)return;
 setPreviewSourceFile(file);
 const d=imported?.circuits?.[i];
 if(d){const state=reviewState(d);state.previewState=null;d.view='original';}
 syncCircuitView(i);
 if($('importStatus'))writeStatus('Original preview source attached: '+file.name+'. Preview stays on this computer.');
}
function enlargeCircuitView(i){
 const d=imported?.circuits?.[i];
 if(!d)return;
 if(activeCircuitView(d)==='original'){
  const page=Number(d.page),preview=imported.pagePreviews?.[page];
  if(!preview)return toast('Select the same document again to preview pages.');
  const box=document.createElement('dialog');
  box.className='wire-compare';
  box.innerHTML=`<div class="spread"><strong>${esc(d.title||d.figure||'Circuit')} · original p. ${esc(page)}</strong><button class="alt small" type="button" data-close>Close</button></div><div class="wire-page"><img src="data:image/png;base64,${esc(preview)}" alt="${esc('Original handout page '+page)}"></div>`;
  box.querySelector('[data-close]').onclick=()=>box.close();
  document.body.append(box);box.onclose=()=>box.remove();box.showModal();
  return;
 }
 const svg=currentCircuitSvg(d);
 if(svg)enlargeCircuit(svg);
}

/* ---------- Pin mapping and netlist helpers ---------- */
function pinLabels(kind,count){
 const map={Q:['Collector','Base','Emitter'],M:['Drain','Gate','Source','Body'],E:['Output','Reference','Non-inverting (+)','Inverting (−)'],D:['Anode','Cathode'],V:['Positive (+)','Negative (−)'],I:['Source','Return'],R:['Terminal A','Terminal B'],C:['Plate A','Plate B'],L:['Terminal A','Terminal B']};
 const names=map[String(kind||'').toUpperCase()]||[];
 return Array.from({length:count},(_,j)=>names[j]||('Pin '+(j+1)));
}
function pinFieldIndexes(kind,count){
 return Array.from({length:count},(_,j)=>j+1);
}
function netlistRows(netlist,id){
 return String(netlist||'').split(/\r?\n/).map((line,index)=>({line,index,fields:line.trim().split(/\s+/)}))
  .filter(row=>row.fields[0]&&row.fields[0].toUpperCase()===String(id).toUpperCase());
}
function pinCountForKind(kind){
 return ({Q:3,M:4,E:4})[String(kind||'').toUpperCase()]||2;
}
function parseNetlistComponents(netlist){
 const rows=[];
 for(const row of String(netlist||'').split(/\r?\n/)){
  const line=row.trim();
  if(!line||line.startsWith('*')||line.startsWith('.'))continue;
  const fields=line.split(/\s+/);
  const name=fields[0];if(!name)continue;
  const kind=name[0].toUpperCase(),count=pinCountForKind(kind);
  if(fields.length<1+count+1)continue;
  rows.push({name,kind,nodes:fields.slice(1,1+count),value:fields.slice(1+count).join(' '),fields});
 }
 return rows;
}
function validatePinNode(value){
 const text=String(value??'').trim();
 if(!text)return {error:'Enter a node name for every pin.'};
 if(!/^[A-Za-z0-9_]{1,20}$/.test(text))return {error:'Use 1–20 letters, digits or underscores for each node name.'};
 return {value:text};
}
function replaceNetlistLine(netlist,index,newLine){
 const text=String(netlist??'');
 const eol=text.includes('\r\n')?'\r\n':'\n';
 const lines=text.split(/\r?\n/);
 if(index<0||index>=lines.length)return text;
 lines[index]=newLine;
 return lines.join(eol);
}
function applyPinEditsToNetlist(netlist,elementId,kind,values){
 const rows=netlistRows(netlist,elementId);
 if(!rows.length)return {ok:false,error:'Netlist row not found for '+elementId+'. Use Edit wiring instead.'};
 const row=rows[0],fields=[...row.fields],indexes=pinFieldIndexes(kind,values.length);
 const cleaned=[];
 for(let j=0;j<values.length;j++){
  const checked=validatePinNode(values[j]);
  if(checked.error)return {ok:false,error:pinLabels(kind,values.length)[j]+': '+checked.error};
  cleaned.push(checked.value);
 }
 values.forEach((_,j)=>{
  const idx=indexes[j];
  if(idx!==undefined&&idx<fields.length)fields[idx]=cleaned[j];
 });
 const newLine=fields.join(' ');
 return {ok:true,netlist:replaceNetlistLine(netlist,row.index,newLine),line:newLine,row:fields};
}
function currentCardNetlist(i){
 const d=imported?.circuits?.[i];
 const field=$('wiring'+i);
 if(field&&d&&!d.saved)return field.value;
 return d?.netlist||'';
}
function clearFieldInvalid(el){
 if(el?.removeAttribute)el.removeAttribute('aria-invalid');
}
function currentCardConfig(i,d){
 const base=d?.input&&typeof d.input==='object'?d.input:{};
 const config={...(d?.config||{}),...(base.config||{})};
 const use=(key,id)=>{
  const el=$(id);
  if(el){
   const v=String(el.value??'').trim();
   config[key]=key==='frequency'||key==='amplitude'?(v===''?'':v):v;
  }
 };
 use('source','drive'+i);use('output','output'+i);use('frequency','freq'+i);use('amplitude','peak'+i);
 return config;
}
function cardInputFromDom(i,d){
 const base=d?.input&&typeof d.input==='object'?d.input:{};
 const input={...base,netlist:currentCardNetlist(i),config:currentCardConfig(i,d)};
 for(const key of ['title','summary','readings','questions','uncertainties','figure','page','variants','steps']){
  if(input[key]==null&&d?.[key]!=null)input[key]=d[key];
 }
 if(!input.graph&&d?.graph)input.graph=d.graph;
 return input;
}

/* ---------- In-card focus, highlight and issue navigation ---------- */
function findComponentTargets(root,component){
 const wanted=String(component||'').toUpperCase();
 if(!root||!wanted)return [];
 return [...root.querySelectorAll('[data-element]')].filter(el=>String(el.dataset.element||'').toUpperCase()===wanted);
}
function scrollOptions(block='center'){
 try{
  const reduced=window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;
  return {block,inline:'center',behavior:reduced?'auto':'smooth'};
 }catch(_){return {block,inline:'center'}}
}
function highlightComponentInRoot(root,component,issue=null,opts={}){
 if(!root)return false;
 const targets=findComponentTargets(root,component);
 if(!targets.length)return false;
 root.querySelectorAll('.review-component-active').forEach(el=>el.classList.remove('review-component-active'));
 targets.forEach(el=>{
  el.classList.add('review-component-active');
  if(opts.focus){
   if(!el.hasAttribute('tabindex'))el.setAttribute('tabindex','-1');
   if(issue?.message&&el.setAttribute)el.setAttribute('aria-label',(component+' — '+issue.message).slice(0,300));
  }
 });
 if(opts.focus){
  const first=targets[0];
  try{first.focus({preventScroll:true})}catch(_){try{first.focus()}catch(__){}}
 }
 if(opts.scroll!==false){
  try{targets[0].scrollIntoView(scrollOptions())}catch(_){try{targets[0].scrollIntoView()}catch(__){}}
 }
 return true;
}
function markIssueMarker(root,issue,opts={}){
 if(!root||!issue)return [];
 const component=issueComponent(issue);
 const markers=[...root.querySelectorAll('.graph-issue')].filter(el=>{
  if(component&&String(el.dataset.component||'').toUpperCase()===component.toUpperCase())return true;
  return issue.kind&&String(el.dataset.issueKind||'')===String(issue.kind);
 });
 markers.forEach(el=>el.classList.add('review-issue-active'));
 if(markers.length&&opts.scroll!==false){
  try{markers[0].scrollIntoView(scrollOptions())}catch(_){}
 }
 return markers;
}
function issueSignature(issue){
 const component=issueComponent(issue);
 return [issue.kind||'',component||'',String(issue.message||'').trim()].join('|');
}
function locateIssueInCard(i,issue,opts={}){
 const d=imported?.circuits?.[i];
 if(!d||!issue)return {found:false,view:activeCircuitView(d)};
 const component=issueComponent(issue);
 let view=activeCircuitView(d),switched=false;
 if(component){
  if(view==='original'){
   const av=availableCircuitViews(d);
   if(av.reconstructed){d.view='reconstructed';switched=true;syncCircuitView(i);}
   else if(av.optimized){d.view='optimized';switched=true;syncCircuitView(i);}
  }
  view=activeCircuitView(d);
  const host=$('circuitView'+i);
  let found=highlightComponentInRoot(host,component,issue,{focus:!!opts.focus,scroll:opts.scroll!==false});
  if(!found&&host){markIssueMarker(host,issue,{scroll:opts.scroll!==false});}
  return {found,view,switched,component};
 }
 const host=$('circuitView'+i);
 const markers=markIssueMarker(host,issue,{scroll:opts.scroll!==false});
 return {found:markers.length>0,view,switched:false,component:''};
}
function markActiveIssue(i,issue,opts={}){
 const wrap=$('wrap'+i),d=imported?.circuits?.[i];
 if(!wrap)return;
 wrap.querySelectorAll('.issue-item.is-active').forEach(el=>{el.classList.remove('is-active');el.removeAttribute('aria-current')});
 if(!issue){const state=reviewState(d);if(state)state.activeIssue=null;return;}
 const wanted=issueSignature(issue);
 wrap.querySelectorAll('.issue-item[data-issue-signature]').forEach(el=>{
  if(el.dataset.issueSignature===wanted){el.classList.add('is-active');el.setAttribute('aria-current','true')}
 });
 const state=reviewState(d);
 if(state)state.activeIssue={signature:wanted,component:issueComponent(issue),kind:issue.kind||'',message:issue.message||''};
 if(opts.locate){
  const host=$('circuitView'+i);
  if(host&&issueComponent(issue))highlightComponentInRoot(host,issueComponent(issue),issue,{focus:!!opts.focus,scroll:opts.scroll!==false});
  else if(host)markIssueMarker(host,issue,{scroll:opts.scroll!==false});
 }
}
function restoreActiveIssue(i,opts={}){
 const d=imported?.circuits?.[i],wrap=$('wrap'+i),state=reviewState(d);
 if(!d||!wrap||!state?.activeIssue)return;
 const active=state.activeIssue;
 const issues=circuitIssues(d);
 let index=issues.findIndex(issue=>issueSignature(issue)===active.signature);
 if(index<0&&active.component)index=issues.findIndex(issue=>String(issueComponent(issue)).toUpperCase()===String(active.component).toUpperCase()&&(!active.kind||issue.kind===active.kind));
 if(index<0){state.activeIssue=null;return;}
 const issue=issues[index];
 wrap.querySelectorAll('.issue-item').forEach(el=>{el.classList.remove('is-active');el.removeAttribute('aria-current')});
 const item=wrap.querySelector(`.issue-item[data-issue-index="${index}"]`);
 if(item){item.classList.add('is-active');item.setAttribute('aria-current','true')}
 const host=$('circuitView'+i);
 if(host){
  if(issueComponent(issue))highlightComponentInRoot(host,issueComponent(issue),issue,{focus:!!opts.focus,scroll:!!opts.scroll});
  else markIssueMarker(host,issue,{scroll:!!opts.scroll});
 }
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
 if(index<0){
  if(hint){hint.textContent=(message?message+' ':'')+'Component row '+component+' was not found in the wiring editor. Add it or edit the netlist manually.';hint.hidden=false}
  return;
 }
 let start=0;
 for(let n=0;n<index;n++)start+=lines[n].length+1;
 field.setSelectionRange(start,start+lines[index].length);
}
function fixCircuitIssue(i,j,options={}){
 if(options&&options.nodeType===1)options={trigger:options};
 const d=imported?.circuits?.[i],issues=circuitIssues(d),issue=issues[j];
 if(!d||!issue)return;
 document.querySelectorAll('dialog.wire-compare').forEach(box=>box.close());
 const component=issueComponent(issue);
 markActiveIssue(i,issue,{locate:true,focus:false});
 const missing=(Array.isArray(d.missing)?d.missing:[]).indexOf(component);
 if(component&&missing>=0&&$('miss'+i+'_'+missing)){
  locateIssueInCard(i,issue,{focus:false});
  const input=$('miss'+i+'_'+missing);
  const details=input.closest('details');if(details)details.open=true;
  input.scrollIntoView({block:'center'});input.focus();
  return;
 }
 if(component){
  const netlist=currentCardNetlist(i);
  const rows=netlistRows(netlist,component);
  const av=availableCircuitViews(d);
  if(rows.length){
   compareWiring(i,{component,issueIndex:j,issue,returnFocus:options.trigger||document.activeElement});
   return;
  }
  focusNetlistRow(i,component,issue.message);
  return;
 }
 focusNetlistRow(i,'',issue.message);
}
function locateCircuitIssue(i,j){
 const d=imported?.circuits?.[i],issue=circuitIssues(d)[j];
 if(!d||!issue)return;
 markActiveIssue(i,issue,{locate:true,focus:true});
 const result=locateIssueInCard(i,issue,{focus:true});
 const component=issueComponent(issue);
 if(!component&&result.found)setCardStatus(i,{type:'info',message:'This warning is not linked to one component. The matching marker is highlighted in the diagram.'});
 else if(result.switched)setCardStatus(i,{type:'info',message:'Switched to the '+activeCircuitView(d)+' view to locate '+(component||'the warning')+'.'});
 else if(component&&!result.found)setCardStatus(i,{type:'info',message:(component||'The component')+' is not drawn in this view. Use Compare with PDF or edit the netlist row.'});
}
function graphIssueHtml(d,i){
 const issues=circuitIssues(d);
 if(!issues.length)return '';
 const rows=issues.map((issue,j)=>{
  const component=issueComponent(issue);
  const missing=(Array.isArray(d?.missing)?d.missing:[]).indexOf(component);
  const primary=component?(missing>=0?'Enter value':(netlistRows(d.netlist||'',component).length?'Fix pins':'Find row')):'Open wiring';
  const signature=esc(issueSignature(issue));
  return `<li class="issue-item" data-issue-index="${j}" data-issue-signature="${signature}">
   <div class="issue-main">
    <span class="issue-kind">${esc(issueKindLabel(issue.kind))}</span>
    ${component?`<span class="issue-component">${esc(component)}</span>`:'<span class="issue-component missing">No component linked</span>'}
    <span class="issue-message">${esc(issue.message)}</span>
   </div>
   <div class="issue-actions">
    <button type="button" class="text small" onclick="locateCircuitIssue(${i},${j})">Locate</button>
    <button type="button" class="text small issue-fix" onclick="fixCircuitIssue(${i},${j},this)">${esc(primary)}</button>
   </div>
   ${Array.isArray(issue.components)&&issue.components.length>1?`<small class="issue-related">Related: ${esc(issue.components.filter(c=>c!==component).join(', '))}</small>`:''}
  </li>`;
 });
 return `<div class="note warn graph-issues" role="region" aria-label="Review warnings">
  <div class="spread"><b>Review warnings (${issues.length})</b><small>Yellow marks show inferred or suspect connections. Treat them as review cues.</small></div>
  <ul class="issue-list">${rows.join('')}</ul>
 </div>`;
}

/* ---------- Card UI state preservation ---------- */
function readCardUi(i,d){
 const wrap=$('wrap'+i);
 if(!wrap||!d)return null;
 const fields={
  wiring:$('wiring'+i)?.value,
  drive:$('drive'+i)?.value,
  output:$('output'+i)?.value,
  freq:$('freq'+i)?.value,
  peak:$('peak'+i)?.value
 };
 const missingMap={};
 (Array.isArray(d.missing)?d.missing:[]).forEach((key,j)=>{
  const el=$('miss'+i+'_'+j);
  if(el)missingMap[key]=el.value;
 });
 const details={};
 wrap.querySelectorAll('details[data-fold]').forEach(el=>{details[el.dataset.fold]=!!el.open});
 const scrolls={};
 wrap.querySelectorAll('[data-review-scroll]').forEach(el=>{scrolls[el.dataset.reviewScroll]=[el.scrollTop||0,el.scrollLeft||0]});
 const active=document.activeElement;
 let focus=null,selection=null;
 if(active&&wrap.contains(active)){
  const holder=active.closest?.('[data-review-focus]');
  if(holder)focus=holder.dataset.reviewFocus;
  else if(active.dataset?.reviewFocus)focus=active.dataset.reviewFocus;
  if(typeof active.selectionStart==='number')selection=[active.selectionStart,active.selectionEnd,active.selectionDirection||'none'];
 }
 const pick=$('pick'+i);
 return {
  fields,
  missingMap,
  details,
  picked:pick&&!pick.disabled?!!pick.checked:!!reviewState(d)?.picked,
  view:activeCircuitView(d),
  focus,
  selection,
  scrolls,
  scrollX:Number(window.scrollX)||0,
  scrollY:Number(window.scrollY)||0,
  activeIssue:reviewState(d)?.activeIssue||null
 };
}
function captureReviewHeader(){
 if(imported&&$('importLabTitle'))imported.labTitle=$('importLabTitle').value;
}
function captureAllCardUi(){
 if(!imported?.circuits)return;
 let focused=null;
 const active=document.activeElement;
 for(let i=0;i<imported.circuits.length;i++){
  const d=imported.circuits[i],wrap=$('wrap'+i);
  if(!wrap)continue;
  const ui=readCardUi(i,d);
  if(!ui)continue;
  const state=reviewState(d);
  state.ui=ui;
  if(ui.picked!==undefined)state.picked=ui.picked;
  if(ui.view)d.view=ui.view;
  if(ui.activeIssue)state.activeIssue=ui.activeIssue;
  if(active&&wrap.contains(active)&&ui.focus)focused={d,ui};
 }
 reviewFocusMemory=focused;
 captureReviewHeader();
}
function applyRestoredUi(i,d,ui){
 const wrap=$('wrap'+i);
 if(!wrap||!ui)return;
 const state=reviewState(d);
 if(ui.picked!==undefined)state.picked=ui.picked;
 const pick=$('pick'+i);
 if(pick&&!pick.disabled)pick.checked=!!ui.picked;
 if(ui.fields){
  const map={wiring:'wiring'+i,drive:'drive'+i,output:'output'+i,freq:'freq'+i,peak:'peak'+i};
  for(const [key,id] of Object.entries(map)){
   const el=$(id);
   if(el&&ui.fields[key]!==undefined)el.value=ui.fields[key];
  }
 }
 if(ui.missingMap&&Array.isArray(d.missing)){
  d.missing.forEach((key,j)=>{
   if(Object.prototype.hasOwnProperty.call(ui.missingMap,key)){
    const el=$('miss'+i+'_'+j);
    if(el)el.value=ui.missingMap[key];
   }
  });
 }
 if(ui.details){
  wrap.querySelectorAll('details[data-fold]').forEach(el=>{
   if(Object.prototype.hasOwnProperty.call(ui.details,el.dataset.fold))el.open=!!ui.details[el.dataset.fold];
  });
 }
 if(ui.activeIssue)state.activeIssue=ui.activeIssue;
 restoreActiveIssue(i,{focus:false,scroll:false});
 if(ui.scrolls)restoreScrollContainers(wrap,ui.scrolls);
}
function restoreScrollContainers(root,scrolls){
 if(!root||!scrolls)return;
 root.querySelectorAll('[data-review-scroll]').forEach(el=>{
  const saved=scrolls[el.dataset.reviewScroll];
  if(!saved)return;
  el.scrollTop=saved[0]||0;el.scrollLeft=saved[1]||0;
 });
}
function findCardFocusTarget(i,key,d){
 const wrap=$('wrap'+i);
 if(!wrap||!key)return null;
 if(key.startsWith('fold:')){
  const name=key.slice(5);
  return [...wrap.querySelectorAll('details[data-fold]')].find(el=>el.dataset.fold===name)?.querySelector('summary')||null;
 }
 if(key==='missing'){
  return null;
 }
 return [...wrap.querySelectorAll('[data-review-focus]')].find(el=>el.dataset.reviewFocus===key)||null;
}
function restoreFocusFromUi(i,d,ui,fallbackToStatus=false){
 if(!ui?.focus)return;
 let target=findCardFocusTarget(i,ui.focus,d);
 if(!target&&fallbackToStatus)target=$('reviewStatus'+i);
 if(!target)return;
 try{target.focus({preventScroll:true})}catch(_){try{target.focus()}catch(__){}}
 if(ui.selection&&typeof target.setSelectionRange==='function'&&typeof ui.selection[0]==='number'){
  try{target.setSelectionRange(ui.selection[0],ui.selection[1]??ui.selection[0],ui.selection[2]||'none')}catch(_){}
 }
}
function restoreReviewFocus(circuitsList){
 if(!reviewFocusMemory)return;
 const {d,ui}=reviewFocusMemory;
 reviewFocusMemory=null;
 const i=circuitsList.indexOf(d);
 if(i<0)return;
 let target=findCardFocusTarget(i,ui.focus,d);
 if(target&&target.disabled){
  target=[...($('wrap'+i)?.querySelectorAll('[data-review-focus]')||[])].find(el=>!el.disabled)||null;
 }
 if(!target)return;
 try{target.focus({preventScroll:true})}catch(_){try{target.focus()}catch(__){}}
 if(ui.selection&&typeof target.setSelectionRange==='function'&&typeof ui.selection[0]==='number'){
  try{target.setSelectionRange(ui.selection[0],ui.selection[1]??ui.selection[0],ui.selection[2]||'none')}catch(_){}
 }
}
function restoreWindowScroll(x,y){
 try{window.scrollTo(Number(x)||0,Number(y)||0)}catch(_){}
}
function setImportLabTitle(value){
 if(imported)imported.labTitle=value;
}

/* ---------- Local resolve, retry and cancel ---------- */
function reviewField(label,id,value='',key='',type='text',extra=''){
 return `<label>${esc(label)}<input id="${esc(id)}" type="${esc(type)}" value="${esc(value??'')}" ${key?`data-review-focus="${esc(key)}"`:''} oninput="clearFieldInvalid(this)" ${extra}></label>`;
}
function missingControl(d,i,key,j){
 const id='miss'+i+'_'+j,focusKey='missing:'+key;
 const state=reviewState(d);
 const live=state?.ui?.missingMap&&Object.prototype.hasOwnProperty.call(state.ui.missingMap,key)?state.ui.missingMap[key]:undefined;
 const current=live!==undefined?live:(d.values?.[key]??'');
 const keyText=String(key??''),options=d.choices?.[keyText.slice(1)];
 if(keyText.startsWith('@')&&Array.isArray(options)&&options.length){
  return `<label>${esc(keyText==='@source'?'Drive source':'Output node')}<select id="${esc(id)}" data-review-focus="${esc(focusKey)}" onchange="clearFieldInvalid(this)"><option value="">Select from the diagram</option>${options.map(n=>`<option value="${esc(n)}" ${String(current)===String(n)?'selected':''}>${esc(n)}</option>`).join('')}</select></label>`;
 }
 const label=keyText==='@frequency'?'Drive frequency (Hz)':keyText==='@amplitude'?'Peak amplitude (V)':keyText;
 return reviewField(label,id,current,focusKey);
}
function statusHtml(i,status){
 if(!status)return '';
 if(status.type==='loading'){
  return `<div class="inline-loading review-status-box"><span class="spinner" aria-hidden="true"></span><span>${esc(status.message||'Working locally…')}</span><button type="button" class="alt small review-cancel" onclick="cancelResolve(${i})">Cancel</button></div>`;
 }
 if(status.type==='error'){
  return `<div class="note warn review-status-box" role="alert"><b>${esc(status.title||'Local check failed')}</b><p>${esc(status.message||'Could not complete the local check. Your edits were kept.')}</p><div class="row review-status-actions"><button type="button" class="alt small" data-review-focus="retry" onclick="retryResolve(${i})">Retry</button><button type="button" class="text small" onclick="dismissResolveStatus(${i})">Dismiss</button></div></div>`;
 }
 if(status.type==='cancelled'){
  return `<div class="note review-status-box review-status-cancelled"><span>${esc(status.message||'Local check cancelled. Your edits were kept.')}</span><button type="button" class="text small" onclick="dismissResolveStatus(${i})">Dismiss</button></div>`;
 }
 if(status.type==='outcome'){
  const tone=status.tone==='warn'?' warn':'';
  return `<div class="note review-status-box${tone}" role="status"><b>${esc(status.title||'Local check finished')}</b><p>${esc(status.message||'')}</p>${status.detail?`<p class="sm">${esc(status.detail)}</p>`:''}</div>`;
 }
 return `<div class="note review-status-box"><span>${esc(status.message||'')}</span></div>`;
}
function setCardStatus(i,status){
 const d=imported?.circuits?.[i];
 if(d&&status)reviewState(d).status=status;
 const box=$('reviewStatus'+i);
 if(!box)return;
 if(!status){box.hidden=true;box.innerHTML='';return;}
 box.hidden=false;
 box.innerHTML=statusHtml(i,status);
}
function dismissResolveStatus(i){
 const d=imported?.circuits?.[i];
 if(d){const state=reviewState(d);if(state&&state.resolve?.button)setButtonBusy(state.resolve.button,false);if(state)state.status=null;}
 const box=$('reviewStatus'+i);
 if(box){box.hidden=true;box.innerHTML=''}
}
function validateMissingInputs(i,d){
 const missing=Array.isArray(d?.missing)?d.missing:[];
 let first=null;
 missing.forEach((key,j)=>{
  const el=$('miss'+i+'_'+j);
  if(!el)return;
  if(!String(el.value??'').trim()){
   el.setAttribute('aria-invalid','true');
   if(!first)first=el;
  }else el.removeAttribute('aria-invalid');
 });
 if(first){
  const details=first.closest('details');if(details)details.open=true;
  try{first.scrollIntoView({block:'center'})}catch(_){}
  try{first.focus({preventScroll:true})}catch(_){try{first.focus()}catch(__){}}
  return first;
 }
 return null;
}
function readMissingValues(i,d){
 return Object.fromEntries((Array.isArray(d?.missing)?d.missing:[]).map((key,j)=>[key,String($('miss'+i+'_'+j)?.value??'').trim()]));
}
function setButtonBusySafe(button,busy,label){
 if(!button)return;
 if(typeof setButtonBusy==='function')setButtonBusy(button,busy,label);
 else{button.disabled=!!busy;if(busy)button.dataset.busy='1';else delete button.dataset.busy;}
}
function applyResultUiAndStatus(i,oldD,result,ctx={}){
 const oldState=reviewState(oldD);
 const live=ctx.live||readCardUi(i,oldD)||{};
 const submitted=ctx.submitted||{};
 if(oldState){
  oldState.previewToken++;
  oldState.preview=null;
  oldState.pinCtrl=null;
  reviewStates.set(result,oldState);
 }
 if(live.view&&availableCircuitViews(result)[live.view])result.view=live.view;
 else if(oldD?.view&&availableCircuitViews(result)[oldD.view])result.view=oldD.view;
 const priorStatus=oldState?.status||null;
 const priorPicked=live.picked;
 imported.circuits[i]=result;
 const state=reviewState(result);
 if(priorPicked!==undefined)state.picked=priorPicked;
 if(live.activeIssue)state.activeIssue=live.activeIssue;
 const wrap=$('wrap'+i);
 if(!wrap)return {unapplied:false};
 const scroll=[live.scrollX, live.scrollY];
 wrap.innerHTML=reviewCard(result,i);
 afterCardRender(i);
 // Details stay open where the instructor had them open.
 if(live.details){
  wrap.querySelectorAll('details[data-fold]').forEach(el=>{
   if(Object.prototype.hasOwnProperty.call(live.details,el.dataset.fold))el.open=!!live.details[el.dataset.fold];
  });
 }
 const pick=$('pick'+i);
 if(pick&&!pick.disabled&&priorPicked!==undefined)pick.checked=!!priorPicked;
 // Preserve typed missing values, even if this recheck did not submit them.
 if(Array.isArray(result.missing)){
  result.missing.forEach((key,j)=>{
   const el=$('miss'+i+'_'+j);
   if(!el)return;
   if(live.missingMap&&Object.prototype.hasOwnProperty.call(live.missingMap,key))el.value=live.missingMap[key];
   else if(result.values&&result.values[key]!=null)el.value=String(result.values[key]);
  });
 }
 let unapplied=false;
 const fieldChanged=(key,id)=>{
  if(!live.fields||!submitted.fields)return;
  if(live.fields[key]!==submitted.fields[key]){
   const el=$(id);
   if(el&&live.fields[key]!==undefined){el.value=live.fields[key];unapplied=true}
  }
 };
 fieldChanged('wiring','wiring'+i);fieldChanged('drive','drive'+i);fieldChanged('output','output'+i);fieldChanged('freq','freq'+i);fieldChanged('peak','peak'+i);
 if(live.missingMap&&submitted.missingMap){
  for(const [key,value] of Object.entries(live.missingMap)){
   if(value!==submitted.missingMap[key]&&!(Array.isArray(result.missing)&&result.missing.includes(key)))unapplied=true;
  }
 }
 if(live.picked!==undefined&&priorPicked!==undefined){
  // already restored above
 }
 if(live.activeIssue)restoreActiveIssue(i,{focus:false,scroll:false});
 if(live.scrolls)restoreScrollContainers(wrap,live.scrolls);
 restoreWindowScroll(scroll[0],scroll[1]);
 if(live.focus)restoreFocusFromUi(i,result,live,true);
 if(!ctx.silent){
  if(ctx.outcome)setCardStatus(i,ctx.outcome);
  else if(priorStatus&&priorStatus.type!=='loading')setCardStatus(i,priorStatus);
  else setCardStatus(i,null);
 }
 return {unapplied};
}
async function performResolve(i,opts={}){
 const recheck=!!opts.recheck,propagate=!!opts.propagate;
 const d=imported?.circuits?.[i];
 if(!d)return {status:'missing'};
 const state=reviewState(d);
 if(state.resolve?.busy)return {status:'busy'};
 state.lastResolve={recheck,propagate};
 let values={},input;
 if(!recheck){
  const invalid=validateMissingInputs(i,d);
  if(invalid){
   const message='Fill in each missing value. Use 1k for 1000 and 10u for 10 micro.';
   setCardStatus(i,{type:'error',title:'Missing values',message});
   if(opts.modalCtrl)opts.modalCtrl.setError?.(message);
   return {status:'invalid'};
  }
  values=readMissingValues(i,d);
 }
 input=cardInputFromDom(i,d);
 const token=++state.resolveToken,session=reviewSession;
 const submitted=readCardUi(i,d)||{};
 const button=opts.button||(opts.recheck?$('wrap'+i)?.querySelector('[data-review-focus="recheck"]'):$('wrap'+i)?.querySelector('[data-review-focus="apply"]'));
 state.resolve={busy:true,token,recheck,propagate,button,modalCtrl:opts.modalCtrl||null,submitted,values,input};
 state.lastResolve={recheck,propagate};
 setButtonBusySafe(button,true,recheck?'Rechecking…':'Simulating…');
 if(opts.modalCtrl?.setBusy)opts.modalCtrl.setBusy();
 setCardStatus(i,{type:'loading',message:recheck?'Rechecking wiring and simulating locally…':'Applying values and simulating locally…'});
 let data;
 try{
  data=await api('studio/resolve',{input,values,recheck});
 }catch(error){
  if(token!==state.resolveToken||session!==reviewSession){return {status:'cancelled'}}
  state.resolve=null;
  setButtonBusySafe(button,false);
  setCardStatus(i,{type:'error',title:recheck?'Local recheck failed':'Simulation failed',message:error?.message||'Could not complete the local check. Your edits were kept.'});
  if(opts.modalCtrl?.setError)opts.modalCtrl.setError(error?.message||'Could not complete the local check. Pin edits were kept in the wiring editor.');
  return {status:'error',error};
 }
 if(token!==state.resolveToken||session!==reviewSession)return {status:'cancelled'};
 if(!imported||imported.circuits?.[i]!==d)return {status:'cancelled'};
 const live=readCardUi(i,d)||{};
 state.resolve=null;
 const outcome=buildOutcomeStatus(data,recheck);
 const applied=applyResultUiAndStatus(i,d,data,{submitted,live,outcome,silent:false});
 if(applied.unapplied){
  outcome.message+=' Changes made while rechecking were kept where possible; run Recheck locally again to apply them.';
  setCardStatus(i,outcome);
 }
 updateBatchCount();
 let propagated=0;
 if(propagate)propagated=await propagateSharedValues(i,data,values,{session});
 else showSharedPlaceholders(i,values);
 const resultStatus=data?.missing?.length?'Fill in the missing values.':data?.ok?'Simulation complete. Review the new settings.':'Check the wiring and drive settings.';
 toast(propagated?`Applied shared values to ${propagated+1} sections.`:resultStatus);
 return {status:'ok',result:data,propagated,unapplied:applied.unapplied};
}
function buildOutcomeStatus(result,recheck){
 if(Array.isArray(result?.missing)&&result.missing.length){
  return {type:'outcome',tone:'warn',title:'Review updated',message:'Local check finished, but values are still missing. Enter them and apply again.'};
 }
 if(!result?.ok){
  return {type:'outcome',tone:'warn',title:'Review updated',message:'Local check finished, but the circuit is still not simulated. Check the wiring and drive settings.'};
 }
 if(result?.check){
  return {type:'outcome',tone:'warn',title:'Simulated locally',message:'Simulation ran locally. Wiring warnings remain; review them below. Simulation does not verify the wiring.'};
 }
 return {type:'outcome',tone:'info',title:'Simulated locally',message:'Simulation ran locally. Simulation does not verify the wiring; compare with the handout.'};
}
function showSharedPlaceholders(i,values){
 const sharedParts=Object.fromEntries(Object.entries(values||{}).filter(([key])=>!String(key).startsWith('@')));
 if(!Object.keys(sharedParts).length)return;
 imported.circuits.forEach((other,n)=>{
  if(n===i||!other)return;
  for(const [name,value] of Object.entries(sharedParts)){
   const j=Array.isArray(other.missing)?other.missing.indexOf(name):-1;
   const el=j>=0?$('miss'+n+'_'+j):null;
   if(el)el.placeholder='Previous '+name+' = '+value;
  }
 });
}
async function propagateSharedValues(i,result,values,ctx={}){
 const sharedParts=Object.fromEntries(Object.entries(values||{}).filter(([key,value])=>!String(key).startsWith('@')&&String(value).trim()));
 let propagated=0;
 if(!Object.keys(sharedParts).length)return 0;
 for(let n=0;n<imported.circuits.length;n++){
  if(n===i)continue;
  const other=imported.circuits[n];
  if(!other||!Array.isArray(other.missing)||!other.missing.length)continue;
  const overlap=other.missing.filter(key=>key in sharedParts);
  if(!overlap.length)continue;
  const otherState=reviewState(other);
  if(otherState.resolve?.busy)continue;
  const canAuto=other.missing.every(key=>key in sharedParts);
  if(canAuto){
   const otherToken=++otherState.resolveToken,session=ctx.session??reviewSession;
   const submitted=readCardUi(n,other)||{};
   const input=cardInputFromDom(n,other);
   try{
    const subRes=await api('studio/resolve',{input,values:Object.fromEntries(other.missing.map(key=>[key,sharedParts[key]])),recheck:false});
    if(otherToken!==otherState.resolveToken||session!==reviewSession||imported?.circuits?.[n]!==other)continue;
    const live=readCardUi(n,other)||{};
    applyResultUiAndStatus(n,other,subRes,{
     submitted,live,silent:false,
     outcome:{type:'outcome',tone:subRes?.ok?'info':'warn',title:'Shared values applied',message:subRes?.ok?'Simulated locally with the shared values. Simulation does not verify the wiring.':'Local check finished, but this section still needs attention.'}
    });
    propagated++;
   }catch(_){/* keep the sibling editable; the main card result is still valid */}
  }else{
   overlap.forEach(key=>{
    const j=other.missing.indexOf(key);
    const el=j>=0?$('miss'+n+'_'+j):null;
    if(el)el.value=sharedParts[key];
   });
   propagated++;
  }
 }
 return propagated;
}
function cancelResolve(i){
 const d=imported?.circuits?.[i];
 if(!d)return;
 const state=reviewState(d);
 if(!state.resolve?.busy)return;
 const current=state.resolve;
 state.resolveToken++;
 state.resolve=null;
 setButtonBusySafe(current.button,false);
 setCardStatus(i,{type:'cancelled',message:'Local check cancelled. Your edits were kept.'});
 if(current.modalCtrl?.setCancelled)current.modalCtrl.setCancelled();
}
function retryResolve(i){
 const d=imported?.circuits?.[i];
 if(!d)return;
 const state=reviewState(d);
 const last=state.lastResolve||{recheck:true,propagate:false};
 setCardStatus(i,{type:'loading',message:last.recheck?'Retrying local recheck…':'Retrying simulation…'});
 const button=last.recheck?$('wrap'+i)?.querySelector('[data-review-focus="recheck"]'):$('wrap'+i)?.querySelector('[data-review-focus="apply"]');
 resolveCard(i,!!last.recheck,!!last.propagate,button);
}
function resolveCard(i,recheck=false,propagate=false,button=null){
 return performResolve(i,{recheck,propagate,button});
}
function updateBatchCount(){
 const el=$('batchCount');
 if(!el||!imported)return;
 const c=Array.isArray(imported.circuits)?imported.circuits:[];
 const ready=c.filter(d=>d.ok).length;
 const unresolved=c.filter(d=>!d.ok||d.check).length;
 const rasterCount=Array.isArray(imported.incomplete_figures)?imported.incomplete_figures.length:0;
 el.textContent=`${imported.method||''} · ${ready} of ${c.length} simulated${unresolved?' · '+unresolved+' need attention':''}${rasterCount?` · ${rasterCount} incomplete figure${rasterCount===1?'':'s'} · review only · not simulated`:''}`;
}

/* ---------- Compare & pin inspection dialog ---------- */
function modalIssuesHtml(d){
 const issues=circuitIssues(d);
 if(!issues.length)return '';
 return `<div class="note warn graph-issues review-modal-issues" role="region" aria-label="Review warnings">
  <div class="spread"><b>Review warnings (${issues.length})</b><small>Select one to inspect its component.</small></div>
  <ul class="issue-list">${issues.map((issue,j)=>{
   const component=issueComponent(issue);
   return `<li class="issue-item" data-issue-index="${j}">
    <div class="issue-main"><span class="issue-kind">${esc(issueKindLabel(issue.kind))}</span>${component?`<span class="issue-component">${esc(component)}</span>`:'<span class="issue-component missing">No component linked</span>'}<span class="issue-message">${esc(issue.message)}</span></div>
    <div class="issue-actions"><button type="button" class="text small" data-modal-issue="${j}">${component?'Inspect':'Show'}</button></div>
   </li>`;
  }).join('')}</ul>
 </div>`;
}
function modalStatusHtml(status){
 if(!status)return '';
 if(status.type==='loading')return `<div class="inline-loading review-status-box"><span class="spinner" aria-hidden="true"></span><span>${esc(status.message||'Working locally…')}</span><button type="button" class="alt small review-cancel" data-modal-cancel>Cancel</button></div>`;
 if(status.type==='error')return `<div class="note warn review-status-box" role="alert"><b>${esc(status.title||'Pin fix failed')}</b><p>${esc(status.message||'Your pin edits were kept in the wiring editor.')}</p><div class="row review-status-actions"><button type="button" class="alt small" data-modal-retry>Retry</button><button type="button" class="text small" data-modal-dismiss>Dismiss</button></div></div>`;
 if(status.type==='cancelled')return `<div class="note review-status-box review-status-cancelled"><span>${esc(status.message||'Local check cancelled. Pin edits were kept in the wiring editor.')}</span></div>`;
 if(status.type==='validation')return `<div class="note warn review-status-box" role="alert"><b>Check pin names</b><p>${esc(status.message||'')}</p></div>`;
 return '';
}
function compareWiring(i,options={}){
 const item=imported?.circuits?.[i];
 if(!item)return;
 const netlist=currentCardNetlist(i);
 const drawing=item.views?.reconstructed||item.svg||item.views?.optimized||'';
 const page=Number(item.page);
 const hasPage=Number.isInteger(page)&&page>0;
 const parsed=parseNetlistComponents(netlist);
 if(!drawing&&!hasPage&&!parsed.length)return;
 const returnFocus=options.returnFocus||document.activeElement;
 const box=document.createElement('dialog');
 box.className='wire-compare';
 box.setAttribute('aria-label','Compare wiring with source');
 box.innerHTML=`<div class="spread review-modal-head"><strong>${esc(item.title||item.figure||'Circuit')} · p. ${esc(hasPage?page:'—')}</strong>
  <button class="alt small" type="button" data-close>Close</button></div>
  <div class="pair gap review-compare-grid">
   <div class="review-pane"><div class="spread"><b>Handout</b><button type="button" class="text" data-zoom>Zoom in</button></div>
    <div class="wire-page review-handout" data-review-scroll="compare-handout"><div class="inline-loading"><span class="spinner" aria-hidden="true"></span><span>Rendering locally…</span></div></div></div>
   <div class="review-pane"><div class="spread"><b>Extracted wiring</b><div class="row">${item.saved?'':'<button class="text small" data-edit type="button">Edit wiring</button>'}</div></div>
    <div class="schematic wire-schematic">${drawing||'<div class="note warn review-missing"><b>No schematic drawing supplied</b><p>Choose a component below or edit a netlist row to inspect the pins.</p></div>'}</div>
    ${item.wiring_issues?.length?`<div class="note warn">${item.wiring_issues.map(esc).join('<br>')}</div>`:''}
    <div class="wire-pin" aria-live="polite">Select a symbol or choose a component to inspect its pins, check warnings and fix a suspect connection.</div>
    <div class="row review-component-row"><label class="grow">Component<select data-component-select aria-label="Choose component to inspect"><option value="">Select a component…</option>${parsed.length?parsed.map((c,idx)=>`<option value="${idx}">${esc(c.name)} · ${esc(c.kind)}${c.value?' · '+esc(c.value):''}</option>`).join(''):'<option value="" disabled>No component rows found</option>'}</select></label></div>
    <div class="wire-pin-editor" data-pin-editor hidden></div>
    ${modalIssuesHtml(item)}
    ${!graphEvidenceAvailable(item)?'<div class="note review-evidence missing-evidence"><span>No graph inspection evidence was supplied for this section. Pin inspection and local re-simulation still work.</span></div>':''}
    <small>Check feedback endpoints, ground, supply polarity and the selected output. A successful simulation does not verify wiring.</small>
    <div data-compare-status role="status" aria-live="polite"></div>
   </div>
  </div>`;
 document.body.append(box);
 let previewSeq=0;
 let pinBusy=false;
 let pinRetry=null;
 let lastSelected=null;
 let closedBySuccess=false;
 const previewEl=box.querySelector('.review-handout');
 const zoom=box.querySelector('[data-zoom]');
 const pinHint=box.querySelector('.wire-pin');
 const editor=box.querySelector('[data-pin-editor]');
 const compareStatus=box.querySelector('[data-compare-status]');
 const selectEl=box.querySelector('[data-component-select]');
 const modalState=reviewState(item);
 const setModalStatus=status=>{
  if(!compareStatus||!box.isConnected)return;
  compareStatus.innerHTML=modalStatusHtml(status);
  const cancelBtn=compareStatus.querySelector('[data-modal-cancel]');
  if(cancelBtn)cancelBtn.onclick=()=>cancelResolve(i);
  const dismissBtn=compareStatus.querySelector('[data-modal-dismiss]');
  if(dismissBtn)dismissBtn.onclick=()=>setModalStatus(null);
 };
 const setEditorDisabled=busy=>{
  box.querySelectorAll('[data-pin-index],[data-component-select],[data-focus-row]').forEach(el=>{el.disabled=!!busy});
  const apply=editor.querySelector('[data-apply-pin]');
  if(apply&&!item.saved){setButtonBusySafe(apply,busy,busy?'Re-simulating…':'');apply.disabled=!!busy;}
 };
 const modalCtrl={
  box,
  isOpen:()=>box.isConnected&&box.open,
  setBusy(){
   pinBusy=true;
   setEditorDisabled(true);
   const pinStatus=editor.querySelector('[data-pin-status]');
   if(pinStatus){
    pinStatus.innerHTML=modalStatusHtml({type:'loading',message:'Applying pin fix and re-simulating locally…'});
    const cancel=pinStatus.querySelector('[data-modal-cancel]');
    if(cancel)cancel.onclick=()=>cancelResolve(i);
   }
   setModalStatus(null);
  },
  setError(message){
   pinBusy=false;
   setEditorDisabled(false);
   if(item.saved)setEditorDisabled(true);
   const pinStatus=editor.querySelector('[data-pin-status]');
   if(pinStatus){
    pinStatus.innerHTML=modalStatusHtml({type:'error',title:'Pin fix did not simulate',message:message||'Your pin edits were kept in the wiring editor. Fix the values or retry.'});
    const retry=pinStatus.querySelector('[data-modal-retry]');
    if(retry)retry.onclick=()=>{if(pinRetry)pinRetry()};
    const dismiss=pinStatus.querySelector('[data-modal-dismiss]');
    if(dismiss)dismiss.onclick=()=>{pinStatus.innerHTML=''};
   }
   setModalStatus(null);
  },
  setCancelled(){
   pinBusy=false;
   setEditorDisabled(false);
   if(item.saved)setEditorDisabled(true);
   const pinStatus=editor.querySelector('[data-pin-status]');
   if(pinStatus)pinStatus.innerHTML=modalStatusHtml({type:'cancelled',message:'Local check cancelled. Pin edits were kept in the wiring editor and were not simulated.'});
   setModalStatus(null);
  }
 };
 modalState.pinCtrl=modalCtrl;
 const syncSymbols=()=>{
  box.querySelectorAll('[data-element][data-nodes]').forEach(el=>{
   const name=el.dataset.element||'',pins=String(el.dataset.nodes||'').trim().split(/\s+/).filter(Boolean),kind=el.dataset.kind||name[0]||'';
   const labels=pinLabels(kind,pins.length);
   const description=name+' · '+pins.map((n,j)=>(labels[j]?labels[j]+' ':'')+(n==='0'?'GND':n)).join(' · ');
   el.setAttribute('tabindex','0');el.setAttribute('role','button');el.setAttribute('aria-label',description);
   if(el.dataset.reviewBound==='1')return;
   el.dataset.reviewBound='1';
   el.onclick=()=>{if(!pinBusy)selectCompareComponent(name,{kind,pins,focusEditor:false,fromSymbol:true})};
   el.onkeydown=event=>{if(['Enter',' '].includes(event.key)){event.preventDefault();if(!pinBusy)selectCompareComponent(name,{kind,pins,focusEditor:true,fromSymbol:true})}};
  });
 };
 const highlightSelected=name=>{
  box.querySelectorAll('[data-element]').forEach(g=>g.classList.toggle('wire-selected',String(g.dataset.element||'').toUpperCase()===String(name||'').toUpperCase()));
 };
 const selectCompareComponent=(name,opts={})=>{
  const wanted=String(name||'').toUpperCase();
  if(!wanted||pinBusy)return false;
  const currentNetlist=currentCardNetlist(i);
  const rows=parseNetlistComponents(currentNetlist);
  const row=rows.find(c=>c.name.toUpperCase()===wanted);
  const sourceSymbol=findComponentTargets(box,wanted)[0];
  const sourceKind=opts.kind||sourceSymbol?.dataset.kind||row?.kind||wanted[0];
  const sourceNodes=opts.pins||(sourceSymbol?.dataset.nodes?String(sourceSymbol.dataset.nodes).trim().split(/\s+/).filter(Boolean):[]);
  const displayName=row?.name||sourceSymbol?.dataset.element||name;
  const pinNodes=row?.nodes?.length?row.nodes:sourceNodes;
  const kind=row?.kind||sourceKind||String(displayName||'')[0]||'';
  const labels=pinLabels(kind,pinNodes.length);
  const description=displayName+' · '+pinNodes.map((n,j)=>(labels[j]?labels[j]+' ':'')+(n==='0'?'GND':n)).join(' · ')+(row?.value?' · value '+row.value:'');
  pinHint.textContent=description;
  lastSelected={name:displayName,kind,row,nodes:pinNodes};
  highlightSelected(wanted);
  if(selectEl){
   const idx=rows.findIndex(c=>c.name.toUpperCase()===wanted);
   selectEl.value=idx>=0?String(idx):'';
  }
  if(!pinNodes.length){
   editor.hidden=false;
   editor.innerHTML=`<div class="note warn review-status-box"><b>${esc(displayName)}</b><p>No pin row or symbol data was found for this component. Use the wiring editor to inspect its netlist row.</p></div>`;
   return true;
  }
  const indexes=pinFieldIndexes(kind,pinNodes.length);
  const current=pinNodes.map((net,j)=>{
   const token=row?.fields?.[indexes[j]];
   return token??net;
  });
  const value=row?.fields?.slice(1+pinNodes.length).join(' ')||row?.value||'';
  const allIssues=circuitIssues(item);
  const related=allIssues.filter(issue=>{
   const comp=issueComponent(issue);
   return String(comp).toUpperCase()===String(displayName).toUpperCase()||(issue.components||[]).some(c=>String(c).toUpperCase()===String(displayName).toUpperCase());
  });
  const pinInputs=pinNodes.map((net,j)=>`<label>${esc(labels[j])}<input data-pin-index="${j}" value="${esc(current[j]==='0'?'0':current[j])}" aria-label="${esc(labels[j]+' for '+displayName)}" autocomplete="off" spellcheck="false" ${item.saved?'disabled':''}></label>`).join('');
  const relatedHtml=related.length
   ?`<div class="note warn sm review-related-issues">${related.map(issue=>`<div>${esc(issue.message)}</div>`).join('')}</div>`
   :'<small>No graph warning is attached to this symbol.</small>';
  editor.hidden=false;
  editor.innerHTML=`<div class="pin-fix"><div class="spread"><b>${esc(displayName)} pins</b><button type="button" class="alt small" data-focus-row>Focus netlist row</button></div>
   <div class="row review-pin-meta">${value?`<span class="review-pin-value">Value kept: <b>${esc(value)}</b></span>`:''}${item.saved?'<span class="pill">Saved · read only</span>':''}</div>
   <div class="pin-grid">${pinInputs}</div>${relatedHtml}
   <div data-pin-status role="status" aria-live="polite"></div>
   ${item.saved?'':'<div class="actions"><button type="button" class="small" data-apply-pin>Apply pin fix &amp; re-simulate locally</button></div>'}</div>`;
  editor.querySelector('[data-focus-row]').onclick=()=>{box.close();focusNetlistRow(i,displayName);const wiring=$('wiring'+i);const details=wiring?.closest('details');if(details)details.open=true};
  const applyBtn=editor.querySelector('[data-apply-pin]');
  const runApply=async()=>{
   if(!applyBtn||pinBusy||!lastSelected)return;
   const inputs=[...editor.querySelectorAll('[data-pin-index]')];
   if(!inputs.length)return;
   const result=await applyPinFix(i,lastSelected.name,lastSelected.kind,inputs.map(input=>input.value),box,{modalCtrl,editor});
   if(result?.status==='ok'){closedBySuccess=true;if(box.isConnected&&box.open)box.close()}
  };
  pinRetry=runApply;
  if(applyBtn)applyBtn.onclick=runApply;
  if(opts.focusEditor){
   const first=editor.querySelector('[data-pin-index]');
   if(first&&!first.disabled)first.focus();
   else{
    const target=editor.querySelector('.pin-fix');
    if(target){if(!target.hasAttribute('tabindex'))target.setAttribute('tabindex','-1');target.focus()}
   }
  }
  return true;
 };
 box.querySelector('[data-close]').onclick=()=>box.close();
 const edit=box.querySelector('[data-edit]');
 if(edit)edit.onclick=()=>{box.close();focusNetlistRow(i);const wiring=$('wiring'+i);const details=wiring?.closest('details');if(details)details.open=true};
 syncSymbols();
 if(selectEl){
  selectEl.onchange=()=>{
   const row=parsed[Number(selectEl.value)];
   if(row)selectCompareComponent(row.name,{kind:row.kind,pins:row.nodes,focusEditor:false});
  };
 }
 box.querySelectorAll('[data-modal-issue]').forEach(btn=>{
  btn.onclick=()=>{
   const issue=circuitIssues(item)[Number(btn.dataset.modalIssue)];
   if(!issue)return;
   const component=issueComponent(issue);
   if(component){
    selectCompareComponent(component,{focusEditor:true});
   }else{
    const markers=markIssueMarker(box,issue,{scroll:true});
    pinHint.textContent=issue.message+(markers.length?'':' · This warning is not linked to a component. Use Edit wiring to inspect the rows.');
   }
   box.querySelectorAll('.review-modal-issues .issue-item').forEach(li=>{li.classList.toggle('is-active',li.dataset.issueIndex===btn.dataset.modalIssue)});
  };
 });
 const renderHandoutMissing=(error,message)=>{
  previewEl.innerHTML=`<div class="note warn review-missing" data-original-state="${error?'error':'missing'}" role="${error?'alert':'status'}">
   <b>${esc(error?'Original page preview failed':'Original page preview unavailable')}</b>
   <p>${esc(message||'Select the same PDF document again to preview the original page. Pin inspection and local re-simulation still work.')}</p>
   <div class="row review-missing-actions">
    ${importSource&&hasPage?'<button type="button" class="alt small" data-retry-preview>Try again</button>':''}
    ${hasPage?`<label class="review-file-label">Choose the same PDF<input class="review-file-input" type="file" accept=".pdf,image/*" aria-label="Choose the same handout PDF" data-compare-file></label>`:''}
   </div>
  </div>`;
  const retry=previewEl.querySelector('[data-retry-preview]');
  if(retry)retry.onclick=()=>loadHandout();
  const fileInput=previewEl.querySelector('[data-compare-file]');
  if(fileInput)fileInput.onchange=()=>attachCompareFile(fileInput);
 };
 const renderHandoutImage=preview=>{
  const img=new Image();img.src='data:image/png;base64,'+preview;img.alt='Handout page '+page;
  previewEl.replaceChildren(img);
 };
 const attachCompareFile=input=>{
  const file=input?.files?.[0];
  if(!file)return;
  if(imported?.name&&file.name&&file.name!==imported.name)imported.pagePreviews={};
  importSource=file;
  loadHandout();
 };
 const loadHandout=async()=>{
  if(!hasPage){renderHandoutMissing(false,'No source page is linked to this draft. Pin inspection and local re-simulation still work.');return;}
  const cached=imported?.pagePreviews?.[page];
  if(cached){renderHandoutImage(cached);return;}
  if(!importSource){renderHandoutMissing(false);return;}
  const token=++previewSeq,session=reviewSession;
  previewEl.innerHTML=`<div class="wire-page circuit-original" data-original-state="loading"><div class="inline-state"><span class="spinner" aria-hidden="true"></span><span>Rendering original page ${esc(page)}…</span><button type="button" class="alt small review-cancel" data-cancel-preview>Cancel</button></div></div>`;
  const cancelBtn=previewEl.querySelector('[data-cancel-preview]');
  if(cancelBtn)cancelBtn.onclick=()=>{
   if(token!==previewSeq)return;
   previewSeq++;
   renderHandoutMissing(false,'Preview loading cancelled. Pin inspection and local re-simulation still work.');
  };
  try{
   const data=await api('studio/preview',formData(importSource,{page}));
   if(token!==previewSeq||session!==reviewSession||!box.isConnected||!box.open)return;
   imported.pagePreviews=imported.pagePreviews||{};
   imported.pagePreviews[page]=data.preview;
   renderHandoutImage(data.preview);
  }catch(e){
   if(token!==previewSeq||session!==reviewSession||!box.isConnected||!box.open)return;
   renderHandoutMissing(true,e?.message||'Could not render the original page.');
  }
 };
 box.onclose=()=>{
  previewSeq++;
  pinBusy=false;
  if(modalState.pinCtrl===modalCtrl)modalState.pinCtrl=null;
  const state=reviewState(item);
  const current=state?.resolve;
  if(current?.busy&&current.modalCtrl===modalCtrl){
   state.resolveToken++;
   state.resolve=null;
   setButtonBusySafe(current.button,false);
   setCardStatus(i,{type:'cancelled',message:'Pin recheck cancelled. Pin edits were kept in the wiring editor.'});
  }
  box.remove();
  if(closedBySuccess){
   const card=$('wrap'+i);
   const status=$('reviewStatus'+i)||card?.querySelector('[data-review-focus="compare"]');
   if(status){try{status.focus({preventScroll:true})}catch(_){try{status.focus()}catch(__){}}}
  }else if(returnFocus&&returnFocus.isConnected&&typeof returnFocus.focus==='function'){
   try{returnFocus.focus({preventScroll:true})}catch(_){try{returnFocus.focus()}catch(__){}}
  }else{
   const card=$('wrap'+i);
   const target=card?.querySelector('[data-review-focus="compare"]')||$('reviewStatus'+i);
   if(target&&typeof target.focus==='function'){try{target.focus({preventScroll:true})}catch(_){}}
  }
  if(imported?.circuits?.[i]===item&&activeCircuitView(item)==='original'&&imported?.pagePreviews?.[page]){
   const host=$('circuitView'+i);
   if(host&&!host.querySelector('img'))syncCircuitView(i);
  }
 };
 box.showModal();
 zoom.onclick=()=>{zoom.textContent=previewEl.classList.toggle('zoomed')?'Fit page':'Zoom in'};
 loadHandout();
 if(options.component){
  selectCompareComponent(options.component,{focusEditor:true,kind:options.kind,pins:options.pins});
 }else if(options.issue&&issueComponent(options.issue)){
  selectCompareComponent(issueComponent(options.issue),{focusEditor:true});
 }
 if(options.issue&&!issueComponent(options.issue)){
  const markers=markIssueMarker(box,options.issue,{scroll:false});
  pinHint.textContent=options.issue.message+(markers.length?'':' · This warning is not linked to a component. Use Edit wiring to inspect the rows.');
 }
 return box;
}
async function applyPinFix(i,elementId,kind,values,box,options={}){
 const d=imported?.circuits?.[i];
 if(!d)return {status:'missing'};
 const failModal=message=>{
  const editor=options.editor||box?.querySelector('[data-pin-editor]');
  const pinStatus=editor?.querySelector('[data-pin-status]');
  if(pinStatus)pinStatus.innerHTML=modalStatusHtml({type:'validation',message});
 };
 if(d.saved){
  const message='Saved sections can only be edited in the single editor.';
  failModal(message);
  return {status:'invalid',error:message};
 }
 const netlist=currentCardNetlist(i);
 const edited=applyPinEditsToNetlist(netlist,elementId,kind,values);
 if(!edited.ok){
  const message=edited.error||'Could not update the pin row.';
  failModal(message);
  return {status:'invalid',error:message};
 }
 const field=$('wiring'+i);
 if(field)field.value=edited.netlist;
 const result=await performResolve(i,{recheck:true,propagate:false,modalCtrl:options.modalCtrl,origin:'pin'});
 if(result?.status==='busy'){
  const message='A local check is already running for this section. Wait for it to finish or cancel it before applying a pin fix.';
  failModal(message);
  return result;
 }
 if(result?.status==='ok'){
  const res=result.result;
  const hint=$('wireIssue'+i);
  if(hint){
   hint.textContent=res?.ok
    ?(res.check?'Pin fix applied and simulated locally. Wiring warnings remain; review them below.':'Pin fix applied and simulated locally. Simulation does not verify the wiring.')
    :'Pin fix applied, but the section still needs attention. Check the missing values and warnings.';
   hint.hidden=false;
  }
 }
 return result;
}

/* ---------- Card, review list and draft creation ---------- */
function reviewCard(d,i){
 const missing=Array.isArray(d.missing)?d.missing:[],opts=d.config||{};
 const title=esc(d.title||d.figure||'Circuit');
 const status=reviewStatusLabel(d);
 const variants=(d.comparisons||[]).map(v=>'<tr><td>'+esc(v.label)+'</td><td>'+fmt(v.dc)+'</td><td>'+fmt(v.vpp)+'</td><td>'+fmt(v.gain)+'</td></tr>').join('');
 const warnings=(d.warnings||[]).map(String);
 const av=availableCircuitViews(d);
 const readings=Array.isArray(d.readings)?d.readings.length:0;
 const questions=Array.isArray(d.questions)?d.questions.length:0;
 const state=reviewState(d);
 const picked=state?.picked??!d.excluded;
 const parsedNets=parseNetlistComponents(d.netlist||'');
 const canInspect=av.reconstructed||av.optimized||av.original||parsedNets.length>0;
 return section((i+1)+' · '+title,`<div id="review${i}" class="spread review-head">
 <label class="row"><input type="checkbox" id="pick${i}" data-review-focus="pick" onchange="setPick(${i},this.checked)" ${d.saved?'disabled':picked?'checked':''}>Include in lab</label>
 <div class="row review-head-actions">
  <button type="button" class="alt small" data-review-focus="move-up" aria-label="Move section up" ${i===0?'disabled':''} onclick="reorderImport(${i},-1)">↑</button>
  <button type="button" class="alt small" data-review-focus="move-down" aria-label="Move section down" ${i===imported.circuits.length-1?'disabled':''} onclick="reorderImport(${i},1)">↓</button>
  <span class="pill ${d.ok&&!d.check?'inside':!d.ok?'outside':'borderline'}">${esc(status)}</span>
 </div></div>
 <div class="review-meta"><small>${esc(d.figure||'')}${d.page?' · '+pageButton(d.page):''} · ${readings} readings · ${questions} graded · ${opts.discussion?.length||0} discussion</small></div>
 ${d.ok?tiles(d.simulation||{},['dc','vpp','gain','phase'])+(typeof eeSummaryHtml==='function'?eeSummaryHtml(d.simulation||{}):''):''}
 <div class="cols review-body"><div class="review-visual">
  ${viewToggleHtml(d,i)}
  <div id="circuitView${i}" class="schematic circuit-view" data-circuit="${i}" data-view="${activeCircuitView(d)}" data-review-scroll="circuit">${circuitViewHtml(d,i)}</div>
  ${canInspect?`<div class="row circuit-actions review-actions"><button type="button" class="text small" data-review-focus="enlarge" onclick="enlargeCircuitView(${i})">Enlarge diagram</button><button type="button" class="text small" data-review-focus="compare" onclick="compareWiring(${i})">${av.original?'Compare with PDF':'Inspect pins'}</button></div>`:''}
  <div class="review-note-line"><small>${esc(av.reconstructed||av.optimized||av.original?(d.ok?'Simulated results only. Compare the schematic with the handout and review warnings.':'Wiring preview only. ? marks an unknown value.'):'Verify missing values and connections before simulating. Incomplete sections can still be saved inside the lab draft for later editing.')}</small></div>
  ${reviewEvidenceHtml(d)}
  ${graphIssueHtml(d,i)}
 </div>
 <div class="review-wiring"><pre data-review-scroll="netlist">${esc(d.netlist||'')}</pre>
 ${missing.length?`<div class="pair review-missing-fields">${missing.map((name,j)=>missingControl(d,i,name,j)).join('')}</div>
 <div class="row review-actions-row"><button type="button" class="small" data-review-focus="apply" onclick="resolveCard(${i},false,false,this)">Apply &amp; simulate locally</button>${hasSharedMissing(i)?`<button type="button" class="alt small" data-review-focus="apply-all" onclick="resolveCard(${i},false,true,this)">Apply to all matching sections</button>`:''}</div>`:''}
 <div id="reviewStatus${i}" class="review-status" role="status" aria-live="polite" tabindex="-1" data-review-focus="status" hidden></div>
 ${!d.saved&&d.input?`<details data-fold="wiring"><summary data-review-focus="fold:wiring">Correct wiring and drive</summary>
 <div id="wireIssue${i}" class="note warn sm" hidden></div>
 <label>Component rows · use ? for unknown values<textarea id="wiring${i}" data-review-focus="wiring" rows="8" spellcheck="false" oninput="clearFieldInvalid(this)">${esc(d.netlist||'')}</textarea></label>
 <div class="pair">${reviewField('Drive source','drive'+i,opts.source??'V1','drive')}${reviewField('Output node','output'+i,opts.output??'out','output')}
 ${reviewField('Drive frequency (Hz)','freq'+i,opts.frequency??1000,'freq')}${reviewField('Peak amplitude (V)','peak'+i,opts.amplitude??1,'peak')}</div>
 <button type="button" class="small" data-review-focus="recheck" onclick="resolveCard(${i},true,false,this)">Recheck locally</button></details>`:''}
 ${d.original_wiring?`<details data-fold="original-wiring"><summary data-review-focus="fold:original-wiring">Compare original wiring before AI repair</summary><pre>${esc(d.original_wiring)}</pre></details>`:''}
 ${variants?`<div class="table"><table><tr><th>Setting</th><th>DC (V)</th><th>Vpp</th><th>Gain (dB)</th></tr>${variants}</table></div>`:''}
 ${opts.discussion?.length?'<details data-fold="discussion"><summary data-review-focus="fold:discussion">Discussion questions</summary>'+list(opts.discussion)+'</details>':''}
 ${warnings.length?'<div class="note warn review-warnings">'+list(warnings)+'</div>':''}
 <button type="button" class="text small" data-review-focus="single-editor" onclick="editImported(${i})">Open in single editor</button>
 </div></div>`)
}
function pageButton(page){
 return importSource&&Number.isInteger(page)&&page>0&&page<=Math.max((imported?.pages||[]).length,1)
  ?'<button type="button" class="text small" onclick="inspectPage('+page+')">View p. '+page+'</button>'
  :esc(page||'—');
}
function hasSharedMissing(i){
 const parts=((imported?.circuits?.[i]?.missing)||[]).map(String).filter(key=>!key.startsWith('@'));
 if(!parts.length)return false;
 return imported.circuits.some((other,n)=>n!==i&&(other?.missing||[]).some(key=>parts.includes(key)));
}
function reorderImport(i,delta){
 const next=i+delta;
 if(!imported?.circuits||next<0||next>=imported.circuits.length)return;
 const savedScroll=window.scrollY||0;
 captureAllCardUi();
 const listArr=imported.circuits;
 for(const step of imported.steps||[]){
  if(step.circuit===i+1)step.circuit=next+1;
  else if(step.circuit===next+1)step.circuit=i+1
 }
 [listArr[i],listArr[next]]=[listArr[next],listArr[i]];
 showImport({preserveScroll:true,keepUi:true,scrollY:savedScroll});
}
function showSavedRasterDraft(detail){
 if(!detail||!detail.original_figure)return;
 if(typeof rasterReviewClearSession==='function')rasterReviewClearSession();
 cancelPendingReviewWork();closeReviewDialogs();importToken++;
 const figure=detail.original_figure;
 imported={name:detail.source_name||'Saved raster draft',method:'Saved raster review draft',circuits:[],steps:[],pages:[],warnings:[],incomplete_figures:[figure],labTitle:detail.title||'Saved raster draft',source:'',savedRasterDraft:detail,rasterSourceFingerprint:detail.source_fingerprint||''};
 importSource=null;reviewSession++;reviewFocusMemory=null;
 showImport();
 if(typeof attachSavedRasterDraft==='function')attachSavedRasterDraft(detail);
}
function instructionReviewHtml(review){
 if(!Array.isArray(review?.rows)||!review.rows.length)return '';
 const rows=review.rows.map(row=>`<tr><td>${pageButton(row.page)}</td><td>${esc(row.figure||'—')}</td><td>${esc(row.kind)}</td><td>${esc(row.text)}</td></tr>`).join('');
 return `<details class="card gap"><summary>Handout instructions · ${review.rows.length} of ${esc(review.total)}</summary>
 <p>Check each excerpt against the original page. These suggestions do not change the circuit or grading.</p>
 <div class="table"><table><tr><th>Page</th><th>Figure</th><th>Task</th><th>Source excerpt</th></tr>${rows}</table></div></details>`;
}
function showImport(options={}){
 if(!imported)return;
 if(!Array.isArray(imported.circuits))imported.circuits=[];
 const c=imported.circuits;
 const incomplete=Array.isArray(imported.incomplete_figures)?imported.incomplete_figures.filter(f=>f&&typeof f==='object'):[];
 if(!c.length&&!incomplete.length)return;
 const preserve=!!options.preserveScroll;
 const savedScroll=[Number(window.scrollX)||0,preserve?Number(options.scrollY??window.scrollY)||0:0];
 cancelPendingReviewWork();
 closeReviewDialogs();
 const steps=imported.steps||[];
 const ready=c.filter(d=>d.ok).length;
 const unresolved=c.filter(d=>!d.ok||d.check).length;
 const rasterCount=incomplete.length;
 const rasterHtml=rasterCount&&typeof rasterReviewSectionHtml==='function'?rasterReviewSectionHtml(imported):'';
 const plan=steps.map(s=>`<tr><td>${pageButton(s.page)}</td><td>${esc(s.title)}</td><td>${Number(s.circuit)>0?'<a href="#review'+(Number(s.circuit)-1)+'">Section '+Number(s.circuit)+'</a>':'Needs review'}</td></tr>`).join('');
 const warnings=Array.isArray(imported.warnings)?imported.warnings:[];
 const hasCircuits=c.length>0;
 const savedDraft=imported.savedRasterDraft;
 const summary=savedDraft
  ? `Saved raster review draft #${esc(savedDraft.id??'')} · ${esc(savedDraft.title||'')} · ${esc(savedDraft.status_label||savedDraft.status||'')} · revision ${esc(savedDraft.revision??'')}`
  : `${esc(imported.method||'Import')} · ${imported.cached?'Recent result · ':''}${esc(imported.elapsed??'—')} s · ${ready} of ${c.length} simulated${unresolved?' · '+unresolved+' need attention':''}${rasterCount?` · ${rasterCount} incomplete figure${rasterCount===1?'':'s'} · review only · not simulated`:''}`;
 $('main').innerHTML=`<button class="text" onclick="leaveReviewHome()">← All experiments</button>
 <h1>${savedDraft?'Saved raster review':'Review handout'} · ${esc(imported.name||'Handout')}</h1><p id="batchCount">${summary}</p>
 ${savedDraft?'<p>Reopened from the server. Original and edited graphs are kept separate; review the differences, validation state and revision history. Reattach the same PDF locally to inspect the original page preview.</p>':(hasCircuits?'<p>Default: one handout creates one multi-section lab draft. You can reorder, rename, split, merge, and approve each section separately inside the saved lab.</p>':'<p>No automatic draft was emitted for this handout. The incomplete figure sections below are staff-only review items: they are not simulated and are not ready for auto-grading. Use the interactive overlay to inspect detections and the local correction panel to prepare a draft.</p>')}
 ${hasCircuits?`<div class="card gap">${reviewField('Lab title','importLabTitle',imported.labTitle??(imported.name||'').replace(/\.pdf$/i,''),'import-title','text','oninput="setImportLabTitle(this.value)"')}</div>`:''}
 ${instructionReviewHtml(imported.instruction_review)}
 ${plan?section('Lab steps',`<div class="table"><table><tr><th>Page</th><th>Task</th><th>Review</th></tr>${plan}</table></div>`):''}
 ${warnings.length?'<div class="note warn">'+list(warnings)+'</div>':''}
 ${rasterHtml?`<div id="rasterReviewHost" class="raster-review-host">${rasterHtml}</div>`:''}
 ${hasCircuits?`<div class="gap">${c.map((d,i)=>'<div id="wrap'+i+'" class="review-wrap" data-review-index="'+i+'">'+reviewCard(d,i)+'</div>').join('')}</div>`:''}
 <div class="actions">${hasCircuits?'<button id="createBatch" onclick="createLabDraft()">Create lab draft</button><button class="alt" onclick="createSeparateDrafts()">Save as separate experiments</button>':'<button id="createBatch" disabled title="Incomplete figures are review-only and cannot be saved as a lab draft yet">Create lab draft</button><button class="alt" disabled title="Incomplete figures are review-only and cannot create separate experiments yet">Save as separate experiments</button>'}<button class="alt" onclick="closeReviewWithConfirm()">Close review</button></div>
 ${rasterCount?`<p class="sm raster-actions-note">${hasCircuits?'Incomplete figures are review-only and are not included in lab drafts or auto-grading.':'Incomplete raster figures are review-only: not simulated, not auto-graded and not automatically turned into lab sections. Correct them in the review draft, save the draft to the server, run backend validation and explicitly approve it when ready.'}</p>`:''}`;
 c.forEach((d,i)=>{
  afterCardRender(i);
  if(options.keepUi)applyRestoredUi(i,d,reviewState(d)?.ui);
 });
 if(rasterHtml&&typeof afterRasterReviewRender==='function')afterRasterReviewRender(imported);
 if(options.keepUi)restoreReviewFocus(c);
 if(preserve)restoreWindowScroll(savedScroll[0],savedScroll[1]);
 else restoreWindowScroll(0,0);
}
function editImported(i){
 const c=imported?.circuits?.[i];
 if(!c)return;
 captureAllCardUi();
 reviewReturnScroll=Number(window.scrollY)||0;
 studio({...c,svg:null,source:imported.source,pages:imported.pages,method:imported.method});
 $('main').insertAdjacentHTML('afterbegin','<button class="text" onclick="returnToReview()">← Return to handout review</button>');
 if(c.ok&&typeof simulate==='function')simulate()
}
function returnToReview(){
 showImport({preserveScroll:true,keepUi:true,scrollY:reviewReturnScroll});
}
async function createLabDraft(){
 const submit=$('createBatch');
 if(!imported||!submit||submit.disabled)return;
 const circuits=Array.isArray(imported.circuits)?imported.circuits:[];
 if(!circuits.length){
  if(Array.isArray(imported.incomplete_figures)&&imported.incomplete_figures.length)return toast('Incomplete raster figures are review-only and cannot be saved as a lab draft yet.');
  return toast('Include at least one section.');
 }
 const picked=circuits.filter((d,i)=>!d.saved&&$('pick'+i)?.checked);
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
   sections:picked.map((d,idx)=>{
    const i=imported.circuits.indexOf(d);
    const ui=i>=0?readCardUi(i,d):null;
    const netlist=ui?.fields?.wiring??d.netlist??'';
    const config=i>=0?currentCardConfig(i,d):(d.config||{});
    return {
     title:(d.title||d.figure||'Section '+(idx+1)).slice(0,160),
     figure:d.figure||'',
     page:d.page||null,
     summary:d.summary||'',
     netlist,
     config,
     readings:d.readings||[],
     questions:d.questions||[],
     incomplete_reason:!d.ok?(d.warnings||['Needs wiring or value review.']).join(' '):'',
    };
   }),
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
 if(!imported)return;
 const circuits=Array.isArray(imported.circuits)?imported.circuits:[];
 if(!circuits.length&&Array.isArray(imported.incomplete_figures)&&imported.incomplete_figures.length)return toast('Incomplete raster figures are review-only and cannot be saved as separate experiments yet.');
 const selected=circuits.filter((d,i)=>!d.saved&&d.ok&&$('pick'+i)?.checked);
 if(!selected.length)return toast('Select at least one simulated circuit.');
 let made=0,failed=[];
 for(const d of selected){
  const i=imported.circuits.indexOf(d);
  const ui=i>=0?readCardUi(i,d):null;
  const netlist=ui?.fields?.wiring??d.netlist;
  const config=i>=0?currentCardConfig(i,{...d,config:d.config}):d.config;
  try{
   await api('studio/save',{netlist,config,title:(d.title||d.figure||'Imported circuit').slice(0,120),summary:d.summary,source:imported.source,pages:imported.pages,readings:d.readings,questions:d.questions,published:false});
   made++;d.saved=true;d.netlist=netlist;d.config=config;
  }catch(e){failed.push((d.title||d.figure)+': '+e.message)}
 }
 if(!user?.staff||!$('createBatch')||!imported)return;
 const savedScroll=Number(window.scrollY)||0;
 captureAllCardUi();
 showImport({preserveScroll:true,keepUi:true,scrollY:savedScroll});
 if(imported.circuits.every(d=>d.saved))sessionStorage.removeItem(jobStorage);
 const notice=document.createElement('div');
 notice.className=failed.length?'note warn':'note';
 notice.textContent=made+' separate draft(s) saved to All experiments. '+failed.join(' • ');
 $('main').querySelector('h1')?.after(notice)
}
