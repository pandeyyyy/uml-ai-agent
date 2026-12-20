import os, time, secrets
from collections import defaultdict, deque
from fastapi import HTTPException, Request

ALLOWED_ORIGINS = [o.strip() for o in os.environ.get(
    "ALLOWED_ORIGINS", "http://localhost:5500,http://127.0.0.1:5500,http://localhost:3000").split(",")]
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "")
RATE = int(os.environ.get("RATE_LIMIT_PER_MIN", "20"))
_hits = defaultdict(deque)

def rate_limit(request: Request):
    """Basic in-memory limit per client IP (resets on restart)."""
    ip = request.client.host if request.client else "unknown"
    now, q = time.time(), _hits[ip]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= RATE:
        raise HTTPException(429, "Too many requests. Please wait a minute.")
    q.append(now)

def admin_only(request: Request):
    """Protects export/metrics. Send header X-Admin-Token or ?token= in the URL."""
    if not ADMIN_TOKEN:
        raise HTTPException(403, "Set the ADMIN_TOKEN environment variable to enable this endpoint.")
    tok = request.headers.get("x-admin-token") or request.query_params.get("token") or ""
    if not secrets.compare_digest(tok, ADMIN_TOKEN):
        raise HTTPException(403, "Invalid admin token.")
