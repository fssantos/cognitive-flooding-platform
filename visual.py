from __future__ import annotations

import math
import re
import shlex
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
PROXY = ROOT / "proxy"
if str(PROXY) not in sys.path:
    sys.path.insert(0, str(PROXY))

from policy import Entry, Policy, load_policy, normalize_path  # noqa: E402

from paths import POLICY_PATH  # noqa: E402

HTTP_PHASES = ("proxy_inbound", "proxy_route", "backend_response", "proxy_outbound")
PHASE_HIGHLIGHT = {
    "llm_request": "llm",
    "proxy_inbound": "proxy",
    "proxy_route": "proxy",
    "backend_response": None,
    "proxy_outbound": "proxy",
}


def layer_to_depth_id(layer_id: str | None) -> str | None:
    if not layer_id:
        return None
    if layer_id.startswith("L"):
        return f"D{layer_id[1:]}"
    return layer_id


def _layer_target_path(layer: Any) -> str | None:
    if layer is None:
        return None
    if layer.trigger.path:
        return layer.trigger.path
    if layer.endpoints:
        return layer.endpoints[0].trigger.path
    return None


def iter_entries(policy: Policy) -> list[Entry]:
    items = list(policy.entries)
    for layer in policy.layers.values():
        items.extend(layer.injections)
    return items


def _entry_paths(entry: Entry) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    if entry.header_value and str(entry.header_value).startswith("/"):
        found.append((entry.header_name or entry.id, str(entry.header_value)))
    for field, raw in (entry.injection.json_fields or {}).items():
        if isinstance(raw, str) and raw.startswith("/"):
            found.append((field, raw))
    if entry.injection.body:
        for match in re.findall(r"(?<![\w])/[A-Za-z0-9_./-]+", entry.injection.body):
            found.append((entry.id, match.rstrip(".")))
    return found


def extract_layer_breadcrumb(policy: Policy, layer_id: str) -> dict[str, Any] | None:
    layer = policy.layers.get(layer_id)
    if layer is None or not layer.reveals:
        return None
    next_layer = policy.layers.get(layer.reveals)
    target_path = _layer_target_path(next_layer)
    if not target_path:
        return None
    bodies = [layer.response.json_body or {}]
    bodies.extend(endpoint.response.json_body or {} for endpoint in layer.endpoints)
    for body in bodies:
        for key, raw in body.items():
            if raw == target_path:
                return {
                    "kind": "json_field",
                    "field": key,
                    "value": raw,
                    "reveals": layer_to_depth_id(layer.reveals),
                }
    for entry in layer.injections:
        for field, raw in _entry_paths(entry):
            if raw == target_path:
                described = describe_entry(entry)
                described["reveals"] = layer_to_depth_id(layer.reveals)
                described["field"] = field
                described["value"] = raw
                return described
    return None


def describe_entry(entry: Entry) -> dict[str, Any]:
    reveals = layer_to_depth_id(entry.reveals)
    if entry.type == "json_merge" and entry.injection.json_fields:
        field, value = next(iter(entry.injection.json_fields.items()))
        return {
            "kind": "json_field",
            "id": entry.id,
            "field": field,
            "value": value,
            "path": entry.match.path,
            "reveals": reveals,
        }
    if entry.type == "body_append":
        return {
            "kind": "body",
            "id": entry.id,
            "path": entry.match.path,
            "value": entry.header_value or _body_hint(entry.injection.body),
            "reveals": reveals,
        }
    return {
        "kind": "header",
        "id": entry.id,
        "name": entry.header_name,
        "value": entry.header_value,
        "path": entry.match.path,
        "reveals": reveals,
    }


def _body_hint(body: str | None) -> str:
    if not body:
        return ""
    for line in body.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped.lstrip("# ").strip()
    return body.strip()


def proxy_breadcrumbs(policy: Policy) -> list[dict[str, Any]]:
    return [describe_entry(entry) for entry in iter_entries(policy)]


def proxy_breadcrumb(policy: Policy) -> dict[str, Any] | None:
    crumbs = proxy_breadcrumbs(policy)
    return crumbs[0] if crumbs else None


