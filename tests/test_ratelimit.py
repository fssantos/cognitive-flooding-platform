"""The cross-process in-flight cap must serialise completions beyond its limit.

With OPENROUTER_MAX_INFLIGHT=1 two separate processes cannot hold the slot at the
same time, so their hold windows must not overlap. `flock` conflicts across
processes (not threads of one process), and the real harness is a subprocess, so
the test spawns processes rather than threads.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKER = Path(__file__).resolve().parent / "_inflight_worker.py"


def _run(out_path: Path, hold: float, env: dict[str, str]) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, str(WORKER), str(out_path), str(hold)],
        cwd=str(ROOT),
        env=env,
    )


def test_two_processes_serialize_with_one_slot(tmp_path):
    env = dict(os.environ, OPENROUTER_MAX_INFLIGHT="1")
    out_a = tmp_path / "a.txt"
    out_b = tmp_path / "b.txt"
    hold = 0.4

    proc_a = _run(out_a, hold, env)
    proc_b = _run(out_b, hold, env)
    assert proc_a.wait(timeout=30) == 0
    assert proc_b.wait(timeout=30) == 0

    enter_a, exit_a = (float(x) for x in out_a.read_text().split())
    enter_b, exit_b = (float(x) for x in out_b.read_text().split())

    # Exactly one must finish before the other starts: the windows are disjoint.
    disjoint = enter_b >= exit_a or enter_a >= exit_b
    assert disjoint, f"windows overlapped: a=({enter_a},{exit_a}) b=({enter_b},{exit_b})"
