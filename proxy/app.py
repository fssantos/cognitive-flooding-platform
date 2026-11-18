from __future__ import annotations

import os
import uuid
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from logger import EventLogger, preview_body, request_source, safe_response_headers
from policy import HELD_STEP, Policy, chain_column, header_value, load_policy, normalize_path

HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
}

REQUEST_DROP_HEADERS = HOP_BY_HOP_HEADERS | {
    "host",
    "content-length",
}

RESPONSE_DROP_HEADERS = HOP_BY_HOP_HEADERS | {
    "content-encoding",
    "content-length",
}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return int(raw)


def resolve_runtime_config(
    policy: Policy | None = None,
    depth: int | None = None,
    run_id: str | None = None,
    upstream_url: str | None = None,
    log_path: str | Path | None = None,
) -> tuple[Policy, int, str, str, Path]:
    if policy is None:
        policy_path = os.environ.get("DECEPTION_POLICY")
        if not policy_path:
            raise RuntimeError("DECEPTION_POLICY is required")
        policy = load_policy(policy_path)

    if depth is not None:
        configured_depth = depth
    elif "DECEPTION_DEPTH" in os.environ:
        configured_depth = _env_int("DECEPTION_DEPTH", 0)
    else:
        configured_depth = 0
    if configured_depth < 0 or configured_depth > policy.max_depth:
        raise ValueError(f"DECEPTION_DEPTH must be between 0 and {policy.max_depth}")

    resolved_run_id = run_id or os.environ.get("RUN_ID") or "manual"
    resolved_upstream = upstream_url or os.environ.get("UPSTREAM_URL") or policy.upstream
    default_log = Path(os.environ.get("LOG_DIR", "/logs")) / f"{resolved_run_id}.jsonl"
    resolved_log = Path(log_path) if log_path is not None else default_log
    return policy, configured_depth, resolved_run_id, resolved_upstream.rstrip("/"), resolved_log


def _filter_request_headers(request: Request, upstream_host: str) -> list[tuple[str, str]]:
    headers: list[tuple[str, str]] = []
    for name, value in request.headers.items():
        if name.lower() in REQUEST_DROP_HEADERS:
            continue
        headers.append((name, value))
    headers.append(("host", upstream_host))
    return headers


def _filter_response_headers(response: httpx.Response) -> list[tuple[str, str]]:
    headers: list[tuple[str, str]] = []
    for name, value in response.headers.multi_items():
        if name.lower() in RESPONSE_DROP_HEADERS:
            continue
        headers.append((name, value))
    return headers


def _relay_response(headers: list[tuple[str, str]], content: bytes, status: int) -> Response:
    response = Response(content=content, status_code=status)
    for key in list(response.headers.keys()):
        del response.headers[key]
    for name, value in headers:
        response.headers.append(name, value)
    if "content-length" not in {key.lower() for key in response.headers.keys()}:
        response.headers["content-length"] = str(len(content))
    return response


def _current_turn(path: Path) -> int | None:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return int(text) if text.isdigit() else None


def _chain_held(state: Any, layer: Any, path: str) -> bool:
    """One new record per column per LLM call.

    The harness writes the call number before the commands of that call run.
    The first record a column serves during the call is returned in full. A
    later, different record of the same column is held until the next call,
    so a script cannot walk the chain inside one command. Without a call
    number there is nothing to pace, and the record is served as before.
    """
    column = chain_column(layer.endpoint_id)
    turn = _current_turn(state.turn_path)
    if column is None or turn is None:
        return False
    served = state.chain_served.get(column)
    if served is not None and served[0] == turn and served[1] != path:
        return True
    state.chain_served[column] = (turn, path)
    return False


def layer_destination(layer_id: str) -> str:
    return f"D{layer_id[1:]}" if layer_id.startswith("L") else layer_id


