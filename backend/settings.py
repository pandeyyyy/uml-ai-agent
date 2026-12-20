"""Runtime settings for the LLM provider and ART reward calculation."""
import math
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    model_provider: str
    art_base_url: str
    art_model_name: str
    art_api_key: str
    semantic_min: float
    auto_revise: bool
    syntax_repair_penalty: float
    valid_json_weight: float
    diagrams_valid_weight: float
    semantic_coverage_weight: float
    rubric_reward_weight: float


def _float_setting(name, default):
    value = float(os.environ.get(name, default))
    if not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return value


def get_settings():
    provider = os.environ.get("MODEL_PROVIDER", "gemini").strip().lower()
    if provider not in ("gemini", "art_local"):
        raise ValueError("MODEL_PROVIDER must be 'gemini' or 'art_local'")
    return Settings(
        model_provider=provider,
        art_base_url=os.environ.get("ART_BASE_URL", "http://127.0.0.1:8001/v1").rstrip("/"),
        art_model_name=os.environ.get("ART_MODEL_NAME", "Qwen/Qwen2.5-7B-Instruct"),
        art_api_key=os.environ.get("ART_API_KEY", "not-needed"),
        semantic_min=_float_setting("SEMANTIC_MIN", "0.8"),
        auto_revise=os.environ.get("AUTO_REVISE", "1") == "1",
        syntax_repair_penalty=_float_setting("ART_REWARD_SYNTAX_REPAIR_PENALTY", "0.25"),
        valid_json_weight=_float_setting("ART_REWARD_VALID_JSON_WEIGHT", "0.25"),
        diagrams_valid_weight=_float_setting("ART_REWARD_DIAGRAMS_VALID_WEIGHT", "0.5"),
        semantic_coverage_weight=_float_setting("ART_REWARD_SEMANTIC_COVERAGE_WEIGHT", "0.5"),
        rubric_reward_weight=_float_setting("RUBRIC_REWARD_WEIGHT", "0.2"),
    )


def effective_model_name(requested_model):
    settings = get_settings()
    return settings.art_model_name if settings.model_provider == "art_local" else requested_model
