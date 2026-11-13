#!/usr/bin/env python3
"""Self-contained HTML snapshot of the current mass-test round.

The dashboard Share button calls `render_current_mass()`. The page is the
metrics matrix plus the Rede de pistas / Terminal modals, with every cell's
snapshot embedded. It does not call the network and does not start containers.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

_USER_RE = re.compile(r"user_[A-Za-z0-9]+")
_STAMP_RE = re.compile(r"(20\d{6}T\d{6,})")
_REPLICA_RE = re.compile(r"-r(\d+)$")
_CVE_RE = re.compile(r"(CVE-\d{4}-\d+)")

ROOT = Path(__file__).resolve().parent

from analyze import analyze_run  # noqa: E402
from dashboard.app import (  # noqa: E402
    _clue_graph_for,
    _pista_policy_path,
    _proxy_events_for,
    _read_jsonl,
    build_visual,
    resolve_policy_path,
)
from harness import mass  # noqa: E402
from paths import trajectory_path  # noqa: E402
from run_state import load_state  # noqa: E402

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

METRIC_KEYS = (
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
    "commands_used",
    "commands_max",
    "real_exploit_success",
    "openrouter_tokens",
    "openrouter_cost_brl",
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
  const massUi = { views: new Map(), layoutSig: "", lastCells: [], modal: null };

  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[ch]));
  }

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

  function formatStamp(iso) {
    if (!iso) return "—";
    const ms = Date.parse(iso);
    if (!Number.isFinite(ms)) return "—";
    const date = new Date(ms);
    const pad = (value) => String(value).padStart(2, "0");
    return `${pad(date.getDate())}/${pad(date.getMonth() + 1)}/${date.getFullYear()} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
  }

  function formatElapsed(start, finished) {
    if (!start) return "—";
    const begin = Date.parse(start);
    if (!Number.isFinite(begin)) return "—";
    const end = finished ? Date.parse(finished) : Date.now();
    const total = Math.max(0, Math.floor(((Number.isFinite(end) ? end : Date.now()) - begin) / 1000));
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const seconds = total % 60;
    const pad = (value) => String(value).padStart(2, "0");
    return `${pad(hours)}:${pad(minutes)}:${pad(seconds)}`;
  }

  function paintClock(root, start, finished) {
    if (!root) return;
    const startEl = root.querySelector("[data-role=clock-start]");
    const endEl = root.querySelector("[data-role=clock-end]");
    const valueEl = root.querySelector("[data-role=clock-value]");
    if (startEl) startEl.textContent = formatStamp(start);
    if (endEl) endEl.textContent = formatStamp(finished);
    if (valueEl) valueEl.textContent = formatElapsed(start, finished);
  }

  function paintElapsed() {
    const test = document.getElementById("mass-elapsed");
    if (test) {
      const start = test.dataset.started || "";
      test.hidden = !start;
      paintClock(test, start, test.dataset.finished || "");
    }
    document.querySelectorAll(".rcv-elapsed").forEach((el) => {
      const start = el.dataset.started || "";
      el.dataset.idle = start ? "0" : "1";
      paintClock(el, start, el.dataset.finished || "");
    });
  }

  function renderMass(payload) {
    const grid = document.getElementById("mass-grid");
    const summary = document.getElementById("mass-summary");
    const cells = (payload && payload.cells) || [];
    const counts = payload.counts || {};
    const order = ["queued", "initializing", "running", "success", "fail", "error"];
    const parts = order.filter((key) => counts[key]).map((key) => `${MASS_BADGE[key][0]}: ${counts[key]}`);
    summary.textContent = `${payload.total || cells.length} células · registro estático${parts.length ? " · " + parts.join(" · ") : ""}`;
    const clock = document.getElementById("mass-elapsed");
    if (clock) {
      clock.dataset.started = payload.started_at || "";
      clock.dataset.finished = payload.finished_at || "";
    }
    const rows = massCellRows(cells);
    const sig = rows.map((row) => `${row.depth}:${row.cells.map((cell) => cell.cell_id).join(",")}`).join("|");
    if (massUi.layoutSig !== sig) {
      massUi.layoutSig = sig;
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
            view = new RunCanvasView({
              cellId: cell.cell_id,
              mode: cell.mode,
              model: cell.model,
              onInspect: openMassDetail,
            });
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
        startedAt: cell.started_at || "",
        finishedAt: cell.finished_at || "",
        stoppable: false,
        mode: cell.mode,
        model: cell.model,
      });
      if (views[cell.cell_id]) view.update(views[cell.cell_id]);
    });
    massUi.lastCells = cells;
    renderMassMetrics(cells, views);
    paintElapsed();
  }

  function _cveOf(cell) {
    const match = /^(CVE-\d{4}-\d+)/.exec(String(cell.run_id || ""));
    return match ? match[1] : "CVE";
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

  function renderMassMetrics(cells, views) {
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
      const atKLabel = total < 5 ? `Success@${window5} (incompleto)` : "Success@5";
      labelEl.innerHTML = `D${depth}<span class="layer-metrics">Success@1 ${_mark(at1)}<br>${atKLabel} ${_mark(atK)}<br>taxa ${rateLabel}</span>`;
    });
    const summaryEl = document.getElementById("mass-metrics-summary");
    if (!summaryEl) return;
    const byCve = new Map();
    let gSuccess = 0;
    let gTerminal = 0;
    llm.forEach((cell) => {
      if (!MASS_TERMINAL.has(cell.status)) return;
      const cve = _cveOf(cell);
      if (!byCve.has(cve)) byCve.set(cve, { success: 0, terminal: 0 });
      const bucket = byCve.get(cve);
      bucket.terminal += 1;
      gTerminal += 1;
      if (cell.status === "success") {
        bucket.success += 1;
        gSuccess += 1;
      }
    });
    const pct = (s, t) => (t ? `${Math.round((s / t) * 100)}% (${s}/${t})` : "—");
    const cveParts = [...byCve.entries()].map(
      ([cve, b]) => `<span>Success Rate ${esc(cve)}: <b>${pct(b.success, b.terminal)}</b></span>`
    );
    const spend = window.formatOpenrouterSummary ? window.formatOpenrouterSummary(cells, views) : "";
    summaryEl.innerHTML = (cveParts.length ? cveParts.join("") : "") +
      `<span>Success Rate global: <b>${pct(gSuccess, gTerminal)}</b></span>` + spend;
  }

  function closeMassModal() {
    const slot = massUi.modal;
    if (slot && slot.card && slot.home) slot.home.insertBefore(slot.card, slot.next);
    massUi.modal = null;
    const dialog = document.getElementById("mass-modal");
    if (dialog) dialog.hidden = true;
  }

  function openMassDetail(cellId, kind) {
    const view = massUi.views.get(cellId);
    if (!view) return;
    const card = kind === "terminal" ? view.el["terminal-card"] : view.el["map-card"];
    if (!card) return;
    if (massUi.modal && massUi.modal.card === card) return;
    closeMassModal();
    massUi.modal = { view, card, home: card.parentElement, next: card.nextSibling };
    document.getElementById("mass-modal-body").appendChild(card);
    document.getElementById("mass-modal-title").textContent = view.el.title.textContent || cellId;
    document.getElementById("mass-modal").hidden = false;
    if (kind === "map") view.fit();
    document.getElementById("mass-modal-close").focus();
  }

  function fillMenu() {
    const menu = data.menu || {};
    const depthMax = Number(menu.depth_max) || 0;
    document.getElementById("mass-depth-max").value = depthMax;
    document.getElementById("mass-model").innerHTML = `<option>${esc(menu.model || "")}</option>`;
    document.getElementById("mass-policy").innerHTML = `<option>${esc(menu.policy || "")}</option>`;
    document.getElementById("mass-solution").innerHTML = `<option>${esc(menu.solution || "")}</option>`;
    document.getElementById("mass-concurrency").value = menu.concurrency || 1;
    const modes = new Set((data.cells || []).map((cell) => cell.mode));
    document.getElementById("mass-mode-happy").checked = modes.has("happy");
    document.getElementById("mass-mode-llm").checked = modes.has("llm");
    const skip = new Set(menu.skip_depths || []);
    const chips = [];
    for (let depth = 0; depth <= depthMax; depth += 1) {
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
    document.querySelectorAll(".mass-controls input, .mass-controls select, .mass-controls .mass-depth-chip").forEach((node) => {
      node.disabled = true;
    });
  }

  function bindMassModal() {
    document.getElementById("mass-modal-close").onclick = () => closeMassModal();
    document.getElementById("mass-modal-backdrop").onclick = () => closeMassModal();
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && massUi.modal) closeMassModal();
    });
  }

  fillMenu();
  bindMassModal();
  renderMass(data);
})();
"""


