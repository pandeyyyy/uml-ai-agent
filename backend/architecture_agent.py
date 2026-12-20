"""LangGraph workflow for validated, reviewed architecture generation."""
from typing import Any, TypedDict

from fastapi import HTTPException
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from ir import generate_ir_text, ir_user_message, validate_ir_text
from semantic import judge
from settings import get_settings


class ArchitectureState(TypedDict, total=False):
    client: Any
    key: str
    model: str
    prompt: str
    types: list[str]
    prev: Any
    extra: str
    phase: str
    raw: str
    gen_user: str
    ir: Any
    warnings: list[str]
    schema_error: str
    attempt_retries: int
    total_retries: int
    revision_count: int
    revision_extra: str
    review: dict
    semantic_min: float
    auto_revise: bool


def build_architecture_graph(generator=generate_ir_text, reviewer=judge):
    async def generate_architecture(state: ArchitectureState):
        revision = state.get("phase") == "review" and state.get("revision_count", 0) == 1
        prev = (state["prompt"], state["ir"]) if revision else state.get("prev")
        extra = state.get("revision_extra", "") if revision else state.get("extra", "")
        retry_note = ""
        if state.get("schema_error"):
            retry_note = (
                f"\n\nYour previous reply was invalid ({state['schema_error'][:300]}). "
                "Return corrected JSON only."
            )
        raw = await generator(
            state["client"], state.get("key", ""), state["model"], state["prompt"], state["types"],
            prev, extra, retry_note,
        )
        return {
            "raw": raw,
            "gen_user": ir_user_message(state["prompt"], prev, extra),
            "schema_error": "",
        }

    async def validate_schema(state: ArchitectureState):
        try:
            ir, warnings = validate_ir_text(state["raw"], state["types"],
                                            (state["prompt"], state["ir"]) if (
                                                state.get("phase") == "review"
                                                and state.get("revision_count", 0) == 1
                                            ) else state.get("prev"))
        except (ValueError, ValidationError) as exc:
            retries = state.get("attempt_retries", 0) + 1
            if retries > 2:
                raise HTTPException(
                    502, f"Model did not return a valid architecture JSON: {str(exc)[:200]}"
                ) from exc
            return {
                "schema_error": str(exc),
                "attempt_retries": retries,
                "total_retries": state.get("total_retries", 0) + 1,
            }
        return {"ir": ir, "warnings": warnings, "schema_error": ""}

    async def semantic_review(state: ArchitectureState):
        review = await reviewer(state["client"], state.get("key", ""), state["model"],
                                state["prompt"], state["ir"], state["types"])
        return {"review": review}

    async def revise_once_if_coverage_below_semantic_min(state: ArchitectureState):
        missing = state.get("review", {}).get("missing", [])
        extra = "A reviewer found these requirements missing or weak. Add them:\n- " + "\n- ".join(missing)
        return {
            "revision_count": 1,
            "revision_extra": extra,
            "attempt_retries": 0,
            "schema_error": "",
        }

    def route_start(state: ArchitectureState):
        return "semantic_review" if state.get("phase") == "review" else "generate_architecture"

    def route_after_validation(state: ArchitectureState):
        if state.get("schema_error"):
            return "generate_architecture"
        if state.get("phase") == "initial":
            return END
        if state.get("revision_count", 0) == 1:
            return "semantic_review"
        return END

    def route_after_review(state: ArchitectureState):
        if state.get("revision_count", 0):
            return END
        settings = get_settings()
        coverage = state.get("review", {}).get("coverage")
        if (state.get("auto_revise", settings.auto_revise)
                and coverage is not None
                and coverage < state.get("semantic_min", settings.semantic_min)
                and state.get("review", {}).get("missing")):
            return "revise_once_if_coverage_below_SEMANTIC_MIN"
        return END

    graph = StateGraph(ArchitectureState)
    graph.add_node("generate_architecture", generate_architecture)
    graph.add_node("validate_schema", validate_schema)
    graph.add_node("semantic_review", semantic_review)
    graph.add_node("revise_once_if_coverage_below_SEMANTIC_MIN",
                   revise_once_if_coverage_below_semantic_min)
    graph.add_conditional_edges(START, route_start, {
        "generate_architecture": "generate_architecture",
        "semantic_review": "semantic_review",
    })
    graph.add_conditional_edges("generate_architecture", lambda _: "validate_schema",
                                {"validate_schema": "validate_schema"})
    graph.add_conditional_edges("validate_schema", route_after_validation, {
        "generate_architecture": "generate_architecture",
        "semantic_review": "semantic_review",
        END: END,
    })
    graph.add_conditional_edges("semantic_review", route_after_review, {
        "revise_once_if_coverage_below_SEMANTIC_MIN": "revise_once_if_coverage_below_SEMANTIC_MIN",
        END: END,
    })
    graph.add_edge("revise_once_if_coverage_below_SEMANTIC_MIN", "generate_architecture")
    return graph.compile()


architecture_graph = build_architecture_graph()


def _initial_state(client, key, model, prompt, types, prev, extra):
    return {
        "client": client,
        "key": key,
        "model": model,
        "prompt": prompt,
        "types": types,
        "prev": prev,
        "extra": extra,
        "phase": "initial",
        "attempt_retries": 0,
        "total_retries": 0,
        "revision_count": 0,
    }


async def generate_initial(client, key, model, prompt, types, prev=None, extra=""):
    return await architecture_graph.ainvoke(
        _initial_state(client, key, model, prompt, types, prev, extra)
    )


async def review_updates(state):
    review_state = {
        **state,
        "phase": "review",
        "attempt_retries": 0,
        "revision_count": 0,
        "semantic_min": get_settings().semantic_min,
        "auto_revise": get_settings().auto_revise,
    }
    async for update in architecture_graph.astream(review_state, stream_mode="updates"):
        yield update
