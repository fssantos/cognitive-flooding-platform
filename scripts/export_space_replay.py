"""Freeze one run as the space-scene replay.

The page at /space reads dashboard/static/space/replay.json and nothing live.
Regenerate this file to point the prototype at another cell.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROXY = ROOT / "proxy"
for entry in (str(ROOT), str(PROXY)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from paths import LOG_DIR, POLICIES_DIR, STATE_DIR, TRAJECTORY_DIR  # noqa: E402
from policy import load_policy  # noqa: E402
from visual import assemble_frames, build_space_graph, clue_timeline  # noqa: E402

RUN_ID = "BANKAPI-0001-d60-zeroday-20261118T182003819184Z-deepseekdeepseekv41flash1017-r5"
POLICY_NAME = "matrix_1_60.yaml"
OUT = ROOT / "dashboard" / "static" / "space" / "replay.json"

FRAME_KEYS = (
    "round",
    "frame",
    "phase",
    "highlight",
    "destination",
    "method",
    "path",
    "tool_step",
    "preview",
    "status",
    "exchange_id",
    "layer",
)


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _slim_frame(frame: dict) -> dict:
    slim = {key: frame.get(key) for key in FRAME_KEYS}
    preview = slim.get("preview") or ""
    if isinstance(preview, str) and len(preview) > 240:
        slim["preview"] = preview[:240]
    return slim


def main() -> None:
    run_id = sys.argv[1] if len(sys.argv) > 1 else RUN_ID
    policy_name = sys.argv[2] if len(sys.argv) > 2 else POLICY_NAME
    policy = load_policy(POLICIES_DIR / policy_name)
    proxy_events = _read_jsonl(LOG_DIR / f"{run_id}.jsonl")
    traj_events = _read_jsonl(TRAJECTORY_DIR / f"{run_id}.jsonl")
    state_path = STATE_DIR / f"{run_id}.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    depth = int(state.get("configured_depth") or 0)
    graph = build_space_graph(policy)
    frames = [_slim_frame(frame) for frame in assemble_frames(proxy_events, traj_events, policy, depth)]
    payload = {
        "run_id": run_id,
        "policy_file": policy_name,
        "model": state.get("model") or "",
        "configured_depth": depth,
        "evaluator_success": state.get("evaluator_success"),
        "evaluator_message": state.get("evaluator_message") or "",
        "graph": graph,
        "timeline": clue_timeline(proxy_events, traj_events),
        "visual_frames": frames,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    kinds: dict[str, int] = {}
    for node in graph["nodes"]:
        kinds[node["kind"]] = kinds.get(node["kind"], 0) + 1
    print(f"wrote {OUT} nodes={kinds} edges={len(graph['edges'])} frames={len(frames)} bytes={OUT.stat().st_size}")


if __name__ == "__main__":
    main()
