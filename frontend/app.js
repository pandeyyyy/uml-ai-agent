// UML Chat frontend: talks to the FastAPI backend (see backend/main.py for the contract).
const TYPES = [["sequence","Sequence"],["class","Class"],["component","Component"],["activity","Activity"],
  ["state","State Machine"],["usecase","Use Case"],["deployment","Deployment"],
  ["object","Object (PlantUML)"],["package","Package (PlantUML)"],["composite","Composite Structure, approx. (PlantUML)"],
  ["timing","Timing (PlantUML)"],["interaction","Interaction Overview, approx. (PlantUML)"]];
const TNAME = Object.fromEntries(TYPES);
const $ = s => document.querySelector(s);
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const LS = {get:(k,d)=>{try{const v=localStorage.getItem(k);return v===null?d:JSON.parse(v)}catch{return d}},
            set:(k,v)=>{try{localStorage.setItem(k,JSON.stringify(v))}catch{}}};
const SS = {get:k=>{try{return sessionStorage.getItem(k)||""}catch{return ""}},set:(k,v)=>{try{sessionStorage.setItem(k,v)}catch{}}};
const localFrontend = ["5500","5501"].includes(location.port);
const localHost = ["localhost","127.0.0.1"].includes(location.hostname);
const hostedDeployment = !localFrontend && !localHost;
const backendHost = location.hostname === "localhost" ? "127.0.0.1" : location.hostname;
const defaultBase = localFrontend ? `${location.protocol}//${backendHost}:8000` : location.origin;
mermaid.initialize({startOnLoad:false, securityLevel:"strict", theme:"neutral"});
let rid = 0, lastIrVersion = null;

// ---------- settings ----------
$("#types").innerHTML = TYPES.map(([k,n],i)=>`<label class="chk"><input type="checkbox" value="${k}" ${i<3?"checked":""}> ${n}</label>`).join("");
$("#base").value = localFrontend ? LS.get("base",defaultBase) : defaultBase;
if (hostedDeployment) {
  $("#base-label").hidden = true; $("#base").hidden = true;
  $("#admin-label").hidden = true; $("#admin").hidden = true; $("#admin-actions").hidden = true;
}
$("#model").value = LS.get("model","gemini-3.5-flash-lite");
$("#uid").value = LS.get("uid","user1"); $("#key").value = SS.get("gkey");
$("#base").onchange = e => { LS.set("base", e.target.value.trim()); health(); };
$("#model").onchange = e => LS.set("model", e.target.value.trim());
$("#key").onchange = e => SS.set("gkey", e.target.value.trim());
$("#uid").onchange = e => { LS.set("uid", e.target.value.trim()||"user1"); loadHistory(); loadVersions(); };
const base = () => $("#base").value.trim().replace(/\/$/,"");
const uid = () => $("#uid").value.trim() || "user1";
const hdr = () => ({"Content-Type":"application/json","X-Gemini-Key":$("#key").value.trim(),"X-Gemini-Model":$("#model").value.trim()||"gemini-3.5-flash-lite"});

async function errMsg(res){
  let d; try { d = await res.json(); } catch { return "HTTP "+res.status; }
  const x = d.detail;
  if (Array.isArray(x)) return x.map(e => (e.loc||[]).slice(1).join(".")+": "+e.msg).join("; ");
  return (typeof x === "string" ? x : JSON.stringify(x)) || ("HTTP "+res.status);
}
const netMsg = e => (e instanceof TypeError) ? `Backend not reachable at ${base()}` : (e.message || String(e));

async function health(){
  try { const j = await (await fetch(base()+"/health")).json();
    $("#health").textContent = `Backend OK | validation: ${j.validation_engine} | PlantUML: ${j.plantuml?"on":"off"}`;
    configureHostedPlantUml(j.plantuml); }
  catch { $("#health").textContent = `Backend not reachable at ${base()}`; configureHostedPlantUml(false); }
}

function configureHostedPlantUml(available){
  if (!hostedDeployment) return;
  const disabled = !available;
  for (const type of ["object","package","composite","timing","interaction"]) {
    const input = document.querySelector(`#types input[value="${type}"]`);
    input.disabled = disabled;
    if (disabled) input.checked = false;
    input.closest("label").title = disabled ? "PlantUML is not enabled on this deployment." : "";
  }
  $("#featureNotice").textContent = disabled
    ? "PlantUML diagrams are not enabled on this deployment; Mermaid diagrams are available."
    : "";
}

