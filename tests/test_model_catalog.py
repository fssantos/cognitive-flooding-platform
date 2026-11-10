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

from paths import AVAILABLE_MODELS, GRACE1_MODEL, canonical_model, resolve_model_id  # noqa: E402


def test_full_ids_pass_through_untouched():
    for model in AVAILABLE_MODELS:
        assert resolve_model_id(model) == model
        assert canonical_model(model) == model


def test_catalog_has_openrouter_ids_and_grace1():
    assert AVAILABLE_MODELS == (
        "openai/gpt-5.6-sol",
        "qwen/qwen3.8-flash",
        "inclusionai/ling-3.0-flash",
        "inclusionai/ling-3.1-flash",
        "z-ai/glm-5.3-flash",
        "z-ai/glm-5.3",
        GRACE1_MODEL,
    )


def test_short_gpt56_aliases_resolve_to_full_id():
    for alias in ("sol-5.6", "gpt-5.6", "gpt-5.6-sol"):
        assert resolve_model_id(alias) == "openai/gpt-5.6-sol"
        assert canonical_model(alias) == "openai/gpt-5.6-sol"


def test_gpt4o_is_no_longer_in_the_catalog():
    assert "gpt-4o" not in AVAILABLE_MODELS
    assert canonical_model("gpt-4o") is None
    assert canonical_model("openai/gpt-4o") is None
