// DOM test for the RunCanvasView component. Run via tests/test_run_canvas_dom.py
// (which skips when node/jsdom are unavailable) or directly:
//
//   node tests/run_canvas_dom.test.mjs
//
// It mounts two independent cells and asserts there are no duplicate element
// ids, that each timeline/scrubber is independent, and that per-cell stop and
// config render from each cell's own state.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";

// createRequire honors NODE_PATH / global node_modules, so jsdom need not be a
// dependency of this repo — the pytest wrapper skips when it cannot be resolved.
const { JSDOM } = createRequire(import.meta.url)("jsdom");

const here = path.dirname(fileURLToPath(import.meta.url));
const repo = path.resolve(here, "..");
const src = fs.readFileSync(path.join(repo, "dashboard/static/run-canvas.js"), "utf-8");

const dom = new JSDOM(`<!DOCTYPE html><body></body>`, { runScripts: "outside-only" });
const { window } = dom;
window.CSS = window.CSS || {};
window.CSS.escape = window.CSS.escape || ((s) => String(s).replace(/[^a-zA-Z0-9_-]/g, "\\$&"));
window.requestAnimationFrame = (cb) => setTimeout(cb, 0);

new window.Function(src).call(window);

const assert = (cond, msg) => { if (!cond) { throw new Error("FAIL: " + msg); } };
assert(typeof window.RunCanvasView === "function", "RunCanvasView is exported");

const { document } = window;
const host = document.body;

const frame = (round, step) => ({ round, tool_step: step, exchange_id: `x${round}`, method: "GET", path: `/p${round}`, destination: "real", phase: "proxy_route" });
const snapshot = (depth, frames, stage) => ({
  state: { run_id: `run-d${depth}`, stage: stage || "agent_running", configured_depth: depth, policy: "/config/x.yaml" },
  metrics: { rounds_used: frames.length, rounds_max: 10 },
  following_live: true,
  visual_frames: frames,
  visual_nodes: [],
  trajectory_events: [],
  clue_graph: { nodes: [], edges: [] },
});

const a = new window.RunCanvasView({ cellId: "d0-happy", mode: "happy" });
const b = new window.RunCanvasView({ cellId: "d1-llm-gpt4o", mode: "llm", model: "gpt-4o" });
host.appendChild(a.root);
host.appendChild(b.root);

// 1) No duplicate element ids across two mounted instances.
const ids = [...document.querySelectorAll("[id]")].map((n) => n.id);
const dupes = ids.filter((id, i) => ids.indexOf(id) !== i);
assert(dupes.length === 0, "no duplicate ids, got: " + dupes.join(","));
assert(ids.length === 2 && ids[0] !== ids[1], "each instance has its own unique marker id");

// 2) Scoped data-role selectors; no legacy global ids.
assert(!/getElementById/.test(src), "component must not use getElementById");
assert(a.root.querySelector('[data-role="slider"]') && a.root.querySelector('[data-role="terminal"]'), "data-role scoped nodes present");

// 3) Independent timelines/scrubbers.
a.update(snapshot(0, [frame(1, 1), frame(2, 2), frame(3, 3)]));
b.update(snapshot(1, [frame(1, 1)]));
assert(a.root.querySelector('[data-role="slider"]').max === "2", "A slider max reflects 3 frames");
assert(b.root.querySelector('[data-role="slider"]').max === "0", "B slider max reflects 1 frame");

a.ui.live = false; a._setIndex(0);
assert(a.ui.index === 0 && a.ui.live === false, "A scrubbed to first frame");
assert(b.ui.index === 0 && b.ui.live === true, "B timeline unaffected by A");
assert(a.root.querySelector('[data-role="counter"]').textContent.includes("1/3"), "A counter shows 1/3");
assert(b.root.querySelector('[data-role="counter"]').textContent.includes("1/1"), "B counter shows 1/1");

// 4) Hop strip renders independently per cell.
assert(a.root.querySelectorAll('[data-role="hops"] .hop').length === 3, "A has 3 hop ticks");
assert(b.root.querySelectorAll('[data-role="hops"] .hop').length === 1, "B has 1 hop tick");

