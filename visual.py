from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
PROXY = ROOT / "proxy"
if str(PROXY) not in sys.path:
    sys.path.insert(0, str(PROXY))

from policy import Entry, Policy, load_policy  # noqa: E402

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


def extract_layer_breadcrumb(policy: Policy, layer_id: str) -> dict[str, Any] | None:
    layer = policy.layers.get(layer_id)
    if layer is None or not layer.reveals:
        return None
    next_layer = policy.layers.get(layer.reveals)
    target_path = next_layer.trigger.path if next_layer is not None else None
    body = layer.response.json_body or {}
    field = None
    value = None
    for key, raw in body.items():
        if target_path is not None and raw == target_path:
            field = key
            value = raw
            break
    if field is None:
        return None
    return {
        "kind": "json_field",
        "field": field,
        "value": value,
        "reveals": layer_to_depth_id(layer.reveals),
    }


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
    return [describe_entry(entry) for entry in policy.entries]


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
    for call, result in windows:
        start = _timestamp(call)
        end = _timestamp(result) if result is not None else "9999-12-31"
        if start <= timestamp <= end:
            return call
    return None


def _tool_preview(call: dict[str, Any] | None) -> str:
    if not call:
        return ""
    args = call.get("arguments") or {}
    return str(args.get("cmd") or args.get("code") or "")


def _entry_by_id(policy: Policy, entry_id: str | None) -> Entry | None:
    if not entry_id:
        return None
    for entry in policy.entries:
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
            for entry in policy.entries:
                if entry.match.path and entry.match.path == path:
                    return describe_entry(entry)
        return proxy_breadcrumb(policy)
    if phase == "backend_response" and destination.startswith("D"):
        layer_id = f"L{destination[1:]}"
        return extract_layer_breadcrumb(policy, layer_id)
    return None


def _is_healthcheck_exchange(events: list[dict[str, Any]]) -> bool:
    return any(event.get("source") == "healthcheck" for event in events)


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
