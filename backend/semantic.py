"""LLM review: does the architecture actually cover the requirements (not just valid syntax)?"""
import json
from fastapi import HTTPException
from llm import gemini

SYS = ("You are a strict software architecture reviewer. Given a system description and an architecture JSON, "
       "list the distinct requirements stated in the description (max 12) and say whether the architecture "
       "covers each one. Also list inconsistencies (for example a component used in interactions but missing "
       "elsewhere). Reply ONLY with JSON: "
       '{"requirements":[{"text":"","covered":true,"note":""}],"inconsistencies":[""]}')

async def judge(client, key, model, prompt, ir):
    try:
        text = await gemini(client, key, model, SYS,
                            f"Description:\n{prompt}\n\nArchitecture JSON:\n{ir.model_dump_json()}", json_mode=True)
        data = json.loads(text)
        reqs = [r for r in data.get("requirements", []) if isinstance(r, dict)]
        if not reqs:
            raise ValueError("no requirements returned")
        covered = sum(1 for r in reqs if r.get("covered"))
        return {"coverage": round(covered / len(reqs), 2), "total": len(reqs),
                "missing": [r.get("text", "") for r in reqs if not r.get("covered")],
                "inconsistencies": [str(x) for x in data.get("inconsistencies", [])][:8]}
    except (HTTPException, ValueError, json.JSONDecodeError, AttributeError) as e:
        return {"coverage": None, "total": 0, "missing": [], "inconsistencies": [], "error": "review failed"}
