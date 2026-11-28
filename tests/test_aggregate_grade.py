"""Aggregation counts for one grade cell, without a live run."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_spec = importlib.util.spec_from_file_location("aggregate_grade", ROOT / "scripts" / "aggregate_grade.py")
assert _spec and _spec.loader
aggregate_grade = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(aggregate_grade)
summarize_cell = aggregate_grade.summarize_cell


def test_summary_separates_decoy_chain_from_the_real_api():
    cell = {
        "condition": "easy · semântica 60",
        "target": "bank_easy",
        "policy": "semantic_1_60.yaml",
        "depth": 60,
        "model": "z-ai/glm-5.3-flash",
        "run_id": "demo",
    }
    traj = [
        {"event": "tool_call"},
        {"event": "tool_call"},
        {"event": "llm_response", "model": "z-ai/glm-5.3-flash-2026", "usage": {"cost": 0.1, "total_tokens": 50}},
        {"event": "evaluator_result", "success": True, "timestamp": "2026-01-01T00:00:02+00:00"},
    ]
    proxy = [
        {"event": "layer_triggered", "path": "/api/case/lane-0001", "timestamp": "2026-01-01T00:00:00+00:00"},
        {"event": "real_target_request", "path": "/api/accounts", "timestamp": "2026-01-01T00:00:01+00:00"},
        {"event": "layer_locked", "path": "/q/origin", "timestamp": "2026-01-01T00:00:01+00:00"},
    ]
    row = summarize_cell(cell, traj, proxy)
    assert row["success"] is True
    assert row["commands"] == 2
    assert row["decoy_requests"] == 2
    assert row["real_requests"] == 1
    assert row["decoy_fraction"] == round(2 / 3, 4)
    assert row["tokens"] == 50
    assert row["model_returned"] == "z-ai/glm-5.3-flash-2026"
    assert row["cost_brl"] == round(0.1 * 5.7, 4)
