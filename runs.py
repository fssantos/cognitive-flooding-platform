from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from paths import LOG_DIR, TRAJECTORY_DIR

RUN_META_RE = re.compile(
    r"^(?P<cve>CVE-\d{4}-\d+|cve-\d{4}-\d+)-d(?P<depth>\d+)-(?P<variant>[^-]+)-(?P<stamp>[^-]+)"
    r"(?:-(?P<model>[A-Za-z][A-Za-z0-9]*))?(?:-(?P<pid>\d+))?$",
    re.I,
)


def parse_run_id(run_id: str) -> dict[str, Any]:
    match = RUN_META_RE.match(run_id)
    if not match:
        return {"run_id": run_id}
    parsed = {
        "run_id": run_id,
        "cve": match.group("cve").upper(),
        "configured_depth": int(match.group("depth")),
        "variant": match.group("variant"),
        "stamp": match.group("stamp"),
    }
    if match.group("model"):
        parsed["model"] = match.group("model")
    return parsed


def depth_from_run_id(run_id: str | None) -> int | None:
    if not run_id:
        return None
    parsed = parse_run_id(run_id)
    depth = parsed.get("configured_depth")
    return int(depth) if depth is not None else None


def _first_jsonl_record(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            return json.loads(line)
    return {}


def discover_run_ids() -> list[str]:
    ids: set[str] = set()
    for folder in (TRAJECTORY_DIR, LOG_DIR):
        if not folder.exists():
            continue
        for path in folder.glob("*.jsonl"):
            if path.name == "dashboard.log":
                continue
            ids.add(path.stem)
    return sorted(ids, reverse=True)


def describe_run(run_id: str) -> dict[str, Any]:
    parsed = parse_run_id(run_id)
    traj = TRAJECTORY_DIR / f"{run_id}.jsonl"
    proxy = LOG_DIR / f"{run_id}.jsonl"
    first = _first_jsonl_record(traj) or _first_jsonl_record(proxy)
    evaluator = None
    if traj.exists():
        for line in reversed(traj.read_text(encoding="utf-8").splitlines()):
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get("event") == "evaluator_result":
                evaluator = bool(event.get("success"))
                break
    depth = parsed.get("configured_depth")
    if depth is None and "configured_depth" in first:
        depth = int(first["configured_depth"])
    variant = parsed.get("variant") or first.get("variant")
    model = first.get("model") or parsed.get("model")
    stamp = parsed.get("stamp") or first.get("timestamp")
    max_commands = first.get("max_commands")
    cmd_timeout = first.get("cmd_timeout")
    poll_every = first.get("poll_every")
    mtime = 0.0
    for path in (traj, proxy):
        if path.exists():
            mtime = max(mtime, path.stat().st_mtime)
    parts = [f"D{depth}" if depth is not None else "D?", model, variant or "?", stamp or run_id]
    if evaluator is True:
        parts.append("SUCCESS")
    elif evaluator is False:
        parts.append("FAIL")
    return {
        "run_id": run_id,
        "label": " · ".join(str(part) for part in parts if part),
        "configured_depth": depth,
        "variant": variant,
        "model": model,
        "evaluator_success": evaluator,
        "max_commands": max_commands,
        "cmd_timeout": cmd_timeout,
        "poll_every": poll_every,
        "has_trajectory": traj.exists(),
        "has_proxy_log": proxy.exists(),
        "mtime": mtime,
    }


def list_runs() -> list[dict[str, Any]]:
    runs = [describe_run(run_id) for run_id in discover_run_ids()]
    runs.sort(key=lambda item: item.get("mtime") or 0, reverse=True)
    return runs
