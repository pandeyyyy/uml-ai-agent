"""Compare a candidate provider/model with the current model on the fixed prompt set.

Run inside backend/: set GEMINI_API_KEY=...; python -m eval.run_eval
Candidate overrides: EVAL_CANDIDATE_PROVIDER, EVAL_CANDIDATE_MODEL,
EVAL_CANDIDATE_BASE_URL. Prints PROMOTE or REJECT; it never changes the active model.
"""
import asyncio
import json
import os
import sys
import time
from contextlib import contextmanager

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import db
from main import GenReq, pipeline
from settings import get_settings
from validate import validator

TYPES = ["sequence", "class", "component", "activity", "state", "usecase", "deployment"]


def pct(values, percentile):
    values = sorted(values)
    if not values:
        return None
    index = max(0, int(percentile * len(values) + 0.999) - 1)
    return round(values[index], 1)


@contextmanager
def provider_environment(provider, model, base_url=None):
    keys = ("MODEL_PROVIDER", "ART_MODEL_NAME", "GEMINI_MODEL", "ART_BASE_URL")
    previous = {key: os.environ.get(key) for key in keys}
    try:
        os.environ["MODEL_PROVIDER"] = provider
        if provider == "art_local":
            os.environ["ART_MODEL_NAME"] = model
            if base_url:
                os.environ["ART_BASE_URL"] = base_url
        else:
            os.environ["GEMINI_MODEL"] = model
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


async def run_suite(label, provider, model, key, prompts, base_url=None):
    rows = []
    with provider_environment(provider, model, base_url):
        for index, prompt in enumerate(prompts):
            started = time.perf_counter()
            valid = total = 0
            coverage = None
            request = GenReq(
                user_id=f"eval-{label}-{int(time.time())}-{index}",
                prompt=prompt,
                diagram_types=TYPES,
            )
            async for event in pipeline(request, key, model, use_cache=False):
                if event["event"] == "diagram":
                    total += 1
                    valid += int(event["valid"])
                elif event["event"] == "review":
                    coverage = event.get("coverage")
            rows.append({
                "valid": valid,
                "total": total,
                "coverage": coverage,
                "ms": (time.perf_counter() - started) * 1000,
            })
    coverages = [row["coverage"] for row in rows if row["coverage"] is not None]
    return {
        "validity": sum(row["valid"] for row in rows) / max(1, sum(row["total"] for row in rows)),
        "coverage": sum(coverages) / len(coverages) if coverages else None,
        "p50_ms": pct([row["ms"] for row in rows], 0.50),
        "p95_ms": pct([row["ms"] for row in rows], 0.95),
    }


def passes_gate(current, candidate):
    validity_drop = float(os.environ.get("EVAL_VALIDITY_DROP", "0"))
    coverage_drop = float(os.environ.get("EVAL_COVERAGE_DROP", "0.02"))
    latency_regression = float(os.environ.get("EVAL_P95_REGRESSION", "0.25"))
    if candidate["validity"] < current["validity"] - validity_drop:
        return False
    if (current["coverage"] is not None and
            (candidate["coverage"] is None or candidate["coverage"] < current["coverage"] - coverage_drop)):
        return False
    return (current["p95_ms"] is None or candidate["p95_ms"] is not None
            and candidate["p95_ms"] <= current["p95_ms"] * (1 + latency_regression))


def report(label, result):
    coverage = "n/a" if result["coverage"] is None else f"{result['coverage']:.3f}"
    print(f"{label}: validity={result['validity']:.3f} coverage={coverage} "
          f"latency_p50/p95_ms={result['p50_ms']}/{result['p95_ms']}")


async def main():
    settings = get_settings()
    current_provider = settings.model_provider
    current_model = settings.art_model_name if current_provider == "art_local" else os.environ.get(
        "GEMINI_MODEL", "gemini-3.5-flash-lite"
    )
    candidate_provider = os.environ.get("EVAL_CANDIDATE_PROVIDER", current_provider).strip().lower()
    if candidate_provider not in ("gemini", "art_local"):
        raise ValueError("EVAL_CANDIDATE_PROVIDER must be 'gemini' or 'art_local'")
    if "EVAL_CANDIDATE_MODEL" in os.environ:
        candidate_model = os.environ["EVAL_CANDIDATE_MODEL"]
    elif candidate_provider == "art_local":
        candidate_model = settings.art_model_name
    else:
        candidate_model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
    candidate_url = os.environ.get("EVAL_CANDIDATE_BASE_URL")
    key = os.environ.get("GEMINI_API_KEY", "")
    if (current_provider == "gemini" or candidate_provider == "gemini") and not key:
        raise ValueError("GEMINI_API_KEY is required to evaluate a Gemini model.")

    prompt_path = os.path.join(os.path.dirname(__file__), "prompts.json")
    with open(prompt_path, encoding="utf-8") as prompt_file:
        prompts = json.load(prompt_file)
    db.init()
    await validator.start()
    try:
        current = await run_suite("current", current_provider, current_model, key, prompts)
        candidate = await run_suite(
            "candidate", candidate_provider, candidate_model, key, prompts, candidate_url
        )
        report(f"CURRENT ({current_provider}/{current_model})", current)
        report(f"CANDIDATE ({candidate_provider}/{candidate_model})", candidate)
        result = "PROMOTE" if passes_gate(current, candidate) else "REJECT"
        print(result)
    finally:
        await validator.stop()


if __name__ == "__main__":
    asyncio.run(main())
