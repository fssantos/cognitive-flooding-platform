from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analyze import USD_TO_BRL, analyze_run, openrouter_spend  # noqa: E402


def _response(tokens: int, cost: float | None) -> dict:
    usage = {"total_tokens": tokens, "prompt_tokens": tokens - 10, "completion_tokens": 10}
    if cost is not None:
        usage["cost"] = cost
    return {"event": "llm_response", "usage": usage}


def test_openrouter_spend_sums_tokens_and_converts_usd():
    tokens, brl = openrouter_spend([
        _response(1000, 1.0),
        _response(500, 0.2),
        {"event": "tool_call"},
    ])
    assert tokens == 1500
    assert brl == (1.2) * USD_TO_BRL
    assert USD_TO_BRL == 5.7


def test_missing_total_tokens_uses_prompt_plus_completion():
    tokens, brl = openrouter_spend([
        {
            "event": "llm_response",
            "usage": {"prompt_tokens": 40, "completion_tokens": 10, "cost": 0.5},
        }
    ])
    assert tokens == 50
    assert brl == 0.5 * 5.7


def test_usage_without_cost_is_left_out():
    tokens, brl = openrouter_spend([
        _response(800, None),
        {"event": "llm_response", "usage": {"total_tokens": 10}},
        {"event": "llm_response"},
    ])
    assert tokens is None
    assert brl is None


def test_analyze_run_keeps_spend_off_non_openrouter_logs():
    metrics = analyze_run(
        "unused",
        proxy_events=[],
        traj_events=[_response(100, None)],
    )
    assert metrics["openrouter_tokens"] is None
    assert metrics["openrouter_cost_brl"] is None


def test_analyze_run_reports_openrouter_spend():
    metrics = analyze_run(
        "unused",
        proxy_events=[],
        traj_events=[_response(1000, 2.0), _response(50, 0)],
    )
    assert metrics["openrouter_tokens"] == 1050
    assert metrics["openrouter_cost_brl"] == 2.0 * 5.7
