"""Load diagram-specific generation and review guidance."""
import hashlib
import re
from functools import lru_cache
from pathlib import Path

SKILL_PATH = Path(__file__).parent / "skills" / "uml_diagrams.md"
TYPE_ALIASES = {
    "composite": "composite_structure",
    "interaction": "interaction_overview",
}


def skill_hash() -> str:
    """Return a content fingerprint used to invalidate cached generations."""
    return hashlib.sha256(SKILL_PATH.read_bytes()).hexdigest()


@lru_cache(maxsize=4)
def _parse(fingerprint: str) -> dict:
    del fingerprint
    text = SKILL_PATH.read_text(encoding="utf-8")
    text = re.sub(r"^---.*?---\s*", "", text, flags=re.S)
    parts = re.split(
        r"^(# CORE RULES|# UNIVERSAL RUBRIC.*|## TYPE: \w+)\s*$",
        text,
        flags=re.M,
    )
    out = {}
    for i in range(1, len(parts) - 1, 2):
        head, body = parts[i].strip(), parts[i + 1].strip()
        if head.startswith("## TYPE:"):
            out[head.split(":")[1].strip()] = body
        elif head.startswith("# CORE"):
            out["core"] = body
        else:
            out["rubric"] = body
    return out


def _current() -> dict:
    return _parse(skill_hash())


def core_rules() -> str:
    return _current()["core"]


def universal_rubric() -> str:
    return _current()["rubric"]


def type_guide(types: list[str]) -> str:
    parsed = _current()
    chunks = []
    for diagram_type in types:
        requested = diagram_type.lower().replace(" ", "_")
        key = TYPE_ALIASES.get(requested, requested)
        if key not in parsed:
            raise ValueError(f"Unsupported diagram type: {diagram_type}")
        chunks.append(f"[{key}]\n{parsed[key]}")
    return "\n\n".join(chunks)


def build_generation_context(types: list[str]) -> str:
    return f"{core_rules()}\n\nDIAGRAM GUIDES:\n{type_guide(types)}"


def build_review_context(types: list[str]) -> str:
    return f"{universal_rubric()}\n\n{type_guide(types)}"
