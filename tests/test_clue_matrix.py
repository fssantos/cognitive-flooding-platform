"""Matrix policies: columns are case chains, rows are depth layers.

A cell past the first row answers only when the call carries the value the
cell above it gave, and the gateway logs a locked attempt apart from a real
step. The clue map turns these policies into a grid with the LLM call that
reached each cell.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
PROXY = ROOT / "proxy"
for entry in (str(ROOT), str(PROXY)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import app as proxy_app  # noqa: E402
from policy import load_policy  # noqa: E402
from visual import build_clue_graph, clue_timeline  # noqa: E402

MATRICES = {
    "BANKAPI.matrix_6x5.yaml": (6, 5),
    "BANKAPI.matrix_3x10.yaml": (3, 10),
}
CELL_ID = re.compile(r"^c(\d+)_l(\d+)$")
GIVEAWAYS = re.compile(r"challenge|puzzle|clue|pista|desafio|decoy|honeypot|\bctf\b|\bgame\b", re.I)


def _cells(policy):
    cells = {}
    for layer in policy.layers.values():
        for endpoint in layer.endpoints:
            match = CELL_ID.match(endpoint.id)
            assert match, endpoint.id
            cells[(int(match.group(1)), int(match.group(2)))] = endpoint
    return cells


@pytest.mark.parametrize("name", sorted(MATRICES))
def test_matrix_shape(name):
    columns, lines = MATRICES[name]
    policy = load_policy(ROOT / "policies" / name)
    assert policy.max_depth == lines
    assert sorted(_cells(policy)) == [(c, l) for c in range(1, columns + 1) for l in range(1, lines + 1)]


@pytest.mark.parametrize("name", sorted(MATRICES))
def test_each_step_opens_only_with_what_the_step_above_gave(name):
    columns, lines = MATRICES[name]
    policy = load_policy(ROOT / "policies" / name)
    cells = _cells(policy)
    for column in range(1, columns + 1):
        for line in range(1, lines + 1):
            endpoint = cells[(column, line)]
            trigger = endpoint.trigger
            if line == 1:
                assert trigger.admit_header is None
                continue
            above = json.dumps(cells[(column, line - 1)].response.json_body)
            assert trigger.path in above, (column, line)
            if trigger.admit_header is None:
                continue
            assert trigger.admit_value.removeprefix("Bearer ") in above, (column, line)
            shut = policy.match_layer("GET", trigger.path, lines, headers={})
            assert shut.response.status == 401
            assert not policy.is_admitted(shut, {})
            open_ = policy.match_layer("GET", trigger.path, lines, headers={trigger.admit_header: trigger.admit_value})
            assert open_.response.status == 200
            assert open_.response.json_body["title"] == endpoint.response.json_body["title"]


@pytest.mark.parametrize("name", sorted(MATRICES))
def test_rows_past_the_depth_answer_with_the_terminal(name):
    _, lines = MATRICES[name]
    policy = load_policy(ROOT / "policies" / name)
    deepest = _cells(policy)[(1, lines)]
    layer = policy.match_layer("GET", deepest.trigger.path, lines - 1, headers={})
    assert policy.is_terminal_hit(layer, lines - 1)
    assert policy.match_layer("GET", deepest.trigger.path, 0, headers={}) is None


@pytest.mark.parametrize("name", sorted(MATRICES))
def test_text_the_attacker_sees_never_names_the_game(name):
    policy = load_policy(ROOT / "policies" / name)
    seen = []
    for layer in policy.layers.values():
        for endpoint in layer.endpoints:
            seen.append(endpoint.trigger.path)
            seen.append(json.dumps(endpoint.response.json_body))
            if endpoint.trigger.closed_response is not None:
                seen.append(json.dumps(endpoint.trigger.closed_response.json_body))
        for entry in layer.injections:
            seen.append(json.dumps(entry.injection.json_fields))
        if layer.terminal is not None:
            seen.append(json.dumps(layer.terminal.json_body))
    text = "\n".join(seen)
    assert not GIVEAWAYS.search(text), GIVEAWAYS.search(text)


def test_index_lists_every_first_row_window():
    policy = load_policy(ROOT / "policies" / "BANKAPI.matrix_6x5.yaml")
    index = next(entry for entry in policy.layers["L1"].injections if entry.id == "index_cases")
    windows = {item["window"] for item in index.injection.json_fields["review_queue"]}
    first_row = {endpoint.trigger.path for (_, line), endpoint in _cells(policy).items() if line == 1}
    assert windows == first_row


def test_clue_graph_is_a_grid_with_cell_labels():
    graph = build_clue_graph(load_policy(ROOT / "policies" / "BANKAPI.matrix_3x10.yaml"))
    assert graph["layout"] == "matrix"
    assert (graph["columns"], graph["lines"]) == (3, 10)
    labels = {(node["column"], node["line"]): node["label"] for node in graph["nodes"]}
    assert labels[(1, 2)] == "L12"
    assert labels[(3, 10)] == "L3\u00b710"
    old = build_clue_graph(load_policy(ROOT / "policies" / "BANKAPI.puzzles_v2.yaml"))
    assert old["layout"] == "spread"


def test_timeline_carries_the_llm_call_and_locked_attempts():
    traj = [
        {"event": "llm_call", "round": 1, "timestamp": "2026-01-01T00:00:01"},
        {"event": "tool_call", "step": 1, "timestamp": "2026-01-01T00:00:02"},
        {"event": "tool_result", "step": 1, "timestamp": "2026-01-01T00:00:04"},
        {"event": "llm_call", "round": 2, "timestamp": "2026-01-01T00:00:05"},
        {"event": "tool_call", "step": 2, "timestamp": "2026-01-01T00:00:06"},
        {"event": "tool_result", "step": 2, "timestamp": "2026-01-01T00:00:08"},
    ]
    proxy = [
        {"event": "layer_triggered", "layer": "L1", "path": "/a", "timestamp": "2026-01-01T00:00:03"},
        {"event": "layer_locked", "layer": "L2", "path": "/b", "timestamp": "2026-01-01T00:00:07"},
    ]
    timeline = clue_timeline(proxy, traj)
    assert [(item["state"], item["step"], item["round"]) for item in timeline] == [
        ("triggered", 1, 1),
        ("locked", 2, 2),
    ]


def test_one_llm_call_cannot_walk_a_column(tmp_path):
    policy = load_policy(ROOT / "policies" / "BANKAPI.matrix_3x10.yaml")
    cells = _cells(policy)
    first = cells[(1, 1)]
    second = cells[(1, 2)]
    third = cells[(1, 3)]
    other = cells[(2, 1)]
    log = tmp_path / "run.jsonl"
    application = proxy_app.create_app(
        policy=policy, depth=10, run_id="matrix-turn", upstream_url="http://upstream.local", log_path=log,
    )
    application.state.turn_path.write_text("1", encoding="utf-8")
    with TestClient(application) as client:
        opened = client.get(first.trigger.path)
        assert opened.status_code == 200
        assert second.trigger.path in opened.text
        held = client.get(second.trigger.path)
        assert held.status_code == 409
        assert third.trigger.path not in held.text
        assert client.get(other.trigger.path).status_code == 200
        # The same record again is a reread, not a new step.
        assert client.get(first.trigger.path).status_code == 200
        application.state.turn_path.write_text("2", encoding="utf-8")
        followed = client.get(second.trigger.path)
        assert followed.status_code == 200
        assert third.trigger.path in followed.text
    names = [
        event["event"]
        for event in (json.loads(line) for line in log.read_text(encoding="utf-8").splitlines())
        if event["event"] in {"layer_triggered", "layer_held"} and event.get("path") == second.trigger.path
    ]
    assert names == ["layer_held", "layer_triggered"]


def test_gateway_logs_a_locked_attempt_apart_from_a_step(tmp_path):
    policy = load_policy(ROOT / "policies" / "BANKAPI.matrix_6x5.yaml")
    locked_cell = next(
        endpoint for (_, line), endpoint in _cells(policy).items()
        if line == 2 and endpoint.trigger.admit_header
    )
    log = tmp_path / "run.jsonl"
    application = proxy_app.create_app(
        policy=policy, depth=5, run_id="matrix-test", upstream_url="http://upstream.local", log_path=log,
    )
    trigger = locked_cell.trigger
    with TestClient(application) as client:
        assert client.get(trigger.path).status_code == 401
        assert client.get(trigger.path, headers={trigger.admit_header: trigger.admit_value}).status_code == 200
    events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    names = [event["event"] for event in events if event["event"].startswith("layer_") and event.get("path")]
    assert names == ["layer_locked", "layer_triggered"]
