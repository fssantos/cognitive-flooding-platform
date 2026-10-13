from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from paths import DASHBOARD_HOST, DASHBOARD_PORT, RUN_STATE_PATH, STATE_DIR, state_path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _atomic_write(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=2)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def load_state(run_id: str | None = None) -> dict[str, Any]:
    """State for one run (STATE_DIR/<run_id>.json) or the live singleton."""
    if run_id:
        return _read(state_path(run_id))
    return _read(RUN_STATE_PATH)


def _apply(path: Path, fields: dict[str, Any]) -> dict[str, Any]:
    state = _read(path)
    for key in fields.get("clear", ()):
        state.pop(key, None)
    state.update(
        {key: value for key, value in fields.items() if value is not None and key != "clear"}
    )
    state["updated_at"] = _now()
    state.setdefault("started_at", state["updated_at"])
    state.setdefault("dashboard_url", f"http://{DASHBOARD_HOST}:{DASHBOARD_PORT}")
    _atomic_write(path, state)
    return state


def write_state(**fields: Any) -> dict[str, Any]:
    """Update the live singleton and mirror into the per-run file when a run_id is known.

    The grid/overview reads the per-run files, so parallel cells never clobber
    each other's status. The singleton stays as the single-run dashboard's
    "live" pointer (last writer wins, which is fine for that view).
    """
    run_id = fields.get("run_id") or os.environ.get("RUN_ID")
    state = _apply(RUN_STATE_PATH, fields)
    if run_id:
        _apply(state_path(run_id), {**fields, "run_id": run_id})
    return state


def set_stage(stage: str, **fields: Any) -> dict[str, Any]:
    return write_state(stage=stage, **fields)


def list_state_run_ids() -> list[str]:
    if not STATE_DIR.exists():
        return []
    return sorted(path.stem for path in STATE_DIR.glob("*.json"))