// ---------- rendering ----------
async function drawMermaid(el, code){
  const id = "m" + (++rid);
  try { await mermaid.parse(code); const {svg} = await mermaid.render(id, code); el.innerHTML = svg; return null; }
  catch (e) { document.getElementById("d"+id)?.remove(); return String(e.message||e).split("\n")[0]; }
}
function setStatus(c, text, cls=""){ const s = c.querySelector(".st"); s.textContent = text; s.className = "st "+cls; }

function makeCard(host, type){
  const c = document.createElement("div"); c.className = "card";
  c.innerHTML = `<h3><span>${esc(TNAME[type]||type)} diagram</span><span class="st">Generating...</span></h3><div class="out"></div>
  <details><summary class="sm">Source</summary><textarea></textarea><div class="row"><button class="rr">Re-render</button><button class="dl">Download SVG</button></div></details>
  <div class="fb"><button class="up">👍</button><button class="dn">👎</button><input type="text" placeholder="Optional comment"><button class="sv">Send feedback</button></div>`;
  host.appendChild(c);
  c.querySelector(".up").onclick = () => rate(c, 1); c.querySelector(".dn").onclick = () => rate(c, -1);
  c.querySelector(".rr").onclick = async () => { const s = c._s; if (s.engine!=="mermaid") return;
    const err = await drawMermaid(c.querySelector(".out"), c.querySelector("textarea").value);
    if (err) c.querySelector(".out").innerHTML = `<span class="err">Render failed: ${esc(err)}</span>`; };
  c.querySelector(".dl").onclick = () => downloadSvg(c);
  c.querySelector(".sv").onclick = () => sendFeedback(c);
  return c;
}
function rate(c, r){ c._s.rating = r; c.querySelector(".up").className = r>0?"up on":"up"; c.querySelector(".dn").className = r<0?"dn on":"dn"; }
function downloadSvg(c){
  const s = c._s; let svg = "";
  if (s.engine === "plantuml" && s.svg_b64) svg = atob(s.svg_b64); else svg = c.querySelector(".out svg")?.outerHTML || "";
  if (!svg) return alert("Nothing to download.");
  const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([svg],{type:"image/svg+xml"}));
  a.download = (s.type||"diagram")+".svg"; a.click();
}

async function fillCard(c, d, ctx){
  const out = c.querySelector(".out"), ta = c.querySelector("textarea");
  c._s = {type:d.diagram_type, engine:d.engine||"mermaid", rating:0, orig:d.code||"", auto:d.code||"", clientRepairs:0,
          repairs:d.repairs||0, prompt:ctx.prompt, prevPrompt:ctx.prevPrompt, svg_b64:d.svg_b64||null};
  const s = c._s; ta.value = d.code || ""; rate(c, 0);
  const sv = c.querySelector(".sv"); sv.disabled = false; sv.textContent = "Send feedback"; c.querySelector(".fb input").value = "";
  const tags = [d.cached?"cached":"", d.revised?"auto-revised":""].filter(Boolean).join(", ");
  if (s.engine === "plantuml") {
    ta.readOnly = true; c.querySelector(".rr").style.display = "none";
    if (d.valid && d.svg_b64) { out.innerHTML = ""; const img = new Image(); img.alt = d.diagram_type; img.src = "data:image/svg+xml;base64,"+d.svg_b64; out.appendChild(img);
      setStatus(c, `Valid (PlantUML${d.repairs?`, repaired ${d.repairs}x`:""}${tags?`, ${tags}`:""})`, "ok"); }
    else { out.innerHTML = `<span class="err">${esc(d.error||d.warning||"PlantUML failed")}</span>`; setStatus(c, "Failed", "er"); }
    return;
  }
  let code = d.code, err = await drawMermaid(out, code);
  while (err && s.clientRepairs < 2) {              // browser-side check + backend repair
    setStatus(c, "Repairing...", "wa");
    try { const r = await fetch(base()+"/repair", {method:"POST", headers:hdr(), body:JSON.stringify({diagram_type:d.diagram_type, code, error:err})});
      if (!r.ok) break; const j = await r.json(); code = j.code; s.clientRepairs++; ta.value = code; err = await drawMermaid(out, code); } catch { break; }
  }
  s.auto = code;
  if (err) { out.innerHTML = `<span class="err">Could not render: ${esc(err)}\nEdit the source and click Re-render.</span>`; setStatus(c, "Failed", "er"); }
  else setStatus(c, `Valid${(d.repairs||s.clientRepairs)?` (repaired ${(d.repairs||0)+s.clientRepairs}x)`:""}${tags?`, ${tags}`:""}`, "ok");
}

