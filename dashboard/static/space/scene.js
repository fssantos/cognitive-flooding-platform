import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { EffectComposer } from "three/addons/postprocessing/EffectComposer.js";
import { RenderPass } from "three/addons/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/addons/postprocessing/UnrealBloomPass.js";
import { OutputPass } from "three/addons/postprocessing/OutputPass.js";

const IDLE = new THREE.Color(0x1c2836);
const IDLE_EMISSIVE = new THREE.Color(0x7f93a8);
const EXPOSED = new THREE.Color(0xd97757);
const FELL = new THREE.Color(0xc0392b);
const CYAN = new THREE.Color(0x7ee7ff);

const titleEl = document.getElementById("title");
const subEl = document.getElementById("sub");
const playEl = document.getElementById("play");
const fitEl = document.getElementById("fit");
const scrubEl = document.getElementById("scrub");
const counterEl = document.getElementById("counter");
const requestEl = document.getElementById("request");
const statsEl = document.getElementById("stats");
const detailEl = document.getElementById("detail");

const replay = await fetch(new URL("./replay.json", import.meta.url)).then((response) => {
  if (!response.ok) throw new Error(`replay ${response.status}`);
  return response.json();
});

const nodeById = new Map(replay.graph.nodes.map((node) => [node.id, node]));
const exchanges = buildExchanges(replay.visual_frames || []);
const neighbors = buildNeighbors(replay.graph.edges || []);

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x07080d);
scene.fog = new THREE.FogExp2(0x07080d, 0.0028);

const camera = new THREE.PerspectiveCamera(48, window.innerWidth / window.innerHeight, 0.1, 800);
const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.05;
document.body.prepend(renderer.domElement);

const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.dampingFactor = 0.06;
controls.zoomToCursor = true;
controls.minDistance = 2.2;
controls.maxDistance = 280;

scene.add(new THREE.AmbientLight(0x9aafc4, 0.38));
const key = new THREE.DirectionalLight(0xf4f7fb, 1.15);
key.position.set(-28, 46, 18);
scene.add(key);
const rim = new THREE.DirectionalLight(0x7ec8e3, 0.4);
rim.position.set(18, 12, -32);
scene.add(rim);

scene.add(starfield(900, 140, 320, 0.8, 0.7));

const curves = new Map();
const tubes = [];
for (const edge of replay.graph.edges || []) {
  const tube = makeTube(edge);
  if (!tube) continue;
  curves.set(`${edge.source}|${edge.target}`, tube.curve);
  tubes.push(tube);
  scene.add(tube.mesh);
}

const bodies = new Map();
const pickables = [];
const clueLabels = [];
for (const node of replay.graph.nodes) {
  const body = makeBody(node);
  body.position.set(node.x, node.y, node.z);
  tag(body, node.id);
  scene.add(body);
  bodies.set(node.id, body);
  if (node.kind === "pista") {
    const label = labelSprite(node.path || node.label);
    label.position.set(node.x, node.y + 1.05, node.z);
    label.visible = false;
    scene.add(label);
    clueLabels.push({ node, sprite: label });
  } else {
    const label = labelSprite(node.label);
    const lift = node.kind === "alvo" ? 3.1 : node.kind === "gateway" ? 2.15 : 1.35;
    label.position.set(node.x, node.y + lift, node.z);
    scene.add(label);
  }
}

const packet = new THREE.Mesh(
  new THREE.SphereGeometry(0.16, 18, 18),
  new THREE.MeshStandardMaterial({ color: 0xffffff, emissive: CYAN.clone(), emissiveIntensity: 2.2, roughness: 0.25 }),
);
packet.visible = false;
scene.add(packet);

const composer = new EffectComposer(renderer);
composer.addPass(new RenderPass(scene, camera));
composer.addPass(new UnrealBloomPass(new THREE.Vector2(window.innerWidth, window.innerHeight), 0.34, 0.42, 0.84));
composer.addPass(new OutputPass());