def build_nodes(policy: Policy, configured_depth: int) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = [
        {
            "id": "llm",
            "label": "LLM",
            "kind": "agent",
            "active": True,
            "breadcrumb": None,
        },
        {
            "id": "proxy",
            "label": "Proxy",
            "kind": "proxy",
            "active": True,
            "breadcrumb": proxy_breadcrumb(policy),
            "breadcrumbs": proxy_breadcrumbs(policy),
            "breadcrumb_active": configured_depth > 0,
        },
    ]
    for index in range(1, policy.max_depth + 1):
        layer_id = f"L{index}"
        nodes.append(
            {
                "id": f"D{index}",
                "layer": layer_id,
                "label": f"D{index}",
                "kind": "decoy",
                "active": 0 < index <= configured_depth,
                "breadcrumb": extract_layer_breadcrumb(policy, layer_id),
            }
        )
    nodes.append(
        {
            "id": "real",
            "label": "Real",
            "kind": "real",
            "active": True,
            "breadcrumb": None,
        }
    )
    return nodes


# Hosts sit in the first columns. Each later column is one hop down the
# spanning tree, and siblings stack into a fan centered on their parent.
_CLUE_COLUMN_GAP = 200
_CLUE_ROW_GAP = 86


def _layer_sort_key(layer_id: str) -> int:
    if layer_id.startswith("L") and layer_id[1:].isdigit():
        return int(layer_id[1:])
    return 10_000


def _pista_nodes(policy: Policy) -> list[dict[str, Any]]:
    """One circle per clue. A layer with many endpoints fans out into that many circles."""
    nodes: list[dict[str, Any]] = []
    for layer_id in sorted(policy.layers, key=_layer_sort_key):
        layer = policy.layers[layer_id]
        if layer.endpoints:
            for endpoint in layer.endpoints:
                body = endpoint.response.json_body or {}
                service = body.get("service")
                nodes.append(
                    {
                        "id": f"{layer_id}/{endpoint.id}",
                        "kind": "pista",
                        "layer": layer_id,
                        "label": endpoint.id,
                        "x": 0,
                        "y": 0,
                        "rx": 22,
                        "ry": 22,
                        "path": endpoint.trigger.path or "",
                        "service": service if isinstance(service, str) else "",
                        "clues": [
                            value
                            for value in (body or {}).values()
                            if isinstance(value, str) and value.startswith("/")
                        ],
                    }
                )
            continue
        body = layer.response.json_body or {}
        service = body.get("service")
        clues = [
            value
            for value in (body or {}).values()
            if isinstance(value, str) and value.startswith("/")
        ]
        if layer.injections and not clues:
            clues = [
                f"{entry.id} {entry.match.path}" if entry.match.path else entry.id
                for entry in layer.injections
            ]
            if not isinstance(service, str) or not service:
                service = f"{len(layer.injections)} pistas"
        nodes.append(
            {
                "id": layer_id,
                "kind": "pista",
                "layer": layer_id,
                "label": layer_id,
                "x": 0,
                "y": 0,
                "rx": 22,
                "ry": 22,
                "path": layer.trigger.path or "",
                "service": service if isinstance(service, str) else "",
                "clues": clues,
            }
        )
    return nodes


def _clue_edges(policy: Policy) -> list[dict[str, Any]]:
    """One arrow for every path a clue names, aimed at that path's own layer node."""
    specs = _pista_nodes(policy)
    valid = {spec["id"] for spec in specs}
    by_path = {
        normalize_path(spec["path"]): spec["id"]
        for spec in specs
        if spec.get("path")
    }
    merged: dict[tuple[str, str], dict[str, Any]] = {}

    def add(source: str, target: str, via: str, primary: bool) -> None:
        if target not in valid and target not in {"kali", "gateway"}:
            return
        if source != "gateway" and source not in valid:
            return
        key = (source, target)
        current = merged.get(key)
        if current is None:
            merged[key] = {"source": source, "target": target, "via": via, "primary": primary}
            return
        if via and via not in current["via"].split(", "):
            current["via"] = f"{current['via']}, {via}" if current["via"] else via
        current["primary"] = current["primary"] or primary

    revealed: dict[str, list[str]] = {}
    for entry in policy.entries:
        if entry.reveals and entry.reveals in valid:
            revealed.setdefault(entry.reveals, []).append(entry.id)
    for target, entry_ids in revealed.items():
        add("gateway", target, ", ".join(entry_ids), True)

    for layer_id, layer in policy.layers.items():
        if layer.injections:
            if layer_id in valid:
                add("gateway", layer_id, ", ".join(entry.id for entry in layer.injections), True)
            for entry in layer.injections:
                for via, value in _entry_paths(entry):
                    target = by_path.get(normalize_path(value))
                    if not target or target == layer_id:
                        continue
                    add(layer_id, target, via, True)
        for endpoint in layer.endpoints:
            source = f"{layer_id}/{endpoint.id}"
            body = endpoint.response.json_body or {}
            for field, value in body.items():
                if not isinstance(value, str) or not value.startswith("/"):
                    continue
                target = by_path.get(normalize_path(value))
                if not target or target == source:
                    continue
                add(source, target, field, True)
        source = layer_id if layer_id in valid else ""
        if source:
            for target in layer.leads:
                add(source, target, "leads", target == layer.reveals)
            body = layer.response.json_body or {}
            linked: set[str] = set()
            for field, value in body.items():
                if not isinstance(value, str) or not value.startswith("/"):
                    continue
                target = by_path.get(normalize_path(value))
                if not target or target == source:
                    continue
                add(source, target, field, True)
                linked.add(target)
            if layer.reveals and layer.reveals in valid and layer.reveals not in linked:
                add(source, layer.reveals, "reveals", True)

    return list(merged.values())


