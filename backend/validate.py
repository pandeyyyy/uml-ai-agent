import asyncio, json, re, shutil, logging
from pathlib import Path
log = logging.getLogger("validator")

FLOW = ("flowchart", "graph")
HEADERS = {"sequence": ("sequenceDiagram",), "class": ("classDiagram",),
           "state": ("stateDiagram-v2", "stateDiagram"),
           "component": FLOW, "activity": FLOW, "usecase": FLOW, "deployment": FLOW}

def clean(text: str) -> str:
    m = re.search(r"```(?:mermaid)?\s*\n(.*?)```", text, flags=re.S | re.I)
    text = m.group(1) if m else re.sub(r"```(?:mermaid)?", "", text, flags=re.I)
    text = text.strip()
    if text.lower().startswith("mermaid\n"):
        text = text[8:].strip()
    return text

def heuristic(code: str, dtype: str):
    """Cheap structural check, used before the real parser and as fallback."""
    lines = [l for l in code.splitlines() if l.strip() and not l.strip().startswith("%%")]
    if not lines:
        return "Empty output"
    if not lines[0].strip().startswith(HEADERS.get(dtype, ("",))):
        return f"First line must start with one of {HEADERS.get(dtype)}"
    if dtype in ("component", "activity", "usecase", "deployment"):
        subs = len(re.findall(r"^\s*subgraph\b", code, flags=re.M))
        ends = len(re.findall(r"^\s*end\s*$", code, flags=re.M))
        if subs != ends:
            return f"{subs} subgraph blocks but {ends} 'end' lines"
    return None

class Validator:
    """Runs Mermaid's real parser in a persistent Node process (validator/validate.mjs).
    Falls back to the heuristic check if Node or node_modules are missing."""
    def __init__(self):
        self.proc = None
        self.lock = asyncio.Lock()
        self.engine = "heuristic"

    async def start(self):
        d = Path(__file__).parent / "validator"
        if not shutil.which("node") or not (d / "node_modules").exists():
            log.warning("Node validator unavailable (run `npm install` in backend/validator). Using heuristic only.")
            return
        try:
            self.proc = await asyncio.create_subprocess_exec(
                "node", "validate.mjs", cwd=str(d), stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            line = await asyncio.wait_for(self.proc.stdout.readline(), 30)
            if b"ready" in line:
                self.engine = "mermaid-node"
            else:
                await self.stop()
        except Exception as e:
            log.warning("Validator start failed: %s", e)
            await self.stop()

    async def stop(self):
        proc, self.proc, self.engine = self.proc, None, "heuristic"
        if proc and proc.returncode is None:
            proc.kill()
            try:
                await proc.wait()
            except Exception:
                pass

    async def _ask(self, code):
        async with self.lock:
            self.proc.stdin.write((json.dumps({"id": 1, "code": code}) + "\n").encode())
            await self.proc.stdin.drain()
            line = await asyncio.wait_for(self.proc.stdout.readline(), 15)
            return json.loads(line)

    async def check(self, code: str, dtype: str):
        """Returns None if valid, else an error string."""
        err = heuristic(code, dtype)
        if err:
            return err
        if self.proc and self.proc.returncode is None:
            try:
                r = await self._ask(code)
                return None if r.get("valid") else r.get("error", "Invalid syntax")
            except Exception as e:
                log.warning("Validator crashed (%s); falling back to heuristic", e)
                await self.stop()
        return None

validator = Validator()