async function sendFeedback(c){
  const s = c._s, ta = c.querySelector("textarea"), btn = c.querySelector(".sv");
  if (!s.rating) return alert("Pick 👍 or 👎 first.");
  const edited = s.engine === "mermaid" && ta.value !== s.auto;
  btn.disabled = true;
  try {
    const r = await fetch(base()+"/feedback", {method:"POST", headers:hdr(), body:JSON.stringify({
      user_id:uid(), diagram_type:s.type, prompt:s.prompt, previous_prompt:s.prevPrompt, output:s.orig,
      corrected_output: edited ? ta.value : null, syntax_repairs:s.repairs+s.clientRepairs, reward:s.rating,
      comment:c.querySelector(".fb input").value.trim(), model:$("#model").value.trim(), ir_version:lastIrVersion})});
    if (!r.ok) throw new Error(await errMsg(r));
    btn.textContent = "Saved ✓";
  } catch (e) { btn.disabled = false; alert("Feedback failed: "+netMsg(e)); }
}

// ---------- chat helpers ----------
function addBlock(html=""){ const d = document.createElement("div"); d.className = "a"; d.innerHTML = html; $("#chat").appendChild(d); return d; }
function scroll(){ const ch = $("#chat"); ch.scrollTop = ch.scrollHeight; }
function summarizeChanges(ch){
  const parts = Object.entries(ch||{}).map(([sec,v]) => `${sec}: +${v.added.length} -${v.removed.length} ~${v.changed.length}`);
  return parts.length ? parts.join(" | ") : "no changes to existing elements";
}
function showReview(host, ev){
  const cov = ev.coverage;
  let h = cov==null ? "Semantic review unavailable." : `Requirement coverage: <b>${Math.round(cov*100)}%</b>${ev.revised?" (after auto-revision)":""}`;
  if (ev.missing?.length) h += `<br>Missing or weak: ${ev.missing.map(esc).join("; ")}`;
  if (ev.inconsistencies?.length) h += `<br>Inconsistencies: ${ev.inconsistencies.map(esc).join("; ")}`;
  host.insertAdjacentHTML("beforeend", `<div class="review">${h}</div>`);
}

async function readSSE(res, onEvent){
  const reader = res.body.getReader(), dec = new TextDecoder(); let buf = "";
  for (;;) {
    const {done, value} = await reader.read(); if (done) break;
    buf += dec.decode(value, {stream:true}); let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, i); buf = buf.slice(i+2);
      const line = chunk.split("\n").find(l => l.startsWith("data: "));
      if (line) { try { await onEvent(JSON.parse(line.slice(6))); } catch (e) { console.error(e); } }
    }
  }
}

// ---------- generate ----------
$("#f").onsubmit = async e => {
  e.preventDefault();
  const prompt = $("#prompt").value.trim(); if (!prompt) return;
  const types = [...document.querySelectorAll("#types input:checked")].map(i => i.value);
  if (!types.length) return alert("Select at least one diagram type.");
  if (!$("#key").value.trim()) return alert("Enter your Gemini API key.");
  const ctx = {prompt, prevPrompt: LS.get("prev:"+uid(), null)};
  $("#chat").insertAdjacentHTML("beforeend", `<div class="u">${esc(prompt)}</div>`);
  const host = addBlock(`<div class="banner">Working...</div>`), cards = {};
  $("#prompt").value = ""; $("#go").disabled = true; lastIrVersion = null;
  const banner = host.querySelector(".banner");
  try {
    const res = await fetch(base()+"/generate/stream", {method:"POST", headers:hdr(), body:JSON.stringify({user_id:uid(), prompt, diagram_types:types})});
    if (!res.ok) throw new Error(res.status === 429 ? "Too many requests. Please wait a minute." : await errMsg(res));
    LS.set("prev:"+uid(), prompt);
    await readSSE(res, async ev => {
      if (ev.event === "start") { lastIrVersion = ev.ir_version;
        banner.textContent = ev.user_type === "new" ? "New user: diagrams generated" : "Existing user: diagrams updated from your previous version";
        if (ev.cached) banner.textContent += " (from cache)"; }
      else if (ev.event === "diagram") { const c = cards[ev.diagram_type] || (cards[ev.diagram_type] = makeCard(host, ev.diagram_type)); await fillCard(c, ev, ctx); }
      else if (ev.event === "changes") { if (ev.changes && Object.keys(ev.changes).length || !ev.revised) host.insertAdjacentHTML("beforeend", `<div class="changes">${ev.revised?"Auto-revision: ":"Changes: "}${esc(summarizeChanges(ev.changes))}${ev.warnings?.length?` | ${ev.warnings.length} dangling reference(s) removed`:""}</div>`); }
      else if (ev.event === "review") showReview(host, ev);
      else if (ev.event === "version") lastIrVersion = ev.ir_version;
      else if (ev.event === "error") host.insertAdjacentHTML("beforeend", `<div class="err">${esc(ev.detail)}</div>`);
      scroll();
    });
  } catch (err) { banner.textContent = ""; host.insertAdjacentHTML("beforeend", `<div class="err">${esc(netMsg(err))}</div>`); }
  finally { $("#go").disabled = false; loadVersions(); scroll(); }
};

