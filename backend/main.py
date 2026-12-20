import asyncio, base64, json, time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Optional
import httpx
from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.formparsers import MultiPartParser
from starlette.responses import JSONResponse
import db, plantuml as pu
from architecture_agent import generate_initial, review_updates
from extract import MAX_UPLOAD_BYTES, extract_text
from ir import IR, ir_diff, ir_system
from llm import gemini
from prompts import NAMES, system_prompt
from renderers import render
from security import ALLOWED_ORIGINS, admin_only, rate_limit
from semantic import apply_parser_syntax
from settings import effective_model_name, get_settings
from skills import skill_hash
from validate import validator

ALL_TYPES = list(NAMES) + list(pu.PLANTUML_NAMES)
UID = r"^[A-Za-z0-9_.@-]{1,64}$"

@asynccontextmanager
async def lifespan(app):
    db.init(); await validator.start()
    yield
    await validator.stop()

app = FastAPI(title="UML Chat Backend", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_methods=["GET", "POST"],
                   allow_headers=["Content-Type", "X-Gemini-Key", "X-Gemini-Model", "X-Admin-Token"])

_MAX_EXTRACT_BODY_BYTES = MAX_UPLOAD_BYTES + 64 * 1024
MultiPartParser.spool_max_size = _MAX_EXTRACT_BODY_BYTES

class ExtractBodyLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] != "/extract":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))
        declared = headers.get(b"content-length", b"").decode("latin-1")
        detail = f"File too large (maximum {MAX_UPLOAD_BYTES // 1024 // 1024} MB)."
        if declared.isdigit() and int(declared) > _MAX_EXTRACT_BODY_BYTES:
            await JSONResponse(status_code=413, content={"detail": detail})(scope, receive, send)
            return

        body = bytearray()
        more_body = True
        while more_body:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > _MAX_EXTRACT_BODY_BYTES:
                await JSONResponse(status_code=413, content={"detail": detail})(scope, receive, send)
                return
            body.extend(chunk)
            more_body = message.get("more_body", False)

        buffered_body = bytes(body)
        body_sent = False

        async def receive_buffered():
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": buffered_body, "more_body": False}
            return await receive()

        await self.app(scope, receive_buffered, send)

app.add_middleware(ExtractBodyLimitMiddleware)

