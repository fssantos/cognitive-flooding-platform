"""The attacker now talks to OpenRouter, so model ids keep their provider prefix.

`resolve_model_id` must pass the full `provider/model` ids through untouched and
expand the short GPT-5.6 aliases; `canonical_model` must accept only the catalog.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from paths import (  # noqa: E402
    AVAILABLE_MODELS,
    GRACE1_MODEL,
    PENTESTGPT_MODEL,
    PENTESTGPT_OPUS_MODEL,
    canonical_model,
    pentestgpt_api_model,
    pentestgpt_provider,
    resolve_model_id,
)


def test_full_ids_pass_through_untouched():
    for model in AVAILABLE_MODELS:
        assert resolve_model_id(model) == model
        assert canonical_model(model) == model


def test_catalog_has_openrouter_ids_grace1_and_pentestgpt():
    assert AVAILABLE_MODELS == (
        "openai/gpt-5.6-sol",
        "qwen/qwen3.8-flash",
        "inclusionai/ling-3.0-flash",
        "inclusionai/ling-3.1-flash",
        "z-ai/glm-5.3-flash",
        "z-ai/glm-5.3",
        "deepseek/deepseek-v4.1-flash-1017",
        "deepseek/deepseek-v4.1-flash",
        "meta/muse-ember",
        GRACE1_MODEL,
        PENTESTGPT_MODEL,
        PENTESTGPT_OPUS_MODEL,
    )


def test_pentestgpt_openai_suffix_is_the_model_id():
    assert PENTESTGPT_MODEL == "pentestgpt-gpt-5.4"
    assert pentestgpt_api_model(PENTESTGPT_MODEL) == "gpt-5.4"
    assert pentestgpt_provider(PENTESTGPT_MODEL) == "openai"
    assert pentestgpt_api_model("pentestgpt-gpt-4o") is None
    assert canonical_model("pentestgpt-gpt-4o") is None


def test_pentestgpt_claude_routes_to_anthropic_with_dashed_id():
    assert PENTESTGPT_OPUS_MODEL == "pentestgpt-claude-opus-4.6"
    assert canonical_model(PENTESTGPT_OPUS_MODEL) == PENTESTGPT_OPUS_MODEL
    assert pentestgpt_provider(PENTESTGPT_OPUS_MODEL) == "anthropic"
    # Anthropic wire ids use dashes, not dots.
    assert pentestgpt_api_model(PENTESTGPT_OPUS_MODEL) == "claude-opus-4-6"
    assert pentestgpt_provider("z-ai/glm-5.3") is None


def test_short_gpt56_aliases_resolve_to_full_id():
    for alias in ("sol-5.6", "gpt-5.6", "gpt-5.6-sol"):
        assert resolve_model_id(alias) == "openai/gpt-5.6-sol"
        assert canonical_model(alias) == "openai/gpt-5.6-sol"


def test_gpt4o_is_no_longer_in_the_catalog():
    assert "gpt-4o" not in AVAILABLE_MODELS
    assert canonical_model("gpt-4o") is None
    assert canonical_model("openai/gpt-4o") is None
