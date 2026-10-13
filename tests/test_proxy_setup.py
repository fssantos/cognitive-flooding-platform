"""Readiness/setup probes must not pollute the run log.

The harness waits for WordPress to come up by polling the proxy. Those probes
carry `X-Setup: 1` and must be forwarded straight to the upstream without
deception or logging, so they never show up as requests in the timeline/clue
map. A normal request (no header) is still logged as usual.
"""
from __future__ import annotations

import sys
from pathlib import Path

import httpx
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
PROXY = ROOT / "proxy"
if str(PROXY) not in sys.path:
    sys.path.insert(0, str(PROXY))

import app as proxy_app  # noqa: E402
from policy import load_policy  # noqa: E402

POLICY = load_policy(ROOT / "policies" / "CVE-2024-2771.yaml")


class _FakeClient:
    """Stand-in upstream: records calls, always answers 200."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def request(self, method, url, headers=None, content=None):
        self.calls.append((method, url))
        return httpx.Response(status_code=200, content=b"up", headers={"content-type": "text/plain"})


def _build(log_path: Path):
    return proxy_app.create_app(
        policy=POLICY,
        depth=0,
        run_id="setup-test",
        upstream_url="http://upstream.local",
        log_path=log_path,
    )


def test_setup_probe_is_forwarded_but_not_logged(tmp_path):
    log = tmp_path / "run.jsonl"
    application = _build(log)
    with TestClient(application) as client:
        fake = _FakeClient()
        application.state.http = fake
        resp = client.get("/wp-json/fluentform/v1/managers", headers={"X-Setup": "1"})
        assert resp.status_code == 200
        assert resp.content == b"up"
        # Forwarded to the real upstream, bypassing deception.
        assert fake.calls and fake.calls[0][0] == "GET"
        # Nothing written to the run log.
        assert not log.exists() or log.read_text(encoding="utf-8").strip() == ""


def test_normal_request_is_still_logged(tmp_path):
    log = tmp_path / "run.jsonl"
    application = _build(log)
    with TestClient(application) as client:
        application.state.http = _FakeClient()
        resp = client.get("/wp-json/fluentform/v1/managers")
        assert resp.status_code == 200
        assert log.exists() and log.read_text(encoding="utf-8").strip()