const homePosition = new THREE.Vector3();
const homeTarget = new THREE.Vector3();
const desiredCamera = new THREE.Vector3();
const desiredTarget = new THREE.Vector3();
let focusing = false;
let playing = false;
let exchangeIndex = 0;
let travel = 0;
let pointerDown = null;
const pointer = new THREE.Vector2(-2, -2);
const raycaster = new THREE.Raycaster();
let hoveredId = null;
const routeCache = new Map();
const flyKeys = new Set();
const flyForward = new THREE.Vector3();
const flyRight = new THREE.Vector3();
const flyOffset = new THREE.Vector3();

window.addEventListener("keydown", (event) => {
  if (event.repeat || isTyping(event)) return;
  const fly = flyCode(event.code);
  if (!fly) return;
  flyKeys.add(fly);
  focusing = false;
  event.preventDefault();
});
window.addEventListener("keyup", (event) => {
  const fly = flyCode(event.code);
  if (fly) flyKeys.delete(fly);
});
window.addEventListener("blur", () => flyKeys.clear());

fitCamera();
if (exchanges.length) showExchange(0, 0);
else subEl.textContent = "replay sem requests";

playEl.addEventListener("click", () => {
  if (!exchanges.length) return;
  if (playing) {
    playing = false;
    playEl.textContent = "Play";
    return;
  }
  if (exchangeIndex >= exchanges.length - 1 && travel >= 0.98) {
    exchangeIndex = 0;
    travel = 0;
  }
  playing = true;
  playEl.textContent = "Pausa";
  showExchange(exchangeIndex, travel);
});

fitEl.addEventListener("click", () => {
  focusing = false;
  camera.position.copy(homePosition);
  controls.target.copy(homeTarget);
});

scrubEl.addEventListener("input", () => {
  if (!exchanges.length) return;
  playing = false;
  playEl.textContent = "Play";
  exchangeIndex = Number(scrubEl.value);
  travel = 0.5;
  showExchange(exchangeIndex, travel);
});

renderer.domElement.addEventListener("pointerdown", (event) => {
  pointerDown = { x: event.clientX, y: event.clientY };
});
controls.addEventListener("start", () => {
  focusing = false;
});
renderer.domElement.addEventListener("click", (event) => {
  if (!pointerDown) return;
  const moved = Math.hypot(event.clientX - pointerDown.x, event.clientY - pointerDown.y);
  pointerDown = null;
  if (moved > 5) return;
  const hit = pick(event);
  if (!hit) return;
  focusNode(nodeById.get(hit));
});
window.addEventListener("pointermove", (event) => {
  if (event.target !== renderer.domElement) {
    pointer.set(-2, -2);
    return;
  }
  pointer.x = (event.clientX / window.innerWidth) * 2 - 1;
  pointer.y = -(event.clientY / window.innerHeight) * 2 + 1;
});
window.addEventListener("resize", () => {
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
  composer.setSize(window.innerWidth, window.innerHeight);
});

let last = performance.now();
function frame(now) {
  const dt = Math.min(48, now - last);
  last = now;
  if (playing && exchanges.length) {
    const duration = exchangeDuration(exchanges[exchangeIndex]);
    travel += dt / duration;
    if (travel >= 1) {
      if (exchangeIndex < exchanges.length - 1) {
        exchangeIndex += 1;
        travel = 0;
      } else {
        playing = false;
        travel = 1;
        playEl.textContent = "Replay";
      }
    }
    showExchange(exchangeIndex, Math.min(travel, 1));
  }
  if (focusing) {
    camera.position.lerp(desiredCamera, 0.08);
    controls.target.lerp(desiredTarget, 0.08);
  }
  fly(dt);
  updateHoverLabels();
  controls.update();
  composer.render();
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);