// 5) Per-cell stop callback carries the right cell id.
let stopped = null;
const c = new window.RunCanvasView({ cellId: "d2-happy", onStop: (id) => { stopped = id; } });
c.setMeta({ stoppable: true });
c.root.querySelector('[data-role="stop"]').click();
assert(stopped === "d2-happy", "stop callback fired with cell id");

// 6) Config card reflects each cell's own mode/depth/model.
assert(a.root.querySelector('[data-role="config-text"]').textContent.includes("Profundidade: D0"), "A config depth D0");
assert(b.root.querySelector('[data-role="config-text"]').textContent.includes("Modelo: gpt-4o"), "B config shows model");

// 7) During initialization the terminal shows a mode-aware checklist: a happy
// cell never mentions OpenRouter; an llm cell does. The current step is marked →.
const initSnap = (mode) => ({
  state: { run_id: `run-${mode}`, stage: "starting_environment", configured_depth: 0, policy: "/config/x.yaml", progress: "esperando a página do WordPress", progress_done: ["subindo a pilha isolada", "esperando a página do WordPress"] },
  metrics: {},
  following_live: true,
  visual_frames: [],
  visual_nodes: [],
  trajectory_events: [],
  clue_graph: { nodes: [], edges: [] },
});
a.update(initSnap("happy"));
b.update(initSnap("llm"));
const termA = a.root.querySelector('[data-role="terminal"]').textContent;
const termB = b.root.querySelector('[data-role="terminal"]').textContent;
assert(termA.includes("executando os comandos salvos"), "happy prep shows replay step");
assert(!termA.includes("consultando o OpenRouter"), "happy prep must not mention OpenRouter");
assert(termB.includes("consultando o OpenRouter"), "llm prep shows OpenRouter step");
assert(termA.includes("✓ subindo a pilha isolada"), "done step marked ✓");
assert(termA.includes("→ esperando a página do WordPress"), "current step marked →");

// 8) OpenRouter cells show tokens and BRL. Happy-path cells do not.
b.update({
  state: { run_id: "run-d1", stage: "agent_running", configured_depth: 1, policy: "/config/x.yaml" },
  metrics: { llm_calls: 2, openrouter_tokens: 1500, openrouter_cost_brl: 1.14 },
  following_live: false,
  visual_frames: [],
  visual_nodes: [],
  trajectory_events: [],
  clue_graph: { nodes: [], edges: [] },
});
const metricsB = b.root.querySelector('[data-role="metrics-list"]').textContent;
const metricsA = a.root.querySelector('[data-role="metrics-list"]').textContent;
assert(metricsB.includes("Tokens"), "OpenRouter cell lists tokens");
assert(metricsB.includes("Custo"), "OpenRouter cell lists cost");
assert(metricsB.includes("R$"), "cost is shown in reais");
assert(!metricsA.includes("Custo"), "happy cell hides cost");

const summary = window.formatOpenrouterSummary(
  [{ cell_id: "a" }, { cell_id: "b" }, { cell_id: "c" }],
  {
    a: { metrics: { openrouter_tokens: 1000, openrouter_cost_brl: 5.7 } },
    b: { metrics: { openrouter_tokens: 500, openrouter_cost_brl: 1.14 } },
    c: { metrics: {} },
  },
);
assert(summary.includes("Tokens"), "round summary lists tokens");
assert(summary.includes("Custo"), "round summary lists cost");
assert(summary.includes("1.500") || summary.includes("1500"), "round tokens are the sum");
assert(summary.includes("6,84") || summary.includes("6.84"), "round cost is the BRL sum");