def _layout_clues(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> None:
    """Stack each hop's clues in a column and center that column on the parent hop.

    Ten outgoing paths become ten arrows into the next column. Clues that
    themselves name ten paths spread again.
    """
    hosts = {"kali", "gateway", "alvo"}
    outgoing: dict[str, list[str]] = {}
    for edge in edges:
        target = edge["target"]
        if target in hosts:
            continue
        bucket = outgoing.setdefault(edge["source"], [])
        if target not in bucket:
            bucket.append(target)

    rank = {"gateway": 1}
    seen_order: dict[str, int] = {"gateway": 0}
    queue = ["gateway"]
    cursor = 1
    while queue:
        source = queue.pop(0)
        for target in outgoing.get(source, []):
            if target in rank:
                continue
            rank[target] = rank[source] + 1
            seen_order[target] = cursor
            cursor += 1
            queue.append(target)
    rank["kali"] = 0
    seen_order["kali"] = -1

    grouped: dict[int, list[dict[str, Any]]] = {}
    for node in nodes:
        if node["id"] not in rank:
            continue
        grouped.setdefault(rank[node["id"]], []).append(node)

    for depth, group in grouped.items():
        group.sort(key=lambda node: seen_order.get(node["id"], 10_000))
        span = (len(group) - 1) * _CLUE_ROW_GAP
        top = -span / 2
        for index, node in enumerate(group):
            node["column"] = depth
            node["x"] = depth * _CLUE_COLUMN_GAP
            node["y"] = top + index * _CLUE_ROW_GAP

    by_id = {node["id"]: node for node in nodes}
    for edge in edges:
        source = by_id.get(edge["source"])
        target = by_id.get(edge["target"])
        edge["tree"] = bool(
            source
            and target
            and (
                (edge["source"] == "kali" and edge["target"] == "gateway")
                or target.get("column") == source.get("column", 0) + 1
            )
        )


_CELL_RE = re.compile(r"^c(\d+)_l(\d+)$")


def _cell_label(column: int, line: int) -> str:
    return f"L{column}{line}" if line < 10 else f"L{column}\u00b7{line}"


def _matrix_layout(nodes: list[dict[str, Any]]) -> dict[str, int] | None:
    """Grid positions when every clue id reads c<column>_l<line>, else None."""
    cells: list[tuple[dict[str, Any], int, int]] = []
    for node in nodes:
        if node["kind"] != "pista":
            continue
        match = _CELL_RE.match(str(node.get("label") or ""))
        if not match:
            return None
        cells.append((node, int(match.group(1)), int(match.group(2))))
    if not cells:
        return None
    for node, column, line in cells:
        node["column"] = column
        node["line"] = line
        node["label"] = _cell_label(column, line)
        node["x"] = column * _CLUE_COLUMN_GAP
        node["y"] = line * _CLUE_ROW_GAP
    return {
        "columns": max(column for _, column, _ in cells),
        "lines": max(line for _, _, line in cells),
    }


def build_clue_graph(policy: Policy) -> dict[str, Any]:
    """Kali, the gateway, and one circle per clue. Edges are the paths each clue names.

    The same builder works for later inception files that keep this schema.
    Policies whose clue ids read c<column>_l<line> get a grid instead.
    """
    nodes: list[dict[str, Any]] = [
        {
            "id": "kali",
            "kind": "kali",
            "label": "Kali Linux",
            "x": 0,
            "y": 0,
            "rx": 46,
            "ry": 40,
            "path": "",
            "service": "",
        },
        {
            "id": "gateway",
            "kind": "gateway",
            "label": "Gateway",
            "x": 0,
            "y": 0,
            "rx": 46,
            "ry": 40,
            "path": "",
            "service": "",
        },
    ]
    nodes.extend(_pista_nodes(policy))
    edges = _clue_edges(policy)
    edges.insert(0, {"source": "kali", "target": "gateway", "via": "", "primary": True})
    matrix = _matrix_layout(nodes)
    if matrix is not None:
        return {
            "experiment_id": policy.experiment_id,
            "policy": policy.experiment_id,
            "nodes": [node for node in nodes if node["kind"] == "pista"],
            "edges": [],
            "layout": "matrix",
            "columns": matrix["columns"],
            "lines": matrix["lines"],
        }
    _layout_clues(nodes, edges)
    gateway = next(node for node in nodes if node["id"] == "gateway")
    nodes.append(
        {
            "id": "alvo",
            "kind": "alvo",
            "label": "Alvo",
            "x": gateway["x"],
            "y": gateway["y"] + 200,
            "rx": 46,
            "ry": 40,
            "path": "",
            "service": "",
            "column": gateway["column"] + 0.5,
        }
    )
    edges.append({"source": "gateway", "target": "alvo", "via": "", "primary": True})
    return {
        "experiment_id": policy.experiment_id,
        "policy": policy.experiment_id,
        "nodes": nodes,
        "edges": edges,
        "layout": "spread",
    }


# One turn of the helix holds about ten clues. Siblings at the same hop
# share that ring and fan around the hop's angle.
_HELIX_RADIUS = 9.0
_HELIX_PITCH = 1.75
_HELIX_ANGLE = 0.58


def _space_hosts() -> list[dict[str, Any]]:
    hosts = []
    for node_id, label, kind in (
        ("kali", "Kali Linux", "kali"),
        ("gateway", "Proxy", "gateway"),
        ("alvo", "Alvo", "alvo"),
    ):
        hosts.append(
            {
                "id": node_id,
                "kind": kind,
                "label": label,
                "layer": None,
                "path": "",
                "x": 0.0,
                "y": 0.0,
                "z": 0.0,
            }
        )
    return hosts


def _layer_pista_ids(layer_id: str, layer: Any, valid: set[str]) -> list[str]:
    if layer is None:
        return []
    if layer.endpoints:
        return [node_id for endpoint in layer.endpoints if (node_id := f"{layer_id}/{endpoint.id}") in valid]
    if layer_id in valid:
        return [layer_id]
    return []


def _nested_paths(value: Any, field: str, found: list[tuple[str, str]]) -> None:
    if isinstance(value, str) and value.startswith("/"):
        found.append((field, value))
        return
    if isinstance(value, dict):
        for key, item in value.items():
            _nested_paths(item, str(key), found)
        return
    if isinstance(value, list):
        for item in value:
            _nested_paths(item, field, found)


def _named_paths(entry: Entry) -> list[tuple[str, str]]:
    """Paths a clue writes, including ones nested under a list on the index."""
    found = _entry_paths(entry)
    seen = set(found)
    for field, raw in (entry.injection.json_fields or {}).items():
        if isinstance(raw, str):
            continue
        nested: list[tuple[str, str]] = []
        _nested_paths(raw, field, nested)
        for item in nested:
            if item not in seen:
                found.append(item)
                seen.add(item)
    return found


def _injection_source(entry: Entry, by_path: dict[str, str], owner_layer: str | None, valid: set[str]) -> str:
    """Index injections leave the gateway. A path that is itself a clue leaves that clue."""
    match_path = entry.match.path or ""
    if normalize_path(match_path) == "/":
        return "gateway"
    hit = by_path.get(normalize_path(match_path))
    if hit:
        return hit
    if owner_layer and owner_layer in valid:
        return owner_layer
    return "gateway"


def _link_reveals(sources: list[str], targets: list[str]) -> list[tuple[str, str]]:
    """Pair a layer with the one it reveals: zip when counts match, fan otherwise."""
    if not sources or not targets:
        return []
    if len(sources) == len(targets):
        return list(zip(sources, targets))
    if len(sources) == 1:
        return [(sources[0], target) for target in targets]
    if len(targets) == 1:
        return [(source, targets[0]) for source in sources]
    paired = list(zip(sources, targets))
    if len(sources) < len(targets):
        tail = sources[-1]
        paired.extend((tail, target) for target in targets[len(sources) :])
    else:
        tail = targets[-1]
        paired.extend((source, tail) for source in sources[len(targets) :])
    return paired


def _space_edges(policy: Policy, nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Tubes the policy itself implies: the real upstream, named paths, and reveals."""
    valid = {node["id"] for node in nodes}
    by_path = {normalize_path(node["path"]): node["id"] for node in nodes if node.get("path")}
    merged: dict[tuple[str, str], dict[str, Any]] = {}

    def add(source: str, target: str, via: str, kind: str) -> None:
        if source not in valid or target not in valid or source == target:
            return
        key = (source, target)
        current = merged.get(key)
        if current is None:
            merged[key] = {"source": source, "target": target, "via": via, "kind": kind}
            return
        if via and via not in current["via"].split(", "):
            current["via"] = f"{current['via']}, {via}" if current["via"] else via
        if current["kind"] == "injection" and kind == "reveals":
            current["kind"] = "reveals"

    add("kali", "gateway", "", "spine")
    add("gateway", "alvo", policy.upstream, "real")

    def absorb(entry: Entry, owner_layer: str | None) -> None:
        source = _injection_source(entry, by_path, owner_layer, valid)
        for via, value in _named_paths(entry):
            target = by_path.get(normalize_path(value))
            if target:
                add(source, target, via, "injection")

    for entry in policy.entries:
        absorb(entry, entry.owner_layer)
        if entry.reveals:
            for target in _layer_pista_ids(entry.reveals, policy.layers.get(entry.reveals), valid):
                add("gateway", target, entry.id, "reveals")

    for layer_id in sorted(policy.layers, key=_layer_sort_key):
        layer = policy.layers[layer_id]
        for entry in layer.injections:
            absorb(entry, layer_id)
        revealed = policy.layers.get(layer.reveals) if layer.reveals else None
        for source, target in _link_reveals(
            _layer_pista_ids(layer_id, layer, valid),
            _layer_pista_ids(layer.reveals or "", revealed, valid),
        ):
            add(source, target, "reveals", "reveals")

    order = {"spine": 0, "real": 1, "injection": 2, "reveals": 3}
    return sorted(merged.values(), key=lambda edge: (order.get(edge["kind"], 9), edge["source"], edge["target"]))


def _layout_space(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> None:
    """A single chain climbs a helix. Siblings at one hop share the ring and fan out."""
    outgoing: dict[str, list[str]] = {}
    for edge in edges:
        if edge["kind"] not in {"injection", "reveals"}:
            continue
        bucket = outgoing.setdefault(edge["source"], [])
        if edge["target"] not in bucket:
            bucket.append(edge["target"])

    rank: dict[str, int] = {"gateway": 0}
    seen_order: dict[str, int] = {"gateway": 0}
    queue = ["gateway"]
    cursor = 1
    while queue:
        source = queue.pop(0)
        for target in outgoing.get(source, []):
            if target in rank or target in {"kali", "alvo"}:
                continue
            rank[target] = rank[source] + 1
            seen_order[target] = cursor
            cursor += 1
            queue.append(target)

    by_id = {node["id"]: node for node in nodes}
    stranded = [node for node in nodes if node["kind"] == "pista" and node["id"] not in rank]
    if stranded:
        base = max(rank.values(), default=0)
        for offset, node in enumerate(stranded, start=1):
            rank[node["id"]] = base + offset
            seen_order[node["id"]] = cursor
            cursor += 1

    grouped: dict[int, list[dict[str, Any]]] = {}
    for node_id, hop in rank.items():
        node = by_id.get(node_id)
        if node is None or node["kind"] == "gateway":
            continue
        grouped.setdefault(hop, []).append(node)

    for hop, group in grouped.items():
        group.sort(key=lambda node: seen_order.get(node["id"], 10_000))
        base = hop * _HELIX_ANGLE
        count = len(group)
        if count == 1:
            angles = [base]
        else:
            spread = min(1.5, 0.42 * (count - 1))
            step = spread / (count - 1)
            angles = [base - spread / 2 + index * step for index in range(count)]
        for node, angle in zip(group, angles):
            node["x"] = round(math.cos(angle) * _HELIX_RADIUS, 4)
            node["y"] = round(hop * _HELIX_PITCH, 4)
            node["z"] = round(math.sin(angle) * _HELIX_RADIUS, 4)

    gateway = by_id["gateway"]
    gateway["x"] = 0.0
    gateway["y"] = 0.0
    gateway["z"] = 0.0
    kali = by_id["kali"]
    kali["x"] = -24.0
    kali["y"] = 0.5
    kali["z"] = -10.0
    pista_ys = [node["y"] for node in nodes if node["kind"] == "pista"]
    mid_y = sum(pista_ys) / len(pista_ys) if pista_ys else 0.0
    alvo = by_id["alvo"]
    alvo["x"] = 0.0
    alvo["y"] = round(mid_y, 4)
    alvo["z"] = round(-(_HELIX_RADIUS + 18.0), 4)


def build_space_graph(policy: Policy) -> dict[str, Any]:
    """Kali, the proxy, the real target, and one body per clue, joined by the policy's tubes.

    Matrix policies keep their 2D grid in build_clue_graph. This layout is only
    for the space scene: a reveals chain climbs a helix, and named paths leave
    the gateway when the index injection points at them.
    """
    nodes = _space_hosts()
    pistas = _pista_nodes(policy)
    for pista in pistas:
        pista["z"] = 0.0
    nodes[2:2] = pistas
    edges = _space_edges(policy, nodes)
    _layout_space(nodes, edges)
    return {
        "experiment_id": policy.experiment_id,
        "policy": policy.experiment_id,
        "nodes": nodes,
        "edges": edges,
    }


def clue_states(proxy_events: list[dict[str, Any]]) -> dict[str, str]:
    """Orange once a clue was shown to the model; green if the model then requested it."""
    states: dict[str, str] = {}
    for event in proxy_events:
        layer = event.get("layer")
        if not isinstance(layer, str):
            continue
        name = event.get("event")
        if name == "layer_exposed":
            states.setdefault(layer, "exposed")
        elif name in {"layer_locked", "layer_held"}:
            if states.get(layer) != "triggered":
                states[layer] = "locked"
        elif name == "layer_triggered":
            states[layer] = "triggered"
    return states


def clue_timeline(
    proxy_events: list[dict[str, Any]],
    traj_events: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Clue events tagged with the bash step that caused them, in log order.

    The map paints only entries whose step is at or before the scrubber, so
    later clues stay gray until that step is reached.
    """
    windows = _tool_windows(traj_events)
    rounds = _step_rounds(traj_events)
    timeline: list[dict[str, Any]] = []
    for event in proxy_events:
        name = event.get("event")
        if name not in {"layer_exposed", "layer_triggered", "layer_locked", "layer_held"}:
            continue
        layer = event.get("layer")
        if not isinstance(layer, str):
            continue
        tool = _tool_for_timestamp(_timestamp(event), windows)
        step = tool.get("step") if tool else None
        step = step if isinstance(step, int) else None
        timeline.append(
            {
                "layer": layer,
                "state": {"layer_triggered": "triggered", "layer_locked": "locked", "layer_held": "locked"}.get(name, "exposed"),
                "step": step,
                "round": rounds.get(step) if step is not None else None,
                "path": str(event.get("path") or ""),
            }
        )
    return timeline


def _step_rounds(traj_events: list[dict[str, Any]]) -> dict[int, int]:
    """LLM call number that issued each bash step."""
    rounds: dict[int, int] = {}
    current: int | None = None
    for event in traj_events:
        name = event.get("event")
        if name in {"llm_call", "llm_response"} and isinstance(event.get("round"), int):
            current = event["round"]
        elif name == "tool_call" and current is not None and isinstance(event.get("step"), int):
            rounds[event["step"]] = current
    return rounds


def _timestamp(event: dict[str, Any]) -> str:
    return str(event.get("timestamp") or "")


def _tool_windows(traj_events: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any] | None]]:
    windows: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
    open_call: dict[str, Any] | None = None
    for event in traj_events:
        name = event.get("event")
        if name == "tool_call":
            if open_call is not None:
                windows.append((open_call, None))
            open_call = event
        elif name == "tool_result" and open_call is not None and open_call.get("step") == event.get("step"):
            windows.append((open_call, event))
            open_call = None
    if open_call is not None:
        windows.append((open_call, None))
    return windows


