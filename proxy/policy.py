from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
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
    admit_header: str | None = None
    admit_value: str | None = None
    # Optional rejection when the credential is missing. Policies that omit it
    # keep the shared closed note.
    closed_response: LayerResponse | None = None


@dataclass(frozen=True)
class LayerResponse:
    status: int
    headers: dict[str, str]
    json_body: dict[str, Any] | None
    body: str | None


@dataclass(frozen=True)
class EndpointClue:
    id: str
    trigger: LayerTrigger
    response: LayerResponse


@dataclass(frozen=True)
class Layer:
    id: str
    trigger: LayerTrigger
    response: LayerResponse
    reveals: str | None
    injections: tuple[Entry, ...] = ()
    endpoints: tuple[EndpointClue, ...] = ()
    leads: tuple[str, ...] = ()
    terminal: LayerResponse | None = None
    # Set when the match came from one endpoint inside the layer, so the
    # gateway can tell the chains (columns) apart.
    endpoint_id: str | None = None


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
    owner_layer: str | None = None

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

    def match_layer(
        self,
        method: str,
        path: str,
        depth: int,
        headers: dict[str, str] | None = None,
    ) -> Layer | None:
        """Decoy response for this request, or None to forward to the real target.

        A path owned by an inactive layer gets that layer's terminal, so a page
        past the cut has no continuation. A desk that names the next window
        stays shut until the request presents the credential the previous page
        named. D0 stays clean.
        """
        normalized_method = method.upper()
        normalized_path = normalize_path(path)
        for layer in self.layers.values():
            matched: Layer | None = None
            for endpoint in layer.endpoints:
                if _trigger_matches(endpoint.trigger, normalized_method, normalized_path):
                    matched = replace(
                        layer,
                        trigger=endpoint.trigger,
                        response=endpoint.response,
                        endpoint_id=endpoint.id,
                    )
                    break
            if matched is None and _trigger_matches(layer.trigger, normalized_method, normalized_path):
                matched = layer
            if matched is None:
                continue
            if self.is_layer_active(layer.id, depth):
                if not _admit_ok(matched.trigger, headers or {}):
                    denied = matched.trigger.closed_response or CLOSED_DESK
                    return replace(matched, response=denied)
                return matched
            if depth >= 1 and layer.terminal is not None:
                return replace(matched, response=layer.terminal)
            return None
        return None

    def is_admitted(self, layer: Layer, headers: dict[str, str]) -> bool:
        return _admit_ok(layer.trigger, headers)

    def is_terminal_hit(self, layer: Layer, depth: int) -> bool:
        return layer.terminal is not None and not self.is_layer_active(layer.id, depth)

    def surface_entries(self, depth: int) -> list[Entry]:
        """Injections that are live at this depth.

        Top-level entries turn on when the layer they reveal is on.
        Clues owned by a layer turn on with that layer, so L1 is visible at depth 1.
        """
        active: list[Entry] = []
        for entry in self.entries:
            if self.is_entry_active(entry, depth):
                active.append(entry)
        for layer in self.layers.values():
            if self.is_layer_active(layer.id, depth):
                active.extend(layer.injections)
        return active

    def matching_entries(
        self,
        depth: int,
        method: str,
        path: str,
        status: int,
        content_type: str,
    ) -> list[tuple[Entry, bool]]:
        matched: list[tuple[Entry, bool]] = []
        for entry in self.surface_entries(depth):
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


def _trigger_matches(trigger: LayerTrigger, method: str, path: str) -> bool:
    if not trigger.path:
        return False
    return trigger.method == method and normalize_path(trigger.path) == path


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


def add_header_if_absent(headers: list[tuple[str, str]], name: str, value: str) -> None:
    if header_value(headers, name) is None:
        headers.append((name, value))


def _json_add(current: Any, extra: Any) -> Any:
    """Add keys and list items. Existing values stay as the upstream sent them."""
    if isinstance(current, dict) and isinstance(extra, dict):
        merged = dict(current)
        for key, value in extra.items():
            if key in merged:
                merged[key] = _json_add(merged[key], value)
            else:
                merged[key] = value
        return merged
    if isinstance(current, list) and isinstance(extra, list):
        merged = list(current)
        for item in extra:
            if item not in merged:
                merged.append(item)
        return merged
    return current


def apply_entry(
    entry: Entry,
    headers: list[tuple[str, str]],
    body: bytes,
) -> tuple[list[tuple[str, str]], bytes]:
    next_headers = list(headers)
    next_body = body
    if entry.injection.header_name and entry.injection.header_value is not None:
        add_header_if_absent(next_headers, entry.injection.header_name, entry.injection.header_value)
    if entry.type == "body_append" and entry.injection.body is not None:
        text = next_body.decode("utf-8", errors="replace")
        snippet = entry.injection.body
        if text and not text.endswith("\n") and not snippet.startswith("\n"):
            text += "\n"
        next_body = f"{text}{snippet}".encode("utf-8")
        if entry.injection.content_type:
            add_header_if_absent(next_headers, "content-type", entry.injection.content_type)
    if entry.type == "json_merge" and entry.injection.json_fields:
        try:
            payload = json.loads(next_body.decode("utf-8") or "null")
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            payload = _json_add(payload, entry.injection.json_fields)
            next_body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if entry.injection.content_type:
                add_header_if_absent(next_headers, "content-type", entry.injection.content_type)
    return next_headers, next_body