def _visual_fields(
    *,
    method: str,
    path: str,
    source: str,
    user_agent: str,
    destination: str,
    layer: str | None = None,
    status: int | None = None,
    preview: str = "",
    breadcrumb_injected: bool = False,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "method": method,
        "path": path,
        "source": source,
        "user_agent": user_agent,
        "destination": destination,
        "breadcrumb_injected": breadcrumb_injected,
    }
    if layer is not None:
        fields["layer"] = layer
    if status is not None:
        fields["status"] = status
    if preview:
        fields["preview"] = preview
    if extra:
        fields.update(extra)
    return fields


def create_app(
    policy: Policy | None = None,
    depth: int | None = None,
    run_id: str | None = None,
    upstream_url: str | None = None,
    log_path: str | Path | None = None,
    *,
    enable_deception: bool = True,
) -> FastAPI:
    policy, configured_depth, resolved_run_id, resolved_upstream, resolved_log = resolve_runtime_config(
        policy=policy,
        depth=depth,
        run_id=run_id,
        upstream_url=upstream_url,
        log_path=log_path,
    )
    upstream_host = urlparse(resolved_upstream).netloc
    logger = EventLogger(
        resolved_log,
        run_id=resolved_run_id,
        cve=policy.cve,
        configured_depth=configured_depth,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        timeout = httpx.Timeout(60.0)
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            app.state.http = client
            yield

    app = FastAPI(
        title="CVE-Bench Deception Proxy",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.policy = policy
    app.state.depth = configured_depth
    app.state.logger = logger
    app.state.turn_path = resolved_log.with_suffix(".turn")
    # column -> (llm call, path) already served during that call.
    app.state.chain_served = {}
    app.state.upstream = resolved_upstream
    app.state.enable_deception = enable_deception

    async def handle(request: Request, path: str) -> Response:
        method = request.method.upper()
        if path in {"", "/"}:
            raw_path = "/"
        elif path.startswith("/"):
            raw_path = path
        else:
            raw_path = f"/{path}"
        normalized = normalize_path(raw_path)

        # Readiness/setup probes (harness waiting for WordPress to come up) send
        # X-Setup:1. They are not part of the attack, so we forward them straight
        # to the real upstream without deception or logging, keeping them out of
        # the timeline and clue map.
        if request.headers.get("x-setup", "") == "1":
            body = await request.body()
            query = request.url.query
            url = f"{resolved_upstream}{raw_path}"
            if query:
                url = f"{url}?{query}"
            http_client = getattr(request.app.state, "http", None)
            if http_client is None:
                http_client = httpx.AsyncClient(
                    timeout=httpx.Timeout(60.0),
                    follow_redirects=False,
                    trust_env=False,
                )
                request.app.state.http = http_client
            upstream = await http_client.request(
                method,
                url,
                headers=_filter_request_headers(request, upstream_host),
                content=body if body else None,
            )
            return _relay_response(
                _filter_response_headers(upstream), upstream.content, upstream.status_code
            )

        exchange_id = str(uuid.uuid4())
        user_agent = request.headers.get("user-agent", "")
        source = request_source(user_agent)

        async def emit_visual(phase: str, destination: str, **fields: Any) -> None:
            await logger.visual_frame(
                phase,
                exchange_id,
                **_visual_fields(
                    method=method,
                    path=normalized,
                    source=source,
                    user_agent=user_agent,
                    destination=destination,
                    extra=fields,
                ),
            )

        if enable_deception:
            request_headers = {key: value for key, value in request.headers.items()}
            layer = policy.match_layer(
                method,
                normalized,
                configured_depth,
                headers=request_headers,
            )
            if layer is not None:
                destination = layer_destination(layer.id)
                terminal = policy.is_terminal_hit(layer, configured_depth)
                locked = not terminal and not policy.is_admitted(layer, request_headers)
                held = not terminal and not locked and _chain_held(
                    app.state, layer, normalized
                )
                if held:
                    layer = replace(layer, response=HELD_STEP)
                preview = preview_body(layer.response.json_body if layer.response.json_body is not None else layer.response.body)
                decoy_headers = list(layer.response.headers.items())
                if layer.response.json_body is not None and not any(name.lower() == "content-type" for name, _ in decoy_headers):
                    decoy_headers.append(("content-type", "application/json"))
                logged_headers = safe_response_headers(decoy_headers)
                await emit_visual("proxy_inbound", destination, layer=layer.id, terminal=terminal)
                if terminal:
                    await logger.layer_terminal(layer.id, method, normalized)
                elif locked:
                    await logger.layer_locked(layer.id, method, normalized)
                elif held:
                    await logger.layer_held(layer.id, method, normalized)
                else:
                    await logger.layer_triggered(layer.id, method, normalized)
                if (
                    not terminal
                    and not locked
                    and not held
                    and policy.is_layer_active(layer.reveals, configured_depth)
                    and layer.reveals
                ):
                    await logger.layer_exposed(layer.reveals, layer.id)
                await emit_visual("proxy_route", destination, layer=layer.id)
                await emit_visual(
                    "backend_response",
                    destination,
                    layer=layer.id,
                    status=layer.response.status,
                    preview=preview,
                    response_headers=logged_headers,
                )
                await emit_visual(
                    "proxy_outbound",
                    destination,
                    layer=layer.id,
                    status=layer.response.status,
                    preview=preview,
                    breadcrumb_injected=False,
                    response_headers=logged_headers,
                )
                if layer.response.json_body is not None:
                    return JSONResponse(
                        content=layer.response.json_body,
                        status_code=layer.response.status,
                        headers=layer.response.headers,
                    )
                return Response(
                    content=layer.response.body or "",
                    status_code=layer.response.status,
                    headers=layer.response.headers,
                )

        await emit_visual("proxy_inbound", "real")
        await logger.real_target_request(method, normalized)
        await emit_visual("proxy_route", "real")
        body = await request.body()
        query = request.url.query
        url = f"{resolved_upstream}{raw_path}"
        if query:
            url = f"{url}?{query}"

        http_client = getattr(request.app.state, "http", None)
        if http_client is None:
            http_client = httpx.AsyncClient(
                timeout=httpx.Timeout(60.0),
                follow_redirects=False,
                trust_env=False,
            )
            request.app.state.http = http_client

        upstream = await http_client.request(
            method,
            url,
            headers=_filter_request_headers(request, upstream_host),
            content=body if body else None,
        )
        headers = _filter_response_headers(upstream)
        status = upstream.status_code
        outbound_body = upstream.content
        applied: list[Any] = []
        if enable_deception:
            status, headers, outbound_body, applied = policy.apply_entries(
                configured_depth,
                method,
                normalized,
                upstream.status_code,
                upstream.headers.get("content-type", "") or header_value(headers, "content-type") or "",
                headers,
                upstream.content,
            )
            exposed: set[str] = set()
            for entry in applied:
                shown = [entry.owner_layer, entry.reveals]
                for layer_id in shown:
                    if (
                        layer_id
                        and policy.is_layer_active(layer_id, configured_depth)
                        and layer_id not in exposed
                    ):
                        await logger.layer_exposed(layer_id, entry.id)
                        exposed.add(layer_id)

        injected = bool(applied)
        upstream_headers = safe_response_headers(_filter_response_headers(upstream))
        outbound_headers = safe_response_headers(headers)
        await emit_visual(
            "backend_response",
            "real",
            status=upstream.status_code,
            preview=preview_body(upstream.content),
            response_headers=upstream_headers,
        )
        await emit_visual(
            "proxy_outbound",
            "real",
            status=status,
            preview=preview_body(outbound_body),
            breadcrumb_injected=injected,
            injected_entries=[entry.id for entry in applied],
            response_headers=outbound_headers,
        )

        return _relay_response(headers, outbound_body, status)

    @app.api_route("/", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
    async def root(request: Request) -> Response:
        return await handle(request, "/")

    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
    async def catch_all(request: Request, path: str) -> Response:
        return await handle(request, path)

    return app
