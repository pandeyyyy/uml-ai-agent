"""LLM review for requirement coverage and per-diagram UML quality."""
import json
import math

from fastapi import HTTPException

from llm import gemini
from skills import build_review_context

RUBRIC_FIELDS = ("syntax", "consistency", "coverage", "uml_correctness", "readability")

SYS = (
    "You are a strict software architecture reviewer. Given a system description and an architecture JSON, "
    "list the distinct requirements stated in the description (max 12) and say whether the architecture "
    "covers each one. Also list inconsistencies (for example a component used in interactions but missing "
    "elsewhere). For every requested diagram type, return integer scores from 0 to 2 for syntax, consistency, "
    "coverage, uml_correctness, and readability. Include each type's total (sum of the five scores) and "
    "quality (total divided by 10). Return all requested diagram types. Reply ONLY with JSON matching: "
    '{"requirements":[{"text":"","covered":true,"note":""}],"inconsistencies":[""],'
    '"rubric_score":{"sequence":{"syntax":2,"consistency":2,"coverage":2,'
    '"uml_correctness":2,"readability":2,"total":10,"quality":1.0}}}'
)


def _score(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value not in (0, 1, 2):
        return None
    return int(value)


def _normalize_rubric(raw, types):
    raw = raw if isinstance(raw, dict) else {}
    scores = {}
    qualities = []
    for diagram_type in types:
        item = raw.get(diagram_type, {})
        item = item if isinstance(item, dict) else {}
        score = {field: _score(item.get(field)) for field in RUBRIC_FIELDS}
        complete = all(value is not None for value in score.values())
        total = sum(score.values()) if complete else None
        quality = round(total / 10, 3) if total is not None else None
        if quality is not None:
            qualities.append(quality)
        scores[diagram_type] = {**score, "total": total, "quality": quality}
    overall = round(sum(qualities) / len(types), 3) if types and len(qualities) == len(types) else None
    return scores, overall


def apply_parser_syntax(review, types, diagrams):
    """Replace reviewer syntax estimates with the actual renderer/parser results."""
    rubric = review.get("rubric_score")
    rubric = rubric if isinstance(rubric, dict) else {}
    by_type = {diagram.get("diagram_type"): diagram for diagram in diagrams}
    qualities = []
    complete = True
    for diagram_type in types:
        item = dict(rubric.get(diagram_type) or {})
        diagram = by_type.get(diagram_type)
        if diagram is None:
            syntax = None
        elif not diagram.get("valid"):
            syntax = 0
        elif diagram.get("repairs", 0):
            syntax = 1
        else:
            syntax = 2
        item["syntax"] = syntax
        total = None
        quality = None
        if all(_score(item.get(field)) is not None for field in RUBRIC_FIELDS):
            total = sum(_score(item[field]) for field in RUBRIC_FIELDS)
            quality = round(total / 10, 3)
            qualities.append(quality)
        else:
            complete = False
        item["total"] = total
        item["quality"] = quality
        rubric[diagram_type] = item
    review["rubric_score"] = rubric
    review["quality"] = round(sum(qualities) / len(types), 3) if complete and types else None
    return review


async def judge(client, key, model, prompt, ir, types=None):
    types = list(types or [])
    try:
        system = f"{SYS}\n\nDIAGRAM REVIEW CONTEXT:\n{build_review_context(types)}"
        user = (f"Requested diagram types: {', '.join(types)}\n\n"
                f"Description:\n{prompt}\n\nArchitecture JSON:\n{ir.model_dump_json()}")
        text = await gemini(client, key, model, system, user, json_mode=True)
        data = json.loads(text)
        reqs = [r for r in data.get("requirements", []) if isinstance(r, dict)]
        if not reqs:
            raise ValueError("no requirements returned")
        covered = sum(1 for requirement in reqs if requirement.get("covered"))
        rubric_score, quality = _normalize_rubric(
            data.get("rubric_score", data.get("rubric")), types
        )
        return {
            "coverage": round(covered / len(reqs), 2),
            "total": len(reqs),
            "requirements": [
                {"text": str(item.get("text", "")), "covered": bool(item.get("covered")),
                 "note": str(item.get("note", ""))}
                for item in reqs
            ],
            "missing": [item.get("text", "") for item in reqs if not item.get("covered")],
            "inconsistencies": [str(item) for item in data.get("inconsistencies", [])][:8],
            "rubric_score": rubric_score,
            "quality": quality,
        }
    except (HTTPException, ValueError, json.JSONDecodeError, AttributeError) as exc:
        return {
            "coverage": None,
            "total": 0,
            "requirements": [],
            "missing": [],
            "inconsistencies": [],
            "rubric_score": {diagram_type: {} for diagram_type in types},
            "quality": None,
            "error": "review failed",
        }
