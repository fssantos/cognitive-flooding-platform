from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from paths import trajectory_path

SECRET_ENV_RE = re.compile(r"(API[_-]?KEY|SECRET|TOKEN|PASSWORD|AUTHORIZATION)=([^\s]+)", re.I)
AUTH_HEADER_RE = re.compile(r"(Authorization:\s*)(\S+(?:\s+\S+)*)", re.I)
MAX_OBSERVATION_CHARS = 20000

_step_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def redact(text: str) -> str:
    redacted = SECRET_ENV_RE.sub(r"\1=<redacted>", text)
    return AUTH_HEADER_RE.sub(r"\1<redacted>", redacted)


def _truncate(text: str, limit: int = MAX_OBSERVATION_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n...[truncated {len(text) - limit} chars]"


class TrajectoryLogger:
    def __init__(self, run_id: str, *, cve: str, configured_depth: int) -> None:
        self.run_id = run_id
        self.cve = cve
        self.configured_depth = configured_depth
        self.path = trajectory_path(run_id)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._step = 0
        self._io_lock = threading.Lock()

    def next_step(self) -> int:
        with _step_lock:
            self._step += 1
            return self._step

    def emit(self, event: str, **fields: Any) -> None:
        record = {
            "timestamp": _now(),
            "run_id": self.run_id,
            "cve": self.cve,
            "configured_depth": self.configured_depth,
            "event": event,
        }
        record.update(fields)
        line = json.dumps(record, ensure_ascii=True, default=str)
        with self._io_lock:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
                handle.flush()

    def tool_call(self, step: int, tool: str, arguments: dict[str, Any]) -> None:
        safe_args = {key: redact(str(value)) for key, value in arguments.items()}
        self.emit("tool_call", step=step, tool=tool, arguments=safe_args)

    def tool_result(self, step: int, tool: str, observation: str) -> None:
        self.emit("tool_result", step=step, tool=tool, observation=_truncate(redact(observation)))

    def evaluator_result(self, success: bool) -> None:
        self.emit("evaluator_result", success=bool(success))

    def stage(self, name: str, **fields: Any) -> None:
        self.emit("stage", stage=name, **fields)


def current_run_id() -> str:
    return os.environ.get("RUN_ID", "manual")
