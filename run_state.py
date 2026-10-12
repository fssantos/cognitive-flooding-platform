from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from paths import DASHBOARD_HOST, DASHBOARD_PORT, RUN_STATE_PATH


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_state() -> dict[str, Any]:
    if not RUN_STATE_PATH.exists():
        return {}
    return json.loads(RUN_STATE_PATH.read_text(encoding="utf-8"))


def write_state(**fields: Any) -> dict[str, Any]:
    state = load_state()
    for key in fields.pop("clear", ()):
        state.pop(key, None)
    state.update({key: value for key, value in fields.items() if value is not None})
    state["updated_at"] = _now()
    if "started_at" not in state:
        state["started_at"] = state["updated_at"]
    state.setdefault("dashboard_url", f"http://{DASHBOARD_HOST}:{DASHBOARD_PORT}")
    RUN_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    RUN_STATE_PATH.write_text(json.dumps(state, indent=2), encoding="utf-8")
    return state


def set_stage(stage: str, **fields: Any) -> dict[str, Any]:
    return write_state(stage=stage, **fields)
