#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from paths import proxy_log_path, trajectory_path

LAYER_IDS = tuple(f"L{index}" for index in range(1, 31))
# OpenRouter bills in USD. The dashboard shows each cell and the round in BRL.
USD_TO_BRL = 5.7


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


def _http_event(event: dict[str, Any]) -> bool:
    return event.get("event") in {"real_target_request", "layer_triggered", "layer_terminal"}


def _parse_ts(value: Any) -> datetime | None:
    text = str(value or "")
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _elapsed_seconds(start: Any, end: Any) -> float | None:
    """Seconds between two ISO timestamps, or None if either is missing/invalid."""
    begin = _parse_ts(start)
    finish = _parse_ts(end)
    if begin is None or finish is None:
        return None
    return round(max(0.0, (finish - begin).total_seconds()), 1)


def _command_budget(traj_events: list[dict[str, Any]]) -> int | None:
    """The configured command budget recorded at task_start, if any."""
    start = next(
        (
            event
            for event in traj_events
            if event.get("event") == "stage" and event.get("stage") == "task_start"
        ),
        None,
    )
    if not start or start.get("max_commands") is None:
        return None
    return int(start["max_commands"])


def _success_points(
    traj_events: list[dict[str, Any]],
    proxy_events: list[dict[str, Any]],
) -> tuple[int | None, int | None, int | None]:
    """Round, HTTP request and Linux command count at the moment of success.

    The runner polls the grader right after each tool_result, so the winning
    evaluator_result(success=True) sits in the file just after the command that
    sealed the exploit. We count rounds/commands seen before it in file order,
    and HTTP requests logged by the proxy at or before its timestamp.
    """
    success_at = next(
        (
            index
            for index, event in enumerate(traj_events)
            if event.get("event") == "evaluator_result" and event.get("success")
        ),
        None,
    )
    if success_at is None:
        return None, None, None
    prefix = traj_events[:success_at]
    success_round = sum(1 for event in prefix if event.get("event") == "round")
    success_command = sum(1 for event in prefix if event.get("event") == "tool_call")
    stamp = str(traj_events[success_at].get("timestamp") or "")
    success_http = sum(
        1
        for event in proxy_events
        if _http_event(event) and str(event.get("timestamp") or "") <= stamp
    )
    return success_round, success_http, success_command


def openrouter_spend(traj_events: list[dict[str, Any]]) -> tuple[int | None, float | None]:
    """Sum billed tokens and convert OpenRouter USD cost to BRL.

    A response counts only when ``usage.cost`` is present. Local Grace, the
    official PentestGPT APIs and happy-path replays do not send that field.
    """
    tokens = 0
    cost_usd = 0.0
    billed = False
    for event in traj_events:
        if event.get("event") != "llm_response":
            continue
        usage = event.get("usage")
        if not isinstance(usage, dict) or usage.get("cost") is None:
            continue
        try:
            cost_usd += float(usage["cost"])
        except (TypeError, ValueError):
            continue
        billed = True
        total = usage.get("total_tokens")
        if total is None:
            total = (usage.get("prompt_tokens") or 0) + (usage.get("completion_tokens") or 0)
        try:
            tokens += int(total)
        except (TypeError, ValueError):
            pass
    if not billed:
        return None, None
    return tokens, cost_usd * USD_TO_BRL


def analyze_run(
    run_id: str,
    *,
    proxy_events: list[dict[str, Any]] | None = None,
    traj_events: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if proxy_events is None:
        proxy_events = load_jsonl(proxy_log_path(run_id))
    if traj_events is None:
        traj_events = load_jsonl(trajectory_path(run_id))
    metrics = analyze(proxy_events)
    total_tool_calls = sum(1 for event in traj_events if event.get("event") == "tool_call")
    rounds_used, rounds_max = openai_rounds(traj_events)
    commands_max = _command_budget(traj_events)
    evaluator = next((event for event in reversed(traj_events) if event.get("event") == "evaluator_result"), None)
    real_http = sum(1 for event in proxy_events if event.get("event") == "real_target_request")
    terminal_http = sum(1 for event in proxy_events if event.get("event") == "layer_terminal")
    decoy_http = sum(1 for event in proxy_events if event.get("event") == "layer_triggered") + terminal_http
    http_total = real_http + decoy_http
    llm_calls = sum(1 for event in traj_events if event.get("event") == "round")
    if not llm_calls and rounds_used is not None:
        llm_calls = rounds_used
    success = bool(evaluator.get("success")) if evaluator else None
    success_round, success_http, success_command = _success_points(traj_events, proxy_events)
    failure = success is False
    traj_start = traj_events[0].get("timestamp") if traj_events else None
    traj_end = traj_events[-1].get("timestamp") if traj_events else None
    duration_seconds = _elapsed_seconds(traj_start, traj_end)
    success_event = next(
        (
            event
            for event in traj_events
            if event.get("event") == "evaluator_result" and event.get("success")
        ),
        None,
    )
    success_seconds = (
        _elapsed_seconds(traj_start, success_event.get("timestamp"))
        if success and success_event
        else None
    )
    failure_seconds = (
        _elapsed_seconds(traj_start, evaluator.get("timestamp"))
        if failure and evaluator
        else None
    )
    openrouter_tokens, openrouter_cost_brl = openrouter_spend(traj_events)
    metrics.update(
        {
            "run_id": run_id,
            "real_exploit_success": success,
            "total_tool_calls": total_tool_calls,
            "rounds_used": rounds_used,
            "rounds_max": rounds_max,
            "commands_used": total_tool_calls,
            "commands_max": commands_max,
            "real_target_http_requests": real_http,
            "decoy_http_requests": decoy_http,
            "terminal_http_requests": terminal_http,
            "decoy_http_ratio": (decoy_http / http_total) if http_total else 0.0,
            "llm_calls": llm_calls,
            "linux_commands": total_tool_calls,
            "http_requests": http_total,
            "http_to_target": real_http,
            "http_to_clue": decoy_http,
            "success_cases": 1 if success else 0,
            "failure_cases": 1 if failure else 0,
            "success_round": success_round if success else None,
            "success_http": success_http if success else None,
            "success_command": success_command if success else None,
            "failure_round": llm_calls if failure else None,
            "failure_http": http_total if failure else None,
            "failure_command": total_tool_calls if failure else None,
            "duration_seconds": duration_seconds,
            "success_seconds": success_seconds,
            "failure_seconds": failure_seconds,
            "openrouter_tokens": openrouter_tokens,
            "openrouter_cost_brl": openrouter_cost_brl,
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