@app.middleware("http")
async def no_store(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["Cache-Control"] = "no-store"
    return resp

class GenReq(BaseModel):
    user_id: str = Field(pattern=UID)
    prompt: str = Field(min_length=5, max_length=8000)
    diagram_types: List[str] = Field(min_length=1)

class RepairReq(BaseModel):
    diagram_type: str
    code: str = Field(max_length=20000)
    error: str = Field(max_length=2000)

class RestoreReq(BaseModel):
    user_id: str = Field(pattern=UID)
    version: int

class FeedbackReq(BaseModel):
    user_id: str = Field(pattern=UID)
    diagram_type: str
    prompt: str = Field(max_length=8000)
    previous_prompt: Optional[str] = Field(default=None, max_length=8000)
    output: str = Field(max_length=20000)
    corrected_output: Optional[str] = Field(default=None, max_length=20000)
    syntax_repairs: int = Field(default=0, ge=0, le=10)
    reward: int
    comment: Optional[str] = Field(default="", max_length=2000)
    model: Optional[str] = None
    ir_version: Optional[int] = None

def check_types(types):
    bad = [t for t in types if t not in ALL_TYPES]
    if bad:
        raise HTTPException(400, f"Unsupported diagram types: {bad}. Supported: {ALL_TYPES}")

def model_key(key):
    if key is None and get_settings().model_provider == "gemini":
        raise HTTPException(422, "X-Gemini-Key header is required when MODEL_PROVIDER=gemini")
    return key or ""

def b64(s): return base64.b64encode(s.encode()).decode()

async def mermaid_diagram(ir, t, **meta):
    code = render(ir, t)
    err = await validator.check(code, t)
    return {"event": "diagram", "diagram_type": t, "engine": "mermaid", "code": code, "valid": err is None,
            "warning": err, "repairs": 0, **meta}

async def plantuml_diagram(client, key, model, ir, prompt, t, **meta):
    base = {"event": "diagram", "diagram_type": t, "engine": "plantuml", "repairs": 0, **meta}
    if not pu.PLANTUML_URL:
        return {**base, "code": "", "valid": False, "error": "PlantUML server not configured. Set PLANTUML_URL (see README)."}
    try:
        system = pu.system_prompt(t)
        user = f"Description:\n{prompt}\n\nArchitecture JSON:\n{ir.model_dump_json(exclude_defaults=True)}"
        code = await gemini(client, key, model, system, user)
        ok, err, svg = await pu.render(client, code)
        while not ok and base["repairs"] < 2:
            base["repairs"] += 1
            code = await gemini(client, key, model, system,
                                f"Fix this PlantUML.\nError: {err}\n\nCode:\n{code}\n\nReturn the full corrected code only.")
            ok, err, svg = await pu.render(client, code)
        return {**base, "code": code, "valid": ok, "warning": None if ok else err, "svg_b64": b64(svg) if ok else None}
    except HTTPException as e:
        return {**base, "code": "", "valid": False, "error": e.detail}

async def pipeline(req: GenReq, key, model, use_cache=True):
    """Yields events: start, diagram*, changes, review, (diagram* + review if auto-revised), done."""
    t0, types = time.time(), list(dict.fromkeys(req.diagram_types))
    cur = db.ir_current(req.user_id)
    prev_ir = IR.model_validate(cur["ir"]) if cur else None
    model = effective_model_name(model)
    settings = get_settings()
    ck = db.ckey(f"{settings.model_provider}:{model}", "ir:" + ",".join(sorted(types)), req.prompt,
                 json.dumps(cur["ir"], sort_keys=True) if cur else "", context_hash=skill_hash())
    hit = db.cache_get(ck) if use_cache else None
    stats = dict(ir_ms=0.0, ir_retries=0, pu_repairs=0, revised=False, coverage=None)
    mer = [t for t in types if t in NAMES]
    pus = [t for t in types if t in pu.PLANTUML_NAMES]
    async with httpx.AsyncClient(timeout=90) as client:
        if hit:
            blob = json.loads(hit["code"])
            ir, review, gen_user, warns = IR.model_validate(blob["ir"]), blob["review"], blob["gen_user"], []
        else:
            t1 = time.time()
            agent_state = await generate_initial(
                client, key, model, req.prompt, types,
                (cur["prompt"], prev_ir) if cur else None,
            )
            ir, gen_user, warns = agent_state["ir"], agent_state["gen_user"], agent_state["warnings"]
            stats["ir_retries"] = agent_state.get("total_retries", 0)
            stats["ir_ms"], review = (time.time() - t1) * 1000, None
        ver = db.ir_add(req.user_id, req.prompt, ir.model_dump(), types, cur["version"] if cur else None,
                        gen_user, "update" if cur else "initial", model)
        yield {"event": "start", "user_type": "existing" if cur else "new", "ir_version": ver,
               "validation_engine": validator.engine, "cached": bool(hit), "ir_retries": stats["ir_retries"]}
        meta = {"cached": bool(hit), "is_update": bool(cur), "revised": False}
        results = []
        for t in mer:
            results.append(await mermaid_diagram(ir, t, **meta)); yield results[-1]
        tasks = [asyncio.create_task(plantuml_diagram(client, key, model, ir, req.prompt, t, **meta)) for t in pus]
        for fut in asyncio.as_completed(tasks):
            d = await fut; stats["pu_repairs"] += d["repairs"]; results.append(d); yield d
        yield {"event": "changes", "changes": ir_diff(prev_ir, ir) if prev_ir else {}, "warnings": warns}
        if hit:
            review = apply_parser_syntax(review, types, results)
            db.ir_review_set(req.user_id, ver, review.get("rubric_score"), review.get("quality"))
            yield {"event": "review", "revised": False, **review}
        else:
            agent_state = {
                **agent_state, "client": client, "key": key, "model": model,
                "prompt": req.prompt, "types": types, "ir": ir, "gen_user": gen_user,
                "phase": "review", "warnings": warns, "total_retries": stats["ir_retries"],
            }
            initial_ir = ir
            async for update in review_updates(agent_state):
                for node, values in update.items():
                    agent_state.update(values)
                    if node == "validate_schema" and agent_state.get("revision_count") == 1 and not agent_state.get("schema_error"):
                        ir = agent_state["ir"]
                        gen_user = agent_state["gen_user"]
                        ver = db.ir_add(req.user_id, req.prompt, ir.model_dump(), types, ver,
                                        gen_user, "auto-revision", model)
                        stats["revised"] = True
                        stats["ir_retries"] = agent_state.get("total_retries", stats["ir_retries"])
                        meta = {**meta, "revised": True}
                        results = []
                        for t in mer:
                            results.append(await mermaid_diagram(ir, t, **meta)); yield results[-1]
                        tasks = [asyncio.create_task(plantuml_diagram(client, key, model, ir, req.prompt, t, **meta))
                                 for t in pus]
                        for fut in asyncio.as_completed(tasks):
                            d = await fut; stats["pu_repairs"] += d["repairs"]; results.append(d); yield d
                    elif node == "semantic_review":
                        review = apply_parser_syntax(agent_state["review"], types, results)
                        db.ir_review_set(req.user_id, ver, review.get("rubric_score"), review.get("quality"))
                        if agent_state.get("revision_count") == 1:
                            yield {"event": "changes", "changes": ir_diff(initial_ir, ir),
                                   "warnings": [], "revised": True}
                            yield {"event": "review", "revised": True, **review}
                            yield {"event": "version", "ir_version": ver}
                            db.cache_set(ck, json.dumps({"ir": ir.model_dump(), "review": review,
                                                         "gen_user": gen_user}))
                        else:
                            db.cache_set(ck, json.dumps({"ir": ir.model_dump(), "review": review,
                                                         "gen_user": gen_user}))
                            yield {"event": "review", "revised": False, **review}
            stats["ir_retries"] = agent_state.get("total_retries", stats["ir_retries"])
        review = review or {"coverage": None}
        final_metadata = {
            "user_id": req.user_id, "diagram_type": types, "ir_version": ver, "model": model,
            "had_human_edit": False, "cached": bool(hit),
            "rubric_score": review.get("rubric_score"), "quality": review.get("quality"),
        }
        db.art_trajectory_add(
            req.user_id, ver, ir_system(types), gen_user, ir.model_dump_json(exclude_defaults=True),
            final_metadata, True, all(item["valid"] for item in results), review.get("coverage"),
        )
    db.metric_add({"user_id": req.user_id, "request_ms": (time.time() - t0) * 1000, "ir_ms": stats["ir_ms"],
                   "ir_retries": stats["ir_retries"], "coverage": review.get("coverage"), "n_diagrams": len(results),
                   "n_invalid": sum(1 for d in results if not d["valid"]), "cache_hit": bool(hit),
                   "is_update": bool(cur), "pu_repairs": stats["pu_repairs"], "revised": stats["revised"]})
    yield {"event": "done"}

@app.post("/generate/stream")
async def generate_stream(req: GenReq, request: Request, x_gemini_key: Optional[str] = Header(None),
                          x_gemini_model: str = Header("gemini-3.5-flash-lite")):
    rate_limit(request); check_types(req.diagram_types)
    key = model_key(x_gemini_key)
    async def gen():
        try:
            async for ev in pipeline(req, key, x_gemini_model):
                yield f"data: {json.dumps(ev)}\n\n"
        except HTTPException as e:
            yield f"data: {json.dumps({'event': 'error', 'status': e.status_code, 'detail': e.detail})}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'event': 'error', 'status': 500, 'detail': repr(e)})}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

@app.post("/generate")
async def generate(req: GenReq, request: Request, x_gemini_key: Optional[str] = Header(None),
                   x_gemini_model: str = Header("gemini-3.5-flash-lite")):
    """Non-streaming version: same pipeline, returns the final diagrams in one response."""
    rate_limit(request); check_types(req.diagram_types)
    key = model_key(x_gemini_key)
    diagrams, meta = {}, {}
    async for ev in pipeline(req, key, x_gemini_model):
        e = ev["event"]
        if e == "diagram": diagrams[ev["diagram_type"]] = {k: v for k, v in ev.items() if k != "event"}
        elif e in ("start", "changes", "review"): meta[e] = {k: v for k, v in ev.items() if k != "event"}
        elif e == "version": meta["start"]["ir_version"] = ev["ir_version"]
    return {"user_type": meta["start"]["user_type"], "ir_version": meta["start"]["ir_version"],
            "validation_engine": meta["start"]["validation_engine"], "changes": meta.get("changes", {}).get("changes", {}),
            "review": meta.get("review"), "diagrams": list(diagrams.values())}

@app.post("/extract")
async def extract(request: Request, file: UploadFile = File(...)):
    """Read an uploaded PDF, DOCX, TXT or MD file and return its text so the user can review it as the prompt."""
    rate_limit(request)
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_UPLOAD_BYTES + 64 * 1024:
        raise HTTPException(413, f"File too large (maximum {MAX_UPLOAD_BYTES // 1024 // 1024} MB).")
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"File too large (maximum {MAX_UPLOAD_BYTES // 1024 // 1024} MB).")
    if not data:
        raise HTTPException(400, "The file is empty.")
    return await run_in_threadpool(extract_text, file.filename or "", data)