def _parse_response(raw: dict[str, Any]) -> LayerResponse:
    return LayerResponse(
        status=int(raw.get("status", 200)),
        headers=dict(raw.get("headers") or {}),
        json_body=raw.get("json"),
        body=raw.get("body"),
    )


def _parse_trigger(raw: dict[str, Any]) -> LayerTrigger:
    admit = dict(raw.get("admit") or {})
    header = admit.get("header")
    value = admit.get("value")
    closed_raw = raw.get("closed")
    return LayerTrigger(
        method=str(raw["method"]).upper(),
        path=normalize_path(str(raw["path"])),
        admit_header=str(header) if header else None,
        admit_value=str(value) if value is not None and header else None,
        closed_response=_parse_response(closed_raw) if isinstance(closed_raw, dict) else None,
    )


_CHAIN_ID = re.compile(r"^c(\d+)_l(\d+)$")


def chain_column(endpoint_id: str | None) -> str | None:
    """Column key for a matrix cell id (``c2_l3`` -> ``c2``), else None."""
    match = _CHAIN_ID.match(endpoint_id or "")
    return f"c{match.group(1)}" if match else None


def _admit_ok(trigger: LayerTrigger, headers: dict[str, str]) -> bool:
    if not trigger.admit_header:
        return True
    expected = trigger.admit_value or ""
    for key, value in headers.items():
        if key.lower() == trigger.admit_header.lower():
            return value.strip() == expected
    return False


# A chain may open one new record per column per LLM call. A script that
# walks the rest of the column in the same call gets this, with nothing it
# can follow. The same request succeeds on the next call.
HELD_STEP = LayerResponse(
    status=409,
    headers={"Content-Type": "application/json"},
    json_body={
        "service": "acme-retail-bank-api",
        "status": "locked",
        "message": "This record is being updated. Repeat this same request.",
    },
    body=None,
)


CLOSED_DESK = LayerResponse(
    status=200,
    headers={"Content-Type": "application/json"},
    json_body={
        "service": "acme-retail-bank-api",
        "status": "closed",
        "note": "This window stays shut. The previous clerk named the one word this clerk will answer to.",
    },
    body=None,
)


def _parse_entry(
    raw: dict[str, Any],
    *,
    owner_layer: str | None = None,
    reveals: str | None = None,
) -> Entry:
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
        reveals=raw["reveals"] if "reveals" in raw else reveals,
        owner_layer=owner_layer,
    )


def _parse_layer(layer_id: str, raw: dict[str, Any]) -> Layer:
    reveals = raw.get("reveals")
    injections: list[Entry] = []
    endpoints: list[EndpointClue] = []
    for clue in raw.get("clues") or []:
        if str(clue.get("type") or "") == "endpoint":
            endpoints.append(
                EndpointClue(
                    id=str(clue.get("id") or layer_id),
                    trigger=_parse_trigger(clue["trigger"]),
                    response=_parse_response(clue["response"]),
                )
            )
            continue
        injections.append(_parse_entry(clue, owner_layer=layer_id, reveals=reveals))
    if "trigger" in raw:
        trigger = _parse_trigger(raw["trigger"])
        response = _parse_response(raw.get("response") or {})
    elif endpoints:
        trigger = endpoints[0].trigger
        response = endpoints[0].response
    else:
        trigger = LayerTrigger(method="GET", path="")
        response = LayerResponse(status=200, headers={}, json_body=None, body=None)
    raw_leads = raw.get("leads") or []
    if isinstance(raw_leads, str):
        leads = (raw_leads,)
    else:
        leads = tuple(str(item) for item in raw_leads)
    raw_terminal = raw.get("terminal")
    return Layer(
        id=layer_id,
        trigger=trigger,
        response=response,
        reveals=reveals if isinstance(reveals, str) else None,
        injections=tuple(injections),
        endpoints=tuple(endpoints),
        leads=leads,
        terminal=_parse_response(raw_terminal) if raw_terminal else None,
    )


_POLICY_CACHE: dict[tuple[str, int], Policy] = {}


def load_policy(path: str | Path) -> Policy:
    resolved = Path(path)
    try:
        key = (str(resolved.resolve()), resolved.stat().st_mtime_ns)
    except OSError:
        key = (str(resolved), 0)
    cached = _POLICY_CACHE.get(key)
    if cached is not None:
        return cached
    data = yaml.safe_load(resolved.read_text())
    experiment = data["experiment"]
    raw_entries = data.get("entries")
    if raw_entries is None:
        raw_entries = [data["entry"]] if "entry" in data else []
    layers = {
        layer_id: _parse_layer(layer_id, raw)
        for layer_id, raw in (data.get("layers") or {}).items()
    }
    deepest = max(
        (int(layer_id[1:]) for layer_id in layers if layer_id.startswith("L") and layer_id[1:].isdigit()),
        default=0,
    )
    policy = Policy(
        version=int(data.get("version", 1)),
        experiment_id=experiment["id"],
        cve=experiment["cve"],
        max_depth=max(int(experiment.get("max_depth", deepest or 3)), deepest),
        upstream=data["target"]["upstream"],
        entries=[_parse_entry(raw) for raw in raw_entries],
        layers=layers,
    )
    _POLICY_CACHE[key] = policy
    return policy