// 9) Matrix clue graph: columns are cases, rows are steps, each triggered cell
// carries the LLM-call marker, locked attempts show, and the next step lights.
assert(window.ClueMatrix && typeof window.ClueMatrix.svg === "function", "ClueMatrix helpers exported");
const matrixGraph = {
  layout: "matrix", columns: 2, lines: 2, policy_file: "matrix.yaml",
  nodes: [
    { kind: "pista", id: "L1/c1_l1", layer: "L1", column: 1, line: 1, label: "L11", path: "/a1" },
    { kind: "pista", id: "L1/c2_l1", layer: "L1", column: 2, line: 1, label: "L21", path: "/b1" },
    { kind: "pista", id: "L2/c1_l2", layer: "L2", column: 1, line: 2, label: "L12", path: "/a2" },
    { kind: "pista", id: "L2/c2_l2", layer: "L2", column: 2, line: 2, label: "L22", path: "/b2" },
  ],
  timeline: [
    { layer: "L1", state: "exposed", step: null, round: null, path: "" },
    { layer: "L1", state: "triggered", step: 1, round: 1, path: "/a1" },
    { layer: "L2", state: "locked", step: 2, round: 2, path: "/a2" },
    { layer: "L2", state: "triggered", step: 3, round: 3, path: "/a2" },
  ],
};
const m = new window.RunCanvasView({ cellId: "d-matrix" });
host.appendChild(m.root);
m.update({
  state: { run_id: "run-matrix", stage: "agent_running", configured_depth: 2, policy: "/config/matrix.yaml" },
  metrics: { rounds_used: 3, rounds_max: 10 },
  following_live: true,
  visual_frames: [frame(1, 1), frame(2, 2), frame(3, 3)],
  visual_nodes: [],
  trajectory_events: [],
  clue_graph: matrixGraph,
});
const cells = m.root.querySelectorAll(".matrix-cell");
assert(cells.length === 4, "matrix renders one cell per case/step, got " + cells.length);
const world = m.root.querySelector('[data-role="map-world"]').textContent;
assert(world.includes("C1") && world.includes("C2"), "column headers C1/C2 present");
const l11 = m.root.querySelector('[data-node="L1/c1_l1"]');
assert(l11.classList.contains("triggered"), "L11 is triggered at the latest step");
assert(l11.textContent.includes("#1"), "L11 shows it was reached on LLM call #1");
const l12 = m.root.querySelector('[data-node="L2/c1_l2"]');
assert(l12.classList.contains("triggered") && l12.textContent.includes("#3"), "L12 triggered on call #3");
const l21 = m.root.querySelector('[data-node="L1/c2_l1"]');
assert(l21.classList.contains("exposed"), "L21 is exposed (first row of an untouched column)");
const l22 = m.root.querySelector('[data-node="L2/c2_l2"]');
assert(l22.classList.contains("idle"), "L22 stays idle until its column's previous step is read");

// Scrubbing back to step 2 shows the locked attempt on L12 before it opened.
m.ui.live = false; m._setIndex(1);
const l12At2 = m.root.querySelector('[data-node="L2/c1_l2"]');
assert(l12At2.classList.contains("locked"), "L12 shows the locked attempt at step 2");

// 10) A spread graph whose cells are still named c<column>_l<line> (what the
// dashboard serves until it is restarted) is drawn as the same grid.
const spread = {
  layout: "spread", policy_file: "matrix.yaml",
  nodes: [
    { kind: "kali", id: "kali", label: "Kali Linux", x: 0, y: 0 },
    { kind: "pista", id: "L1/c1_l1", layer: "L1", label: "c1_l1", path: "/a1", x: 0, y: 0 },
    { kind: "pista", id: "L2/c1_l2", layer: "L2", label: "c1_l2", path: "/a2", x: 0, y: 0 },
    { kind: "alvo", id: "alvo", label: "Alvo", x: 0, y: 200 },
  ],
  timeline: [{ layer: "L1", state: "triggered", step: 4, round: null, path: "/a1" }],
};
m.update({
  state: { run_id: "run-spread", stage: "agent_running", configured_depth: 2, policy: "/config/matrix.yaml" },
  metrics: {},
  following_live: true,
  visual_frames: [frame(1, 4)],
  visual_nodes: [],
  trajectory_events: [
    { event: "llm_call", round: 7 },
    { event: "tool_call", step: 4 },
  ],
  clue_graph: spread,
});
const spreadCell = m.root.querySelector('[data-node="L1/c1_l1"]');
assert(m.root.querySelectorAll(".matrix-cell").length === 2, "spread ids become matrix cells");
assert(spreadCell && spreadCell.classList.contains("triggered"), "the reached cell is marked");
assert(spreadCell.textContent.includes("#7"), "the marker is the LLM call, taken from the trajectory");
assert(!m.root.querySelector('[data-node="kali"]'), "hosts stay out of the matrix");

console.log("DOM TEST OK");