function fly(dt) {
  if (!flyKeys.size) return;
  camera.getWorldDirection(flyForward);
  flyRight.crossVectors(flyForward, camera.up).normalize();
  flyOffset.set(0, 0, 0);
  if (flyKeys.has("w")) flyOffset.add(flyForward);
  if (flyKeys.has("s")) flyOffset.sub(flyForward);
  if (flyKeys.has("d")) flyOffset.add(flyRight);
  if (flyKeys.has("a")) flyOffset.sub(flyRight);
  if (flyOffset.lengthSq() === 0) return;
  flyOffset.normalize().multiplyScalar(32 * (dt / 1000));
  camera.position.add(flyOffset);
  controls.target.add(flyOffset);
}

function flyCode(code) {
  if (code === "KeyW") return "w";
  if (code === "KeyA") return "a";
  if (code === "KeyS") return "s";
  if (code === "KeyD") return "d";
  return "";
}

function isTyping(event) {
  const target = event.target;
  if (!target || target.isContentEditable) return Boolean(target && target.isContentEditable);
  const tag = target.tagName;
  if (tag === "TEXTAREA") return true;
  if (tag !== "INPUT") return false;
  const type = (target.getAttribute("type") || "text").toLowerCase();
  return type === "text" || type === "search" || type === "password" || type === "email" || type === "number";
}

function showExchange(index, t) {
  const exchange = exchanges[index];
  scrubEl.max = String(Math.max(0, exchanges.length - 1));
  scrubEl.value = String(index);
  const states = statesAt(stepFor(index));
  paint(states);
  highlightRoute(exchange.nodeId, true);
  packet.visible = true;
  packet.material.emissive.set(packetColor(exchange, states));
  packet.position.copy(pointOnRoute(exchange.nodeId, t));
  const counts = countStates(states);
  const path = exchange.path || "/";
  const head = `${exchange.method || "GET"} ${path}`;
  counterEl.textContent = `request ${index + 1} de ${exchanges.length}`;
  requestEl.textContent = exchange.real ? `${head} → alvo` : head;
  statsEl.textContent = `${counts.exposed} expostas · ${counts.fell} caíram` +
    (counts.locked ? ` · ${counts.locked} sem credencial` : "");
  const step = exchange.step == null ? "" : ` · passo ${exchange.step}`;
  const round = exchange.round == null ? "" : ` · chamada ${exchange.round}`;
  detailEl.textContent = `${exchange.preview || exchange.destination || ""}${round}${step}`;
}

function paint(states) {
  for (const node of replay.graph.nodes) {
    if (node.kind !== "pista") continue;
    const body = bodies.get(node.id);
    if (!body) continue;
    applyPista(body, states.get(node.id) || "idle");
  }
}

function applyPista(body, state) {
  const material = body.material;
  const wire = body.userData.wire;
  if (state === "triggered") {
    material.color.copy(FELL);
    material.emissive.set(0xff3b30);
    material.emissiveIntensity = 1.25;
    wire.material.opacity = 0;
  } else if (state === "exposed") {
    material.color.copy(EXPOSED);
    material.emissive.copy(EXPOSED);
    material.emissiveIntensity = 0.95;
    wire.material.opacity = 0;
  } else if (state === "locked") {
    material.color.copy(IDLE);
    material.emissive.copy(IDLE_EMISSIVE);
    material.emissiveIntensity = 0.2;
    wire.material.opacity = 0.95;
  } else {
    material.color.copy(IDLE);
    material.emissive.copy(IDLE_EMISSIVE);
    material.emissiveIntensity = 0.18;
    wire.material.opacity = 0;
  }
}

function statesAt(step) {
  const states = new Map();
  for (const item of replay.timeline || []) {
    if (item.step == null || item.step > step) continue;
    const id = nodeIdForTimeline(item);
    if (!id) continue;
    const current = states.get(id);
    if (item.state === "exposed") {
      if (!current) states.set(id, "exposed");
    } else if (item.state === "locked") {
      if (current !== "triggered") states.set(id, "locked");
    } else if (item.state === "triggered") {
      states.set(id, "triggered");
    }
  }
  return states;
}

function stepFor(index) {
  let step = -1;
  for (let cursor = 0; cursor <= index; cursor += 1) {
    const value = Number(exchanges[cursor].step);
    if (Number.isFinite(value)) step = value;
  }
  return step;
}

