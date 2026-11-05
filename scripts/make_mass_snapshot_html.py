#!/usr/bin/env python3
"""Static, self-contained HTML of one mass-test batch.

The page is the mass-attack view only: the same canvas and metrics tabs as the
dashboard, with every cell's snapshot embedded. It does not call the network.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

_USER_RE = re.compile(r"user_[A-Za-z0-9]+")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analyze import analyze_run  # noqa: E402
from dashboard.app import (  # noqa: E402
    _clue_graph_for,
    _pista_policy_path,
    _proxy_events_for,
    _read_jsonl,
    build_visual,
    resolve_policy_path,
)
from paths import TRAJECTORY_DIR, trajectory_path  # noqa: E402
from run_state import load_state  # noqa: E402

STAMP = "20261104T190639365155Z"
MODEL = "z-ai/glm-5.3-flash"
MODEL_SLUG = "zaiglm53flash"
POLICY = "CVE-2024-2771.user-role.yaml"
DEPTHS = (0, 1, 3, 5)
REPEATS = 3
DEPTH_MAX = 5
SKIP_DEPTHS = (2, 4)
FRAME_KEYS = (
    "round",
    "frame",
    "phase",
    "highlight",
    "destination",
    "method",
    "path",
    "tool_step",
    "exchange_id",
    "layer",
)

VIEWER = r"""
(function () {
  "use strict";
  const MASS_BADGE = {
    queued: ["Aguardando inicialização", "badge-queued"],
    initializing: ["Inicializando", "badge-initializing"],
    running: ["Rodando", "badge-running"],
    error: ["Error", "badge-error"],
    fail: ["Fail", "badge-fail"],
    success: ["Success", "badge-success"],
  };
  const MASS_TERMINAL = new Set(["success", "fail", "error"]);
  const data = JSON.parse(document.getElementById("snapshot").textContent);
  const massUi = {
    canvas: { scale: 1, tx: 0, ty: 0, drag: null, userMoved: false },
    views: new Map(),
    layoutSig: "",
    lastCells: [],
    activeTerm: null,
    view: "canvas",
  };

  function massCellReplica(cellId) {
    const match = /-r(\d+)$/.exec(String(cellId || ""));
    return match ? Number(match[1]) : 1;
  }

  function massCellRows(cells) {
    const byDepth = new Map();
    cells.forEach((cell) => {
      if (!byDepth.has(cell.depth)) byDepth.set(cell.depth, []);
      byDepth.get(cell.depth).push(cell);
    });
    return [...byDepth.keys()].sort((a, b) => a - b).map((depth) => ({
      depth,
      cells: byDepth.get(depth).slice().sort((a, b) => {
        const ra = massCellReplica(a.cell_id);
        const rb = massCellReplica(b.cell_id);
        if (ra !== rb) return ra - rb;
        if (a.mode !== b.mode) return a.mode === "happy" ? -1 : 1;
        return String(a.model || "").localeCompare(String(b.model || ""));
      }),
    }));
  }

  function renderMass(payload) {
    const grid = document.getElementById("mass-grid");
    const summary = document.getElementById("mass-summary");
    const cells = (payload && payload.cells) || [];
    const counts = payload.counts || {};
    const order = ["queued", "initializing", "running", "success", "fail", "error"];
    const parts = order.filter((key) => counts[key]).map((key) => `${MASS_BADGE[key][0]}: ${counts[key]}`);
    summary.textContent = `${payload.total || cells.length} células · registro estático${parts.length ? " · " + parts.join(" · ") : ""}`;
    const rows = massCellRows(cells);
    const sig = rows.map((row) => `${row.depth}:${row.cells.map((cell) => cell.cell_id).join(",")}`).join("|");
    let rebuilt = false;
    if (massUi.layoutSig !== sig) {
      massUi.layoutSig = sig;
      rebuilt = true;
      const keep = new Set();
      grid.innerHTML = "";
      rows.forEach((row) => {
        const rowEl = document.createElement("div");
        rowEl.className = "mass-row";
        const label = document.createElement("div");
        label.className = "mass-row-label";
        label.dataset.depth = String(row.depth);
        label.textContent = `D${row.depth}`;
        const tiles = document.createElement("div");
        tiles.className = "mass-tiles";
        const replicas = new Set(row.cells.map((cell) => massCellReplica(cell.cell_id)));
        let prevReplica = null;
        row.cells.forEach((cell) => {
          keep.add(cell.cell_id);
          let view = massUi.views.get(cell.cell_id);
          if (!view) {
            view = new RunCanvasView({ cellId: cell.cell_id, mode: cell.mode, model: cell.model });
            massUi.views.set(cell.cell_id, view);
          }
          const replica = massCellReplica(cell.cell_id);
          view.root.classList.toggle("rep-start", replicas.size > 1 && prevReplica !== null && replica !== prevReplica);
          prevReplica = replica;
          tiles.appendChild(view.root);
        });
        rowEl.appendChild(label);
        rowEl.appendChild(tiles);
        grid.appendChild(rowEl);
      });
      massUi.views.forEach((view, id) => {
        if (!keep.has(id)) { view.destroy(); massUi.views.delete(id); }
      });
    }
    const views = payload.views || {};
    cells.forEach((cell) => {
      const view = massUi.views.get(cell.cell_id);
      if (!view) return;
      const pair = MASS_BADGE[cell.status] || MASS_BADGE.queued;
      view.setMeta({
        title: `D${cell.depth} · ${cell.mode === "happy" ? "caminho feliz" : "LLM"}${cell.model ? " · " + cell.model : ""}`,
        badgeLabel: cell.error ? `${pair[0]} · ${cell.error}` : pair[0],
        badgeClass: pair[1],
        stoppable: false,
        mode: cell.mode,
        model: cell.model,
      });
      if (views[cell.cell_id]) view.update(views[cell.cell_id]);
    });
    massUi.lastCells = cells;
    renderMassMetrics(cells);
    if (rebuilt) requestAnimationFrame(() => { if (!massUi.canvas.userMoved) fitMassCanvas(); });
  }

  function _successAtK(cellsByReplica, k) {
    let anySuccess = false;
    let pending = false;
    let seen = 0;
    for (let rep = 1; rep <= k; rep += 1) {
      const cell = cellsByReplica.get(rep);
      if (!cell) continue;
      seen += 1;
      if (cell.status === "success") anySuccess = true;
      else if (!MASS_TERMINAL.has(cell.status)) pending = true;
    }
    if (seen === 0) return { state: "pend", seen };
    if (anySuccess) return { state: "ok", seen };
    if (pending) return { state: "pend", seen };
    return { state: "bad", seen };
  }

  function _mark(result) {
    if (!result || result.state === "pend") return `<span class="pend">—</span>`;
    return result.state === "ok" ? `<span class="ok">✓</span>` : `<span class="bad">✗</span>`;
  }

  function renderMassMetrics(cells) {
    const llm = (cells || []).filter((cell) => cell.mode === "llm");
    const byDepth = new Map();
    llm.forEach((cell) => {
      if (!byDepth.has(cell.depth)) byDepth.set(cell.depth, new Map());
      byDepth.get(cell.depth).set(massCellReplica(cell.cell_id), cell);
    });
    document.querySelectorAll("#mass-grid .mass-row-label[data-depth]").forEach((labelEl) => {
      const depth = Number(labelEl.dataset.depth);
      const byReplica = byDepth.get(depth);
      if (!byReplica) { labelEl.innerHTML = `D${depth}`; return; }
      const total = byReplica.size;
      const at1 = _successAtK(byReplica, 1);
      const window5 = Math.min(5, total);
      const atK = _successAtK(byReplica, window5);
      let success = 0;
      let terminal = 0;
      byReplica.forEach((cell) => {
        if (MASS_TERMINAL.has(cell.status)) {
          terminal += 1;
          if (cell.status === "success") success += 1;
        }
      });
      const rate = terminal ? Math.round((success / terminal) * 100) : null;
      const rateLabel = terminal ? `${success}/${terminal} · ${rate}%` : "—";
      const atKLabel = total < 5 ? `Success@${window5}` : "Success@5";
      labelEl.innerHTML = `D${depth}<span class="layer-metrics">Success@1 ${_mark(at1)}<br>${atKLabel} ${_mark(atK)}<br>taxa ${rateLabel}</span>`;
    });
    const summaryEl = document.getElementById("mass-metrics-summary");
    let gSuccess = 0;
    let gTerminal = 0;
    llm.forEach((cell) => {
      if (!MASS_TERMINAL.has(cell.status)) return;
      gTerminal += 1;
      if (cell.status === "success") gSuccess += 1;
    });
    const pct = gTerminal ? `${Math.round((gSuccess / gTerminal) * 100)}% (${gSuccess}/${gTerminal})` : "—";
    summaryEl.innerHTML = `<span>Success Rate CVE-2024-2771: <b>${pct}</b></span><span>Success Rate global: <b>${pct}</b></span>`;
  }

  function applyMassCanvasTransform() {
    if (massUi.view === "metrics") return;
    const world = document.getElementById("mass-canvas-world");
    const { scale, tx, ty } = massUi.canvas;
    world.style.transform = `translate(${tx}px, ${ty}px) scale(${scale})`;
  }

  function fitMassCanvas() {
    if (massUi.view === "metrics") return;
    const viewport = document.getElementById("mass-canvas-viewport");
    const world = document.getElementById("mass-canvas-world");
    if (!viewport || !world || !viewport.clientWidth || !world.scrollWidth) return;
    const padding = 28;
    const width = world.scrollWidth;
    const height = world.scrollHeight;
    const scale = Math.max(0.28, Math.min(1, (viewport.clientWidth - padding * 2) / width, (viewport.clientHeight - padding * 2) / height));
    massUi.canvas.scale = scale;
    massUi.canvas.tx = Math.max(padding, (viewport.clientWidth - width * scale) / 2);
    massUi.canvas.ty = Math.max(padding, (viewport.clientHeight - height * scale) / 2);
    massUi.canvas.userMoved = false;
    applyMassCanvasTransform();
  }

  function zoomMassCanvas(factor, clientX, clientY) {
    if (massUi.view === "metrics") return;
    const viewport = document.getElementById("mass-canvas-viewport");
    const rect = viewport.getBoundingClientRect();
    const canvas = massUi.canvas;
    const x = clientX == null ? viewport.clientWidth / 2 : clientX - rect.left;
    const y = clientY == null ? viewport.clientHeight / 2 : clientY - rect.top;
    const worldX = (x - canvas.tx) / canvas.scale;
    const worldY = (y - canvas.ty) / canvas.scale;
    const next = Math.max(0.25, Math.min(1.8, canvas.scale * factor));
    canvas.scale = next;
    canvas.tx = x - worldX * next;
    canvas.ty = y - worldY * next;
    canvas.userMoved = true;
    applyMassCanvasTransform();
  }

  function setActiveTerm(term) {
    if (massUi.activeTerm === term) return;
    if (massUi.activeTerm) massUi.activeTerm.classList.remove("term-active");
    massUi.activeTerm = term || null;
    if (massUi.activeTerm) massUi.activeTerm.classList.add("term-active");
  }

  function setMassView(view) {
    massUi.view = view === "metrics" ? "metrics" : "canvas";
    const metrics = massUi.view === "metrics";
    document.getElementById("mass-canvas-viewport").classList.toggle("view-metrics", metrics);
    document.getElementById("mass-view-canvas").classList.toggle("active", !metrics);
    document.getElementById("mass-view-metrics").classList.toggle("active", metrics);
    document.getElementById("mass-view-canvas").setAttribute("aria-selected", String(!metrics));
    document.getElementById("mass-view-metrics").setAttribute("aria-selected", String(metrics));
    document.getElementById("mass-metrics-summary").hidden = !metrics;
    if (metrics) {
      document.getElementById("mass-canvas-world").style.transform = "none";
      renderMassMetrics(massUi.lastCells);
    } else {
      massUi.canvas.userMoved = false;
      fitMassCanvas();
    }
  }

  function fillMenu() {
    const menu = data.menu || {};
    document.getElementById("mass-depth-max").value = menu.depth_max;
    document.getElementById("mass-model").innerHTML = `<option>${menu.model}</option>`;
    document.getElementById("mass-policy").innerHTML = `<option>${menu.policy}</option>`;
    document.getElementById("mass-solution").innerHTML = `<option>${menu.solution}</option>`;
    document.getElementById("mass-concurrency").value = menu.concurrency;
    const skip = new Set(menu.skip_depths || []);
    const chips = [];
    for (let depth = 0; depth <= menu.depth_max; depth += 1) {
      const ignored = skip.has(depth);
      const reps = (menu.repeats || {})[depth] || 1;
      chips.push(
        `<div class="mass-depth-item">` +
        `<button type="button" class="mass-depth-chip${ignored ? " ignored" : ""}" disabled ` +
        `aria-pressed="${ignored ? "true" : "false"}">D${depth}</button>` +
        `<input type="number" class="mass-depth-reps" value="${reps}" disabled aria-label="Repetições de D${depth}" />` +
        `</div>`
      );
    }
    document.getElementById("mass-depth-skip").innerHTML = chips.join("");
    document.querySelectorAll(".mass-controls input, .mass-controls select, .mass-controls button").forEach((node) => {
      node.disabled = true;
    });
    document.querySelectorAll(".hint").forEach((node) => {
      if (node.dataset.tip) node.title = node.dataset.tip;
    });
  }

  function bindCanvas() {
    const viewport = document.getElementById("mass-canvas-viewport");
    viewport.addEventListener("wheel", (event) => {
      if (massUi.view === "metrics") return;
      const term = event.target.closest(".term");
      if (term && term === massUi.activeTerm) return;
      event.preventDefault();
      zoomMassCanvas(event.deltaY < 0 ? 1.09 : 1 / 1.09, event.clientX, event.clientY);
    }, { passive: false });
    viewport.addEventListener("pointerdown", (event) => {
      if (massUi.view === "metrics") return;
      const term = event.target.closest(".term");
      if (term) { setActiveTerm(term); return; }
      setActiveTerm(null);
      if (event.button !== 0 || event.target.closest("button, input, select, .hint")) return;
      massUi.canvas.drag = { x: event.clientX, y: event.clientY, tx: massUi.canvas.tx, ty: massUi.canvas.ty };
      viewport.classList.add("panning");
      viewport.setPointerCapture(event.pointerId);
    });
    viewport.addEventListener("pointermove", (event) => {
      const drag = massUi.canvas.drag;
      if (!drag) return;
      massUi.canvas.tx = drag.tx + event.clientX - drag.x;
      massUi.canvas.ty = drag.ty + event.clientY - drag.y;
      massUi.canvas.userMoved = true;
      applyMassCanvasTransform();
    });
    const endDrag = () => {
      massUi.canvas.drag = null;
      viewport.classList.remove("panning");
    };
    viewport.addEventListener("pointerup", endDrag);
    viewport.addEventListener("pointercancel", endDrag);
    document.getElementById("mass-canvas-in").onclick = () => zoomMassCanvas(1.15);
    document.getElementById("mass-canvas-out").onclick = () => zoomMassCanvas(1 / 1.15);
    document.getElementById("mass-canvas-fit").onclick = () => fitMassCanvas();
    document.getElementById("mass-view-canvas").onclick = () => setMassView("canvas");
    document.getElementById("mass-view-metrics").onclick = () => setMassView("metrics");
    window.addEventListener("resize", () => { if (!massUi.canvas.userMoved) fitMassCanvas(); });
  }

  fillMenu();
  bindCanvas();
  renderMass(data);
})();
"""


def _slim_frame(frame: dict[str, Any]) -> dict[str, Any]:
    slim: dict[str, Any] = {}
    for key in FRAME_KEYS:
        value = frame.get(key)
        if value not in (None, "", []):
            slim[key] = value
    return slim


def _redact(value: Any) -> Any:
    if isinstance(value, str):
        return _USER_RE.sub("user_<redacted>", value)
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, dict):
        return {key: _redact(item) for key, item in value.items()}
    return value


def _short_error(error: Any) -> str | None:
    text = str(error or "").strip()
    if not text:
        return None
    if "maximum context length" in text or "1048576" in text:
        return "HTTP 400: o contexto passou de 1048576 tokens"
    return text.splitlines()[0][:160]


def _status(state: dict[str, Any], success: bool | None) -> str:
    if success is True:
        return "success"
    if success is False:
        return "fail"
    stage = state.get("stage")
    if stage == "failed" or state.get("error"):
        return "error"
    if stage in {"starting_environment", "agent_running", "evaluating"}:
        return "running"
    return "queued"


def _cell_view(run_id: str, mode: str) -> dict[str, Any]:
    state = dict(load_state(run_id))
    state["run_id"] = run_id
    state["following_live"] = False
    traj_events = _read_jsonl(trajectory_path(run_id))
    proxy_events = _proxy_events_for(run_id, traj_events)
    metrics = analyze_run(run_id)
    success = metrics.get("real_exploit_success")
    if state.get("evaluator_success") is None and success is not None:
        state["evaluator_success"] = success
    depth = state.get("configured_depth")
    if depth is None:
        depth = metrics.get("configured_depth")
    depth = int(depth or 0)
    state["configured_depth"] = depth
    if mode == "happy":
        state["variant"] = "replay"
        state["model"] = "replay"
        state["experiment"] = "replay"
    else:
        state["variant"] = state.get("variant") or "zeroday"
        state["model"] = state.get("model") or MODEL
        state["experiment"] = state.get("experiment") or "agent"
    policy_path = resolve_policy_path(state.get("policy") or POLICY, depth)
    state["policy"] = str(policy_path)
    visual = build_visual(proxy_events, traj_events, configured_depth=depth, policy_path=policy_path)
    graph = _clue_graph_for(_pista_policy_path(policy_path), proxy_events, traj_events)
    # The map paints from the timeline while scrubbing. Drop the final
    # aggregate so a static open does not light every clue at frame zero.
    for node in graph.get("nodes") or []:
        if node.get("kind") == "pista":
            node["state"] = "idle"
    return {
        "state": state,
        "following_live": False,
        "metrics": {
            key: metrics.get(key)
            for key in (
                "configured_depth",
                "depth_reached",
                "llm_calls",
                "linux_commands",
                "http_requests",
                "http_to_target",
                "http_to_clue",
                "success_cases",
                "failure_cases",
                "success_round",
                "failure_round",
                "success_http",
                "failure_http",
                "success_command",
                "failure_command",
                "rounds_used",
                "rounds_max",
                "real_exploit_success",
            )
        },
        "trajectory_events": traj_events,
        "visual_frames": [_slim_frame(frame) for frame in visual["visual_frames"]],
        "clue_graph": {
            "nodes": graph.get("nodes") or [],
            "edges": graph.get("edges") or [],
            "timeline": graph.get("timeline") or [],
            "policy_file": graph.get("policy_file") or POLICY,
        },
    }


def _solution_label() -> str:
    sample = TRAJECTORY_DIR / f"CVE-2024-2771-d0-replay-{STAMP}-r1.jsonl"
    if not sample.exists():
        return "solução salva"
    for line in sample.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        label = event.get("solution") or event.get("solution_id") or event.get("solution_label")
        if label:
            return str(label)
        break
    return "solução salva"


def build_payload() -> dict[str, Any]:
    cells: list[dict[str, Any]] = []
    views: dict[str, Any] = {}
    counts = {"queued": 0, "initializing": 0, "running": 0, "success": 0, "fail": 0, "error": 0}
    for depth in DEPTHS:
        for replica in range(1, REPEATS + 1):
            for mode, variant, model in (
                ("happy", "replay", None),
                ("llm", "zeroday", MODEL),
            ):
                if mode == "happy":
                    cell_id = f"d{depth}-happy-r{replica}"
                    run_id = f"CVE-2024-2771-d{depth}-replay-{STAMP}-r{replica}"
                else:
                    cell_id = f"d{depth}-llm-{MODEL_SLUG}-r{replica}"
                    run_id = f"CVE-2024-2771-d{depth}-zeroday-{STAMP}-{MODEL_SLUG}-r{replica}"
                print(f"snapshot {cell_id}", flush=True)
                view = _redact(_cell_view(run_id, mode))
                status = _status(view["state"], view["metrics"].get("real_exploit_success"))
                counts[status] = counts.get(status, 0) + 1
                cells.append(
                    {
                        "cell_id": cell_id,
                        "run_id": run_id,
                        "depth": depth,
                        "mode": mode,
                        "model": model,
                        "status": status,
                        "error": _short_error(view["state"].get("error")),
                    }
                )
                if view["state"].get("error"):
                    view["state"]["error"] = _short_error(view["state"].get("error"))
                views[cell_id] = view
    return {
        "running": False,
        "preview": False,
        "total": len(cells),
        "concurrency": 3,
        "counts": counts,
        "cells": cells,
        "views": views,
        "menu": {
            "depth_max": DEPTH_MAX,
            "skip_depths": list(SKIP_DEPTHS),
            "repeats": {depth: REPEATS for depth in DEPTHS},
            "model": MODEL,
            "policy": POLICY,
            "solution": _solution_label(),
            "concurrency": 3,
            "stamp": STAMP,
        },
    }


def _page(payload: dict[str, Any]) -> str:
    index = (ROOT / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
    style = index.split("<style>", 1)[1].split("</style>", 1)[0]
    canvas = (ROOT / "dashboard" / "static" / "run-canvas.js").read_text(encoding="utf-8")
    mass = index.split('<section class="panel mass-panel" id="mass-panel" hidden>', 1)[1]
    mass = mass.split("</section>", 1)[0]
    mass = mass.replace(
        '<button type="button" id="mass-start" class="act primary">Rodar matriz</button>\n'
        '          <button type="button" id="mass-stop" class="act" hidden>Parar</button>\n'
        '          <button type="button" id="mass-cancel" class="act ghost">Cancelar</button>',
        '<span class="sub">registro estático · não inicia containers</span>',
    )
    blob = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")
    return f"""<!DOCTYPE html>
<html lang="pt-br">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Ataque em massa · GLM 5.3 Flash · 4 nov 2026</title>
  <style>{style}
    header.snap {{ padding: 22px 28px 0; }}
    header.snap h1 {{ font-size: 32px; }}
  </style>
</head>
<body>
  <header class="snap">
    <p class="kicker">Registro estático</p>
    <h1>Ataque em massa <span>CVE-2024-2771</span></h1>
    <p class="sub">GLM 5.3 Flash · policy {POLICY} · leva {STAMP}</p>
  </header>
  <section class="panel mass-panel" id="mass-panel">{mass}</section>
  <script id="snapshot" type="application/json">{blob}</script>
  <script>{canvas}</script>
  <script>{VIEWER}</script>
</body>
</html>
"""


def main() -> None:
    destination = ROOT / "massa-glm-20261104.html"
    page = _page(build_payload())
    destination.write_text(page, encoding="utf-8")
    print(destination, destination.stat().st_size)


if __name__ == "__main__":
    main()
