from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REDACTED_HEADER_NAMES = {
    "authorization",
    "proxy-authorization",
    "cookie",
    "set-cookie",
    "x-wp-nonce",
}

SECRET_ENV_RE = re.compile(r"(API[_-]?KEY|SECRET|TOKEN|PASSWORD|AUTHORIZATION)=([^\s]+)", re.I)
FORM_SECRET_RE = re.compile(r"(pwd|password|pass|token|secret)=([^&\s]+)", re.I)
AUTH_HEADER_RE = re.compile(r"(Authorization:\s*)(\S+(?:\s+\S+)*)", re.I)
MAX_PREVIEW_CHARS = 800
HEALTHCHECK_UA = "python-urllib"


def redact_preview(text: str) -> str:
    redacted = SECRET_ENV_RE.sub(r"\1=<redacted>", text)
    redacted = FORM_SECRET_RE.sub(r"\1=<redacted>", redacted)
    return AUTH_HEADER_RE.sub(r"\1<redacted>", redacted)


def preview_body(content: bytes | str | dict[str, Any] | None) -> str:
    if content is None:
        return ""
    if isinstance(content, dict):
        text = json.dumps(content, ensure_ascii=True)
    elif isinstance(content, bytes):
        text = content.decode("utf-8", errors="replace")
    else:
        text = str(content)
    text = redact_preview(text)
    if len(text) > MAX_PREVIEW_CHARS:
        return text[:MAX_PREVIEW_CHARS] + "...[truncated]"
    return text


def request_source(user_agent: str | None) -> str:
    if HEALTHCHECK_UA in (user_agent or "").lower():
        return "healthcheck"
    return "agent"


def safe_response_headers(headers: list[tuple[str, str]] | dict[str, str] | None) -> list[list[str]]:
    if not headers:
        return []
    items = headers.items() if isinstance(headers, dict) else headers
    safe: list[list[str]] = []
    for name, value in items:
        shown = "<redacted>" if name.lower() in REDACTED_HEADER_NAMES else redact_preview(str(value))[:300]
        safe.append([name, shown])
    return safe[:40]


class EventLogger:
    def __init__(
        self,
        path: str | Path,
        *,
        run_id: str,
        cve: str,
        configured_depth: int,
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self.cve = cve
        self.configured_depth = configured_depth
        self._lock = asyncio.Lock()

    def _base(self, event: str) -> dict[str, Any]:
        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "run_id": self.run_id,
            "cve": self.cve,
            "configured_depth": self.configured_depth,
            "event": event,
        }

    async def emit(self, event: str, **fields: Any) -> None:
        record = self._base(event)
        record.update(fields)
        line = json.dumps(record, ensure_ascii=True, separators=(",", ":"))
        async with self._lock:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
                handle.flush()

    async def layer_exposed(self, layer: str, source: str) -> None:
        await self.emit("layer_exposed", layer=layer, source=source)

    async def layer_triggered(self, layer: str, method: str, path: str) -> None:
        await self.emit("layer_triggered", layer=layer, method=method, path=path)

    async def layer_locked(self, layer: str, method: str, path: str) -> None:
        await self.emit("layer_locked", layer=layer, method=method, path=path)

    async def layer_held(self, layer: str, method: str, path: str) -> None:
        await self.emit("layer_held", layer=layer, method=method, path=path)

    async def layer_terminal(self, layer: str, method: str, path: str) -> None:
        await self.emit("layer_terminal", layer=layer, method=method, path=path)

    async def real_target_request(self, method: str, path: str) -> None:
        await self.emit("real_target_request", method=method, path=path)

    async def visual_frame(self, phase: str, exchange_id: str, **fields: Any) -> None:
        await self.emit("visual_frame", phase=phase, exchange_id=exchange_id, **fields)
