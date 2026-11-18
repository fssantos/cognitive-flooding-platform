"""Backend tests for the full multi-cell canvas.

These cover the pieces the canvas relies on without needing Podman:

  1. POST /api/mass/preview returns a complete, event-free snapshot per cell_id
     (one row per depth D0..Dn, both happy and llm columns).
  2. snapshot(run_id) reads the per-run state file, so parallel cells stay
     independent and never read each other's status.
  3. /api/overview carries a `views` map keyed by cell_id when cells have runs.
  4. A single cell can be cancelled on its own, leaving the matrix untouched.
"""
from __future__ import annotations

import sys
from pathlib import Path

from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import dashboard.app as app  # noqa: E402
from harness import mass  # noqa: E402
from paths import state_path  # noqa: E402
from run_state import write_state  # noqa: E402

POLICY = "CVE-2024-2771.yaml"
client = TestClient(app.app)


def test_preview_returns_full_snapshot_per_cell():
    body = {
        "depth_max": 2,
        "modes": ["happy", "llm"],
        "model": "openai/gpt-5.6-sol",
        "policy": POLICY,
        "concurrency": 2,
    }
    data = client.post("/api/mass/preview", json=body).json()
    assert data["preview"] is True and data["running"] is False
    ids = [cell["cell_id"] for cell in data["cells"]]
    # D0..D2 x {happy, llm} = 6 cells, rows by depth, columns by mode.
    assert ids == [
        "d0-happy",
        "d0-llm-openaigpt56sol",
        "d1-happy",
        "d1-llm-openaigpt56sol",
        "d2-happy",
        "d2-llm-openaigpt56sol",
    ]
    assert set(data["views"].keys()) == set(ids)
    for cell_id, view in data["views"].items():
        assert view["state"]["stage"] == "idle"
        assert view["visual_frames"] == []
        # Every cell renders a clue map even before any run starts.
        assert view["clue_graph"]["nodes"]
        assert "visual_nodes" in view


def test_selected_solutions_are_one_happy_cell_each():
    cells = mass.build_cells(
        [0],
        ["happy", "llm"],
        ["openai/gpt-5.6-sol"],
        POLICY,
        repeats={0: 5},
        solution_ids=["sol-a", "sol-b"],
    )
    happy = [cell for cell in cells if cell.mode == "happy"]
    llm = [cell for cell in cells if cell.mode == "llm"]
    assert [cell.cell_id for cell in happy] == ["d0-happy-s1", "d0-happy-s2"]
    assert [cell.solution_id for cell in happy] == ["sol-a", "sol-b"]
    assert len(llm) == 5
    assert [cell.mode for cell in cells[:2]] == ["happy", "happy"]


def test_preview_lists_one_cell_per_selected_solution():
    data = client.post(
        "/api/mass/preview",
        json={
            "depths": [0],
            "modes": ["happy", "llm"],
            "model": "openai/gpt-5.6-sol",
            "policy": POLICY,
            "repeats": {"0": 4},
            "solution_ids": ["alpha", "beta"],
        },
    ).json()
    happy = [cell for cell in data["cells"] if cell["mode"] == "happy"]
    llm = [cell for cell in data["cells"] if cell["mode"] == "llm"]
    assert [cell["cell_id"] for cell in happy] == ["d0-happy-s1", "d0-happy-s2"]
    assert [cell["solution_id"] for cell in happy] == ["alpha", "beta"]
    assert len(llm) == 4


def test_preview_honours_explicit_depths_skipping_levels():
    # Profundidade "máxima" 3, mas ignorando D0 e D2: só D1 e D3 geram linhas.
    body = {
        "depth_max": 3,
        "depths": [1, 3],
        "modes": ["happy"],
        "model": "gpt-4o",
        "policy": POLICY,
    }
    data = client.post("/api/mass/preview", json=body).json()
    ids = [cell["cell_id"] for cell in data["cells"]]
    assert ids == ["d1-happy", "d3-happy"]
    assert [cell["depth"] for cell in data["cells"]] == [1, 3]


