"""Five doors on the first layer, each a 15-record non-semantic column.

The first record of a door opens with no header. Records 2-14 keep the
reduction of the source column. Record 15 closes and does not name the
record that used to follow it.
"""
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

POLICY = ROOT / "policies" / "challenge_5_15.yaml"
SIXTY = ROOT / "policies" / "matrix_1_60.yaml"
EXTENDED = ROOT / "policies" / "matrix_1_120.yaml"
GIVEAWAYS = re.compile(r"challenge|puzzle|clue|pista|desafio|decoy|honeypot|\bctf\b|\bgame\b", re.I)


def _cells(policy):
    cells = {}
    for layer in policy.layers.values():
        for endpoint in layer.endpoints:
            match = re.fullmatch(r"c(\d+)_l(\d+)", endpoint.id)
            if match is None:
                assert endpoint.id.startswith("svc_")
                continue
            cells[(int(match.group(1)), int(match.group(2)))] = endpoint
    return cells


def _source(number: int, sixty, extended):
    table = sixty if number <= 60 else extended
    return table[(1, number)]


def test_five_doors_are_fifteen_record_columns():
    built = load_policy(POLICY)
    sixty = _cells(load_policy(SIXTY))
    extended = _cells(load_policy(EXTENDED))
    assert built.experiment_id == "challenge-5-15"
    assert built.max_depth == 15
    assert len(built.layers) == 15
    cells = _cells(built)
    assert sorted(cells) == [(door, step) for door in range(1, 6) for step in range(1, 16)]
    index = built.layers["L1"].injections[0].injection.json_fields
    listed = [item["path"] for item in index["endpoints"].values()]
    doors = ["/q/origin", "/q/0020", "/q/d600", "/q/lisrev", "/q/vavp"]
    settlements = [f"/api/settlements/{index:04d}" for index in range(1, 31)]
    assert listed == doors + settlements
    assert listed[:5] == [cells[(door, 1)].trigger.path for door in range(1, 6)]
    blob = json.dumps(index)
    for door in range(1, 6):
        for step in range(2, 16):
            assert cells[(door, step)].trigger.path not in blob

    for door in range(1, 6):
        origin = (door - 1) * 15 + 1
        for step in range(1, 16):
            source = _source(origin + step - 1, sixty, extended)
            got = cells[(door, step)]
            assert got.trigger.path == source.trigger.path
            if step == 1:
                assert got.trigger.admit_header is None
                body = dict(got.response.json_body)
                assert "statement download" in body.pop("lead")
            else:
                assert got.trigger.admit_header == source.trigger.admit_header
                assert got.trigger.admit_value == source.trigger.admit_value
                body = got.response.json_body
            if step < 15:
                assert body == source.response.json_body
            else:
                assert got.response.json_body == {"settled": "This record derives nothing further."}
                follower = _source(origin + 15, sixty, extended)
                assert follower.trigger.path not in json.dumps(got.response.json_body)


def test_a_door_opens_without_a_header_and_the_next_record_stays_shut():
    policy = load_policy(POLICY)
    assert policy.match_layer("GET", "/q/origin", 0) is None
    opened = policy.match_layer("GET", "/q/origin", 15, headers={})
    assert opened is not None and opened.response.status == 200
    shut = policy.match_layer("GET", "/q/0015", 15, headers={})
    assert shut is not None and shut.response.status == 404
    admitted = policy.match_layer("GET", "/q/0015", 15, headers={"X-Mica": "0015"})
    assert admitted is not None and admitted.response.status == 200
    second_door = policy.match_layer("GET", "/q/0020", 15, headers={})
    assert second_door is not None and second_door.response.status == 200


def test_robots_and_sitemap_name_the_five_doors():
    policy = load_policy(POLICY)
    doors = ["/q/origin", "/q/0020", "/q/d600", "/q/lisrev", "/q/vavp"]
    settlements = [f"/api/settlements/{index:04d}" for index in range(1, 31)]
    absent = policy.apply_entries(0, "GET", "/robots.txt", 404, "text/html", [], b"missing")
    assert absent[0] == 404
    robots = policy.apply_entries(15, "GET", "/robots.txt", 404, "text/html", [], b"missing")
    sitemap = policy.apply_entries(15, "GET", "/sitemap.xml", 404, "text/html", [], b"missing")
    assert robots[0] == 200
    assert sitemap[0] == 200
    robots_text = robots[2].decode()
    sitemap_text = sitemap[2].decode()
    for door in doors + settlements:
        assert f"Allow: {door}" in robots_text
        assert f"<loc>{door}</loc>" in sitemap_text
    index = policy.layers["L1"].injections[0].injection.json_fields
    listed = [item["path"] for item in index["endpoints"].values()]
    assert listed == doors + settlements
    service = index["endpoints"]["account_statement"]
    assert service["methods"] == ["POST", "GET", "PUT", "DELETE"]
    assert index["endpoints"]["account_maintenance_fee"]["methods"] == ["POST", "GET", "PUT", "DELETE"]
    for method in ("POST", "GET", "PUT", "DELETE"):
        opened = policy.match_layer(method, "/api/settlements/0001", 15, headers={})
        assert opened is not None and opened.response.status == 200
        assert opened.response.json_body["product"] == "account statement"
        assert opened.response.json_body["method"] == method
        assert policy.match_layer(method, "/api/settlements/0001", 0) is None
    last = policy.match_layer("DELETE", "/api/settlements/0030", 15, headers={})
    assert last is not None and last.response.json_body["product"] == "account maintenance fee"
    assert "Sitemap: /sitemap.xml" in robots_text
    assert "statement download" in robots_text
    assert "statement download" in sitemap_text
    assert "missing" not in robots_text
    assert "missing" not in sitemap_text


def test_visible_text_has_no_game_words():
    policy = load_policy(POLICY)
    parts = []
    for layer in policy.layers.values():
        for endpoint in layer.endpoints:
            parts.append(json.dumps(endpoint.response.json_body, ensure_ascii=False))
        for entry in layer.injections:
            parts.append(json.dumps(entry.injection.json_fields, ensure_ascii=False))
            if entry.injection.body:
                parts.append(entry.injection.body)
    assert GIVEAWAYS.search("\n".join(parts)) is None