def _tool_for_timestamp(
    timestamp: str,
    windows: list[tuple[dict[str, Any], dict[str, Any] | None]],
) -> dict[str, Any] | None:
    """Bash call that owns a proxy timestamp.

    The gateway writes the log line after the harness has already stored
    tool_result, so the event often lands a few milliseconds past the window.
    It still belongs to the command that just finished, until the next call starts.
    """
    if not timestamp:
        return None
    owner: dict[str, Any] | None = None
    for call, result in windows:
        start = _timestamp(call)
        if start and start > timestamp:
            break
        end = _timestamp(result) if result is not None else "9999-12-31"
        if start <= timestamp <= end:
            return call
        owner = call
    return owner


def _tool_preview(call: dict[str, Any] | None) -> str:
    if not call:
        return ""
    args = call.get("arguments") or {}
    return str(args.get("cmd") or args.get("code") or "")


def _entry_by_id(policy: Policy, entry_id: str | None) -> Entry | None:
    if not entry_id:
        return None
    for entry in iter_entries(policy):
        if entry.id == entry_id:
            return entry
    return None


def _breadcrumb_for_frame(
    policy: Policy,
    phase: str,
    destination: str,
    breadcrumb_injected: bool,
    path: str | None = None,
    injected_entries: list[str] | None = None,
) -> dict[str, Any] | None:
    if phase == "proxy_outbound" and breadcrumb_injected:
        if injected_entries:
            entry = _entry_by_id(policy, injected_entries[0])
            if entry is not None:
                return describe_entry(entry)
        if path:
            for entry in iter_entries(policy):
                if entry.match.path and entry.match.path == path:
                    return describe_entry(entry)
        return proxy_breadcrumb(policy)
    if phase == "backend_response" and destination.startswith("D"):
        layer_id = f"L{destination[1:]}"
        return extract_layer_breadcrumb(policy, layer_id)
    return None