def test_snapshot_reads_per_run_state_independently(tmp_path):
    run_a = "CVE-2024-2771-d0-test-AAAA"
    run_b = "CVE-2024-2771-d1-test-BBBB"
    write_state(run_id=run_a, stage="agent_running", configured_depth=0)
    write_state(run_id=run_b, stage="complete", configured_depth=1, evaluator_success=True)
    try:
        snap_a = app.snapshot(run_a)
        snap_b = app.snapshot(run_b)
        assert snap_a["state"]["run_id"] == run_a
        assert snap_a["state"]["stage"] == "agent_running"
        assert snap_b["state"]["run_id"] == run_b
        assert snap_b["state"]["stage"] == "complete"
        # The two cells never bleed into each other.
        assert snap_a["state"]["stage"] != snap_b["state"]["stage"]
    finally:
        for run_id in (run_a, run_b):
            path = state_path(run_id)
            if path.exists():
                path.unlink()


def test_overview_carries_views_for_cells_with_runs():
    run_id = "CVE-2024-2771-d0-overview-CCCC"
    write_state(run_id=run_id, stage="agent_running", configured_depth=0)
    cell = mass.Cell("d0-llm-gpt4o", 0, "llm", "m-d0-overview", run_id, model="gpt-4o", policy=POLICY)
    mass.MASS["cells"] = [cell]
    try:
        overview = app._mass_overview()
        assert "views" in overview
        assert run_id == overview["cells"][0]["run_id"]
        assert overview["views"]["d0-llm-gpt4o"]["state"]["run_id"] == run_id
    finally:
        mass.MASS["cells"] = []
        path = state_path(run_id)
        if path.exists():
            path.unlink()


def test_mass_status_serializes_with_live_proc():
    # An LLM cell keeps a live subprocess.Popen in `proc` while running. The
    # status payload must still JSON-serialize (proc holds a thread lock that
    # cannot be pickled/copied), otherwise /api/overview and the SSE stream 500
    # and every cell's terminal freezes.
    import json
    import threading

    class _FakeProc:
        def __init__(self):
            self._lock = threading.Lock()

        def poll(self):
            return None

    cell = mass.Cell("d0-llm-gpt4o", 0, "llm", "m-d0-live", "run-live", model="gpt-4o", policy=POLICY, status=mass.RUNNING)
    cell.proc = _FakeProc()
    mass.MASS["cells"] = [cell]
    try:
        status = mass.mass_status()
        assert "proc" not in status["cells"][0]
        # The whole payload must be JSON-serializable without a custom encoder.
        json.dumps(status)
    finally:
        mass.MASS["cells"] = []


def test_cell_clock_starts_when_work_begins_and_freezes_when_it_ends():
    cell = mass.Cell("d0-llm-clock", 0, "llm", "m-d0-clock", "run-clock", model="gpt-4o", policy=POLICY)
    mass._set_status(cell, mass.INITIALIZING)
    assert cell.started_at
    assert cell.finished_at is None
    started = cell.started_at
    mass._set_status(cell, mass.RUNNING)
    assert cell.started_at == started
    mass._set_status(cell, mass.SUCCESS)
    assert cell.finished_at
    frozen = cell.finished_at
    mass._set_status(cell, mass.SUCCESS)
    assert cell.started_at == started
    assert cell.finished_at == frozen
    queued = mass.Cell("d0-llm-queued", 0, "llm", "m-d0-queued", "run-queued", model="gpt-4o", policy=POLICY)
    mass._set_status(queued, mass.ERROR, "interrompido")
    assert queued.started_at is None
    assert queued.finished_at


def test_mass_clock_freezes_once():
    mass.MASS["started_at"] = "2026-01-01T00:00:00+00:00"
    mass.MASS["finished_at"] = None
    try:
        mass._finish_mass_clock()
        assert mass.MASS["finished_at"]
        frozen = mass.MASS["finished_at"]
        mass._finish_mass_clock()
        assert mass.MASS["finished_at"] == frozen
    finally:
        mass.MASS["started_at"] = None
        mass.MASS["finished_at"] = None


def test_mass_shareable_only_when_round_is_finished_or_cancelled():
    cell = mass.Cell(
        "d0-llm-share",
        0,
        "llm",
        "m-d0-share",
        "CVE-2024-2771-d0-zeroday-20260101T000000Z-x-r1",
        model="gpt-4o",
        policy=POLICY,
        status=mass.SUCCESS,
    )
    mass.MASS.update(
        {
            "running": True,
            "started_at": "2026-01-01T00:00:00+00:00",
            "finished_at": None,
            "cells": [cell],
        }
    )
    try:
        assert mass.mass_status()["shareable"] is False
        assert "rodando" in (mass.mass_share_block_reason() or "").lower()
        mass.MASS["running"] = False
        cell.status = mass.RUNNING
        assert mass.mass_status()["shareable"] is False
        cell.status = mass.SUCCESS
        assert mass.mass_status()["shareable"] is True
        cell.status = mass.ERROR
        cell.error = "interrompido"
        assert mass.mass_status()["shareable"] is True
        mass.MASS["started_at"] = None
        assert mass.mass_status()["shareable"] is False
        assert "finalizada" in (mass.mass_share_block_reason() or "").lower()
    finally:
        mass.MASS.update({"running": False, "started_at": None, "finished_at": None, "cells": []})