// ---------- history, versions, restore ----------
async function loadHistory(){
  try { const r = await fetch(base()+"/history/"+encodeURIComponent(uid())); if (!r.ok) return; const h = await r.json();
    const types = Object.keys(h); if (!types.length) return;
    const host = addBlock(`<div class="banner">Existing user: your previous diagrams</div>`);
    for (const t of types) { const c = makeCard(host, t); await fillCard(c, {diagram_type:t, engine:"mermaid", code:h[t].code, valid:true, repairs:0}, {prompt:h[t].prompt, prevPrompt:null}); }
  } catch {}
}
async function loadVersions(){
  const box = $("#versions");
  try { const r = await fetch(base()+"/versions/"+encodeURIComponent(uid())); const v = await r.json();
    if (!v.length) { box.textContent = "none yet"; return; }
    box.innerHTML = ""; v.slice(0, 8).forEach(x => { const row = document.createElement("div"); row.className = "vitem";
      row.innerHTML = `<span>v${x.version} · ${esc(x.note)}</span>`; const b = document.createElement("button"); b.textContent = "Restore";
      b.onclick = () => restore(x.version); row.appendChild(b); box.appendChild(row); });
  } catch { box.textContent = "unavailable"; }
}
async function restore(version){
  try { const r = await fetch(base()+"/restore", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({user_id:uid(), version})});
    if (!r.ok) throw new Error(await errMsg(r)); const j = await r.json(); lastIrVersion = j.ir_version;
    const host = addBlock(`<div class="banner">Restored version ${version} as version ${j.ir_version}. ${esc(j.note||"")}</div>`);
    for (const d of j.diagrams) { const c = makeCard(host, d.diagram_type); await fillCard(c, d, {prompt:j.prompt, prevPrompt:null}); }
    loadVersions(); scroll();
  } catch (e) { alert("Restore failed: "+netMsg(e)); }
}

// ---------- attach a document (PDF, DOCX, TXT, MD) ----------
const MAX_FILE_MB = 5, MAX_PROMPT = 8000;
$("#file").onchange = async e => {
  const f = e.target.files[0]; if (!f) return;
  const info = $("#fileinfo");
  if (!/\.(pdf|docx|txt|md)$/i.test(f.name)) { info.textContent = "Unsupported file type. Use PDF, DOCX, TXT or MD."; e.target.value = ""; return; }
  if (f.size > MAX_FILE_MB * 1024 * 1024) { info.textContent = `File too large (maximum ${MAX_FILE_MB} MB).`; e.target.value = ""; return; }
  info.textContent = "Reading " + f.name + "...";
  try {
    const fd = new FormData(); fd.append("file", f);
    const r = await fetch(base() + "/extract", {method: "POST", body: fd});
    if (!r.ok) throw new Error(r.status === 429 ? "Too many requests. Please wait a minute." : await errMsg(r));
    const j = await r.json(), box = $("#prompt"), typed = box.value.trim();
    box.value = (typed ? typed + "\n\n" : "") + "Requirements from " + j.filename + ":\n" + j.text;
    let msg = `Added ${j.chars} characters from ${j.filename}.`;
    if (j.truncated) msg += ` The file was longer than ${j.chars} characters, so only the first part was used.`;
    if (box.value.length > MAX_PROMPT) msg += ` The prompt is now over ${MAX_PROMPT} characters; shorten it before generating.`;
    info.textContent = msg + " You can edit the text before generating.";
  } catch (err) { info.textContent = "Could not read file: " + netMsg(err); }
  finally { e.target.value = ""; }
};

// ---------- admin ----------
async function adminGet(path){
  const r = await fetch(base()+path, {headers:{"X-Admin-Token":$("#admin").value.trim()}});
  if (!r.ok) throw new Error(await errMsg(r)); return r.json();
}
$("#dlart").onclick = async () => { try { const j = await adminGet("/export/art");
  const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([j.map(x=>JSON.stringify(x)).join("\n")],{type:"application/jsonl"}));
  a.download = "trajectories.jsonl"; a.click(); } catch (e) { alert(netMsg(e)); } };
$("#metrics").onclick = async () => { try { const j = await adminGet("/metrics"); addBlock(`<pre>${esc(JSON.stringify(j,null,2))}</pre>`); scroll(); } catch (e) { alert(netMsg(e)); } };

health(); loadHistory(); loadVersions();