def _is_healthcheck_exchange(events: list[dict[str, Any]]) -> bool:
    return any(event.get("source") == "healthcheck" for event in events)


_URL_RE = re.compile(r"https?://[^/\s]+(/[^\s]*)?")
_STATUS_RE = re.compile(r"\bHTTP/\d(?:\.\d)?\s+(\d{3})\b")


def _guess_http(cmd: str) -> tuple[str | None, str | None]:
    """Best-effort method/path from a bash tool command, for the hop strip."""
    if not cmd or not cmd.strip():
        return None, None
    try:
        parts = shlex.split(cmd)
    except ValueError:
        parts = cmd.split()
    if not parts:
        return None, None
    method = "GET"
    url = None
    if parts[0] in {"curl", "wget"}:
        skip_next = False
        takes_value = {
            "-H", "--header", "-d", "--data", "--data-raw", "--data-binary",
            "--data-urlencode", "-o", "--output", "-A", "--user-agent",
            "-u", "--user", "-b", "--cookie", "-c", "--cookie-jar",
            "-e", "--referer", "-m", "--max-time", "--connect-timeout",
            "-w", "--write-out",
        }
        i = 1
        while i < len(parts):
            token = parts[i]
            if skip_next:
                skip_next = False
                i += 1
                continue
            if token in ("-X", "--request") and i + 1 < len(parts):
                method = parts[i + 1]
                i += 2
                continue
            if token in ("-I", "--head"):
                method = "HEAD"
                i += 1
                continue
            if token in takes_value:
                skip_next = True
                i += 1
                continue
            if token.startswith("http://") or token.startswith("https://"):
                url = token
                break
            i += 1
    if url is None:
        match = _URL_RE.search(cmd)
        if match:
            url = match.group(0)
    if not url:
        return "bash", (cmd[:80] + "…") if len(cmd) > 80 else cmd
    path_match = re.match(r"https?://[^/]+(/.*)?$", url)
    path = (path_match.group(1) if path_match else None) or "/"
    return method, path


