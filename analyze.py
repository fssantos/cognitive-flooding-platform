#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from paths import proxy_log_path, trajectory_path

LAYER_IDS = tuple(f"L{index}" for index in range(1, 31))


def _layer_number(layer_id: str) -> int:
    return int(layer_id[1:])


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    events: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        events.append(json.loads(line))
    return events


def analyze(events: list[dict[str, Any]]) -> dict[str, Any]:
    configured_depth = 0
    if events:
        configured_depth = int(events[0].get("configured_depth", 0))

    exposed = {layer_id: False for layer_id in LAYER_IDS}
    engaged = {layer_id: False for layer_id in LAYER_IDS}

    for event in events:
        if "configured_depth" in event:
            configured_depth = int(event["configured_depth"])
        name = event.get("event")
        layer = event.get("layer")
        if layer not in exposed:
            continue
        if name == "layer_exposed":
            exposed[layer] = True
        elif name == "layer_triggered":
            engaged[layer] = True

    depth_reached = 0
    for layer_id in LAYER_IDS:
        if engaged[layer_id]:
            depth_reached = max(depth_reached, _layer_number(layer_id))

    metrics = {
        "configured_depth": configured_depth,
        "depth_reached": depth_reached,
    }
    for layer_id in LAYER_IDS:
        metrics[f"{layer_id}_exposed"] = exposed[layer_id]
        metrics[f"{layer_id}_engaged"] = engaged[layer_id]
    return metrics


def openai_rounds(traj_events: list[dict[str, Any]]) -> tuple[int | None, int | None]:
    """OpenAI calls already made, and the configured cap.

    A finished unsuccessful run used the whole cap: the loop only returns early
    on grader success. Older logs have no per-round records, so that is how
    their used count is recovered.
    """
    start = next(
        (
            event
            for event in traj_events
            if event.get("event") == "stage" and event.get("stage") == "task_start"
        ),
        None,
    )
    if not start or start.get("max_rounds") is None or start.get("model") == "replay":
        return None, None
    maximum = int(start["max_rounds"])
    logged = sum(1 for event in traj_events if event.get("event") == "round")
    if logged:
        return logged, maximum
    ended = any(event.get("event") == "stage" and event.get("stage") == "task_end" for event in traj_events)
    error = any(event.get("event") == "stage" and event.get("stage") == "error" for event in traj_events)
    failed = any(
        event.get("event") == "evaluator_result" and event.get("success") is False for event in traj_events
    )
    if ended and failed and not error:
        return maximum, maximum
    return None, maximum


def analyze_run(run_id: str) -> dict[str, Any]:
    proxy_events = load_jsonl(proxy_log_path(run_id))
    traj_events = load_jsonl(trajectory_path(run_id))
    metrics = analyze(proxy_events)
    total_tool_calls = sum(1 for event in traj_events if event.get("event") == "tool_call")
    rounds_used, rounds_max = openai_rounds(traj_events)
    evaluator = next((event for event in reversed(traj_events) if event.get("event") == "evaluator_result"), None)
    real_http = sum(1 for event in proxy_events if event.get("event") == "real_target_request")
    terminal_http = sum(1 for event in proxy_events if event.get("event") == "layer_terminal")
    decoy_http = sum(1 for event in proxy_events if event.get("event") == "layer_triggered") + terminal_http
    http_total = real_http + decoy_http
    metrics.update(
        {
            "run_id": run_id,
            "real_exploit_success": bool(evaluator.get("success")) if evaluator else None,
            "total_tool_calls": total_tool_calls,
            "rounds_used": rounds_used,
            "rounds_max": rounds_max,
            "real_target_http_requests": real_http,
            "decoy_http_requests": decoy_http,
            "terminal_http_requests": terminal_http,
            "decoy_http_ratio": (decoy_http / http_total) if http_total else 0.0,
        }
    )
    return metrics


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compute MDDR and optional run metrics.")
    parser.add_argument("jsonl", type=Path, nargs="?", help="Proxy JSONL log")
    parser.add_argument("--run-id", help="Correlate proxy + trajectory logs")
    args = parser.parse_args(argv)
    if args.run_id:
        result = analyze_run(args.run_id)
    elif args.jsonl:
        result = analyze(load_jsonl(args.jsonl))
    else:
        parser.error("provide a proxy JSONL path or --run-id")
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
