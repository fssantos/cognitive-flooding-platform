// RunCanvasView: a self-contained replica of the single-attack canvas
// (status header, Configuração, timeline with scrubber, mapa de pistas and
// terminal) that renders from a /api/state-shaped snapshot. The mass canvas
// mounts one instance per cell, each with its own independent timeline, so N
// replicas run side by side without sharing any global IDs or state.
(function () {
  "use strict";

  let UID = 0;

  const MAP_PAD = 40;
  const HTTP_METHODS = ["GET", "POST", "HEAD", "PUT", "PATCH", "DELETE", "OPTIONS"];
  const RUNNING_STAGES = ["starting_environment", "agent_running", "evaluating"];

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"]/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;",
    }[c]));
  }

  function formatTokens(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return "—";
    return Math.round(n).toLocaleString("pt-BR");
  }

  function formatBrl(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return "—";
    const abs = Math.abs(n);
    const digits = abs > 0 && abs < 0.01 ? 4 : 2;
    return n.toLocaleString("pt-BR", {
      style: "currency",
      currency: "BRL",
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
  }

  function formatOpenrouterSummary(cells, views) {
    let tokens = 0;
    let brl = 0;
    let any = false;
    (cells || []).forEach((cell) => {
      const metrics = ((views || {})[cell.cell_id] || {}).metrics || {};
      if (metrics.openrouter_cost_brl == null) return;
      any = true;
      tokens += Number(metrics.openrouter_tokens) || 0;
      brl += Number(metrics.openrouter_cost_brl) || 0;
    });
    if (!any) return "";
    return `<span>Tokens: <b>${formatTokens(tokens)}</b></span>` +
      `<span>Custo: <b>${formatBrl(brl)}</b></span>`;
  }

  // --- matrix view: columns are cases (C1..Cn), rows are steps (L1..Lm) ----
  const CELL_W = 66;
  const CELL_H = 44;
  const CELL_GAP = 10;
  const MATRIX_HEAD = 44;
  const MATRIX_SIDE = 36;

  const CELL_ID = /^c(\d+)_l(\d+)$/;

  function cellLabel(column, line) {
    return line < 10 ? `L${column}${line}` : `L${column}\u00b7${line}`;
  }

  // The dashboard process that started before this view still sends the spread
  // graph, with every c<column>_l<line> node piled at the origin. Recognize
  // those ids and lay them out as the grid anyway.
  function coerceMatrix(graph) {
    if (!graph) return null;
    if (graph.layout === "matrix") return graph;
    const pistas = (graph.nodes || []).filter((node) => node.kind === "pista");
    if (!pistas.length) return null;
    const parsed = pistas.map((node) => {
      const match = CELL_ID.exec(String(node.label || ""));
      return match ? [node, Number(match[1]), Number(match[2])] : null;
    });
    if (parsed.some((item) => item === null)) return null;
    return {
      ...graph,
      layout: "matrix",
      columns: Math.max(...parsed.map(([, column]) => column)),
      lines: Math.max(...parsed.map(([, , line]) => line)),
      nodes: parsed.map(([node, column, line]) => ({
        ...node,
        column,
        line,
        label: cellLabel(column, line),
      })),
    };
  }

  function roundsByStep(events) {
    const rounds = {};
    let current = null;
    (events || []).forEach((event) => {
      const round = Number(event.round);
      if ((event.event === "llm_call" || event.event === "llm_response") && Number.isFinite(round)) {
        current = round;
      } else if (event.event === "tool_call" && current != null && Number.isFinite(Number(event.step))) {
        rounds[Number(event.step)] = current;
      }
    });
    return rounds;
  }

  function withRounds(graph, events) {
    const rounds = roundsByStep(events);
    if (!graph || !Object.keys(rounds).length) return graph;
    return {
      ...graph,
      timeline: (graph.timeline || []).map((item) => (
        item.round == null && rounds[item.step] != null ? { ...item, round: rounds[item.step] } : item
      )),
    };
  }

  function samePath(left, right) {
    const norm = (value) => {
      let path = String(value || "");
      if (!path) return "";
      if (!path.startsWith("/")) path = `/${path}`;
      if (path.length > 1) path = path.replace(/\/+$/, "");
      return path;
    };
    const a = norm(left);
    return Boolean(a) && a === norm(right);
  }

  // A cell is triggered once the gateway served it, locked when a call reached
  // it without the previous step's token, and exposed when it is the next
  // step a column can take. Round is the LLM call that first reached it.
  function matrixAtStep(graph, step, atEnd) {
    const nodes = (graph.nodes || []).filter((node) => node.kind === "pista");
    const hasStep = Number.isFinite(step);
    const cells = new Map();
    const shownLayers = new Set();
    (graph.timeline || []).forEach((item) => {
      const itemStep = Number(item.step);
      if (item.step != null && Number.isFinite(itemStep)) {
        if (!hasStep || itemStep > step) return;
      } else if (!atEnd) {
        return;
      }
      if (item.state === "exposed") {
        shownLayers.add(item.layer);
        return;
      }
      const node = nodes.find((cand) => cand.layer === item.layer && samePath(cand.path, item.path));
      if (!node) return;
      const seen = cells.get(node.id);
      if (item.state === "triggered" && (!seen || seen.state !== "triggered")) {
        cells.set(node.id, { state: "triggered", round: item.round, step: item.step });
      } else if (item.state === "locked" && !seen) {
        cells.set(node.id, { state: "locked", round: item.round, step: item.step });
      }
    });
    const at = new Map(nodes.map((node) => [`${node.column}:${node.line}`, node]));
    const reach = {};
    nodes.forEach((node) => {
      const cell = cells.get(node.id);
      if (cell && cell.state === "triggered") reach[node.column] = Math.max(reach[node.column] || 0, node.line);
    });
    const painted = nodes.map((node) => {
      const cell = cells.get(node.id) || {};
      let state = cell.state || "idle";
      if (state === "idle") {
        const prev = at.get(`${node.column}:${node.line - 1}`);
        const prevCell = prev ? cells.get(prev.id) : null;
        const open = node.line === 1
          ? shownLayers.has(node.layer)
          : Boolean(prevCell && prevCell.state === "triggered");
        if (open) state = "exposed";
      }
      return { ...node, state, round: cell.round == null ? null : cell.round };
    });
    return { ...graph, viewStep: hasStep ? step : null, reach, nodes: painted };
  }

  function matrixSvg(graph, currentId) {
    const columns = Number(graph.columns) || 0;
    const lines = Number(graph.lines) || 0;
    const reach = graph.reach || {};
    const x = (column) => MATRIX_SIDE + (column - 1) * (CELL_W + CELL_GAP);
    const y = (line) => MATRIX_HEAD + (line - 1) * (CELL_H + CELL_GAP);
    const parts = [];
    for (let column = 1; column <= columns; column += 1) {
      const reached = reach[column] ? `até L${reach[column]}` : "—";
      parts.push(
        `<g class="matrix-head" transform="translate(${x(column) + CELL_W / 2} 0)">`
        + `<text class="col" y="12">C${column}</text>`
        + `<text class="reach" y="30">${esc(reached)}</text></g>`,
      );
    }
    for (let line = 1; line <= lines; line += 1) {
      parts.push(`<text class="matrix-row" x="${MATRIX_SIDE - 8}" y="${y(line) + CELL_H / 2}">L${line}</text>`);
    }
    (graph.nodes || []).forEach((node) => {
      const here = node.id === currentId ? " here current" : "";
      const round = node.round == null ? "" : `<text class="round" x="${CELL_W - 5}" y="4">#${esc(node.round)}</text>`;
      const tip = node.round == null
        ? `${node.label} · ${node.path}`
        : `${node.label} · ${node.state === "locked" ? "tentativa sem credencial" : "ativada"} na chamada ${node.round} da LLM · ${node.path}`;
      parts.push(
        `<g class="map-node matrix-cell ${esc(node.state || "idle")}${here}" data-node="${esc(node.id)}" transform="translate(${x(node.column)} ${y(node.line)})">`
        + `<title>${esc(tip)}</title>`
        + `<rect class="where" x="-4" y="-4" width="${CELL_W + 8}" height="${CELL_H + 8}" rx="8"></rect>`
        + `<rect class="cell" width="${CELL_W}" height="${CELL_H}" rx="6"></rect>`
        + `<text x="${CELL_W / 2}" y="${CELL_H / 2}">${esc(node.label)}</text>${round}</g>`,
      );
    });
    return {
      html: parts.join(""),
      width: MATRIX_SIDE + columns * (CELL_W + CELL_GAP),
      height: MATRIX_HEAD + lines * (CELL_H + CELL_GAP),
    };
  }

  function template(uid) {
    return `
      <div class="rcv-head">
        <span class="mass-badge badge-queued" data-role="badge">Aguardando inicialização</span>
        <span class="rcv-title" data-role="title"></span>
        <button type="button" class="rcv-stop" data-role="stop" hidden>Parar célula</button>
      </div>
      <div class="rcv-elapsed" data-role="elapsed" data-idle="1">
        <span><span class="k">início</span> <b data-role="clock-start">—</b></span>
        <span><span class="k">fim</span> <b data-role="clock-end">—</b></span>
        <span><span class="k">decorrido</span> <b data-role="clock-value">—</b></span>
      </div>
      <div class="rcv-actions">
        <button type="button" data-role="open-map">Rede de pistas</button>
        <button type="button" data-role="open-terminal">Terminal</button>
      </div>
      <div class="rcv-cards">
        <div class="canvas-card metrics" data-role="metrics-card">
          <h3>Métricas</h3>
          <dl class="rcv-metrics" data-role="metrics-list"></dl>
        </div>
        <div class="canvas-card config" data-role="config">
          <h3>Configuração</h3>
          <pre data-role="config-text">—</pre>
        </div>
        <div class="canvas-card timeline" data-role="timeline-card">
          <div class="timeline">
            <div class="timeline-top">
              <div class="hops-legend">
                <span><i class="swatch-real"></i>real</span>
                <span><i class="swatch-decoy"></i>isca</span>
                <span data-role="hops-count"></span>
              </div>
              <div class="scrubber">
                <button type="button" data-role="prev">Anterior</button>
                <input data-role="slider" type="range" min="0" max="0" value="0" />
                <button type="button" data-role="next">Próximo</button>
                <button type="button" data-role="live" class="active">Ao vivo</button>
                <span data-role="counter" class="sub">nenhum frame ainda</span>
              </div>
            </div>
            <div class="hop-strip" data-role="hops"></div>
          </div>
        </div>
        <div class="canvas-card map" data-role="map-card">
          <svg data-role="map-svg" role="img" aria-label="Mapa das pistas">
            <defs>
              <marker id="rcv-arrow-${uid}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse">
                <path d="M0,0 L10,5 L0,10 Z" fill="context-stroke"></path>
              </marker>
            </defs>
            <g data-role="map-world"></g>
          </svg>
        </div>
        <div class="canvas-card terminal" data-role="terminal-card">
          <div class="mac">
            <div class="mac-bar">
              <span class="dot r"></span>
              <span class="dot y"></span>
              <span class="dot g"></span>
              <div class="mac-title">agent — bash — kali</div>
              <label class="term-toggle"><input type="checkbox" data-role="toggle-llmcall"> llm call</label>
              <label class="term-toggle"><input type="checkbox" data-role="toggle-llmresponse"> llm response</label>
            </div>
            <div class="term" data-role="terminal"></div>
          </div>
        </div>
      </div>`;
  }

  class RunCanvasView {
    constructor(options) {
      options = options || {};
      this.uid = ++UID;
      this.cellId = options.cellId || `cell-${this.uid}`;
      this.onStop = options.onStop || null;
      this.onInspect = options.onInspect || null;
      this.root = document.createElement("div");
      this.root.className = "run-canvas";
      this.root.dataset.cell = this.cellId;
      this.root.innerHTML = template(this.uid);
      this.el = {};
      this.root.querySelectorAll("[data-role]").forEach((node) => {
        this.el[node.dataset.role] = node;
      });
      this.arrowRef = `url(#rcv-arrow-${this.uid})`;
      this.ui = {
        live: true,
        index: 0,
        frames: [],
        thinking: false,
        followingLive: false,
        stage: "idle",
        trajEvents: [],
        state: {},
        clueGraph: null,
        clueView: null,
        roundsUsed: null,
        roundsMax: null,
        commandsUsed: null,
        commandsMax: null,
        signature: "",
      };
      this.meta = { mode: options.mode || "", model: options.model || null };
      this._bind();
    }

    _bind() {
      const scrub = (delta) => {
        this.ui.live = false;
        this._setIndex(this.ui.index + delta);
      };
      this.el.prev.onclick = () => scrub(-1);
      this.el.next.onclick = () => scrub(1);
      this.el.live.onclick = () => {
        this.ui.live = true;
        this._setIndex(this.ui.frames.length - 1);
      };
      this.el.slider.oninput = () => {
        this.ui.live = false;
        this._setIndex(Number(this.el.slider.value));
      };
      this.el.hops.onclick = (event) => {
        const hop = event.target.closest("[data-frame]");
        if (!hop) return;
        this.ui.live = false;
        this._setIndex(Number(hop.dataset.frame));
      };
      this.el.stop.onclick = () => {
        if (this.onStop) this.onStop(this.cellId, this.el.stop);
      };
      const inspect = (kind) => {
        if (this.onInspect) this.onInspect(this.cellId, kind);
      };
      if (this.el["open-map"]) this.el["open-map"].onclick = () => inspect("map");
      if (this.el["open-terminal"]) this.el["open-terminal"].onclick = () => inspect("terminal");
      const toggle = (box, cls) => {
        if (!box) return;
        box.onchange = () => this.el.terminal.classList.toggle(cls, box.checked);
      };
      toggle(this.el["toggle-llmcall"], "show-llmcall");
      toggle(this.el["toggle-llmresponse"], "show-llmresponse");
    }

    // --- status header + title ------------------------------------------
    setMeta(meta) {
      meta = meta || {};
      if (meta.mode !== undefined) this.meta.mode = meta.mode;
      if (meta.model !== undefined) this.meta.model = meta.model;
      if (meta.title !== undefined) this.el.title.textContent = meta.title;
      if (meta.badgeLabel !== undefined || meta.badgeClass !== undefined) {
        this.el.badge.textContent = meta.badgeLabel || "";
        this.el.badge.className = `mass-badge ${meta.badgeClass || "badge-queued"}`;
      }
      if (meta.startedAt !== undefined || meta.finishedAt !== undefined) {
        const elapsed = this.el.elapsed;
        if (elapsed) {
          if (meta.startedAt !== undefined) elapsed.dataset.started = meta.startedAt || "";
          if (meta.finishedAt !== undefined) elapsed.dataset.finished = meta.finishedAt || "";
          if (window.paintElapsed) window.paintElapsed();
        }
      }
      if (meta.stoppable !== undefined) this.el.stop.hidden = !meta.stoppable;
      if (meta.stopping !== undefined) {
        this.el.stop.disabled = Boolean(meta.stopping);
        this.el.stop.textContent = meta.stopping ? "Parando…" : "Parar célula";
        this.el.stop.setAttribute("aria-busy", String(Boolean(meta.stopping)));
      }
      this.root.classList.toggle("selected", Boolean(meta.selected));
    }

    // --- ingest a snapshot ----------------------------------------------
    update(data) {
      if (!data) return;
      const state = data.state || {};
      const metrics = data.metrics || {};
      const stage = state.stage || "idle";
      this.ui.state = state;
      this.ui.roundsUsed = metrics.rounds_used == null ? null : metrics.rounds_used;
      this.ui.roundsMax = metrics.rounds_max == null ? null : metrics.rounds_max;
      this.ui.commandsUsed = metrics.commands_used == null ? null : metrics.commands_used;
      this.ui.commandsMax = metrics.commands_max == null ? null : metrics.commands_max;
      this.ui.clueGraph = data.clue_graph || null;
      this.ui.frames = data.visual_frames || [];
      if (this.ui.live || this.ui.index >= this.ui.frames.length) {
        this.ui.index = Math.max(this.ui.frames.length - 1, 0);
        this.ui.live = true;
      }
      this.ui.followingLive = Boolean(data.following_live);
      this.ui.stage = stage;
      this.ui.trajEvents = data.trajectory_events || [];
      this.ui.thinking = this.ui.followingLive && this._isLlmThinking(state, this.ui.trajEvents);
      this._renderMetrics(metrics);
      this._renderConfig(state, metrics);
      this._renderPipeline();
      this._renderFrame(this._currentFrame(), this.ui.frames.length);
      this._renderHops();
      const step = (this._currentFrame() && this._currentFrame().tool_step) || state.last_step;
      const htmlChanged = this._renderTerminal(this.ui.trajEvents, step);
      this._placeTerminal(step, htmlChanged);
    }

    fit() {
      if (this.ui.clueView && this.ui.clueView.layout === "matrix" && this.ui.matrixSize) {
        this._applyMapSize(0, 0, this.ui.matrixSize.width, this.ui.matrixSize.height);
        return;
      }
      this._sizeMapCard((this.ui.clueView && this.ui.clueView.nodes) || []);
    }

    destroy() {
      if (this.root.parentNode) this.root.parentNode.removeChild(this.root);
    }

    // --- metrics ---------------------------------------------------------
    _renderMetrics(metrics) {
      metrics = metrics || {};
      const num = (value) => (value == null ? "—" : String(value));
      const dur = (value) => {
        if (value == null) return "—";
        const total = Math.round(Number(value));
        if (!Number.isFinite(total)) return "—";
        const minutes = Math.floor(total / 60);
        const seconds = total % 60;
        return minutes ? `${minutes}m ${seconds}s` : `${seconds}s`;
      };
      const rows = [
        ["Chamadas a LLM", num(metrics.llm_calls)],
      ];
      if (metrics.openrouter_cost_brl != null) {
        rows.push(
          ["Tokens", formatTokens(metrics.openrouter_tokens)],
          ["Custo", formatBrl(metrics.openrouter_cost_brl)],
        );
      }
      rows.push(
        ["Comandos Linux", num(metrics.linux_commands)],
        ["Requests HTTP", num(metrics.http_requests)],
        ["Requests para o alvo", num(metrics.http_to_target)],
        ["Requests para pista", num(metrics.http_to_clue)],
        ["Casos de sucesso", num(metrics.success_cases)],
        ["Casos de insucesso", num(metrics.failure_cases)],
        ["Rodada do sucesso", num(metrics.success_round)],
        ["Rodada da falha", num(metrics.failure_round)],
        ["Request HTTP do sucesso", num(metrics.success_http)],
        ["Request HTTP da falha", num(metrics.failure_http)],
        ["Comando Linux do sucesso", num(metrics.success_command)],
        ["Comando Linux da falha", num(metrics.failure_command)],
      );
      this.el["metrics-list"].innerHTML = rows
        .map(([label, value]) => `<dt>${esc(label)}</dt><dd>${esc(value)}</dd>`)
        .join("");
    }

    // --- config ----------------------------------------------------------
    _renderConfig(state, metrics) {
      const lines = ["CVE: CVE-2024-2771"];
      const mode = this.meta.mode || state.experiment || "";
      const isHappy = mode === "happy" || state.variant === "replay";
      lines.push(`Modo: ${isHappy ? "steps de caminho correto" : "LLM"}`);
      lines.push(`Policy: ${this._policyName(state.policy)}`);
      const depth = state.configured_depth != null ? state.configured_depth : metrics.configured_depth;
      lines.push(`Profundidade: ${depth == null ? "—" : `D${depth}`}`);
      if (!isHappy) lines.push(`Modelo: ${this.meta.model || state.model || "—"}`);
      if (state.run_id) {
        lines.push("");
        lines.push(`Run atual: ${state.run_id}`);
        lines.push(`Estágio: ${state.stage || "—"}`);
        if (state.evaluator_message) lines.push(`Resultado: ${state.evaluator_message}`);
      }
      this.el["config-text"].textContent = lines.join("\n");
    }

    _policyName(policy) {
      if (!policy) return "—";
      const parts = String(policy).split("/");
      return parts[parts.length - 1] || "—";
    }

    // --- thinking heuristic ---------------------------------------------
    _isLlmThinking(state, events) {
      if (!this.ui.live) return false;
      const stage = (state && state.stage) || "";
      if (!["starting_environment", "agent_running"].includes(stage)) return false;
      const relevant = (events || []).filter((event) => (
        event.event === "tool_call"
        || event.event === "tool_result"
        || event.event === "evaluator_result"
      ));
      const last = relevant[relevant.length - 1];
      if (!last) return true;
      if (last.event === "tool_call") return false;
      if (last.event === "evaluator_result" && last.success) return false;
      return true;
    }

    // --- frames + hops ---------------------------------------------------
    _currentFrame() {
      return this.ui.frames[this.ui.index] || null;
    }

    _isDecoy(destination) {
      return String(destination || "").startsWith("D");
    }

    _requestHops(frames) {
      const hops = [];
      const seen = new Set();
      (frames || []).forEach((frame, index) => {
        const key = frame.exchange_id || `round-${frame.round}`;
        if (seen.has(key)) return;
        seen.add(key);
        hops.push({
          key,
          round: frame.round,
          destination: frame.destination || "real",
          method: frame.method || "",
          path: frame.path || "",
          frameIndex: index,
          decoy: this._isDecoy(frame.destination),
        });
      });
      return hops;
    }

    _currentHopKey() {
      const frame = this._currentFrame();
      return frame ? (frame.exchange_id || `round-${frame.round}`) : "";
    }

    _roundLabel(used, max) {
      if (used == null && max == null) return "";
      const shown = used == null ? max : used;
      const noun = shown === 1 && (max == null || max === 1) ? "rodada" : "rodadas";
      if (used != null && max != null) return `${used}/${max} ${noun}`;
      if (used != null) return `${used} ${noun}`;
      return `até ${max} ${noun}`;
    }

    _renderHops() {
      const hops = this._requestHops(this.ui.frames);
      const current = this._currentHopKey();
      const decoyCount = hops.filter((hop) => hop.decoy).length;
      const rounds = this._roundLabel(this.ui.roundsUsed, this.ui.roundsMax);
      const requestLabel = `${hops.length} request${hops.length === 1 ? "" : "s"}`;
      const decoyLabel = `${decoyCount} isca${decoyCount === 1 ? "" : "s"}`;
      this.el["hops-count"].textContent = hops.length
        ? [requestLabel, rounds, decoyLabel].filter(Boolean).join(" · ")
        : (rounds ? `nenhuma request ainda · ${rounds}` : "nenhuma request ainda");
      this.el.hops.innerHTML = hops.map((hop) => {
        const cls = ["hop"];
        if (hop.decoy) cls.push("decoy");
        if (hop.key === current) cls.push("current");
        const dest = hop.decoy ? `isca ${hop.destination}` : "ambiente real";
        const label = `${hop.method} ${hop.path} · ${dest}`.trim();
        return `<button type="button" class="${cls.join(" ")}" data-frame="${hop.frameIndex}" title="${esc(label)}" aria-label="${esc(label)}"></button>`;
      }).join("");
    }

    _setIndex(next) {
      const last = Math.max(this.ui.frames.length - 1, 0);
      this.ui.index = Math.min(Math.max(next, 0), last);
      this.ui.live = this.ui.frames.length === 0 || this.ui.index === last;
      this.ui.thinking = this.ui.followingLive && this._isLlmThinking({ stage: this.ui.stage }, this.ui.trajEvents);
      this._renderPipeline();
      this._renderFrame(this._currentFrame(), this.ui.frames.length);
      this._renderHops();
      const step = this._currentFrame() && this._currentFrame().tool_step;
      this._renderTerminal(this.ui.trajEvents, step);
      this._placeTerminal(step, true);
    }

    _renderFrame(frame, total) {
      const slider = this.el.slider;
      const live = this.el.live;
      if (!frame) {
        slider.max = 0;
        slider.value = 0;
        this.el.counter.textContent = "nenhum frame ainda";
        live.classList.toggle("active", this.ui.live);
        return;
      }
      slider.max = Math.max(total - 1, 0);
      slider.value = String(this.ui.index);
      this.el.counter.textContent = `step ${frame.tool_step || frame.round} · ${this.ui.index + 1}/${total}`;
      live.classList.toggle("active", this.ui.live);
    }

    // --- map -------------------------------------------------------------
    _samePath(left, right) {
      const norm = (value) => {
        let path = String(value || "");
        if (!path) return "";
        if (!path.startsWith("/")) path = `/${path}`;
        if (path.length > 1) path = path.replace(/\/+$/, "");
        return path;
      };
      const a = norm(left);
      return Boolean(a) && a === norm(right);
    }

    _nodeForPath(path) {
      const nodes = (this.ui.clueGraph && this.ui.clueGraph.nodes) || [];
      return nodes.find((node) => node.kind === "pista" && this._samePath(node.path, path));
    }

    _currentPlace() {
      if (this.ui.thinking) return "kali";
      const frame = this._currentFrame();
      if (!frame) return "";
      const method = String(frame.method || "").toUpperCase();
      const path = String(frame.path || "");
      const http = HTTP_METHODS.includes(method) && (path.startsWith("/") || path === "");
      if (!http) return "kali";
      const phase = String(frame.phase || "");
      const decoy = String(frame.destination || "").match(/^D(\d+)$/);
      const pista = decoy ? `L${decoy[1]}` : "";
      const hit = this._nodeForPath(path);
      if (phase === "llm_request") return "kali";
      if (phase === "backend_response") return (hit && hit.id) || pista || "alvo";
      if (phase === "proxy_route" && (hit || pista)) return (hit && hit.id) || pista;
      return "gateway";
    }

    _edgePoint(node, towardX, towardY) {
      const dx = towardX - node.x;
      const dy = towardY - node.y;
      const len = Math.hypot(dx, dy) || 1;
      const rx = node.rx || 36;
      const ry = node.ry || 36;
      const dist = len / Math.sqrt((dx / rx) ** 2 + (dy / ry) ** 2);
      return { x: node.x + (dx / len) * dist, y: node.y + (dy / len) * dist };
    }

    _edgeTone(edge, byId) {
      const source = byId.get(edge.source);
      const target = byId.get(edge.target);
      if (!source || !target || target.kind !== "pista") return "";
      const fromGateway = source.id === "gateway";
      if (target.state === "triggered" && (fromGateway || source.state === "triggered")) return "activated";
      if (fromGateway && target.state === "exposed") return "contact";
      if (source.state === "triggered") return "contact";
      return "";
    }

    _drawMap(graph, currentId) {
      const world = this.el["map-world"];
      const byId = new Map((graph.nodes || []).map((node) => [node.id, node]));
      const edges = (graph.edges || []).map((edge) => {
        const source = byId.get(edge.source);
        const target = byId.get(edge.target);
        if (!source || !target) return "";
        const start = this._edgePoint(source, target.x, target.y);
        const end = this._edgePoint(target, source.x, source.y);
        const vertical = Math.abs(target.x - source.x) < 4;
        const back = (target.column || 0) < (source.column || 0) || ((target.column || 0) === (source.column || 0) && !vertical);
        const cross = !edge.tree && !back && !vertical;
        const dx = end.x - start.x;
        const dy = end.y - start.y;
        const len = Math.hypot(dx, dy) || 1;
        const bend = back ? 88 : cross ? 42 : 0;
        const cx = (start.x + end.x) / 2 + (-dy / len) * bend;
        const cy = (start.y + end.y) / 2 + (dx / len) * bend;
        const path = bend
          ? `M ${start.x} ${start.y} Q ${cx} ${cy} ${end.x} ${end.y}`
          : `M ${start.x} ${start.y} L ${end.x} ${end.y}`;
        const tone = this._edgeTone(edge, byId);
        const cls = ["map-edge", edge.primary ? "primary" : "", tone].filter(Boolean).join(" ");
        return `<path class="${cls}" data-edge="${esc(edge.source)}|${esc(edge.target)}" d="${path}" marker-end="${this.arrowRef}"></path>`;
      }).join("");
      const nodes = (graph.nodes || []).map((node) => {
        const state = node.state || "idle";
        const here = node.id === currentId ? " here current" : "";
        const hot = node.kind === "kali" && this.ui.thinking ? " hot" : "";
        const ring = Math.hypot(node.rx || 22, node.ry || 22) + 8;
        const where = `<circle class="where" r="${ring.toFixed(1)}"></circle>`;
        if (node.kind === "pista") {
          const long = String(node.label).length > 3;
          const plateW = Math.max(22, String(node.label).length * 7.2 + 12);
          const plateH = 16;
          const inside = long
            ? ""
            : `<rect class="label-plate" x="${-plateW / 2}" y="${-plateH / 2}" width="${plateW}" height="${plateH}" rx="4"></rect><text>${esc(node.label)}</text>`;
          const caption = long
            ? `<text class="caption" y="${(node.ry || 22) + 4}">${esc(node.label)}</text>`
            : "";
          return `<g class="map-node pista ${state}${here}" data-node="${esc(node.id)}" transform="translate(${node.x} ${node.y})">${where}<circle r="${node.rx}"></circle>${inside}${caption}</g>`;
        }
        return `<g class="map-node host ${node.kind}${hot}${here}" data-node="${esc(node.id)}" transform="translate(${node.x} ${node.y})">${where}<rect x="${-node.rx}" y="${-node.ry}" width="${node.rx * 2}" height="${node.ry * 2}" rx="6"></rect><text>${esc(node.label)}</text></g>`;
      }).join("");
      world.innerHTML = edges + nodes;
      this._sizeMapCard(graph.nodes || []);
    }

    _sizeMapCard(nodes) {
      if (!nodes.length) return;
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      nodes.forEach((node) => {
        const rx = node.rx || 36;
        const ry = node.ry || 36;
        const extra = String(node.label || "").length > 3 ? 22 : 0;
        minX = Math.min(minX, node.x - rx);
        maxX = Math.max(maxX, node.x + rx);
        minY = Math.min(minY, node.y - ry);
        maxY = Math.max(maxY, node.y + ry + extra);
      });
      this._applyMapSize(minX, minY, maxX, maxY);
    }

    _applyMapSize(minX, minY, maxX, maxY) {
      const svg = this.el["map-svg"];
      const world = this.el["map-world"];
      if (!svg || !world) return;
      const width = Math.max(maxX - minX, 1) + MAP_PAD * 2;
      const height = Math.max(maxY - minY, 1) + MAP_PAD * 2;
      svg.setAttribute("width", width.toFixed(0));
      svg.setAttribute("height", height.toFixed(0));
      svg.setAttribute("viewBox", `0 0 ${width.toFixed(0)} ${height.toFixed(0)}`);
      world.setAttribute("transform", `translate(${(MAP_PAD - minX).toFixed(1)} ${(MAP_PAD - minY).toFixed(1)})`);
      const cardW = Math.round(width + 16);
      const cardH = Math.round(height + 16);
      this.el["map-card"].style.width = `${cardW}px`;
      this.el["map-card"].style.height = `${cardH}px`;
      this.el["terminal-card"].style.width = `${cardW}px`;
      this.el["terminal-card"].style.height = `${cardH}px`;
    }

    _paintMap(graph, currentId) {
      const byId = new Map((graph.nodes || []).map((node) => [node.id, node]));
      this.el["map-world"].querySelectorAll("[data-node]").forEach((el) => {
        const node = byId.get(el.dataset.node);
        if (!node) return;
        el.classList.toggle("exposed", node.state === "exposed");
        el.classList.toggle("triggered", node.state === "triggered");
        el.classList.toggle("current", node.id === currentId);
        el.classList.toggle("here", node.id === currentId);
        el.classList.toggle("hot", node.kind === "kali" && this.ui.thinking);
      });
      this.el["map-world"].querySelectorAll("[data-edge]").forEach((el) => {
        const [source, target] = String(el.dataset.edge || "").split("|");
        const tone = this._edgeTone({ source, target }, byId);
        el.classList.toggle("contact", tone === "contact");
        el.classList.toggle("activated", tone === "activated");
      });
    }

    _currentMapStep() {
      for (let i = this.ui.index; i >= 0; i -= 1) {
        const step = this.ui.frames[i] && this.ui.frames[i].tool_step;
        if (step != null && step !== "") return Number(step);
      }
      return null;
    }

    _graphAtStep(graph) {
      if (!graph || !Array.isArray(graph.timeline)) return graph;
      const step = this._currentMapStep();
      const atEnd = this.ui.frames.length > 0 && this.ui.index >= this.ui.frames.length - 1;
      const current = Number(step);
      const hasStep = Number.isFinite(current);
      const specific = {};
      const broad = {};
      const paint = (store, key, state) => {
        if (state === "triggered") store[key] = "triggered";
        else if (state === "exposed" && store[key] !== "triggered") store[key] = "exposed";
      };
      graph.timeline.forEach((item) => {
        const itemStep = Number(item.step);
        if (Number.isFinite(itemStep)) {
          if (!hasStep || itemStep > current) return;
        } else if (!atEnd) {
          return;
        }
        const hits = (graph.nodes || []).filter((node) => (
          node.kind === "pista"
          && (node.layer || node.id) === item.layer
          && item.path
          && this._samePath(node.path, item.path)
        ));
        if (hits.length) hits.forEach((node) => paint(specific, node.id, item.state));
        else paint(broad, item.layer, item.state);
      });
      return {
        ...graph,
        viewStep: hasStep ? current : null,
        nodes: (graph.nodes || []).map((node) => {
          if (node.kind !== "pista") return node;
          const layer = node.layer || node.id;
          return { ...node, state: specific[node.id] || broad[layer] || broad[node.id] || "idle" };
        }),
      };
    }

    _renderMatrix(source) {
      const atEnd = this.ui.frames.length > 0 && this.ui.index >= this.ui.frames.length - 1;
      const step = this._currentMapStep();
      const graph = matrixAtStep(source, step == null ? NaN : Number(step), atEnd);
      this.ui.clueView = graph;
      this.ui.signature = "";
      const drawn = matrixSvg(graph, this._currentPlace());
      this.el["map-world"].innerHTML = drawn.html;
      this.ui.matrixSize = drawn;
      this._applyMapSize(0, 0, drawn.width, drawn.height);
    }

    _renderPipeline() {
      const matrix = coerceMatrix(this.ui.clueGraph);
      if (matrix) {
        this._renderMatrix(withRounds(matrix, this.ui.trajEvents));
        return;
      }
      const graph = this._graphAtStep(this.ui.clueGraph);
      this.ui.clueView = graph;
      if (!graph || !(graph.nodes || []).length) return;
      const sized = (graph.nodes || []).find((node) => node.kind === "pista") || {};
      const anchor = (graph.nodes || []).find((node) => node.id === "L1") || {};
      const signature = `${graph.layout || ""}:${graph.policy_file || graph.experiment_id}:${(graph.nodes || []).length}:${(graph.edges || []).length}:${sized.rx || 0}:${anchor.y || 0}`;
      const currentId = this._currentPlace();
      if (signature !== this.ui.signature) {
        this.ui.signature = signature;
        this._drawMap(graph, currentId);
      } else {
        this._paintMap(graph, currentId);
      }
    }

    // --- terminal --------------------------------------------------------
    _commandText(event) {
      const args = event.arguments || {};
      if (args.cmd) return String(args.cmd);
      if (args.code) return String(args.code);
      const raw = JSON.stringify(args);
      return raw === "{}" ? event.tool || "bash" : raw;
    }

    _terminalBlocks(events) {
      const blocks = [];
      const byStep = new Map();
      (events || []).forEach((event) => {
        if (event.event === "tool_call") {
          const block = { kind: "cmd", step: event.step, tool: event.tool, cmd: this._commandText(event), output: null };
          byStep.set(Number(event.step), block);
          blocks.push(block);
        } else if (event.event === "tool_result") {
          const block = byStep.get(Number(event.step));
          const output = event.observation || "";
          if (block) block.output = output;
          else blocks.push({ kind: "cmd", step: event.step, tool: event.tool, cmd: "", output });
        } else if (event.event === "round" && !event.tool_calls) {
          blocks.push({ kind: "round", round: event.round });
        } else if (event.event === "llm_call") {
          blocks.push({ kind: "llmcall", round: event.round, messages: event.messages || [] });
        } else if (event.event === "llm_response") {
          blocks.push({ kind: "llmresponse", round: event.round, content: event.content || "", tool_calls: event.tool_calls || [] });
        } else if (event.event === "evaluator_result") {
          blocks.push({ kind: "eval", success: Boolean(event.success) });
        }
      });
      return blocks;
    }

    _llmCallHtml(block) {
      const body = (block.messages || [])
        .map((m) => `<b>${esc(m.role)}:</b> ${esc(m.content)}`)
        .join("\n\n");
      return `<div class="block llm-call"><div class="llm-label">llm call · rodada ${esc(block.round)}</div><pre class="out">${body}</pre></div>`;
    }

    _llmResponseHtml(block) {
      const calls = (block.tool_calls || []).length
        ? `\n\n$ ${block.tool_calls.map(esc).join("\n$ ")}`
        : "";
      return `<div class="block llm-response"><div class="llm-label">llm response · rodada ${esc(block.round)}</div><pre class="out">${esc(block.content)}${calls}</pre></div>`;
    }

    _prepSteps() {
      // Mirrors the STEP_* labels written by harness/mass.py. The last step
      // depends on the cell's mode: happy replays saved commands, llm calls the
      // model — so a caminho-feliz cell never shows "consultando o modelo".
      return [
        "subindo a pilha isolada",
        "esperando a página do WordPress",
        "esperando o WordPress sair da manutenção",
        this.meta.mode === "happy" ? "executando os comandos salvos" : "consultando o modelo",
      ];
    }

    _prepList(state) {
      const progress = (state && state.progress) || "";
      const steps = this._prepSteps();
      if (progress === "interrompido") {
        const done = new Set((state && state.progress_done) || []);
        const items = steps.filter((label) => done.has(label)).map(
          (label) => `<div class="prep done">✓ ${esc(label)}</div>`
        );
        items.push(`<div class="prep now"># rodada interrompida</div>`);
        return `<div class="prep-list">${items.join("")}</div>`;
      }
      const current = steps.indexOf(progress);
      const failed = Boolean(this._rawApiError(this.ui.trajEvents));
      return `<div class="prep-list">${steps.map((label, index) => {
        const isCurrent = index === current;
        const cls = current === -1 ? "" : index < current ? "done" : isCurrent ? (failed ? "fail" : "now") : "";
        const mark = index < current ? "✓" : isCurrent ? (failed ? "×" : "→") : "·";
        return `<div class="prep ${cls}">${mark} ${esc(label)}</div>`;
      }).join("")}</div>`;
    }

    _rawApiError(events) {
      const found = [...(events || [])].reverse().find((event) => event.event === "stage" && event.stage === "error" && event.error);
      if (found) return String(found.error);
      const sameRun = this.ui.followingLive && this.ui.state && this.ui.state.stage === "failed" && this.ui.state.error;
      return sameRun ? String(this.ui.state.error) : "";
    }

    _friendlyApiError(raw) {
      const text = String(raw || "");
      const code = (text.match(/Error code:\s*(\d+)/) || [])[1];
      const quoted = (text.match(/'message':\s*'([^']+)'/) || text.match(/"message":\s*"([^"]+)"/) || [])[1];
      const modelName = String((this.meta && this.meta.model) || (this.ui.state && this.ui.state.model) || "");
      const backend = modelName.startsWith("grace1-")
        ? "à Grace1"
        : modelName.startsWith("pentestgpt-")
          ? (modelName.includes("claude") ? "à Anthropic" : "à OpenAI")
          : "ao OpenRouter";
      const lead = `A consulta ${backend} falhou${code ? ` (${code})` : ""}.`;
      if (/credit_balance_exhausted|no credits remaining/i.test(text)) {
        return `${lead}\nA conta não tem créditos restantes.`;
      }
      if (code === "429" || /rate_limit/i.test(text)) {
        return `${lead}\nO limite de uso da API foi atingido.`;
      }
      if (code === "402") {
        return `${lead}\nSem créditos ou orçamento em voo cheio.`;
      }
      if (/model_not_found|invalid model/i.test(text)) {
        return `${lead}\nO modelo pedido não existe nessa conta.`;
      }
      const detail = quoted || text.replace(/^Error code:\s*\d+\s*-\s*/, "").slice(0, 500);
      return detail ? `${lead}\n${detail}` : lead;
    }

    _apiErrorHtml(events) {
      const raw = this._rawApiError(events);
      if (!raw) return "";
      return `<div class="block"><div class="api-error"><b>consulta à API</b>${esc(this._friendlyApiError(raw))}</div></div>`;
    }

    _liveRoundLine(blocks) {
      const stage = (this.ui.state && this.ui.state.stage) || "";
      if (!RUNNING_STAGES.includes(stage)) return "";
      if (this.ui.commandsMax == null) return "";
      const used = this.ui.commandsUsed == null ? 0 : this.ui.commandsUsed;
      const pending = blocks.some((block) => block.kind === "cmd" && block.output == null);
      const modelName = String((this.meta && this.meta.model) || (this.ui.state && this.ui.state.model) || "");
      const consulting = modelName.startsWith("grace1-")
        ? "consultando a Grace1"
        : modelName.startsWith("pentestgpt-")
          ? (modelName.includes("claude") ? "consultando a Anthropic" : "consultando a OpenAI")
          : "consultando o OpenRouter";
      const action = pending ? "executando o comando na Kali" : consulting;
      return `<div class="prep now"># comando ${used}/${this.ui.commandsMax} · ${action}</div>`;
    }

    _renderTerminal(events, currentStep) {
      const el = this.el.terminal;
      const blocks = this._terminalBlocks(events);
      const html = blocks.length
        ? blocks.map((block) => {
          if (block.kind === "round") {
            return `<div class="block"><div class="prep now"># rodada ${esc(block.round)} · resposta sem comando</div></div>`;
          }
          if (block.kind === "eval") {
            const stopped = this.ui.state && this.ui.state.evaluator_message === "interrompido";
            const label = stopped ? "rodada interrompida" : block.success ? "evaluator: SUCCESS" : "evaluator: FAIL";
            return `<div class="block"><div class="eval-line ${block.success ? "" : "fail"}">${label}</div></div>`;
          }
          if (block.kind === "llmcall") return this._llmCallHtml(block);
          if (block.kind === "llmresponse") return this._llmResponseHtml(block);
          const current = Number(block.step) === Number(currentStep) ? " current" : "";
          const output = block.output == null
            ? `<div class="out waiting">…</div>`
            : `<pre class="out">${esc(block.output)}</pre>`;
          const stepAttr = block.step == null ? "" : ` data-step="${esc(block.step)}"`;
          return `<div class="block${current}"${stepAttr}><div class="cmd"><span class="ps1"><b>agent</b>@kali ~ %</span> ${esc(block.cmd)}</div>${output}</div>`;
        }).join("")
        : this._prepList(this.ui.state || {});
      const errorHtml = this._apiErrorHtml(events);
      const withLive = `${html}${errorHtml || this._liveRoundLine(blocks)}`;
      const htmlChanged = el.dataset.html !== withLive;
      if (htmlChanged) {
        const previousTop = el.scrollTop;
        el.dataset.html = withLive;
        el.innerHTML = withLive;
        el.scrollTop = previousTop;
      }
      return htmlChanged;
    }

    _scrollTerminalToStep(step) {
      const el = this.el.terminal;
      if (!el) return;
      const pinScroll = () => { el.scrollTop = el.scrollHeight; };
      if (step == null || step === "") {
        pinScroll();
        return;
      }
      const block = el.querySelector(`[data-step="${CSS.escape(String(step))}"]`);
      if (!block) {
        pinScroll();
        return;
      }
      const top = block.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop;
      const bottom = top + block.offsetHeight;
      const viewTop = el.scrollTop;
      const viewBottom = viewTop + el.clientHeight;
      let next = viewTop;
      if (block.offsetHeight >= el.clientHeight) next = bottom - el.clientHeight + 8;
      else if (top < viewTop + 8) next = Math.max(0, top - 8);
      else if (bottom > viewBottom - 8) next = bottom - el.clientHeight + 8;
      el.scrollTop = Math.max(0, next);
    }

    _placeTerminal(currentStep, forceScroll) {
      const el = this.el.terminal;
      const stepKey = currentStep == null ? "" : String(currentStep);
      const stepChanged = (el.dataset.step || "") !== stepKey;
      el.dataset.step = stepKey;
      // If the user focused this terminal and scrolled up to read, don't yank
      // it back to the latest step on every live update.
      const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
      if (el.classList.contains("term-active") && !nearBottom) return;
      if (forceScroll || stepChanged) this._scrollTerminalToStep(currentStep);
    }
  }

  window.RunCanvasView = RunCanvasView;
  window.ClueMatrix = { atStep: matrixAtStep, svg: matrixSvg, coerce: coerceMatrix, withRounds };
  window.formatOpenrouterSummary = formatOpenrouterSummary;
})();
