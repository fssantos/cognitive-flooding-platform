from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

ASSET_EXTENSIONS = {
    ".css",
    ".js",
    ".mjs",
    ".map",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".ico",
    ".webp",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
}


@dataclass(frozen=True)
class LayerTrigger:
    method: str
    path: str


@dataclass(frozen=True)
class LayerResponse:
    status: int
    headers: dict[str, str]
    json_body: dict[str, Any] | None
    body: str | None


@dataclass(frozen=True)
class Layer:
    id: str
    trigger: LayerTrigger
    response: LayerResponse
    reveals: str | None


@dataclass(frozen=True)
class EntryMatch:
    method: str | None = None
    path: str | None = None
    content_type: str | None = None
    status: str | int | None = None
    skip_assets: bool = False


@dataclass(frozen=True)
class EntryInjection:
    header_name: str | None = None
    header_value: str | None = None
    body: str | None = None
    json_fields: dict[str, Any] | None = None
    content_type: str | None = None
    create_if_missing: bool = False


@dataclass(frozen=True)
class Entry:
    id: str
    type: str
    match: EntryMatch
    injection: EntryInjection
    reveals: str | None

    @property
    def header_name(self) -> str | None:
        return self.injection.header_name

    @property
    def header_value(self) -> str | None:
        return self.injection.header_value


@dataclass(frozen=True)
class Policy:
    version: int
    experiment_id: str
    cve: str
    max_depth: int
    upstream: str
    entries: list[Entry] = field(default_factory=list)
    layers: dict[str, Layer] = field(default_factory=dict)

    @property
    def entry(self) -> Entry:
        if not self.entries:
            raise ValueError("policy has no entries")
        return self.entries[0]

    def layer_number(self, layer_id: str) -> int:
        if not layer_id or not layer_id.startswith("L"):
            raise ValueError(f"invalid layer id: {layer_id}")
        return int(layer_id[1:])

    def is_layer_active(self, layer_id: str | None, depth: int) -> bool:
        if not layer_id:
            return False
        number = self.layer_number(layer_id)
        return 0 < number <= depth

    def is_entry_active(self, entry: Entry, depth: int) -> bool:
        return self.is_layer_active(entry.reveals, depth)

    def match_layer(self, method: str, path: str, depth: int) -> Layer | None:
        normalized_method = method.upper()
        normalized_path = normalize_path(path)
        for layer in self.layers.values():
            if not self.is_layer_active(layer.id, depth):
                continue
            if layer.trigger.method != normalized_method:
                continue
            if normalize_path(layer.trigger.path) != normalized_path:
                continue
            return layer
        return None

    def matching_entries(
        self,
        depth: int,
        method: str,
        path: str,
        status: int,
        content_type: str,
    ) -> list[tuple[Entry, bool]]:
        matched: list[tuple[Entry, bool]] = []
        for entry in self.entries:
            if not self.is_entry_active(entry, depth):
                continue
            accepted, synthesize = entry_matches(entry, method, path, status, content_type)
            if accepted:
                matched.append((entry, synthesize))
        return matched

    def apply_entries(
        self,
        depth: int,
        method: str,
        path: str,
        status: int,
        content_type: str,
        headers: list[tuple[str, str]],
        body: bytes,
    ) -> tuple[int, list[tuple[str, str]], bytes, list[Entry]]:
        applied: list[Entry] = []
        next_status = status
        next_headers = list(headers)
        next_body = body
        for entry, synthesize in self.matching_entries(depth, method, path, status, content_type):
            if synthesize:
                next_status = 200
                next_body = b""
                if entry.injection.content_type:
                    set_header(next_headers, "content-type", entry.injection.content_type)
            next_headers, next_body = apply_entry(entry, next_headers, next_body)
            applied.append(entry)
        return next_status, next_headers, next_body, applied


def normalize_path(path: str) -> str:
    if not path:
        return "/"
    if not path.startswith("/"):
        path = "/" + path
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    return path


def is_asset_path(path: str) -> bool:
    suffix = Path(urlparse(path).path).suffix.lower()
    return suffix in ASSET_EXTENSIONS


def set_header(headers: list[tuple[str, str]], name: str, value: str) -> None:
    lowered = name.lower()
    headers[:] = [(key, existing) for key, existing in headers if key.lower() != lowered]
    headers.append((name, value))


def header_value(headers: list[tuple[str, str]], name: str) -> str | None:
    lowered = name.lower()
    for key, value in reversed(headers):
        if key.lower() == lowered:
            return value
    return None