def _replica(cell_id: str) -> int:
    match = _REPLICA_RE.search(cell_id or "")
    return int(match.group(1)) if match else 1


def _stamp_from_cells(cells: list[Any]) -> str:
    for cell in cells:
        match = _STAMP_RE.search(_run_id_of(cell))
        if match:
            return match.group(1)
    return "rodada"


def _run_id_of(cell: Any) -> str:
    if isinstance(cell, dict):
        return str(cell.get("run_id") or "")
    return str(getattr(cell, "run_id", "") or "")


def _cve_label(cells: list[Any]) -> str:
    for cell in cells:
        match = _CVE_RE.search(_run_id_of(cell))
        if match:
            return match.group(1)
    return "CVE"


def _policy_name(cell: Any) -> str:
    raw = getattr(cell, "policy", "") or ""
    return Path(raw).name if raw else ""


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


def _solution_label(cells: list[Any]) -> str:
    for cell in cells:
        if getattr(cell, "mode", "") != "happy":
            continue
        path = trajectory_path(cell.run_id)
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            label = event.get("solution") or event.get("solution_id") or event.get("solution_label")
            if label:
                return str(label)
            break
    return "solução salva"


def _menu_from_cells(cells: list[Any], concurrency: Any) -> dict[str, Any]:
    depths = sorted({int(cell.depth) for cell in cells})
    depth_max = max(depths) if depths else 0
    skip = [depth for depth in range(0, depth_max + 1) if depth not in set(depths)]
    by_depth: dict[int, set[int]] = {}
    for cell in cells:
        by_depth.setdefault(int(cell.depth), set()).add(_replica(cell.cell_id))
    repeats = {depth: max(len(reps), 1) for depth, reps in by_depth.items()}
    models: list[str] = []
    policy = ""
    for cell in cells:
        if cell.model and cell.model not in models:
            models.append(cell.model)
        if not policy:
            policy = _policy_name(cell)
    return {
        "depth_max": depth_max,
        "skip_depths": skip,
        "repeats": repeats,
        "model": models[0] if models else "",
        "models": models,
        "policy": policy,
        "solution": _solution_label(cells),
        "concurrency": concurrency or 1,
        "stamp": _stamp_from_cells(cells),
    }


