import sqlite3, hashlib, json, math, os, time
from contextlib import contextmanager
DB_PATH = os.environ.get("DB_PATH", "uml.db")

@contextmanager
def conn():
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback(); raise
    finally:
        c.close()

def init():
    with conn() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript("""
        CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, code TEXT, repairs INTEGER);
        CREATE TABLE IF NOT EXISTS feedback(
          id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, user_id TEXT, model TEXT,
          diagram_type TEXT, prompt TEXT, previous_prompt TEXT, output TEXT,
          corrected_output TEXT, syntax_repairs INTEGER, reward INTEGER, comment TEXT);
        CREATE TABLE IF NOT EXISTS ir_versions(
          user_id TEXT, version INTEGER, prompt TEXT, ir TEXT, types TEXT, parent INTEGER,
          gen_user TEXT, note TEXT, created_at REAL, PRIMARY KEY(user_id, version));
        CREATE TABLE IF NOT EXISTS metrics(
          ts REAL, user_id TEXT, request_ms REAL, ir_ms REAL, ir_retries INTEGER, coverage REAL,
          n_diagrams INTEGER, n_invalid INTEGER, cache_hit INTEGER, is_update INTEGER,
          pu_repairs INTEGER, revised INTEGER);
        """)
        cols = [r["name"] for r in c.execute("PRAGMA table_info(feedback)")]
        if "ir_version" not in cols:   # migration for databases created by the older backend
            c.execute("ALTER TABLE feedback ADD COLUMN ir_version INTEGER")

def ckey(model, kind, prompt, prev):
    return hashlib.sha256(f"{model}|{kind}|{prompt}|{prev or ''}".encode()).hexdigest()

def cache_get(key):
    with conn() as c:
        r = c.execute("SELECT code, repairs FROM cache WHERE key=?", (key,)).fetchone()
    return dict(r) if r else None

def cache_set(key, code, repairs=0):
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (key, code, repairs))

def _row(r):
    d = dict(r); d["ir"] = json.loads(d["ir"]); d["types"] = json.loads(d["types"]); return d

def ir_current(user_id):
    with conn() as c:
        r = c.execute("SELECT * FROM ir_versions WHERE user_id=? ORDER BY version DESC LIMIT 1", (user_id,)).fetchone()
    return _row(r) if r else None

def ir_get(user_id, version):
    with conn() as c:
        r = c.execute("SELECT * FROM ir_versions WHERE user_id=? AND version=?", (user_id, version)).fetchone()
    return _row(r) if r else None

def ir_add(user_id, prompt, ir, types, parent, gen_user, note):
    with conn() as c:
        v = (c.execute("SELECT COALESCE(MAX(version),0) FROM ir_versions WHERE user_id=?", (user_id,)).fetchone()[0]) + 1
        c.execute("INSERT INTO ir_versions VALUES(?,?,?,?,?,?,?,?,?)",
                  (user_id, v, prompt, json.dumps(ir), json.dumps(types), parent, gen_user, note, time.time()))
    return v

def ir_list(user_id):
    with conn() as c:
        rows = c.execute("SELECT version,prompt,types,parent,note,created_at FROM ir_versions "
                         "WHERE user_id=? ORDER BY version DESC", (user_id,)).fetchall()
    return [{**dict(r), "types": json.loads(r["types"]), "prompt": r["prompt"][:120]} for r in rows]

def user_exists(user_id):
    return ir_current(user_id) is not None

def feedback_add(f):
    with conn() as c:
        c.execute("""INSERT INTO feedback(ts,user_id,model,diagram_type,prompt,previous_prompt,output,
                     corrected_output,syntax_repairs,reward,comment,ir_version) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (time.time(), f["user_id"], f.get("model"), f["diagram_type"], f["prompt"],
                   f.get("previous_prompt"), f["output"], f.get("corrected_output"),
                   f.get("syntax_repairs", 0), f["reward"], f.get("comment") or "", f.get("ir_version")))

def feedback_all():
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM feedback ORDER BY id")]

def metric_add(m):
    with conn() as c:
        c.execute("INSERT INTO metrics VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                  (time.time(), m["user_id"], m["request_ms"], m["ir_ms"], m["ir_retries"], m["coverage"],
                   m["n_diagrams"], m["n_invalid"], int(m["cache_hit"]), int(m["is_update"]),
                   m["pu_repairs"], int(m["revised"])))

def _pct(vals, p):
    if not vals: return None
    vals = sorted(vals); return round(vals[max(0, math.ceil(p * len(vals)) - 1)], 1)

def metrics_summary():
    with conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM metrics")]
    n = len(rows)
    if not n: return {"requests": 0}
    fresh = [r for r in rows if not r["cache_hit"]]
    cov = [r["coverage"] for r in rows if r["coverage"] is not None]
    nd = sum(r["n_diagrams"] for r in rows) or 1
    return {"requests": n,
            "cache_hit_rate": round(sum(r["cache_hit"] for r in rows) / n, 3),
            "ir_retry_rate": round(sum(1 for r in fresh if r["ir_retries"]) / (len(fresh) or 1), 3),
            "invalid_diagram_rate": round(sum(r["n_invalid"] for r in rows) / nd, 3),
            "plantuml_repairs_total": sum(r["pu_repairs"] for r in rows),
            "auto_revision_rate": round(sum(r["revised"] for r in rows) / n, 3),
            "avg_semantic_coverage": round(sum(cov) / len(cov), 3) if cov else None,
            "request_ms": {"p50": _pct([r["request_ms"] for r in rows], .5), "p95": _pct([r["request_ms"] for r in rows], .95)},
            "fresh_request_ms": {"p50": _pct([r["request_ms"] for r in fresh], .5), "p95": _pct([r["request_ms"] for r in fresh], .95)},
            "ir_generation_ms": {"p50": _pct([r["ir_ms"] for r in fresh], .5), "p95": _pct([r["ir_ms"] for r in fresh], .95)}}
