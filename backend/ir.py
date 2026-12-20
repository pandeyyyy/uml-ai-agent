"""Intermediate Representation (IR): one JSON architecture from which ALL diagrams are derived."""
import json, re
from typing import List, Optional, Literal
from pydantic import BaseModel, ValidationError
from fastapi import HTTPException
from llm import gemini
from skills import build_generation_context

SECTIONS = {
    "sequence": ["actors", "components", "interactions"],
    "class": ["classes", "class_relations"],
    "component": ["actors", "components", "links"],
    "activity": ["steps", "flows"],
    "state": ["states", "transitions"],
    "usecase": ["actors", "use_cases"],
    "deployment": ["components", "deploy_nodes", "links"],
}
PLANTUML_SECTIONS = ["actors", "components", "links", "classes", "class_relations", "deploy_nodes"]
ALL = ["actors", "components", "links", "interactions", "classes", "class_relations", "states",
       "transitions", "steps", "flows", "use_cases", "deploy_nodes"]
LIMITS = {"actors": 8, "components": 25, "links": 40, "interactions": 30, "classes": 15,
          "class_relations": 30, "states": 15, "transitions": 30, "steps": 25, "flows": 40,
          "use_cases": 15, "deploy_nodes": 15}

class Actor(BaseModel): id: str; name: str = ""
class Component(BaseModel): id: str; name: str = ""; layer: str = ""
class Link(BaseModel): src: str; dst: str; label: str = ""
class Interaction(BaseModel): src: str; dst: str; message: str = ""; reply: bool = False
class ClassDef(BaseModel): id: str; name: str = ""; attributes: List[str] = []; methods: List[str] = []
class ClassRel(BaseModel):
    src: str; dst: str; label: str = ""
    kind: Literal["inherits", "composes", "aggregates", "associates", "depends"] = "associates"
class State(BaseModel): id: str; name: str = ""
class Transition(BaseModel): src: str; dst: str; event: str = ""
class Step(BaseModel):
    id: str; text: str = ""
    kind: Literal["start", "action", "decision", "end"] = "action"
class Flow(BaseModel): src: str; dst: str; label: str = ""
class UseCase(BaseModel): id: str; name: str = ""; actors: List[str] = []
class DeployNode(BaseModel):
    id: str; name: str = ""; parent: Optional[str] = None; artifacts: List[str] = []

class IR(BaseModel):
    title: str = ""
    actors: List[Actor] = []
    components: List[Component] = []
    links: List[Link] = []
    interactions: List[Interaction] = []
    classes: List[ClassDef] = []
    class_relations: List[ClassRel] = []
    states: List[State] = []
    transitions: List[Transition] = []
    steps: List[Step] = []
    flows: List[Flow] = []
    use_cases: List[UseCase] = []
    deploy_nodes: List[DeployNode] = []

EXAMPLE = ('{"title":"","actors":[{"id":"officer","name":"Compliance Officer"}],'
 '"components":[{"id":"fetcher","name":"Circular Fetcher","layer":"Ingestion"}],'
 '"links":[{"src":"fetcher","dst":"parser","label":"raw circular"}],'
 '"interactions":[{"src":"officer","dst":"fetcher","message":"request circulars","reply":false}],'
 '"classes":[{"id":"Clause","name":"Clause","attributes":["id: str"],"methods":["summary(): str"]}],'
 '"class_relations":[{"src":"Circular","dst":"Clause","kind":"composes","label":"has"}],'
 '"states":[{"id":"Fetched","name":"Fetched"}],'
 '"transitions":[{"src":"START","dst":"Fetched","event":"download"}],'
 '"steps":[{"id":"s1","text":"Fetch circular","kind":"action"}],'
 '"flows":[{"src":"s1","dst":"s2","label":""}],'
 '"use_cases":[{"id":"uc1","name":"View gap analysis","actors":["officer"]}],'
 '"deploy_nodes":[{"id":"cloud","name":"Cloud","parent":null,"artifacts":[]},'
 '{"id":"app","name":"App Server","parent":"cloud","artifacts":["fetcher"]}]}')

def sections_for(types):
    s = []
    for t in types:
        for x in SECTIONS.get(t, PLANTUML_SECTIONS):
            if x not in s:
                s.append(x)
    return s

def ir_system(types):
    secs = sections_for(types)
    base = ("You are a senior software architect. Convert the system description into ONE consistent "
            "architecture as JSON. Reply with JSON only.\n"
            f"Fill ONLY these sections: {', '.join(secs)}. Leave every other section as an empty list.\n"
            "Rules: ids are short unique snake_case ASCII; the SAME element must use the SAME id in every "
            "section (a component used in interactions, links and deployment keeps one id); every src/dst/"
            "parent/artifact must reference an existing id (transitions may use START and END); cover every "
            "requirement in the description; limits: at most 25 components, 15 classes, 30 interactions; "
            "short labels, no quotes or markup inside labels.\n"
            f"Shape example (fill only the requested sections):\n{EXAMPLE}")
    return f"{base}\n\nDIAGRAM SKILL CONTEXT:\n{build_generation_context(types)}"

def clean_id(s):
    return re.sub(r"[^A-Za-z0-9_]+", "_", str(s).strip()).strip("_") or "x"