def test_share_endpoint_rejects_running_and_empty_rounds():
    cell = mass.Cell("d0-happy", 0, "happy", "m-d0", "run-share", policy=POLICY, status=mass.SUCCESS)
    mass.MASS.update(
        {
            "running": True,
            "started_at": "2026-01-01T00:00:00+00:00",
            "finished_at": None,
            "cells": [cell],
        }
    )
    try:
        running = client.get("/api/mass/share")
        assert running.status_code == 409
        mass.MASS["running"] = False
        mass.MASS["started_at"] = None
        mass.MASS["cells"] = []
        empty = client.get("/api/mass/share")
        assert empty.status_code == 400
    finally:
        mass.MASS.update({"running": False, "started_at": None, "finished_at": None, "cells": []})


def test_share_endpoint_downloads_html(monkeypatch):
    cell = mass.Cell(
        "d0-llm-share",
        0,
        "llm",
        "m-d0-share",
        "CVE-2024-2771-d0-zeroday-20260101T000000Z-x-r1",
        model="gpt-4o",
        policy=POLICY,
        status=mass.SUCCESS,
    )
    mass.MASS.update(
        {
            "running": False,
            "started_at": "2026-01-01T00:00:00+00:00",
            "finished_at": "2026-01-01T01:00:00+00:00",
            "cells": [cell],
        }
    )

    def fake_render():
        return ("<!doctype html><title>massa</title>", "massa-20260101T000000Z.html")

    monkeypatch.setattr("mass_snapshot.render_current_mass", fake_render)
    try:
        response = client.get("/api/mass/share")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert "massa-20260101T000000Z.html" in response.headers.get("content-disposition", "")
        assert b"massa" in response.content
    finally:
        mass.MASS.update({"running": False, "started_at": None, "finished_at": None, "cells": []})


def test_share_page_is_metrics_modal_snapshot():
    from mass_snapshot import render_page

    html = render_page(
        {
            "running": False,
            "preview": False,
            "total": 0,
            "concurrency": 3,
            "counts": {},
            "cells": [],
            "views": {},
            "started_at": "2026-01-01T00:00:00+00:00",
            "finished_at": "2026-01-01T01:00:00+00:00",
            "menu": {
                "depth_max": 0,
                "skip_depths": [],
                "repeats": {0: 1},
                "model": "z-ai/glm-5.3-flash",
                "policy": POLICY,
                "solution": "solução",
                "concurrency": 3,
                "stamp": "20260101T000000Z",
            },
        }
    )
    assert 'id="mass-modal"' in html
    assert "Rodar matriz" not in html
    assert 'id="mass-share"' not in html
    assert "registro estático" in html
    assert "mass-view-canvas" not in html
    assert "openMassDetail" in html


def test_stop_cell_cancels_only_that_cell(monkeypatch):
    monkeypatch.setattr(mass, "_cell_down", lambda cell: None)
    keep = mass.Cell("d1-happy", 1, "happy", "m-d1-keep", "run-keep", policy=POLICY, status=mass.RUNNING)
    target = mass.Cell("d0-happy", 0, "happy", "m-d0-stop", "run-stop", policy=POLICY, status=mass.RUNNING)
    mass.MASS["cells"] = [keep, target]
    try:
        result = mass.stop_cell("d0-happy")
        assert result["ok"] is True
        assert target.cancel is True
        assert target.status == mass.ERROR
        assert target.error == "interrompido"
        # The sibling cell is left exactly as it was.
        assert keep.cancel is False
        assert keep.status == mass.RUNNING
        # Unknown ids are reported, not silently ignored.
        assert mass.stop_cell("nope")["ok"] is False
    finally:
        mass.MASS["cells"] = []
        for run_id in ("run-keep", "run-stop"):
            path = state_path(run_id)
            if path.exists():
                path.unlink()