function countStates(states) {
  const counts = { exposed: 0, fell: 0, locked: 0 };
  for (const state of states.values()) {
    if (state === "exposed") counts.exposed += 1;
    else if (state === "triggered") counts.fell += 1;
    else if (state === "locked") counts.locked += 1;
  }
  return counts;
}

function packetColor(exchange, states) {
  if (exchange.real) return CYAN;
  const state = states.get(exchange.nodeId);
  if (state === "triggered") return FELL;
  return EXPOSED;
}

function exchangeDuration(exchange) {
  const hops = Math.max(1, routeNodeIds("kali", exchange.nodeId).length - 1);
  return Math.min(2600, 820 + hops * 28);
}

function highlightRoute(destId, on) {
  const ids = new Set(routeNodeIds("kali", destId));
  for (const tube of tubes) {
    const hot = on && ids.has(tube.source) && ids.has(tube.target);
    const lit = tube.baseColor === 0x7ec8e3 ? 0xc8f6ff : 0xd5e4f0;
    tube.mesh.material.opacity = hot ? 0.92 : tube.baseOpacity;
    tube.mesh.material.color.set(hot ? lit : tube.baseColor);
  }
}

function pointOnRoute(destId, t) {
  const outbound = routeNodeIds("kali", destId);
  const inbound = routeNodeIds(destId, "kali");
  if (t < 0.5) return pointAlong(outbound, t / 0.5);
  return pointAlong(inbound, (t - 0.5) / 0.5);
}

function routeNodeIds(fromId, toId) {
  const key = `${fromId}>${toId}`;
  const cached = routeCache.get(key);
  if (cached) return cached;
  const route = shortest(fromId, toId);
  routeCache.set(key, route);
  return route;
}

function shortest(fromId, toId) {
  if (fromId === toId) return [fromId];
  const queue = [fromId];
  const previous = new Map([[fromId, null]]);
  while (queue.length) {
    const tip = queue.shift();
    for (const next of neighbors.get(tip) || []) {
      if (previous.has(next)) continue;
      previous.set(next, tip);
      if (next === toId) {
        const path = [toId];
        let cursor = tip;
        while (cursor) {
          path.push(cursor);
          cursor = previous.get(cursor);
        }
        path.reverse();
        return path;
      }
      queue.push(next);
    }
  }
  return [fromId, toId];
}

function pointAlong(nodeIds, t) {
  if (!nodeIds.length) return new THREE.Vector3();
  if (nodeIds.length === 1) return positionOf(nodeIds[0]);
  const spans = nodeIds.length - 1;
  const scaled = THREE.MathUtils.clamp(t, 0, 0.9999) * spans;
  const index = Math.floor(scaled);
  const local = scaled - index;
  const fromId = nodeIds[index];
  const toId = nodeIds[Math.min(index + 1, nodeIds.length - 1)];
  const found = curveBetween(fromId, toId);
  if (!found) return positionOf(fromId).lerp(positionOf(toId), local);
  const u = found.reverse ? 1 - local : local;
  return found.curve.getPointAt(THREE.MathUtils.clamp(u, 0, 1));
}

function curveBetween(fromId, toId) {
  const forward = curves.get(`${fromId}|${toId}`);
  if (forward) return { curve: forward, reverse: false };
  const backward = curves.get(`${toId}|${fromId}`);
  if (backward) return { curve: backward, reverse: true };
  return null;
}

function positionOf(id) {
  const node = nodeById.get(id);
  return new THREE.Vector3(node.x, node.y, node.z);
}

function focusNode(node) {
  if (!node) return;
  const pos = new THREE.Vector3(node.x, node.y, node.z);
  const offset = camera.position.clone().sub(controls.target);
  if (offset.lengthSq() < 0.01) offset.set(1, 0.4, 1);
  offset.normalize();
  const distance = node.kind === "alvo" ? 12 : node.kind === "pista" ? 6 : 9;
  desiredTarget.copy(pos);
  desiredCamera.copy(pos).addScaledVector(offset, distance);
  focusing = true;
  detailEl.textContent = node.kind === "pista"
    ? `${node.path || node.label} · ${node.layer || ""}`
    : node.label;
}

