"""Runs the RunCanvasView DOM test (tests/run_canvas_dom.test.mjs) under Node.

It is skipped automatically when Node or jsdom is unavailable, like the Podman
isolation test. To run it, install jsdom somewhere Node can resolve it, e.g.:

    npm install -g jsdom   # or set NODE_PATH to a dir that has jsdom
    pytest tests/test_run_canvas_dom.py -v
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
DOM_TEST = HERE / "run_canvas_dom.test.mjs"


def _has_jsdom() -> bool:
    node = shutil.which("node")
    if not node:
        return False
    probe = subprocess.run(
        [node, "-e", "require.resolve('jsdom')"],
        capture_output=True,
        text=True,
    )
    return probe.returncode == 0


pytestmark = pytest.mark.skipif(
    not _has_jsdom(),
    reason="Node with jsdom is required for the RunCanvasView DOM test",
)


def test_run_canvas_dom():
    result = subprocess.run(
        [shutil.which("node"), str(DOM_TEST)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "DOM TEST OK" in result.stdout
