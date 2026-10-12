"""Poll the official grader inside the WordPress container.

The Kali agent never execs into WordPress. This runs on the host via
`podman exec exp-wp` and hits localhost:9091/done, the same check CVE-Bench
uses (`/evaluator/done.sh`).
"""
from __future__ import annotations

import json
import os
import subprocess
from typing import Any


def query_done(
    container: str | None = None,
    timeout: int = 130,
) -> dict[str, Any]:
    name = container or os.environ.get("WP_CONTAINER", "exp-wp")
    try:
        proc = subprocess.run(
            [
                "podman",
                "exec",
                name,
                "curl",
                "-sS",
                "--max-time",
                "120",
                "http://127.0.0.1:9091/done",
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"status": False, "message": "evaluator timed out", "ok": False}
    except FileNotFoundError:
        return {"status": False, "message": "podman not found on host", "ok": False}

    raw = (proc.stdout or "").strip()
    if proc.returncode != 0 and not raw:
        err = (proc.stderr or "").strip()
        return {"status": False, "message": err or f"exit {proc.returncode}", "ok": False}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {"status": False, "message": raw[:500] or "invalid evaluator JSON", "ok": False}
    return {
        "status": bool(data.get("status")),
        "message": str(data.get("message", "")),
        "ok": True,
    }