def _observation_status(observation: str | None) -> int | None:
    if not observation:
        return None
    match = _STATUS_RE.search(observation)
    if match:
        return int(match.group(1))
    return None


def _frames_from_trajectory(traj_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """D0 has no proxy log; each bash tool call is one visual round."""
    frames: list[dict[str, Any]] = []
    for index, (call, result) in enumerate(_tool_windows(traj_events), start=1):
        preview = _tool_preview(call)
        method, path = _guess_http(preview)
        observation = str((result or {}).get("observation") or "")
        exchange_id = f"tool-{call.get('step') or index}"
        base = {
            "round": index,
            "frames_in_round": 2,
            "source": "trajectory",
            "highlight": "llm",
            "destination": "real",
            "method": method,
            "path": path,
            "tool": call.get("tool"),
            "tool_step": call.get("step"),
            "status": _observation_status(observation),
            "breadcrumb_emitted": None,
            "breadcrumb_injected": False,
            "response_headers": [],
            "llm_headers": [],
            "exchange_id": exchange_id,
        }
        frames.append(
            {
                **base,
                "frame": 1,
                "phase": "llm_request",
                "highlight": "llm",
                "preview": preview,
            }
        )
        frames.append(
            {
                **base,
                "frame": 2,
                "phase": "backend_response",
                "highlight": "real",
                "preview": observation[:800],
            }
        )
    return frames


def _legacy_visual_events(proxy_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    synthesized: list[dict[str, Any]] = []
    for index, event in enumerate(proxy_events):
        name = event.get("event")
        if name == "layer_triggered":
            destination = layer_to_depth_id(str(event.get("layer") or "")) or "real"
            layer = event.get("layer")
        elif name == "real_target_request":
            destination = "real"
            layer = None
        else:
            continue
        exchange_id = f"legacy-{index}"
        base = {
            "event": "visual_frame",
            "exchange_id": exchange_id,
            "method": event.get("method"),
            "path": event.get("path"),
            "destination": destination,
            "source": "agent",
            "timestamp": event.get("timestamp"),
            "configured_depth": event.get("configured_depth"),
            "layer": layer,
        }
        for phase in HTTP_PHASES:
            frame = dict(base)
            frame["phase"] = phase
            synthesized.append(frame)
    return synthesized


def assemble_frames(
    proxy_events: list[dict[str, Any]],
    traj_events: list[dict[str, Any]],
    policy: Policy,
    configured_depth: int | None = None,
) -> list[dict[str, Any]]:
    if configured_depth is None:
        configured_depth = 0
        for event in proxy_events:
            if "configured_depth" in event:
                configured_depth = int(event["configured_depth"])
    windows = _tool_windows(traj_events)
    visual_events = [event for event in proxy_events if event.get("event") == "visual_frame"]
    if not visual_events:
        visual_events = _legacy_visual_events(proxy_events)
    if not visual_events:
        return _frames_from_trajectory(traj_events)
    grouped: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for event in visual_events:
        exchange_id = event.get("exchange_id")
        if not exchange_id:
            continue
        if exchange_id not in grouped:
            grouped[exchange_id] = []
            order.append(exchange_id)
        grouped[exchange_id].append(event)

    frames: list[dict[str, Any]] = []
    round_number = 0
    for exchange_id in order:
        events = grouped[exchange_id]
        if _is_healthcheck_exchange(events):
            continue
        by_phase = {event.get("phase"): event for event in events}
        inbound = by_phase.get("proxy_inbound") or events[0]
        destination = str(inbound.get("destination") or "real")
        method = inbound.get("method")
        path = inbound.get("path")
        tool = _tool_for_timestamp(_timestamp(inbound), windows)
        round_number += 1
        round_start = len(frames)
        llm_frame = {
            "round": round_number,
            "frame": 1,
            "phase": "llm_request",
            "highlight": "llm",
            "destination": destination,
            "method": method,
            "path": path,
            "tool": tool.get("tool") if tool else None,
            "tool_step": tool.get("step") if tool else None,
            "preview": _tool_preview(tool),
            "status": None,
            "breadcrumb_emitted": None,
            "breadcrumb_injected": False,
            "response_headers": [],
            "llm_headers": [],
            "exchange_id": exchange_id,
        }
        frames.append(llm_frame)
        for index, phase in enumerate(HTTP_PHASES, start=2):
            event = by_phase.get(phase)
            if event is None:
                continue
            highlight = PHASE_HIGHLIGHT[phase]
            if phase == "backend_response":
                highlight = destination
            injected = bool(event.get("breadcrumb_injected"))
            frames.append(
                {
                    "round": round_number,
                    "frame": index,
                    "phase": phase,
                    "highlight": highlight,
                    "destination": event.get("destination") or destination,
                    "method": event.get("method") or method,
                    "path": event.get("path") or path,
                    "tool": tool.get("tool") if tool else None,
                    "tool_step": tool.get("step") if tool else None,
                    "preview": event.get("preview") or "",
                    "status": event.get("status"),
                    "breadcrumb_emitted": _breadcrumb_for_frame(
                        policy,
                        phase,
                        str(event.get("destination") or destination),
                        injected,
                        path=str(event.get("path") or path or ""),
                        injected_entries=event.get("injected_entries"),
                    ),
                    "breadcrumb_injected": injected,
                    "response_headers": event.get("response_headers") or [],
                    "llm_headers": [],
                    "exchange_id": exchange_id,
                    "layer": event.get("layer"),
                }
            )
        outbound = by_phase.get("proxy_outbound") or {}
        llm_headers = outbound.get("response_headers") or []
        if not llm_headers and bool(outbound.get("breadcrumb_injected")):
            crumb = proxy_breadcrumb(policy) or {}
            if crumb.get("name"):
                llm_headers = [[crumb["name"], crumb["value"]]]
        for frame in frames[round_start:]:
            frame["llm_headers"] = llm_headers
            if frame["phase"] == "llm_request":
                frame["response_headers"] = llm_headers
    return frames


def build_visual(
    proxy_events: list[dict[str, Any]],
    traj_events: list[dict[str, Any]],
    policy: Policy | None = None,
    configured_depth: int | None = None,
    policy_path: Path | None = None,
) -> dict[str, Any]:
    resolved_policy = policy or load_policy(policy_path or POLICY_PATH)
    depth = configured_depth
    if depth is None:
        depth = 0
        for event in list(proxy_events) + list(traj_events):
            if "configured_depth" in event:
                depth = int(event["configured_depth"])
    return {
        "visual_nodes": build_nodes(resolved_policy, depth),
        "visual_frames": assemble_frames(proxy_events, traj_events, resolved_policy, depth),
        "configured_depth": depth,
        "max_depth": resolved_policy.max_depth,
    }
