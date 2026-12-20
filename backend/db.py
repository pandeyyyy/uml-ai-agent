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
          corrected_output TEXT, syntax_repairs INTEGER, reward INTEGER, comment TEXT,
          computed_reward REAL, reward_breakdown TEXT);
        CREATE TABLE IF NOT EXISTS ir_versions(
          user_id TEXT, version INTEGER, prompt TEXT, ir TEXT, types TEXT, parent INTEGER,
          gen_user TEXT, note TEXT, created_at REAL, model TEXT, rubric_score TEXT, quality REAL,
          PRIMARY KEY(user_id, version));
        CREATE TABLE IF NOT EXISTS art_trajectories(
          user_id TEXT, ir_version INTEGER, system_message TEXT, user_message TEXT,
          assistant_message TEXT, metadata TEXT, valid_json INTEGER, diagrams_valid INTEGER,
          semantic_coverage REAL, reward REAL NOT NULL DEFAULT 0, reward_breakdown TEXT,
          feedback_count INTEGER NOT NULL DEFAULT 0,
          PRIMARY KEY(user_id, ir_version));
        CREATE TABLE IF NOT EXISTS metrics(
          ts REAL, user_id TEXT, request_ms REAL, ir_ms REAL, ir_retries INTEGER, coverage REAL,
          n_diagrams INTEGER, n_invalid INTEGER, cache_hit INTEGER, is_update INTEGER,
          pu_repairs INTEGER, revised INTEGER);
        """)
        feedback_cols = [r["name"] for r in c.execute("PRAGMA table_info(feedback)")]
        if "ir_version" not in feedback_cols:
            c.execute("ALTER TABLE feedback ADD COLUMN ir_version INTEGER")
        if "model" not in feedback_cols:
            c.execute("ALTER TABLE feedback ADD COLUMN model TEXT")
        if "computed_reward" not in feedback_cols:
            c.execute("ALTER TABLE feedback ADD COLUMN computed_reward REAL")
        if "reward_breakdown" not in feedback_cols:
            c.execute("ALTER TABLE feedback ADD COLUMN reward_breakdown TEXT")
        version_cols = [r["name"] for r in c.execute("PRAGMA table_info(ir_versions)")]
        if "model" not in version_cols:
            c.execute("ALTER TABLE ir_versions ADD COLUMN model TEXT")
        if "rubric_score" not in version_cols:
            c.execute("ALTER TABLE ir_versions ADD COLUMN rubric_score TEXT")
        if "quality" not in version_cols:
            c.execute("ALTER TABLE ir_versions ADD COLUMN quality REAL")

def ckey(model, kind, prompt, prev, context_hash=""):
    return hashlib.sha256(
        f"{model}|{kind}|{prompt}|{prev or ''}|{context_hash}".encode()
    ).hexdigest()

def cache_get(key):
    with conn() as c:
        r = c.execute("SELECT code, repairs FROM cache WHERE key=?", (key,)).fetchone()
    return dict(r) if r else None

def cache_set(key, code, repairs=0):
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (key, code, repairs))

def _row(r):
    d = dict(r)
    d["ir"] = json.loads(d["ir"])
    d["types"] = json.loads(d["types"])
    if d.get("rubric_score"):
        d["rubric_score"] = json.loads(d["rubric_score"])
    return d

def ir_current(user_id):
    with conn() as c:
        r = c.execute("SELECT * FROM ir_versions WHERE user_id=? ORDER BY version DESC LIMIT 1", (user_id,)).fetchone()
    return _row(r) if r else None

def ir_get(user_id, version):
    with conn() as c:
        r = c.execute("SELECT * FROM ir_versions WHERE user_id=? AND version=?", (user_id, version)).fetchone()
    return _row(r) if r else None

def ir_add(user_id, prompt, ir, types, parent, gen_user, note, model=None, rubric_score=None, quality=None):
    with conn() as c:
        v = (c.execute("SELECT COALESCE(MAX(version),0) FROM ir_versions WHERE user_id=?", (user_id,)).fetchone()[0]) + 1
        c.execute("""INSERT INTO ir_versions
                     (user_id,version,prompt,ir,types,parent,gen_user,note,created_at,model,rubric_score,quality)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (user_id, v, prompt, json.dumps(ir), json.dumps(types), parent, gen_user, note, time.time(),
                   model, json.dumps(rubric_score) if rubric_score is not None else None, quality))
    return v

def ir_review_set(user_id, version, rubric_score, quality):
    with conn() as c:
        c.execute("UPDATE ir_versions SET rubric_score=?,quality=? WHERE user_id=? AND version=?",
                  (json.dumps(rubric_score) if rubric_score is not None else None,
                   quality, user_id, version))

