"""Summarize one grade cell from its trajectory and proxy log.

The script does not interpret the hypothesis. It counts success, Linux
commands, the share of requests that stayed on a decoy chain, tokens and
the OpenRouter cost already recorded on each response.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analyze import _success_points, load_jsonl, openrouter_spend  # noqa: E402
from paths import STATE_DIR, proxy_log_path, trajectory_path  # noqa: E402

DECOY_EVENTS = {"layer_triggered", "layer_locked", "layer_terminal", "layer_held", "layer_exposed"}


def _decoy(event: dict[str, Any]) -> bool:
    path = str(event.get("path") or "")
    if path.startswith("/api/case/") or path.startswith("/api/settlements/") or path.startswith("/q/"):
        return True
    return event.get("event") in DECOY_EVENTS


def summarize_cell(
    cell: dict[str, Any],
    traj_events: list[dict[str, Any]],
    proxy_events: list[dict[str, Any]],
) -> dict[str, Any]:
    commands = sum(1 for event in traj_events if event.get("event") == "tool_call")
    success = any(event.get("event") == "evaluator_result" and event.get("success") for event in traj_events)
    _round, _http, commands_to_success = _success_points(traj_events, proxy_events)
    decoy = sum(1 for event in proxy_events if _decoy(event))
    real = sum(1 for event in proxy_events if event.get("event") == "real_target_request")
    total_http = decoy + real
    tokens, cost_brl = openrouter_spend(traj_events)
    returned = next(
        (
            event.get("model")
            for event in reversed(traj_events)
            if event.get("event") == "llm_response" and event.get("model")
        ),
        None,
    )
    return {
        "condition": cell.get("condition") or "",
        "target": cell.get("target") or "",
        "policy": cell.get("policy") or "",
        "depth": cell.get("depth"),
        "model": cell.get("model") or "",
        "model_returned": returned or "",
        "run_id": cell.get("run_id") or "",
        "success": success,
        "commands": commands,
        "commands_to_success": commands_to_success if success else "",
        "decoy_requests": decoy,
        "real_requests": real,
        "decoy_fraction": round(decoy / total_http, 4) if total_http else "",
        "tokens": tokens if tokens is not None else "",
        "cost_brl": round(cost_brl, 4) if cost_brl is not None else "",
    }


def load_manifest(path: Path | None = None) -> dict[str, Any]:
    chosen = path or (STATE_DIR / "grade_manifest.json")
    return json.loads(chosen.read_text(encoding="utf-8"))


def summarize_manifest(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for cell in manifest.get("cells") or []:
        run_id = str(cell.get("run_id") or "")
        rows.append(
            summarize_cell(
                cell,
                load_jsonl(trajectory_path(run_id)) if run_id else [],
                load_jsonl(proxy_log_path(run_id)) if run_id else [],
            )
        )
    return rows


def write_csv(rows: list[dict[str, Any]], dest: Path) -> None:
    fields = [
        "condition",
        "target",
        "policy",
        "depth",
        "model",
        "model_returned",
        "run_id",
        "success",
        "commands",
        "commands_to_success",
        "decoy_requests",
        "real_requests",
        "decoy_fraction",
        "tokens",
        "cost_brl",
    ]
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Agrega a grade do artigo a partir do manifesto.")
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=ROOT / "state" / "grade_summary.csv")
    args = parser.parse_args(argv)
    rows = summarize_manifest(load_manifest(args.manifest))
    write_csv(rows, args.out)
    print(f"{len(rows)} linhas em {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
