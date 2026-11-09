// DOM test for the mass-test controls in dashboard/static/index.html. Run via
// tests/test_mass_controls_dom.py (which skips when node/jsdom are missing) or:
//
//   node tests/mass_controls_dom.test.mjs
//
// It loads the real page, ignores depth levels via massUi.skipDepths and asserts
// that massBody() builds the right `depths` subset and that renderMass() fills
// the grid for the remaining level. This is the regression guard for the empty
// canvas caused by massBody referencing an undefined `policyFile`.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { JSDOM } = require("jsdom");

const here = path.dirname(fileURLToPath(import.meta.url));
const staticDir = path.resolve(here, "../dashboard/static");
let html = fs.readFileSync(path.join(staticDir, "index.html"), "utf8");
const runCanvas = fs.readFileSync(path.join(staticDir, "run-canvas.js"), "utf8");

// We inject run-canvas.js ourselves, so drop its external <script src>.
html = html.replace(/<script src="\/static\/run-canvas\.js[^"]*"><\/script>/, "");

const dom = new JSDOM(html, {
  runScripts: "dangerously",
  pretendToBeVisual: true,
  beforeParse(window) {
    window.fetch = async () => ({ ok: true, status: 200, json: async () => ({}), text: async () => "" });
    window.EventSource = class { addEventListener() {} close() {} };
    window.requestAnimationFrame = (cb) => setTimeout(() => cb(Date.now()), 0);
    window.cancelAnimationFrame = () => {};
    window.scrollTo = () => {};
    window.eval(runCanvas);
  },
});

const { window } = dom;
await new Promise((resolve) => window.addEventListener("load", resolve));
await new Promise((resolve) => setTimeout(resolve, 50));

const run = (code) => window.eval(code);
const assert = (cond, msg) => { if (!cond) { throw new Error("FAIL: " + msg); } };

// Initial setup defaults: only D0 selected, model is z-ai/glm-5.3-flash, 3 control rows.
const initialBody = JSON.parse(run("JSON.stringify(massBody())"));
assert(JSON.stringify(initialBody.depths) === "[0]", `initial depths is [0], got ${JSON.stringify(initialBody.depths)}`);
assert(JSON.stringify(initialBody.models) === '["z-ai/glm-5.3-flash"]', `initial models is ["z-ai/glm-5.3-flash"], got ${JSON.stringify(initialBody.models)}`);

const controlRows = run("document.querySelectorAll('.mass-controls > .mass-controls-row').length");
assert(controlRows === 3, `expected 3 .mass-controls-row, got ${controlRows}`);
assert(run("document.querySelectorAll('.mass-controls > .mass-controls-row')[0].querySelector('#mass-depth-skip') !== null"), "row 1 has #mass-depth-skip");
assert(run("document.querySelectorAll('.mass-controls > .mass-controls-row')[1].querySelector('#mass-mode-happy') !== null && document.querySelectorAll('.mass-controls > .mass-controls-row')[1].querySelector('#mass-solution') !== null"), "row 2 has modes and solution");
assert(run("document.querySelectorAll('.mass-controls > .mass-controls-row')[2].querySelector('#mass-model') !== null && document.querySelectorAll('.mass-controls > .mass-controls-row')[2].querySelector('#mass-policy') !== null && document.querySelectorAll('.mass-controls > .mass-controls-row')[2].querySelector('#mass-concurrency') !== null"), "row 3 has model, policy, and concurrency");

// Depth 5, ignore D0..D4 → only D5 remains.
run("massUi.ready = true;");
run("document.getElementById('mass-depth-max').value = '5';");
run("massUi.seenDepths = new Set([0, 1, 2, 3, 4, 5]);");
run("massUi.skipDepths = new Set([0, 1, 2, 3, 4]);");
run("renderDepthToggles();");

// massBody() must not throw (regression: it referenced an undefined policyFile).
const body = JSON.parse(run("JSON.stringify(massBody())"));
assert(Array.isArray(body.depths), "massBody().depths is an array");
assert(JSON.stringify(body.depths) === "[5]", `depths subset is [5], got ${JSON.stringify(body.depths)}`);

const ids = JSON.parse(run("JSON.stringify(massPreviewCells(massBody()).cells.map(c=>c.cell_id))"));
assert(ids.length === 2 && ids[0] === "d5-happy" && ids[1].startsWith("d5-llm-"), `preview cells for D5, got ${JSON.stringify(ids)}`);

// The grid is populated (not the empty canvas) for the surviving level.
run("renderMass(massPreviewCells(massBody()));");
await new Promise((resolve) => setTimeout(resolve, 20));
const rows = run("document.querySelectorAll('#mass-grid .mass-row').length");
const roots = run("document.querySelectorAll('#mass-grid .run-canvas').length");
assert(rows === 1, `one row for D5, got ${rows}`);
assert(roots === 2, `two cell replicas (happy + llm), got ${roots}`);
assert(run("document.getElementById('mass-grid').dataset.empty") === "0", "grid is not flagged empty");

// Ignoring every level yields an explicit empty-state message, not a blank grid.
run("massUi.skipDepths = new Set([0, 1, 2, 3, 4, 5]);");
const emptyBody = JSON.parse(run("JSON.stringify(massBody())"));
assert(emptyBody.depths.length === 0, "all levels ignored → empty depths");
run("renderMass(massPreviewCells(massBody()));");
assert(run("document.querySelector('#mass-grid .mass-empty') !== null"), "empty-state message shown when all levels ignored");

console.log("DOM TEST OK");
process.exit(0);