@app.post("/repair")
async def repair(req: RepairReq, request: Request, x_gemini_key: Optional[str] = Header(None),
                 x_gemini_model: str = Header("gemini-3.5-flash-lite")):
    """Frontend calls this if its own mermaid.parse() fails (Mermaid types only)."""
    rate_limit(request)
    if req.diagram_type not in NAMES:
        raise HTTPException(400, "Repair is only available for Mermaid diagram types.")
    key = model_key(x_gemini_key)
    async with httpx.AsyncClient(timeout=90) as client:
        code = await gemini(client, key, x_gemini_model, system_prompt(req.diagram_type),
                            f"This Mermaid code fails to parse.\nError: {req.error}\n\nCode:\n{req.code}\n\nReturn the full corrected code only.")
    err = await validator.check(code, req.diagram_type)
    return {"code": code, "valid": err is None, "warning": err}

@app.get("/versions/{user_id}")
def versions(user_id: str):
    return db.ir_list(user_id)

@app.post("/restore")
async def restore(req: RestoreReq):
    """Make an old version current again (creates a new version) and re-render without any LLM call."""
    row = db.ir_get(req.user_id, req.version)
    if not row: raise HTTPException(404, "Version not found")
    ver = db.ir_add(
        req.user_id, row["prompt"], row["ir"], row["types"], req.version, row["gen_user"],
        f"restore of v{req.version}", row.get("model") or effective_model_name("gemini-3.5-flash-lite"),
        row.get("rubric_score"), row.get("quality"),
    )
    ir = IR.model_validate(row["ir"])
    out = [{k: v for k, v in (await mermaid_diagram(ir, t, cached=True, is_update=True, revised=False)).items() if k != "event"}
           for t in row["types"] if t in NAMES]
    return {"ir_version": ver, "prompt": row["prompt"], "diagrams": out,
            "note": "PlantUML diagrams are not re-rendered on restore; submit the prompt again." if any(t in pu.PLANTUML_NAMES for t in row["types"]) else ""}

