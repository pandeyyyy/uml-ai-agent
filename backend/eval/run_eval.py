"""Offline evaluation. Usage (from backend/):  set GEMINI_API_KEY=...  then  python -m eval.run_eval
Runs every prompt WITHOUT cache and reports validity, semantic coverage and latency."""
import asyncio, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import db
from main import GenReq, pipeline
from validate import validator

TYPES = ["sequence", "class", "component", "activity", "state", "usecase", "deployment"]

def pct(v, p):
    v = sorted(v); return round(v[max(0, int(p * len(v) + 0.999) - 1)], 1) if v else None

async def main():
    key, model = os.environ["GEMINI_API_KEY"], os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
    db.init(); await validator.start()
    prompts, rows = json.load(open(os.path.join(os.path.dirname(__file__), "prompts.json"))), []
    for i, p in enumerate(prompts):
        t0, valid, total, cov = time.time(), 0, 0, None
        req = GenReq(user_id=f"eval_{int(t0)}_{i}", prompt=p, diagram_types=TYPES)
        async for ev in pipeline(req, key, model, use_cache=False):
            if ev["event"] == "diagram": total += 1; valid += ev["valid"]
            if ev["event"] == "review": cov = ev.get("coverage")
        rows.append({"valid": valid, "total": total, "coverage": cov, "ms": (time.time() - t0) * 1000})
        print(f"prompt {i+1}: valid {valid}/{total}  coverage {cov}  {rows[-1]['ms']:.0f} ms")
    covs = [r["coverage"] for r in rows if r["coverage"] is not None]
    print("\nSUMMARY")
    print("diagram validity :", round(sum(r["valid"] for r in rows) / max(1, sum(r["total"] for r in rows)), 3))
    print("avg coverage     :", round(sum(covs) / len(covs), 3) if covs else None)
    print("latency p50/p95 ms:", pct([r["ms"] for r in rows], .5), pct([r["ms"] for r in rows], .95))
    await validator.stop()

asyncio.run(main())
