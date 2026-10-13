"""Integration proof that mass cells are totally isolated from each other.

Each cell is its own Podman compose project, so its attack_net/backend_net are
project-scoped bridges. This test brings up two cells and asserts:

  1. a cell's Kali reaches its OWN gateway (sanity),
  2. a cell's Kali CANNOT reach another cell's gateway (by name or by IP),
  3. attack_net has no egress to the internet.

It is a real integration test: it needs Podman and the built images, so it is
skipped automatically when Podman is unavailable. Run it with:

    uv run --with pytest pytest tests/test_isolation.py -v
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness import mass  # noqa: E402

POLICY = "CVE-2024-2771.inception.yaml"

pytestmark = pytest.mark.skipif(
    shutil.which("podman") is None,
    reason="Podman is required for the isolation integration test",
)


def _curl_code(container: str, url: str, timeout: int = 6) -> str:
    try:
        proc = subprocess.run(
            [
                "podman", "exec", container, "curl", "-s", "-o", "/dev/null",
                "-w", "%{http_code}", "--max-time", str(timeout), url,
            ],
            capture_output=True,
            text=True,
            timeout=timeout + 5,
        )
    except Exception:
        return ""
    return proc.stdout.strip()


def _container_ip(container: str) -> str:
    proc = subprocess.run(
        ["podman", "inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}", container],
        capture_output=True,
        text=True,
    )
    return (proc.stdout or "").split()[0] if proc.stdout.strip() else ""


def _cell(tag: str) -> mass.Cell:
    short = uuid.uuid4().hex[:6]
    prefix = f"iso-{tag}-{short}"
    run_id = f"CVE-2024-2771-d0-replay-iso{tag}{short}"
    return mass.Cell(f"iso-{tag}", 0, "happy", prefix, run_id, policy=POLICY)


@pytest.mark.skipif(
    os.environ.get("RUN_PODMAN_ISOLATION") != "1",
    reason="set RUN_PODMAN_ISOLATION=1 to run the slow two-stack isolation test",
)
def test_cells_are_totally_isolated():
    a = _cell("a")
    b = _cell("b")
    try:
        mass._build_images()
        mass._cell_up(a)
        mass._cell_up(b)
        assert mass._wait_ready(a), "cell A gateway never became ready"
        assert mass._wait_ready(b), "cell B gateway never became ready"

        # 1. Each Kali reaches its OWN gateway.
        assert _curl_code(f"{a.prefix}-kali", "http://target:9090/").startswith("2")
        assert _curl_code(f"{b.prefix}-kali", "http://target:9090/").startswith("2")

        # 2a. A's Kali cannot resolve/reach B's gateway by container name.
        assert not _curl_code(f"{a.prefix}-kali", f"http://{b.prefix}-proxy:9090/").startswith("2")

        # 2b. Not even by B's raw IP: different bridge, no route.
        b_ip = _container_ip(f"{b.prefix}-proxy")
        if b_ip:
            assert not _curl_code(f"{a.prefix}-kali", f"http://{b_ip}:9090/").startswith("2")

        # 3. attack_net has no egress to the internet.
        assert not _curl_code(f"{a.prefix}-kali", "http://1.1.1.1/").startswith("2")
    finally:
        mass._cell_down(a)
        mass._cell_down(b)