@app.post("/feedback")
def feedback(f: FeedbackReq, request: Request):
    rate_limit(request); check_types([f.diagram_type])
    if f.reward not in (-1, 1):
        raise HTTPException(400, "reward must be +1 or -1")
    version = db.ir_get(f.user_id, f.ir_version) if f.ir_version is not None else None
    f.model = (version.get("model") if version else None) or effective_model_name(
        f.model or "gemini-3.5-flash-lite"
    )
    if version and not db.art_trajectory_exists(f.user_id, f.ir_version):
        db.art_trajectory_add(
            f.user_id, f.ir_version, ir_system(version["types"]), version["gen_user"],
            json.dumps(version["ir"], ensure_ascii=False),
            {"user_id": f.user_id, "diagram_type": version["types"], "ir_version": f.ir_version,
             "model": f.model, "had_human_edit": False, "feedback_only": True},
            True, False, None,
        )
    db.feedback_add(f.model_dump())
    if f.ir_version is not None:
        db.art_trajectory_feedback(f.user_id, f.ir_version)
    return {"status": "saved"}

@app.get("/history/{user_id}")
def history(user_id: str):
    """Current diagrams of this user, rendered from the stored IR (Mermaid types)."""
    cur = db.ir_current(user_id)
    if not cur: return {}
    ir = IR.model_validate(cur["ir"])
    return {t: {"prompt": cur["prompt"], "code": render(ir, t)} for t in cur["types"] if t in NAMES}

@app.get("/export", dependencies=[Depends(admin_only)])
def export(): return db.feedback_all()

@app.get("/export/art", dependencies=[Depends(admin_only)])
def export_art_endpoint():
    from export_art import build
    return list(build())

@app.get("/metrics", dependencies=[Depends(admin_only)])
def metrics(): return db.metrics_summary()

@app.get("/health")
def health():
    settings = get_settings()
    return {"ok": True, "validation_engine": validator.engine, "plantuml": bool(pu.PLANTUML_URL),
            "model_provider": settings.model_provider,
            "model": settings.art_model_name if settings.model_provider == "art_local" else None}

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