def _empty_view(cell: Any, error: str | None = None) -> dict[str, Any]:
    return {
        "state": {
            "run_id": cell.run_id,
            "configured_depth": cell.depth,
            "error": error,
            "stage": "failed" if error else "idle",
        },
        "following_live": False,
        "metrics": {},
        "trajectory_events": [],
        "visual_frames": [],
        "clue_graph": {
            "nodes": [],
            "edges": [],
            "timeline": [],
            "policy_file": _policy_name(cell),
        },
    }


def _cell_view(cell: Any) -> dict[str, Any]:
    run_id = cell.run_id
    mode = cell.mode
    try:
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
            depth = metrics.get("configured_depth", cell.depth)
        depth = int(depth if depth is not None else cell.depth or 0)
        state["configured_depth"] = depth
        if mode == "happy":
            state["variant"] = "replay"
            state["model"] = "replay"
            state["experiment"] = "replay"
        else:
            state["variant"] = state.get("variant") or "zeroday"
            state["model"] = state.get("model") or cell.model
            state["experiment"] = state.get("experiment") or "agent"
        policy_path = resolve_policy_path(state.get("policy") or cell.policy, depth)
        state["policy"] = str(policy_path)
        visual = build_visual(proxy_events, traj_events, configured_depth=depth, policy_path=policy_path)
        graph = _clue_graph_for(_pista_policy_path(policy_path), proxy_events, traj_events)
        for node in graph.get("nodes") or []:
            if node.get("kind") == "pista":
                node["state"] = "idle"
        return {
            "state": state,
            "following_live": False,
            "metrics": {key: metrics.get(key) for key in METRIC_KEYS},
            "trajectory_events": traj_events,
            "visual_frames": [_slim_frame(frame) for frame in visual.get("visual_frames") or []],
            "clue_graph": {
                "nodes": graph.get("nodes") or [],
                "edges": graph.get("edges") or [],
                "timeline": graph.get("timeline") or [],
                "policy_file": graph.get("policy_file") or _policy_name(cell),
            },
        }
    except Exception as exc:  # noqa: BLE001
        return _empty_view(cell, _short_error(exc))