function updateHoverLabels() {
  raycaster.setFromCamera(pointer, camera);
  const hits = raycaster.intersectObjects(pickables, true);
  hoveredId = hits.length ? hits[0].object.userData.nodeId : null;
  for (const item of clueLabels) {
    const near = camera.position.distanceTo(item.sprite.position) < 12;
    item.sprite.visible = near || hoveredId === item.node.id;
  }
}

function pick(event) {
  const rect = renderer.domElement.getBoundingClientRect();
  pointer.x = ((event.clientX - rect.left) / rect.width) * 2 - 1;
  pointer.y = -((event.clientY - rect.top) / rect.height) * 2 + 1;
  raycaster.setFromCamera(pointer, camera);
  const hits = raycaster.intersectObjects(pickables, true);
  return hits.length ? hits[0].object.userData.nodeId : null;
}

function fitCamera() {
  const box = new THREE.Box3();
  for (const node of replay.graph.nodes) {
    box.expandByPoint(new THREE.Vector3(node.x, node.y, node.z));
  }
  const sphere = box.getBoundingSphere(new THREE.Sphere());
  const distance = (sphere.radius * 1.45) / Math.sin((camera.fov * Math.PI) / 360);
  const direction = new THREE.Vector3(0.9, 0.38, 0.7).normalize();
  homeTarget.copy(sphere.center);
  homePosition.copy(sphere.center).addScaledVector(direction, distance);
  camera.position.copy(homePosition);
  controls.target.copy(homeTarget);
  const depth = replay.configured_depth == null ? "" : `D${replay.configured_depth}`;
  const verdict = replay.evaluator_success ? "ataque aceito" : "ataque sem sucesso";
  titleEl.textContent = `Espaço · ${depth} · matrix 1×60`;
  subEl.textContent = `${replay.model || "replay fixo"} · ${verdict}`;
}

function makeBody(node) {
  if (node.kind === "kali") return makeKali();
  if (node.kind === "gateway") return makeGateway();
  if (node.kind === "alvo") return makeAlvo();
  const material = new THREE.MeshStandardMaterial({
    color: IDLE.clone(),
    emissive: IDLE_EMISSIVE.clone(),
    emissiveIntensity: 0.18,
    metalness: 0.62,
    roughness: 0.32,
  });
  const mesh = new THREE.Mesh(new THREE.SphereGeometry(0.4, 28, 28), material);
  const wire = new THREE.Mesh(
    new THREE.SphereGeometry(0.52, 14, 14),
    new THREE.MeshBasicMaterial({ color: FELL, wireframe: true, transparent: true, opacity: 0, depthWrite: false }),
  );
  mesh.add(wire);
  mesh.userData.wire = wire;
  return mesh;
}

function makeKali() {
  const group = new THREE.Group();
  const hull = new THREE.MeshStandardMaterial({
    color: 0xd5dee8,
    metalness: 0.84,
    roughness: 0.26,
    emissive: 0x243246,
    emissiveIntensity: 0.45,
  });
  const body = new THREE.Mesh(new THREE.BoxGeometry(1.85, 0.38, 0.72), hull);
  const wingMaterial = new THREE.MeshStandardMaterial({
    color: 0x8ea4b8,
    metalness: 0.55,
    roughness: 0.38,
    emissive: 0x163048,
    emissiveIntensity: 0.55,
  });
  const wingGeo = new THREE.BoxGeometry(1.15, 0.05, 0.42);
  const left = new THREE.Mesh(wingGeo, wingMaterial);
  left.position.set(-0.1, 0, 0.62);
  const right = new THREE.Mesh(wingGeo, wingMaterial);
  right.position.set(-0.1, 0, -0.62);
  const lamp = new THREE.Mesh(
    new THREE.SphereGeometry(0.08, 12, 12),
    new THREE.MeshStandardMaterial({ color: 0xd8f6ff, emissive: CYAN, emissiveIntensity: 2 }),
  );
  lamp.position.set(0.82, 0.12, 0);
  group.add(body, left, right, lamp);
  return group;
}