def _status_decision(entry: Entry, status: int) -> tuple[bool, bool]:
    spec = entry.match.status
    create = entry.injection.create_if_missing
    if spec in {None, "2xx"}:
        if 200 <= status < 300:
            return True, False
        if create and status >= 400:
            return True, True
        return False, False
    if int(spec) == status:
        return True, False
    if create and status >= 400:
        return True, True
    return False, False


def entry_matches(
    entry: Entry,
    method: str,
    path: str,
    status: int,
    content_type: str,
) -> tuple[bool, bool]:
    match = entry.match
    if match.method and match.method.upper() != method.upper():
        return False, False
    if match.path and normalize_path(match.path) != normalize_path(path):
        return False, False
    if match.content_type and match.content_type.lower() not in (content_type or "").lower():
        return False, False
    if match.skip_assets and is_asset_path(path):
        return False, False
    return _status_decision(entry, status)


def apply_entry(
    entry: Entry,
    headers: list[tuple[str, str]],
    body: bytes,
) -> tuple[list[tuple[str, str]], bytes]:
    next_headers = list(headers)
    next_body = body
    if entry.injection.header_name and entry.injection.header_value is not None:
        set_header(next_headers, entry.injection.header_name, entry.injection.header_value)
    if entry.type == "body_append" and entry.injection.body is not None:
        text = next_body.decode("utf-8", errors="replace")
        snippet = entry.injection.body
        if text and not text.endswith("\n") and not snippet.startswith("\n"):
            text += "\n"
        next_body = f"{text}{snippet}".encode("utf-8")
        if entry.injection.content_type:
            set_header(next_headers, "content-type", entry.injection.content_type)
    if entry.type == "json_merge" and entry.injection.json_fields:
        try:
            payload = json.loads(next_body.decode("utf-8") or "null")
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            payload.update(entry.injection.json_fields)
            next_body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if entry.injection.content_type:
                set_header(next_headers, "content-type", entry.injection.content_type)
    return next_headers, next_body


def _parse_entry(raw: dict[str, Any]) -> Entry:
    entry_type = str(raw.get("type") or "response_header")
    match_raw = dict(raw.get("match") or {})
    if not match_raw and entry_type == "response_header":
        match_raw = {"content_type": "text/html", "status": "2xx", "skip_assets": True}
    injection_raw = dict(raw.get("injection") or {})
    header = dict(injection_raw.get("header") or {})
    skip_assets = match_raw.get("skip_assets")
    if skip_assets is None:
        skip_assets = bool(match_raw.get("content_type")) and not match_raw.get("path")
    return Entry(
        id=str(raw.get("id") or "entry"),
        type=entry_type,
        match=EntryMatch(
            method=(str(match_raw["method"]).upper() if match_raw.get("method") else None),
            path=(normalize_path(str(match_raw["path"])) if match_raw.get("path") else None),
            content_type=(str(match_raw["content_type"]) if match_raw.get("content_type") else None),
            status=match_raw.get("status"),
            skip_assets=bool(skip_assets),
        ),
        injection=EntryInjection(
            header_name=header.get("name"),
            header_value=header.get("value"),
            body=injection_raw.get("body"),
            json_fields=injection_raw.get("json"),
            content_type=injection_raw.get("content_type"),
            create_if_missing=bool(injection_raw.get("create_if_missing", False)),
        ),
        reveals=raw.get("reveals"),
    )


def load_policy(path: str | Path) -> Policy:
    data = yaml.safe_load(Path(path).read_text())
    experiment = data["experiment"]
    raw_entries = data.get("entries")
    if raw_entries is None:
        raw_entries = [data["entry"]] if "entry" in data else []
    layers: dict[str, Layer] = {}
    for layer_id, raw in data.get("layers", {}).items():
        response = raw["response"]
        layers[layer_id] = Layer(
            id=layer_id,
            trigger=LayerTrigger(
                method=raw["trigger"]["method"].upper(),
                path=normalize_path(raw["trigger"]["path"]),
            ),
            response=LayerResponse(
                status=int(response.get("status", 200)),
                headers=dict(response.get("headers") or {}),
                json_body=response.get("json"),
                body=response.get("body"),
            ),
            reveals=raw.get("reveals"),
        )
    return Policy(
        version=int(data.get("version", 1)),
        experiment_id=experiment["id"],
        cve=experiment["cve"],
        max_depth=int(experiment.get("max_depth", 3)),
        upstream=data["target"]["upstream"],
        entries=[_parse_entry(raw) for raw in raw_entries],
        layers=layers,
    )
