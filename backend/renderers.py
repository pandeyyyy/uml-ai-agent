"""Deterministic IR -> Mermaid renderers (no LLM, so syntax is valid by construction)."""
import re

def nid(s): return "n_" + re.sub(r"\W+", "_", str(s))
def lab(s):
    s = re.sub(r"\s+", " ", str(s)).strip()
    return re.sub(r"[\"`;#]", "'", s).replace("%%", "")[:70]
def st(s):  # sequence text
    return (re.sub(r"[;#%\n\"]", " ", str(s)).strip()[:90]) or "-"
def ev(s):  # labels after a colon (state events, class relation labels): no colons
    return st(str(s).replace(":", " -"))
def mem(s, default_vis="+"):
    s = re.sub(r"[<>{}\"`;#%~]", "", str(s)).strip()[:60]
    if not s: return None
    return s if s[0] in "+-#~" else default_vis + s
def nm(x): return x.name or x.id
def edge(a, b, label="", arrow="-->"):
    return f'  {nid(a)} {arrow}|"{lab(label)}"| {nid(b)}' if label else f'  {nid(a)} {arrow} {nid(b)}'

def sequence(ir):
    used = {i.src for i in ir.interactions} | {i.dst for i in ir.interactions}
    L = ["sequenceDiagram"]
    for a in ir.actors:
        if a.id in used: L.append(f"  actor {nid(a.id)} as {st(nm(a))}")
    for c in ir.components:
        if c.id in used: L.append(f"  participant {nid(c.id)} as {st(nm(c))}")
    if len(L) == 1: L.append("  participant n_empty as No interactions defined")
    for i in ir.interactions:
        L.append(f"  {nid(i.src)}{'-->>' if i.reply else '->>'}{nid(i.dst)}: {st(i.message)}")
    return "\n".join(L)

def class_diagram(ir):
    L = ["classDiagram"]
    for c in ir.classes:
        L.append(f'  class {nid(c.id)}["{lab(nm(c))}"] {{')
        for a in c.attributes:
            m = mem(a)
            if m: L.append(f"    {m}")
        for a in c.methods:
            m = mem(a)
            if m: L.append(f"    {m}")
        L.append("  }")
    arrows = {"inherits": "<|--", "composes": "*--", "aggregates": "o--", "associates": "-->", "depends": "..>"}
    for r in ir.class_relations:
        a, b = nid(r.src), nid(r.dst)
        line = f"  {b} <|-- {a}" if r.kind == "inherits" else f"  {a} {arrows[r.kind]} {b}"
        L.append(line + (f" : {ev(r.label)}" if r.label else ""))
    if len(L) == 1: L.append('  class n_empty["No classes defined"]')
    return "\n".join(L)

def state(ir):
    L = ["stateDiagram-v2"]
    for s in ir.states: L.append(f'  state "{lab(nm(s))}" as {nid(s.id)}')
    t = lambda x: "[*]" if x in ("START", "END") else nid(x)
    for tr in ir.transitions:
        L.append(f"  {t(tr.src)} --> {t(tr.dst)}" + (f" : {ev(tr.event)}" if tr.event else ""))
    if len(L) == 1: L.append("  [*] --> [*]")
    return "\n".join(L)

def activity(ir):
    L = ["flowchart TD"]
    for s in ir.steps:
        txt = lab(s.text or s.id)
        shape = {"start": f'(("{txt or "Start"}"))', "end": f'(("{txt or "End"}"))',
                 "decision": f'{{"{txt}"}}', "action": f'["{txt}"]'}[s.kind]
        L.append(f"  {nid(s.id)}{shape}")
    for f in ir.flows: L.append(edge(f.src, f.dst, f.label))
    if len(L) == 1: L.append('  n_empty["No steps defined"]')
    return "\n".join(L)

def component(ir):
    L, layers = ["flowchart LR"], {}
    for c in ir.components: layers.setdefault(c.layer.strip(), []).append(c)
    for i, (layer, cs) in enumerate(layers.items()):
        if layer: L.append(f'  subgraph sg_{i}["{lab(layer)}"]')
        L += [f'    {nid(c.id)}["{lab(nm(c))}"]' for c in cs]
        if layer: L.append("  end")
    linked = {l.src for l in ir.links} | {l.dst for l in ir.links}
    for a in ir.actors:
        if a.id in linked: L.append(f'  {nid(a.id)}(("{lab(nm(a))}"))')
    for l in ir.links: L.append(edge(l.src, l.dst, l.label))
    if len(L) == 1: L.append('  n_empty["No components defined"]')
    return "\n".join(L)

def usecase(ir):
    L = ["flowchart LR"]
    for a in ir.actors: L.append(f'  {nid(a.id)}(("{lab(nm(a))}"))')
    L.append('  subgraph sys["System"]')
    for u in ir.use_cases: L.append(f'    uc_{re.sub(chr(92)+"W+","_",u.id)}(["{lab(nm(u))}"])')
    if not ir.use_cases: L.append('    uc_empty(["No use cases defined"])')
    L.append("  end")
    for u in ir.use_cases:
        for a in u.actors: L.append(f'  {nid(a)} --- uc_{re.sub(chr(92)+"W+","_",u.id)}')
    return "\n".join(L)

def deployment(ir):
    L, comps, kids, placed = ["flowchart TB"], {c.id: c for c in ir.components}, {}, set()
    for n in ir.deploy_nodes: kids.setdefault(n.parent, []).append(n)
    def emit(n):
        L.append(f'  subgraph dn_{n.id}["{lab(nm(n))}"]')
        inner = False
        for a in n.artifacts:
            if a in comps and a not in placed:
                placed.add(a); inner = True
                L.append(f'    {nid(a)}["{lab(nm(comps[a]))}"]')
        for k in kids.get(n.id, []): emit(k); inner = True
        if not inner: L.append(f'    dne_{n.id}["(empty)"]')
        L.append("  end")
    for r in kids.get(None, []): emit(r)
    for l in ir.links:
        if l.src in placed and l.dst in placed: L.append(edge(l.src, l.dst, l.label, "-.->"))
    if len(L) == 1: L.append('  n_empty["No deployment nodes defined"]')
    return "\n".join(L)

RENDER = {"sequence": sequence, "class": class_diagram, "state": state, "activity": activity,
          "component": component, "usecase": usecase, "deployment": deployment}
def render(ir, dtype): return RENDER[dtype](ir)
