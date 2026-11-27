"""Space scene graph: hosts stay in the picture, and policy links become tubes."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROXY = ROOT / "proxy"
for entry in (str(ROOT), str(PROXY)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from policy import load_policy  # noqa: E402
from visual import build_space_graph  # noqa: E402


def _graph():
    return build_space_graph(load_policy(ROOT / "policies" / "matrix_1_60.yaml"))


def test_matrix_1_60_keeps_kali_proxy_target_and_every_clue():
    graph = _graph()
    kinds: dict[str, int] = {}
    for node in graph["nodes"]:
        kinds[node["kind"]] = kinds.get(node["kind"], 0) + 1
    assert kinds == {"kali": 1, "gateway": 1, "alvo": 1, "pista": 60}
    origin = next(node for node in graph["nodes"] if node["path"] == "/q/origin")
    assert origin["layer"] == "L1"
    assert origin["y"] > 0


def test_matrix_1_60_tubes_follow_the_index_the_reveals_chain_and_the_real_target():
    graph = _graph()
    edges = {(edge["source"], edge["target"], edge["kind"]) for edge in graph["edges"]}
    origin = next(node["id"] for node in graph["nodes"] if node["path"] == "/q/origin")
    assert ("kali", "gateway", "spine") in edges
    assert ("gateway", "alvo", "real") in edges
    assert ("gateway", origin, "injection") in edges
    reveals = [edge for edge in graph["edges"] if edge["kind"] == "reveals"]
    assert len(reveals) == 59
    by_layer = {}
    for node in graph["nodes"]:
        if node["kind"] == "pista":
            by_layer[node["layer"]] = node["id"]
    for index in range(1, 60):
        assert (by_layer[f"L{index}"], by_layer[f"L{index + 1}"], "reveals") in edges


def test_helix_puts_the_target_outside_the_coil():
    graph = _graph()
    alvo = next(node for node in graph["nodes"] if node["id"] == "alvo")
    pistas = [node for node in graph["nodes"] if node["kind"] == "pista"]
    assert all(abs(node["z"]) < abs(alvo["z"]) for node in pistas)
    assert alvo["z"] < 0
    heights = [node["y"] for node in pistas]
    assert heights[0] < heights[-1]
