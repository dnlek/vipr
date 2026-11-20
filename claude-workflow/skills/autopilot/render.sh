#!/usr/bin/env bash
# render.sh: state.sh JSON -> .autopilot/board.html (self-contained Artifact board). Run from project root.
# Edits go to the artifact's shared db collection `edits`, not POST. Prints the output path.
# shortcut: db API (`db.edits.insert`) is UNVERIFIED (artifact-capabilities skill was unavailable); fix dbAdd() only, when the skill is available.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
A=.autopilot; mkdir -p $A
st=$(bash -c "${STATE_CMD:-bash '$HERE/state.sh'}")
ed='[]'; [ -s $A/commands/edits-result.jsonl ] && ed=$(tail -5 $A/commands/edits-result.jsonl | jq -cs .)
data=$(printf '%s' "$st" | jq -c --argjson ed "$ed" '. + {edits:$ed}' | sed 's#</#<\\/#g')
{
cat <<'HEAD'
<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>autopilot board</title>
<style>
:root{--bg:#fff;--fg:#1a1a1a;--mut:#666;--bar:#e3e3e3;--ok:#2a9d4a;--bad:#d33;--card:#f6f6f6}
@media(prefers-color-scheme:dark){:root{--bg:#111;--fg:#e6e6e6;--mut:#999;--bar:#333;--ok:#4cc16c;--bad:#ff5b5b;--card:#1b1b1b}}
body{margin:0;padding:12px;background:var(--bg);color:var(--fg);font:14px/1.4 ui-monospace,Menlo,Consolas,monospace;}
.board{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}
@media(max-width:600px){.board{grid-template-columns:1fr}}
.card{background:var(--card);padding:4px 8px;margin:2px 0;border-radius:4px;overflow-wrap:anywhere}
.card[draggable=true]{cursor:grab}
button{font:inherit;margin:2px 2px 0 0;padding:2px 8px;min-height:28px}
h2{font-size:12px;text-transform:uppercase;color:var(--mut);margin:14px 0 4px}
.row{background:var(--card);padding:4px 8px;margin:2px 0;border-radius:4px;overflow-wrap:anywhere}
.mut{color:var(--mut)}.bad{color:var(--bad)}
.bar{height:10px;background:var(--bar);border-radius:5px;overflow:hidden}
.bar i{display:block;height:100%;background:var(--ok)}.bar i.over{background:var(--bad)}
</style></head><body>
<div class="hd"><b>autopilot board</b> <span id="top" class="mut"></span>
 <button data-a="note">Add note</button> <span id="msg" class="mut"></span></div>
<div class="board">
 <section><h2>Done <span id="n-done"></span></h2><div id="c-done"></div></section>
 <section><h2>Running <span id="n-run"></span></h2><div id="c-run"></div></section>
 <section><h2>Next <span id="n-next"></span></h2><div id="c-next"></div></section>
 <section><h2>Blocked <span id="n-blk"></span></h2><div id="c-blk"></div></section>
</div>
<div id="app"></div>
<script type="application/json" id="state">
HEAD
printf '%s\n' "$data"
cat <<'TAIL'
</script>
<script>
const S=JSON.parse(document.getElementById("state").textContent);let drag=null;
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const age=s=>{s=Math.max(0,Math.floor(Date.now()/1000-s));return s>=3600?Math.floor(s/3600)+"h"+Math.floor(s%3600/60)+"m":s>=60?Math.floor(s/60)+"m"+s%60+"s":s+"s"};
// Only db write: one doc per edit, spec shape {op,id,before,base,text,status:"pending",ts}. API shape unverified.
async function dbAdd(e){
 const m=document.getElementById("msg");
 try{await db.edits.insert({op:e.op,id:e.id||null,before:e.before??null,base:S.base,text:e.text||null,status:"pending",ts:Date.now()});m.textContent="queued for next tick"}
 catch(x){m.textContent="db error"}
}
const mv=(id,before)=>dbAdd({op:"move",id,before});
function cards(list,kind,txt){
 return (list||[]).map((c,i)=>{
  const nx=kind==="next";
  const b=(kind!=="done"?`<button data-a="skip" data-id="${esc(c.id)}">Skip</button>`:"")
   +(kind==="blk"?`<button data-a="retry" data-id="${esc(c.id)}">Retry</button>`:"")
   +(nx?`<button data-a="up" data-i="${i}">&#9650;</button><button data-a="down" data-i="${i}">&#9660;</button>`:"");
  return `<div class="card" data-id="${esc(c.id)}"${nx?' draggable="true"':""}>${esc(c.id)} &middot; ${esc(c.name||c.desc)} &middot; <span class="${kind==="blk"?"bad":"mut"}">${esc(txt(c))}</span><div>${b}</div></div>`}).join("");
}
document.addEventListener("click",e=>{
 const t=e.target.closest("button");if(!t)return;
 const a=t.dataset.a,id=t.dataset.id,q=S.queue||[],i=+t.dataset.i;
 if(a==="note"){const x=prompt("Note (max 500 chars)");if(x&&x.trim())dbAdd({op:"note",text:x.slice(0,500)})}
 else if(a==="skip"||a==="retry")dbAdd({op:a,id});
 else if(a==="up"&&i>0)mv(q[i].id,q[i-1].id);
 else if(a==="down"&&i<q.length-1)mv(q[i].id,q[i+2]?q[i+2].id:null);
});
const nc=document.getElementById("c-next");
nc.addEventListener("dragstart",e=>{const c=e.target.closest(".card");if(c){drag=c.dataset.id;e.dataTransfer.setData("text/plain",drag)}});
nc.addEventListener("dragend",()=>{drag=null});
nc.addEventListener("dragover",e=>{if(drag)e.preventDefault()});
nc.addEventListener("drop",e=>{e.preventDefault();const c=e.target.closest(".card");const id=drag;drag=null;if(id&&c&&c.dataset.id!==id)mv(id,c.dataset.id)});
const bar=(n,u)=>{u=u||{};const p=u.pct||0,c=u.cap||100,o=p>=c;return `<div class="row">${n} <b class="${o?"bad":""}">${p}%</b> <span class="mut">/ cap ${c}%</span><div class="bar"><i class="${o?"over":""}" style="width:${Math.min(100,p)}%"></i></div></div>`};
const s=S;
document.getElementById("top").innerHTML=`${s.stop?'<span class="bad">STOPPING</span>':'running'} · tick: ${s.tick?esc(s.tick.pid)+' '+esc(s.tick.last):'none'}`;
const set=(k,n,html)=>{document.getElementById("n-"+k).textContent="("+n+")";document.getElementById("c-"+k).innerHTML=html};
set("done",(s.done||[]).length,cards(s.done,"done",c=>c.result!=null?c.result+(c.score!=null?" "+c.score:""):""));
set("run",(s.running||[]).length,cards(s.running,"run",c=>age(c.since)));
set("next",(s.queue||[]).length,cards(s.queue,"next",c=>c.meta));
set("blk",(s.blocked||[]).length,cards(s.blocked,"blk",c=>c.why));
let h=`<h2>Pending</h2><div class="row">review ${s.review|0} · gates ${s.gates|0} · questions ${s.questions|0}</div>`;
h+="<h2>Usage</h2>"+bar("5h",s.usage&&s.usage.five)+bar("week",s.usage&&s.usage.week);
const ed=s.edits||[];
if(ed.length)h+="<h2>Edits</h2>"+ed.map(x=>`<div class="mut">${esc([x.op,x.id,x.result||x.status,x.msg||x.reason].filter(v=>v!=null&&v!=="").join(" "))}</div>`).join("");
document.getElementById("app").innerHTML=h;
</script></body></html>
TAIL
} > $A/board.html
echo $A/board.html
