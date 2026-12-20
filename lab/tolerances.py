"""Seeded, bounded ngspice tolerance runs on the approved reference only."""
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from .spice import MODELS, SpiceRunner, bounded, circuit, parse, scalar


def study(net,cfg,options):
    count=int(bounded(options.get("count",32),4,64))
    passive=bounded(options.get('resistors',5),0,50)/100
    beta=bounded(options.get('beta',20),0,70)/100
    seed=int(bounded(options.get('seed',471),0,2147483647))
    rows=parse(net)
    lines,out,f,_=circuit(net,cfg)
    source=lines.splitlines()
    varying=[]
    for i,(name,pins,val) in enumerate(rows):
        internal=name=='RP' and pins==['raw','pole'] and any(row[0]=='EGAIN' for row in rows)
        if name.startswith("R") and passive and not internal:
            varying.append((f"alter {name} =",scalar(val),passive))
        if name.startswith("Q") and beta:
            # Each physical transistor has a separate model instance in this study.
            model=f"Qtrial{i}"
            line_idx=next(
                idx for idx, line in enumerate(source) if line and line.split()[0].upper()==name
            )
            source[line_idx]=" ".join([name,*pins,model])
            source.append(f".model {model} {MODELS[val]}")
            nominal=float(re.search(r'Bf=(\d+)',MODELS[val])[1])
            varying.append((f"altermod {model} bf =",nominal,beta))
    if not varying:
        raise ValueError("Choose a nonzero tolerance for a resistor or BJT in this circuit.")
    rng=np.random.default_rng(seed)
    source=['ScopeSense tolerance study',*source,'.control','set wr_singlescale']
    for k in range(count):
        for cmd,value,width in varying:
            source.append(f"{cmd} {value*(1+rng.uniform(-width,width)):.13g}")
        source.extend(["op",f"wrdata op{k}.tsv v({out})",f"ac lin 1 {f:.12g} {f:.12g}",f"wrdata ac{k}.tsv real(v({out})) imag(v({out}))",
                       f"tran {1/(f*256):.12g} {12/f:.12g} {8/f:.12g}",f"wrdata tr{k}.tsv v({out})","destroy all"])
    source.extend(["quit",".endc",".end",""])
    data=[]
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)
        (path/"study.cir").write_text("\n".join(source),encoding="ascii")
        try:
            result=subprocess.run([SpiceRunner().exe,'-n','-b','-o','study.log','study.cir'],cwd=path,timeout=25,capture_output=True,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            log=(path/"study.log").read_text(errors="replace").lower()
            if result.returncode or 'error' in log or 'no such' in log:
                raise ValueError()
            for k in range(count):
                dc=float(np.loadtxt(path/f"op{k}.tsv",ndmin=2)[0,-1])
                _,real,imag=np.loadtxt(path/f"ac{k}.tsv",ndmin=2)[0]
                t,y=np.loadtxt(path/f"tr{k}.tsv",ndmin=2).T
                if len(t)<128 or (t[-1]-t[0])*f<3.9:
                    raise ValueError()
                wave=np.interp((8+np.arange(1024)/256)/f,t,y)
                data.append([dc,float(np.ptp(wave)),float(20*np.log10(max(1e-12,np.hypot(real,imag))))])
            if not np.isfinite(data).all():
                raise ValueError()
        except (ValueError,IndexError,OSError,subprocess.TimeoutExpired) as e:
            raise ValueError("One or more ngspice samples failed. Try smaller spreads or fewer samples.") from e
    summaries={}
    for key,values in zip(['dc','vpp','gain'],np.array(data).T):
        hist,edges=np.histogram(values,bins=8)
        summaries[key]=dict(mean=float(values.mean()),std=float(values.std(ddof=1)),
                            quantiles=np.percentile(values,[5,50,95]).tolist(),hist=hist.tolist(),edges=edges.tolist())
    return dict(count=count,seed=seed,parts=len(varying),resistors=100*passive,beta=100*beta,metrics=summaries)
