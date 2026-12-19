async function validation(){
 const results=await api('validation'),sims=results.simulations;
 const group=g=>section(g.title+' · '+g.count+' photos',g.scores.map(m=>
 `<div class="spread"><span>${esc(m.name)}</span><b>${m.ok} / ${m.total}</b></div><div class="stripe"><div style="width:${100*m.ok/m.total}%"></div></div>`
 ).join('')+`<div class="note">${g.accepted} of ${g.eligible} captures with both labels met both tolerances and passed consistency checks.</div>`);
 $('main').innerHTML=`<button class="text" onclick="home()">← All experiments</button>
 <div class="tag gap">Local validation · Archived test run</div><h1>How reliable are the results?</h1>
 <p>Measurements from a small development set. These counts include rejected traces and missing predictions. They cannot establish accuracy on a new instrument.</p>
 <div class="pair gap">${results.photos.map(group).join('')}</div>
 ${section('How to read the scores',`<p>Readings compare printed labels with local vision output at ±2%. Trace recovery uses the proposed scales and compares Vpp at ±10% and frequency at ±5%. A separate check blocks conflicting labels before saving. Each denominator counts legible reference values.</p><p>In two Rigol captures, the curve was accurate but the printed values conflicted. A split FFT view, a single transition and a multi-trace display also required manual review.</p>`)}
 ${section('Circuit verification',`<div class="note">${sims.length} advanced circuits · Maximum RMS difference ${Math.max(...sims.map(s=>s.error)).toFixed(4)}% of output Vpp</div>
 <p>Both engines use the same device assumptions and aligned samples. Agreement checks numerical consistency. Hardware measurements are a separate test.</p>
 <div class="table"><table><thead><tr><th>Experiment</th><th>ngspice Vpp</th><th>LTspice Vpp</th><th>RMS / Vpp</th><th>ASC pins</th></tr></thead><tbody>
 ${sims.map(r=>'<tr><td><small>'+esc(r.course)+'</small><br>'+esc(r.title)+'</td><td>'+fmt(r.ng)+'</td><td>'+fmt(r.lt)+'</td><td>'+r.error.toFixed(4)+'%</td><td class="inside">'+esc(r.asc)+'</td></tr>').join('')}</tbody></table></div>`)}
 ${section('Handout import',`<p>In a local benchmark, 3 of 16 page drafts matched the reference connections and values and ran in ngspice. A separate trial on five public handouts with Gemini produced 24 proposals. Seven ran with warnings and 17 needed values or probe selections. Check the original diagrams before approval.</p>`)}`;
 window.scrollTo(0,0)
}