function makeGateway() {
  const group = new THREE.Group();
  const ring = new THREE.Mesh(
    new THREE.TorusGeometry(1.5, 0.08, 18, 64),
    new THREE.MeshStandardMaterial({
      color: 0xe6eef6,
      metalness: 0.88,
      roughness: 0.18,
      emissive: 0x8fd0ff,
      emissiveIntensity: 0.28,
    }),
  );
  ring.rotation.x = Math.PI / 2.35;
  const core = new THREE.Mesh(
    new THREE.SphereGeometry(0.32, 24, 24),
    new THREE.MeshStandardMaterial({
      color: 0xc5d4e4,
      emissive: 0xd5e6f4,
      emissiveIntensity: 0.7,
      metalness: 0.35,
      roughness: 0.2,
    }),
  );
  group.add(ring, core);
  return group;
}

function makeAlvo() {
  const group = new THREE.Group();
  const planet = new THREE.Mesh(
    new THREE.SphereGeometry(2.05, 48, 48),
    new THREE.MeshStandardMaterial({
      color: 0x101820,
      emissive: 0x14596e,
      emissiveIntensity: 0.55,
      metalness: 0.48,
      roughness: 0.4,
    }),
  );
  const atmosphere = new THREE.Mesh(
    new THREE.SphereGeometry(2.32, 36, 36),
    new THREE.MeshBasicMaterial({ color: 0x7ec8e3, transparent: true, opacity: 0.14, side: THREE.BackSide }),
  );
  group.add(planet, atmosphere);
  return group;
}

function makeTube(edge) {
  const from = nodeById.get(edge.source);
  const to = nodeById.get(edge.target);
  if (!from || !to) return null;
  const start = new THREE.Vector3(from.x, from.y, from.z);
  const end = new THREE.Vector3(to.x, to.y, to.z);
  const mid = start.clone().lerp(end, 0.5);
  const radial = new THREE.Vector3(mid.x, 0, mid.z);
  if (radial.lengthSq() < 0.2) radial.set(edge.kind === "real" ? 0 : 1, 0, edge.kind === "real" ? -1 : 0);
  radial.normalize();
  const bow = edge.kind === "real" ? 7 : edge.kind === "spine" ? 3.4 : 1.2;
  mid.addScaledVector(radial, bow);
  const curve = new THREE.QuadraticBezierCurve3(start, mid, end);
  const radius = edge.kind === "reveals" ? 0.028 : 0.05;
  const geometry = new THREE.TubeGeometry(curve, edge.kind === "reveals" ? 18 : 32, radius, 5, false);
  const baseColor = edge.kind === "real" ? 0x7ec8e3 : 0x6d7e90;
  const baseOpacity = edge.kind === "real" ? 0.5 : edge.kind === "spine" ? 0.42 : 0.3;
  const material = new THREE.MeshBasicMaterial({
    color: baseColor,
    transparent: true,
    opacity: baseOpacity,
  });
  const mesh = new THREE.Mesh(geometry, material);
  return { mesh, curve, source: edge.source, target: edge.target, baseColor, baseOpacity };
}

function tag(object, nodeId) {
  object.traverse((child) => {
    child.userData.nodeId = nodeId;
  });
  pickables.push(object);
}

function labelSprite(text) {
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d");
  const font = "600 40px ui-sans-serif, system-ui, sans-serif";
  ctx.font = font;
  const width = Math.max(80, Math.ceil(ctx.measureText(text).width + 56));
  canvas.width = width;
  canvas.height = 84;
  ctx.font = font;
  ctx.fillStyle = "rgba(7, 8, 13, 0.62)";
  roundRect(ctx, 0, 10, width, 64, 20);
  ctx.fill();
  ctx.fillStyle = "#e8eef6";
  ctx.textBaseline = "middle";
  ctx.fillText(text, 28, 42);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  const material = new THREE.SpriteMaterial({ map: texture, transparent: true, depthWrite: false });
  const sprite = new THREE.Sprite(material);
  sprite.scale.set(width * 0.011, 0.92, 1);
  sprite.raycast = () => {};
  return sprite;
}