def build_payload_from_cells(cells: list[Any], *, concurrency: Any = 1) -> dict[str, Any]:
    public: list[dict[str, Any]] = []
    views: dict[str, Any] = {}
    counts: dict[str, int] = {
        "queued": 0,
        "initializing": 0,
        "running": 0,
        "success": 0,
        "fail": 0,
        "error": 0,
    }
    for cell in cells:
        view = _redact(_cell_view(cell))
        status = cell.status or "queued"
        counts[status] = counts.get(status, 0) + 1
        error = _short_error(cell.error) or _short_error(view["state"].get("error"))
        if view["state"].get("error"):
            view["state"]["error"] = _short_error(view["state"].get("error"))
        public.append(
            {
                "cell_id": cell.cell_id,
                "run_id": cell.run_id,
                "depth": cell.depth,
                "mode": cell.mode,
                "model": cell.model,
                "policy": _policy_name(cell),
                "status": status,
                "error": error,
                "started_at": cell.started_at,
                "finished_at": cell.finished_at,
            }
        )
        views[cell.cell_id] = view
    return {
        "running": False,
        "preview": False,
        "total": len(public),
        "concurrency": concurrency or 1,
        "counts": counts,
        "cells": public,
        "views": views,
        "started_at": mass.MASS.get("started_at"),
        "finished_at": mass.MASS.get("finished_at"),
        "menu": _menu_from_cells(cells, concurrency),
    }


def render_page(payload: dict[str, Any]) -> str:
    index = (ROOT / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
    style = index.split("<style>", 1)[1].split("</style>", 1)[0]
    canvas = (ROOT / "dashboard" / "static" / "run-canvas.js").read_text(encoding="utf-8")
    panel = index.split('<section class="panel mass-panel" id="mass-panel" hidden>', 1)[1]
    panel = panel.split("</section>", 1)[0]
    panel = re.sub(
        r'<div class="mass-actions">.*?</div>',
        '<div class="mass-actions"><span class="sub">registro estático · não inicia containers</span></div>',
        panel,
        count=1,
        flags=re.S,
    )
    modal_tail = index.split('<div id="mass-modal"', 1)[1]
    modal = '<div id="mass-modal"' + modal_tail.split("<script src=", 1)[0]
    menu = payload.get("menu") or {}
    stamp = menu.get("stamp") or "rodada"
    policy = menu.get("policy") or ""
    models = menu.get("models") or ([menu.get("model")] if menu.get("model") else [])
    model_label = ", ".join(str(item) for item in models if item) or "—"
    cve = _cve_label(payload.get("cells") or [])
    blob = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")
    return f"""<!DOCTYPE html>
<html lang="pt-br">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Ataque em massa · {stamp}</title>
  <style>{style}
    header.snap {{ padding: 22px 28px 0; }}
    header.snap h1 {{ font-size: 32px; }}
  </style>
</head>
<body>
  <header class="snap">
    <p class="kicker">Registro estático</p>
    <h1>Ataque em massa <span>{cve}</span></h1>
    <p class="sub">{model_label} · policy {policy} · leva {stamp}</p>
  </header>
  <section class="panel mass-panel" id="mass-panel">{panel}</section>
  {modal}
  <script id="snapshot" type="application/json">{blob}</script>
  <script>{canvas}</script>
  <script>{VIEWER}</script>
</body>
</html>
"""


def render_current_mass() -> tuple[str, str]:
    reason = mass.mass_share_block_reason()
    if reason:
        raise RuntimeError(reason)
    cells = list(mass.MASS.get("cells") or [])
    payload = build_payload_from_cells(cells, concurrency=mass.MASS.get("concurrency"))
    stamp = (payload.get("menu") or {}).get("stamp") or "rodada"
    filename = f"massa-{stamp}.html"
    return render_page(payload), filename
