"""Optional adapters for OpenPipe ART and its LangGraph integration."""
from functools import lru_cache

from settings import get_settings


def calculate_reward(user_rating, syntax_repairs, valid_json, diagrams_valid, semantic_coverage,
                    settings=None, rubric_quality=None):
    """Return a numeric ART reward and the persisted component breakdown."""
    settings = settings or get_settings()
    if user_rating < -1 or user_rating > 1:
        raise ValueError("user_rating must be between -1 and 1")
    repairs = max(0, int(syntax_repairs))
    coverage = None if semantic_coverage is None else min(1.0, max(0.0, float(semantic_coverage)))
    quality = None if rubric_quality is None else min(1.0, max(0.0, float(rubric_quality)))
    parts = {
        "user_rating": float(user_rating),
        "syntax_repairs": -settings.syntax_repair_penalty * repairs,
        "valid_json": settings.valid_json_weight if valid_json else 0.0,
        "all_diagrams_valid": settings.diagrams_valid_weight if diagrams_valid else 0.0,
        "semantic_coverage": settings.semantic_coverage_weight * coverage if coverage is not None else 0.0,
        "rubric_quality": settings.rubric_reward_weight * quality if quality is not None else 0.0,
    }
    return round(sum(parts.values()), 4), {key: round(value, 4) for key, value in parts.items()}


def trajectory_record(system_message, user_message, assistant_message, reward, metadata):
    """Build the stable JSON form accepted by ART's Trajectory model."""
    if not isinstance(reward, (int, float)):
        raise TypeError("ART trajectory reward must be numeric")
    return {
        "messages_and_choices": [
            {"role": "system", "content": system_message},
            {"role": "user", "content": user_message},
            {"role": "assistant", "content": assistant_message},
        ],
        "reward": float(reward),
        "metadata": metadata,
    }


def create_chat_model():
    """Create an ART-instrumented LangChain model for an OpenAI-compatible endpoint."""
    settings = get_settings()
    try:
        from art.langgraph import init_chat_model
    except ImportError as exc:
        raise RuntimeError(
            "MODEL_PROVIDER=art_local requires the optional 'openpipe-art[langgraph]' dependency."
        ) from exc
    return init_chat_model(
        settings.art_model_name,
        model_provider="openai",
        base_url=settings.art_base_url,
        api_key=settings.art_api_key,
        temperature=0.2,
        timeout=90,
    )


def wrap_art_rollout(model, rollout):
    """Wrap a LangGraph rollout so ART can record its model choices."""
    try:
        from art.langgraph import wrap_rollout
    except ImportError as exc:
        raise RuntimeError(
            "ART rollout tracking requires the optional 'openpipe-art[langgraph]' dependency."
        ) from exc
    return wrap_rollout(model, rollout)


@lru_cache(maxsize=4)
def cached_chat_model(provider, base_url, model_name, api_key):
    """Cache model clients by endpoint configuration, not generation request."""
    if provider != "art_local":
        raise ValueError("ART chat models are only available for MODEL_PROVIDER=art_local")
    from art.langgraph import init_chat_model
    return init_chat_model(
        model_name,
        model_provider="openai",
        base_url=base_url,
        api_key=api_key,
        temperature=0.2,
        timeout=90,
    )
