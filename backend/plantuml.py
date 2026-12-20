"""PlantUML engine for UML types Mermaid cannot draw. Needs a PlantUML server (see README)."""
import os, zlib, base64
PLANTUML_URL = os.environ.get("PLANTUML_URL", "").rstrip("/")
PLANTUML_NAMES = {"object": "Object", "package": "Package", "composite": "Composite Structure",
                  "timing": "Timing", "interaction": "Interaction Overview"}
HINTS = {
    "object": "Object diagram: 'object Name { field = value }' instances and links between them.",
    "package": "Package diagram: nested 'package \"X\" { ... }' blocks with dependencies '..>' between packages.",
    "composite": "Composite structure (approximation): nested 'component X { component Y }' or 'rectangle', "
                 "with connectors between inner parts.",
    "timing": "Timing diagram: 'concise \"Name\" as N' or 'robust' lines, then '@0', 'N is State', '@100' ...",
    "interaction": "Interaction overview (approximation): PlantUML activity diagram with start, ':step;', "
                   "'if (cond?) then (yes) ... else (no) ... endif', 'stop'.",
}
_PU = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-_"
_B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"

def encode(text: str) -> str:
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    data = c.compress(text.encode()) + c.flush()
    return base64.b64encode(data).decode().rstrip("=").translate(str.maketrans(_B64, _PU))

def system_prompt(dtype):
    return (f"You are a senior software architect. Output ONLY valid PlantUML code for a UML "
            f"{PLANTUML_NAMES[dtype]} diagram, starting with @startuml and ending with @enduml. "
            f"No markdown fences, no commentary. {HINTS[dtype]} Base it strictly on the given architecture "
            "JSON and description, reuse the same element names, at most ~20 elements, short ASCII labels.")

async def render(client, code):
    """Returns (ok, error, svg_text). Uses the server as the syntax checker."""
    if "@startuml" not in code:
        code = "@startuml\n" + code + "\n@enduml"
    r = None
    for attempt in range(2):   # the built-in picoweb server closes connections, so retry once
        try:
            r = await client.get(f"{PLANTUML_URL}/svg/{encode(code)}", headers={"Connection": "close"})
            break
        except Exception:
            if attempt == 1:
                return False, "PlantUML server unreachable", None
    err = r.headers.get("x-plantuml-diagram-error")
    if r.status_code == 200 and not err and "Syntax Error" not in r.text:
        return True, None, r.text
    line = r.headers.get("x-plantuml-diagram-error-line", "?")
    return False, f"{err or 'Syntax error'} (line {line})", None