def ir_list(user_id):
    with conn() as c:
        rows = c.execute("SELECT version,prompt,types,parent,note,created_at,rubric_score,quality FROM ir_versions "
                         "WHERE user_id=? ORDER BY version DESC", (user_id,)).fetchall()
    return [{**dict(r), "types": json.loads(r["types"]),
             "rubric_score": json.loads(r["rubric_score"]) if r["rubric_score"] else None,
             "prompt": r["prompt"][:120]} for r in rows]

def user_exists(user_id):
    return ir_current(user_id) is not None

def feedback_add(f):
    with conn() as c:
        c.execute("""INSERT INTO feedback(ts,user_id,model,diagram_type,prompt,previous_prompt,output,
                     corrected_output,syntax_repairs,reward,comment,ir_version,computed_reward,reward_breakdown)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (time.time(), f["user_id"], f.get("model"), f["diagram_type"], f["prompt"],
                   f.get("previous_prompt"), f["output"], f.get("corrected_output"),
                   f.get("syntax_repairs", 0), f["reward"], f.get("comment") or "", f.get("ir_version"),
                   f.get("computed_reward"), json.dumps(f["reward_breakdown"]) if f.get("reward_breakdown") else None))

def feedback_all():
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM feedback ORDER BY id")]

def art_trajectory_add(user_id, ir_version, system_message, user_message, assistant_message,
                       metadata, valid_json, diagrams_valid, semantic_coverage):
    with conn() as c:
        c.execute("""INSERT OR IGNORE INTO art_trajectories
                     (user_id,ir_version,system_message,user_message,assistant_message,metadata,
                      valid_json,diagrams_valid,semantic_coverage,reward,reward_breakdown,feedback_count)
                     VALUES(?,?,?,?,?,?,?,?,?,0,'{}',0)""",
                  (user_id, ir_version, system_message, user_message, assistant_message,
                   json.dumps(metadata), int(valid_json), int(diagrams_valid), semantic_coverage))

def art_trajectory_exists(user_id, ir_version):
    with conn() as c:
        return c.execute(
            "SELECT 1 FROM art_trajectories WHERE user_id=? AND ir_version=?", (user_id, ir_version)
        ).fetchone() is not None

def art_trajectory_feedback(user_id, ir_version):
    """Recompute one generation's aggregate reward after a diagram feedback submission."""
    from art_integration import calculate_reward
    with conn() as c:
        trajectory = c.execute(
            "SELECT * FROM art_trajectories WHERE user_id=? AND ir_version=?", (user_id, ir_version)
        ).fetchone()
        if not trajectory:
            return None
        feedbacks = [dict(r) for r in c.execute(
            "SELECT id,diagram_type,reward,syntax_repairs,corrected_output,comment FROM feedback "
            "WHERE user_id=? AND ir_version=? ORDER BY id", (user_id, ir_version)
        )]
        if not feedbacks:
            return None
        metadata = json.loads(trajectory["metadata"])
        ratings = [float(row["reward"]) for row in feedbacks]
        repairs = sum(int(row["syntax_repairs"] or 0) for row in feedbacks)
        edited = any(row["corrected_output"] is not None for row in feedbacks)
        reward, breakdown = calculate_reward(
            sum(ratings) / len(ratings), repairs, bool(trajectory["valid_json"]),
            bool(trajectory["diagrams_valid"]), trajectory["semantic_coverage"],
            rubric_quality=metadata.get("quality"),
        )
        metadata.update({
            "had_human_edit": edited,
            "feedback_count": len(feedbacks),
            "feedback": [
                {"diagram_type": row["diagram_type"], "rating": row["reward"],
                 "comment": row["comment"] or ""} for row in feedbacks
            ],
        })
        breakdown = {**breakdown, "feedback_count": len(feedbacks), "syntax_repairs_total": repairs}
        c.execute("""UPDATE art_trajectories SET metadata=?,reward=?,reward_breakdown=?,feedback_count=?
                     WHERE user_id=? AND ir_version=?""",
                  (json.dumps(metadata), reward, json.dumps(breakdown), len(feedbacks), user_id, ir_version))
        for row in feedbacks:
            _, parts = calculate_reward(
                float(row["reward"]), int(row["syntax_repairs"] or 0), bool(trajectory["valid_json"]),
                bool(trajectory["diagrams_valid"]), trajectory["semantic_coverage"],
                rubric_quality=metadata.get("quality"),
            )
            parts["computed_reward"] = round(sum(value for value in parts.values()), 4)
            c.execute("UPDATE feedback SET computed_reward=?,reward_breakdown=? WHERE id=?",
                      (parts["computed_reward"], json.dumps(parts), row["id"]))
        return {"reward": reward, "reward_breakdown": breakdown}

def art_trajectory_all():
    with conn() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT * FROM art_trajectories WHERE feedback_count>0 ORDER BY user_id,ir_version"
        )]
    for row in rows:
        row["metadata"] = json.loads(row["metadata"])
        row["reward_breakdown"] = json.loads(row["reward_breakdown"] or "{}")
    return rows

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
