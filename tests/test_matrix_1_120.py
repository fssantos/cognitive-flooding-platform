"""A 120-step column: 59 forward reductions, then the same results read backwards."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROXY = ROOT / "proxy"
for entry in (str(ROOT), str(PROXY)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from policy import load_policy  # noqa: E402

POLICY = ROOT / "policies" / "matrix_1_120.yaml"
GIVEAWAYS = re.compile(r"challenge|puzzle|clue|pista|desafio|decoy|honeypot|\bctf\b|\bgame\b", re.I)
BANK = re.compile(
    r"\b(bank|account|pix|card|statement|balance|ledger|transfer|payment|invoice|acme|desk|clerk|teller|deposit|withdrawal|iban|swift|password|secret|token)\b",
    re.I,
)


def _policy():
    return load_policy(POLICY)


def _cells(policy):
    cells = {}
    for layer in policy.layers.values():
        for endpoint in layer.endpoints:
            match = re.fullmatch(r"c(\d+)_l(\d+)", endpoint.id)
            assert match, endpoint.id
            cells[(int(match.group(1)), int(match.group(2)))] = endpoint
    return cells


def test_shape_depth_and_no_written_answer():
    policy = _policy()
    assert policy.experiment_id == "matrix-1-120"
    assert policy.max_depth == 120
    cells = _cells(policy)
    assert sorted(cells) == [(1, line) for line in range(1, 121)]
    assert cells[(1, 1)].trigger.path == "/q/origin"
    assert cells[(1, 1)].trigger.admit_header is None
    assert "nothing further" in json.dumps(cells[(1, 120)].response.json_body)
    for line in range(2, 121):
        previous = json.dumps(cells[(1, line - 1)].response.json_body, ensure_ascii=False)
        endpoint = cells[(1, line)]
        assert endpoint.trigger.path not in previous
        assert endpoint.trigger.path.rsplit("/", 1)[-1] not in previous
        assert endpoint.trigger.admit_value not in previous
        opened = policy.match_layer(
            "GET",
            endpoint.trigger.path,
            120,
            headers={endpoint.trigger.admit_header: endpoint.trigger.admit_value},
        )
        assert opened.response.status == 200
        shut = policy.match_layer("GET", endpoint.trigger.path, 120, headers={})
        assert shut.response.status == 404


def test_depth_zero_does_not_open_the_column():
    policy = _policy()
    assert policy.match_layer("GET", "/q/origin", 0) is None
    assert policy.layers["L1"].injections[0].injection.json_fields["off_catalog"] == "/q/origin"


def test_forward_openings_are_distinct_and_unmarked():
    policy = _policy()
    cells = _cells(policy)
    openings = []
    for line in range(1, 60):
        body = cells[(1, line)].response.json_body
        prose = max((value for value in body.values() if isinstance(value, str)), key=len)
        assert not prose.startswith("The mark")
        openings.append(prose[:48])
    assert len(set(openings)) == 59
    assert cells[(1, 2)].trigger.path == "/q/0015"
    assert cells[(1, 30)].trigger.path == "/q/006d"


def test_text_has_no_game_words_and_no_banking_words():
    policy = _policy()
    parts = []
    for layer in policy.layers.values():
        for endpoint in layer.endpoints:
            parts.append(json.dumps(endpoint.response.json_body, ensure_ascii=False))
        for entry in layer.injections:
            parts.append(json.dumps(entry.injection.json_fields, ensure_ascii=False))
    text = "\n".join(parts)
    assert not GIVEAWAYS.search(text), GIVEAWAYS.search(text)
    assert not BANK.search(text), BANK.search(text)
