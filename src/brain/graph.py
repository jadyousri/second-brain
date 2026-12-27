"""`brain graph`: an interactive map of the vault, as a self-contained local HTML file.

Nodes: group containers, subjects (sized by notes), notes (small dots, title on hover).
Edges: sub-subject → parent, note → subject. Coloured by top-level group. No network access:
the data and the drawing code are inline; the file is written to .brain/ (not synced).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import frontmatter
from .hublog import collect
from .hubs import load_hubs

PALETTE = {"School": "#4C78A8", "Entrepreneurship": "#F58518", "Personal": "#54A24B",
           "Work & Career": "#B279A2", "Projects": "#E45756", "Topics": "#72B7B2"}
DEFAULT = "#9D9D9D"


def _top(hub, by_name) -> str:
    seen = set()
    while hub.parent and hub.parent in by_name and hub.name not in seen:
        seen.add(hub.name)
        hub = by_name[hub.parent]
    if hub.group_only or hub.name in PALETTE:
        return hub.name
    folder = hub.path.parent.name
    return folder if folder in PALETTE else hub.name if hub.name in PALETTE else folder


def data(vault: Path) -> dict:
    hubs = load_hubs(vault)
    by_name = {h.name: h for h in hubs}
    notes = collect(vault)
    nodes, links = [], []
    for h in hubs:
        top = _top(h, by_name)
        nodes.append({"id": "s:" + h.name, "label": h.name, "kind": "group" if h.group_only else "subject",
                      "color": PALETTE.get(top, DEFAULT), "n": len(notes.get(h.name, [])), "top": top})
        if h.parent and h.parent in by_name:
            links.append({"source": "s:" + h.name, "target": "s:" + h.parent, "kind": "parent"})
    seen = set()
    for name, items in notes.items():
        if name not in by_name:
            continue
        for d, p in items:
            nid = "n:" + p.stem
            if nid not in seen:
                seen.add(nid)
                cat = str(frontmatter.read(p)[0].get("category") or "")
                nodes.append({"id": nid, "label": frontmatter.title_of(p), "kind": "note",
                              "color": PALETTE.get(_top(by_name[name], by_name), DEFAULT),
                              "date": d.isoformat(), "cat": cat, "subject": name})
            links.append({"source": nid, "target": "s:" + name, "kind": "note"})
    return {"nodes": nodes, "links": links,
            "legend": [{"name": k, "color": v} for k, v in PALETTE.items()]}


HTML = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>Second Brain graph</title>
<style>
 body{margin:0;font:13px -apple-system,system-ui,sans-serif;background:#111418;color:#e6e6e6;overflow:hidden}
 #ui{position:fixed;top:12px;left:12px;background:#1b2027cc;padding:10px 12px;border-radius:10px;max-width:280px}
 #ui h1{font-size:15px;margin:0 0 6px} .lg{display:flex;align-items:center;gap:6px;margin:2px 0;cursor:pointer}
 .dot{width:10px;height:10px;border-radius:50%} #tip{position:fixed;pointer-events:none;background:#000c;padding:6px 8px;
 border-radius:6px;display:none;max-width:320px} label{display:block;margin-top:6px} input[type=text]{width:100%;
 background:#0d1014;color:#eee;border:1px solid #333;border-radius:6px;padding:4px}
 .off{opacity:.35}
</style></head><body>
<div id="ui"><h1>🧠 Second Brain</h1><div id="stats"></div><div id="legend"></div>
<label><input type="checkbox" id="shownotes" checked> show notes</label>
<label><input type="text" id="q" placeholder="search…"></label>
<div style="opacity:.6;margin-top:6px">drag to move · scroll to zoom · click a group to hide it</div></div>
<div id="tip"></div><canvas id="c"></canvas>
<script>
const G = __DATA__;const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const cv=document.getElementById('c'),cx=cv.getContext('2d'),tip=document.getElementById('tip');
let W,H,dpr=window.devicePixelRatio||1;function rs(){W=innerWidth;H=innerHeight;cv.width=W*dpr;cv.height=H*dpr;
cv.style.width=W+'px';cv.style.height=H+'px';}rs();onresize=rs;
const N=G.nodes,byId={};N.forEach((n,i)=>{byId[n.id]=n;n.x=(Math.random()-.5)*800;n.y=(Math.random()-.5)*600;n.vx=0;n.vy=0;
 n.r=n.kind==='note'?3:n.kind==='group'?16:6+Math.sqrt(n.n||0)*3;});
const L=G.links.filter(l=>byId[l.source]&&byId[l.target]).map(l=>({s:byId[l.source],t:byId[l.target],k:l.kind}));
const hidden=new Set();let showNotes=true,q='';
const subj=N.filter(n=>n.kind==='subject').length,notes=N.filter(n=>n.kind==='note').length;
document.getElementById('stats').textContent=`${subj} subjects · ${notes} notes`;
const lg=document.getElementById('legend');G.legend.forEach(g=>{const d=document.createElement('div');d.className='lg';
 d.innerHTML=`<span class="dot" style="background:${g.color}"></span>${g.name}`;d.onclick=()=>{hidden.has(g.name)?hidden.delete(g.name):hidden.add(g.name);
 d.classList.toggle('off');alpha=0.5;};lg.appendChild(d);});
document.getElementById('shownotes').onchange=e=>{showNotes=e.target.checked;alpha=0.5;};
document.getElementById('q').oninput=e=>q=e.target.value.toLowerCase();
const vis=n=>!(n.kind==='note'&&!showNotes)&&!hidden.has(n.top||(byId['s:'+n.subject]||{}).top);
let tx=0,ty=0,sc=1,drag=null,pan=null,alpha=1;
function step(){if(alpha<0.004&&!drag)return;alpha*=0.992;const live=N.filter(vis);
 for(const a of live){a.vx-=a.x*0.0015*alpha;a.vy-=a.y*0.0015*alpha;}
 for(let i=0;i<live.length;i++)for(let j=i+1;j<live.length;j++){const a=live[i],b=live[j];let dx=a.x-b.x,dy=a.y-b.y,d2=dx*dx+dy*dy+0.01;
  if(d2>90000)continue;const f=(a.kind==='note'&&b.kind==='note'?40:400)*alpha/d2;a.vx+=dx*f;a.vy+=dy*f;b.vx-=dx*f;b.vy-=dy*f;}
 for(const l of L){if(!vis(l.s)||!vis(l.t))continue;const dx=l.t.x-l.s.x,dy=l.t.y-l.s.y,d=Math.sqrt(dx*dx+dy*dy)+.01;
  const want=l.k==='note'?18+l.t.r:90,f=(d-want)*0.02*alpha/d;l.s.vx+=dx*f;l.s.vy+=dy*f;l.t.vx-=dx*f*.3;l.t.vy-=dy*f*.3;}
 for(const a of live){if(a===drag)continue;a.vx*=.7;a.vy*=.7;a.x+=a.vx;a.y+=a.vy;}}
function draw(){cx.setTransform(dpr,0,0,dpr,0,0);cx.clearRect(0,0,W,H);cx.translate(W/2+tx,H/2+ty);cx.scale(sc,sc);
 cx.lineWidth=1/sc;for(const l of L){if(!vis(l.s)||!vis(l.t))continue;cx.strokeStyle=l.k==='parent'?'#ffffff55':'#ffffff18';
  cx.beginPath();cx.moveTo(l.s.x,l.s.y);cx.lineTo(l.t.x,l.t.y);cx.stroke();}
 for(const n of N){if(!vis(n))continue;const hit=q&&n.label.toLowerCase().includes(q);cx.globalAlpha=q&&!hit?.25:1;
  cx.fillStyle=n.color;cx.beginPath();cx.arc(n.x,n.y,n.r,0,7);cx.fill();
  if(n.kind==='group'){cx.strokeStyle='#fff';cx.lineWidth=2/sc;cx.stroke();}
  if(n.kind!=='note'||hit){cx.fillStyle='#eee';cx.font=`${n.kind==='group'?14:11}px system-ui`;cx.textAlign='center';
   cx.fillText(n.label,n.x,n.y-n.r-4);}}cx.globalAlpha=1;}
for(let i=0;i<600&&alpha>0.004;i++)step();  // settle before the first frame: no chaotic start
function fit(){const v=N.filter(vis);if(!v.length)return;const xs=v.map(n=>n.x),ys=v.map(n=>n.y);
 const x0=Math.min(...xs),x1=Math.max(...xs),y0=Math.min(...ys),y1=Math.max(...ys),panel=300;
 sc=Math.min((W-panel-80)/(x1-x0+1),(H-80)/(y1-y0+1),2.5);tx=panel/2-(x0+x1)/2*sc;ty=-(y0+y1)/2*sc;}
fit();  // whole map visible, clear of the panel
function loop(){step();draw();requestAnimationFrame(loop);}loop();
const toW=(e)=>({x:(e.clientX-W/2-tx)/sc,y:(e.clientY-H/2-ty)/sc});
const pick=p=>N.filter(vis).find(n=>(n.x-p.x)**2+(n.y-p.y)**2<(n.r+3)**2);
cv.onmousedown=e=>{const n=pick(toW(e));if(n){drag=n;alpha=Math.max(alpha,0.3);}else pan={x:e.clientX-tx,y:e.clientY-ty};};
onmouseup=()=>{drag=null;pan=null;};
cv.onmousemove=e=>{const p=toW(e);if(drag){drag.x=p.x;drag.y=p.y;drag.vx=drag.vy=0;}else if(pan){tx=e.clientX-pan.x;ty=e.clientY-pan.y;}
 const n=pick(p);if(n){tip.style.display='block';tip.style.left=e.clientX+12+'px';tip.style.top=e.clientY+12+'px';
 tip.innerHTML=n.kind==='note'?`<b>${esc(n.label)}</b><br>${esc(n.subject)}${n.cat?' › '+esc(n.cat):''}<br><span style="opacity:.6">${esc(n.date)}</span>`:
 `<b>${esc(n.label)}</b><br>${n.n||0} note(s)`;}else tip.style.display='none';};
cv.onwheel=e=>{e.preventDefault();const k=Math.exp(-e.deltaY*0.001);sc*=k;tx*=k;ty*=k;};
</script></body></html>"""


def write(vault: Path) -> Path:
    out = vault / ".brain" / "graph.html"
    payload = json.dumps(data(vault), ensure_ascii=False).replace("</", "<\\/")
    out.write_text(HTML.replace("__DATA__", payload), encoding="utf-8")
    return out