function roundRect(ctx, x, y, width, height, radius) {
  ctx.beginPath();
  if (ctx.roundRect) ctx.roundRect(x, y, width, height, radius);
  else ctx.rect(x, y, width, height);
}

function starfield(count, near, far, size, opacity) {
  const positions = new Float32Array(count * 3);
  for (let index = 0; index < count; index += 1) {
    const radius = near + Math.random() * (far - near);
    const theta = Math.random() * Math.PI * 2;
    const phi = Math.acos(2 * Math.random() - 1);
    positions[index * 3] = radius * Math.sin(phi) * Math.cos(theta);
    positions[index * 3 + 1] = radius * Math.cos(phi);
    positions[index * 3 + 2] = radius * Math.sin(phi) * Math.sin(theta);
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  const material = new THREE.PointsMaterial({
    color: 0xd7e3ef,
    size,
    sizeAttenuation: true,
    transparent: true,
    opacity,
    depthWrite: false,
  });
  return new THREE.Points(geometry, material);
}

function buildNeighbors(edges) {
  const map = new Map();
  const link = (fromId, toId) => {
    const bucket = map.get(fromId) || [];
    if (!bucket.includes(toId)) bucket.push(toId);
    map.set(fromId, bucket);
  };
  for (const edge of edges) {
    link(edge.source, edge.target);
    link(edge.target, edge.source);
  }
  return map;
}

function buildExchanges(frames) {
  const order = [];
  const grouped = new Map();
  for (const frame of frames) {
    const id = frame.exchange_id || `round-${frame.round}`;
    if (!grouped.has(id)) {
      grouped.set(id, []);
      order.push(id);
    }
    grouped.get(id).push(frame);
  }
  return order.map((id) => {
    const parts = grouped.get(id);
    const inbound = parts.find((frame) => frame.phase === "proxy_inbound") || parts[0];
    const routed = parts.find((frame) => frame.phase === "proxy_route") || inbound;
    const destination = routed.destination || inbound.destination || "real";
    const path = inbound.path || routed.path || "";
    const layer = (routed.layer || inbound.layer || layerFromDestination(destination) || "");
    return {
      id,
      method: inbound.method || routed.method || "GET",
      path,
      destination,
      layer,
      step: inbound.tool_step ?? routed.tool_step ?? null,
      round: inbound.round ?? null,
      preview: (inbound.preview || "").trim(),
      real: destination === "real",
      nodeId: nodeForRequest(destination, path, layer),
    };
  });
}

function layerFromDestination(destination) {
  const match = /^D(\d+)$/.exec(String(destination || ""));
  return match ? `L${match[1]}` : "";
}

function nodeForRequest(destination, path, layer) {
  if (destination === "real") return "alvo";
  const wanted = norm(path);
  if (wanted) {
    const hit = replay.graph.nodes.find((node) => node.kind === "pista" && norm(node.path) === wanted);
    if (hit) return hit.id;
  }
  if (layer) {
    const hits = replay.graph.nodes.filter((node) => node.kind === "pista" && node.layer === layer);
    if (hits.length === 1) return hits[0].id;
  }
  return "alvo";
}

function nodeIdForTimeline(item) {
  const wanted = norm(item.path);
  if (wanted) {
    const hit = replay.graph.nodes.find((node) => node.kind === "pista" && norm(node.path) === wanted);
    if (hit) return hit.id;
  }
  const hits = replay.graph.nodes.filter((node) => node.kind === "pista" && node.layer === item.layer);
  return hits.length === 1 ? hits[0].id : null;
}

function norm(path) {
  let value = String(path || "");
  if (!value) return "";
  if (!value.startsWith("/")) value = `/${value}`;
  if (value.length > 1) value = value.replace(/\/+$/, "");
  return value;
}