def tok(s):
    s = clean_id(s)
    return s.upper() if s.upper() in ("START", "END") else s

def parse_ir(text):
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("Top level must be a JSON object")
    return IR.model_validate({k: v for k, v in data.items() if v is not None})

def normalize(ir: IR):
    """Make ids safe/unique, cap sizes, drop dangling references. Returns (IR, warnings)."""
    w, d = [], ir.model_dump()
    def ids(sec):
        seen, out = set(), []
        for it in d[sec]:
            it["id"] = clean_id(it["id"])
            if it["id"] not in seen:
                seen.add(it["id"]); out.append(it)
        d[sec] = out[:LIMITS[sec]]
        return {i["id"] for i in d[sec]}
    actors, comps, classes = ids("actors"), ids("components"), ids("classes")
    states, steps, ucs, nodes = ids("states"), ids("steps"), ids("use_cases"), ids("deploy_nodes")
    def edges(sec, valid, extra=()):
        keep = []
        for e in d[sec]:
            e["src"], e["dst"] = tok(e["src"]), tok(e["dst"])
            if (e["src"] in valid or e["src"] in extra) and (e["dst"] in valid or e["dst"] in extra):
                keep.append(e)
            else:
                w.append(f"dropped dangling {sec} edge {e['src']}->{e['dst']}")
        d[sec] = keep[:LIMITS[sec]]
    edges("links", actors | comps); edges("interactions", actors | comps)
    edges("class_relations", classes); edges("transitions", states, ("START", "END"))
    edges("flows", steps)
    for u in d["use_cases"]:
        u["actors"] = [a for a in map(clean_id, u["actors"]) if a in actors]
    parent = {}
    for n in d["deploy_nodes"]:
        p = clean_id(n["parent"]) if n["parent"] else None
        parent[n["id"]] = p if p in nodes and p != n["id"] else None
        n["artifacts"] = [a for a in map(clean_id, n["artifacts"]) if a in comps]
    for n in d["deploy_nodes"]:           # break parent cycles
        cur, hops = n["id"], 0
        while parent.get(cur) and hops <= len(nodes):
            cur, hops = parent[cur], hops + 1
        if hops > len(nodes):
            parent[n["id"]] = None
        n["parent"] = parent[n["id"]]
    return IR.model_validate(d), w

def merge_unrequested(prev: IR, new: IR, types):
    """Keep sections of the previous IR that this request did not ask the model to touch."""
    asked, p, n = set(sections_for(types)), prev.model_dump(), new.model_dump()
    for sec in ALL:
        if sec not in asked and not n[sec] and p[sec]:
            n[sec] = p[sec]
    if not n["title"]:
        n["title"] = p["title"]
    return IR.model_validate(n)

def ir_diff(old: IR, new: IR):
    """What changed between two IRs (proves unchanged parts were preserved)."""
    out, o, n = {}, old.model_dump(), new.model_dump()
    for sec in ALL:
        key = (lambda e: e["id"]) if "id" in (n[sec] or o[sec] or [{}])[0] else (lambda e: f'{e["src"]}->{e["dst"]}')
        om, nm = {key(e): e for e in o[sec]}, {key(e): e for e in n[sec]}
        added = [k for k in nm if k not in om]
        removed = [k for k in om if k not in nm]
        changed = [k for k in nm if k in om and nm[k] != om[k]]
        if added or removed or changed:
            out[sec] = {"added": added, "removed": removed, "changed": changed}
    return out

def ir_user_message(prompt, prev=None, extra=""):
    if prev:
        user = (f"Previous description:\n{prev[0]}\n\nPrevious architecture JSON:\n{prev[1].model_dump_json()}\n\n"
                f"Updated description:\n{prompt}\n\nReturn the FULL updated JSON. Keep ids, names and details of "
                "unchanged elements EXACTLY as they are. Change only what the updated description affects.")
    else:
        user = f"System description:\n{prompt}"
    if extra:
        user += f"\n\n{extra}"
    return user

async def generate_ir_text(client, key, model, prompt, types, prev=None, extra="", retry_note=""):
    """Generate one raw architecture response; validation and retrying are handled by the agent."""
    user = ir_user_message(prompt, prev, extra)
    return await gemini(client, key, model, ir_system(types), user + retry_note, json_mode=True)

def validate_ir_text(text, types, prev=None):
    """Parse, merge and normalize one generated response."""
    ir = parse_ir(text)
    if prev:
        ir = merge_unrequested(prev[1], ir, types)
    return normalize(ir)

async def make_ir(client, key, model, prompt, types, prev=None, extra=""):
    """Compatibility wrapper. Returns (ir, user_message, retries, warnings)."""
    user, note, retries = ir_user_message(prompt, prev, extra), "", 0
    while True:
        text = await generate_ir_text(client, key, model, prompt, types, prev, extra, note)
        try:
            ir, warns = validate_ir_text(text, types, prev)
            break
        except (ValueError, ValidationError) as e:
            if retries >= 2:
                raise HTTPException(502, f"Model did not return a valid architecture JSON: {str(e)[:200]}")
            retries += 1
            note = f"\n\nYour previous reply was invalid ({str(e)[:300]}). Return corrected JSON only."
    return ir, user, retries, warns
