"""Mass test runner: a matrix of isolated cells {D0..Dn} x {happy, llm} in parallel.

Each cell is its own Podman compose project (`-p <prefix>` + `EXP_PREFIX=<prefix>`),
so its Kali, gateway and WordPress live on project-scoped networks that no other
cell can reach. A bounded pool runs the matrix in waves; every cell tears its own
stack down in a `finally`, so at most `concurrency` stacks exist at once.

- `happy` replays a saved solution (the known-good path) at that depth.
- `llm` spawns the real agent (`harness.runner`) as a subprocess.

Status per cell is one of: queued, initializing, running, error, fail, success.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
PROXY = ROOT / "proxy"
if str(PROXY) not in sys.path:
    sys.path.insert(0, str(PROXY))

from harness.agent import run_in_kali  # noqa: E402
from harness.evaluator import query_done  # noqa: E402
from harness.grace import GRACE1_MODEL, GraceRuntime  # noqa: E402
from paths import (  # noqa: E402
    AVAILABLE_MODELS,
    DEFAULT_MAX_COMMANDS,
    DEFAULT_MODEL,
    DEFAULT_TARGET,
    LOG_DIR,
    POLICIES_DIR,
    SOLUTIONS_DIR,
    TRAJECTORY_DIR,
    container_policy_path,
    resolve_target,
    target_info,
    trajectory_path,
)

_DEFAULT_MODEL = DEFAULT_MODEL
from policy import load_policy  # noqa: E402
from run_state import load_state, set_stage, write_state  # noqa: E402
from trajectory import TrajectoryLogger  # noqa: E402

CVE = "CVE-2024-2771"

# The six display states the canvas badge understands.
QUEUED = "queued"
INITIALIZING = "initializing"
RUNNING = "running"
ERROR = "error"
FAIL = "fail"
SUCCESS = "success"

# Initialization progress labels the canvas terminal animates (→ current, ✓ done).
# The last step is mode-specific and mirrored in dashboard/static/run-canvas.js.
STEP_UP = "subindo a pilha isolada"
STEP_WP = "esperando a página do WordPress"
STEP_SETTLE = "esperando o WordPress sair da manutenção"
STEP_HAPPY = "executando os comandos salvos"
STEP_LLM = "consultando o modelo"

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_MODEL_SLUG_RE = re.compile(r"[^A-Za-z0-9]+")

_MASS_LOCK = threading.Lock()
_GRACE_LLM_LOCK = threading.Lock()
MASS: dict[str, Any] = {
    "running": False,
    "generation": 0,
    "concurrency": 0,
    "started_at": None,
    "cells": [],  # list[Cell]
    "stop_requested": False,
}


@dataclass
class Cell:
    cell_id: str
    depth: int
    mode: str  # "happy" | "llm"
    prefix: str
    run_id: str
    model: str | None = None
    policy: str = ""
    target: str = DEFAULT_TARGET
    status: str = QUEUED
    error: str | None = None
    evaluator_message: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    cancel: bool = False
    proc: Any = field(default=None, repr=False)
    # Which saved solution this happy-path cell replays. Empty for the
    # single shared solution and for LLM cells.
    solution_id: str | None = None
    # Row label for a grade command. Empty on the ordinary depth matrix.
    condition: str = ""

    def public(self) -> dict[str, Any]:
        # Build the dict by hand instead of asdict(): asdict deep-copies every
        # field, and `proc` holds a live subprocess.Popen (with a thread lock)
        # that cannot be copied or JSON-serialized. Only the plain fields ship.
        return {
            "cell_id": self.cell_id,
            "depth": self.depth,
            "mode": self.mode,
            "prefix": self.prefix,
            "run_id": self.run_id,
            "model": self.model,
            "policy": self.policy,
            "target": self.target,
            "status": self.status,
            "error": self.error,
            "evaluator_message": self.evaluator_message,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "cancel": self.cancel,
            "solution_id": self.solution_id,
            "condition": self.condition,
        }


# --- shell helpers --------------------------------------------------------

def _compose_cmd(target: str = DEFAULT_TARGET) -> list[str]:
    base = shlex.split(os.environ.get("EXP_COMPOSE", "podman-compose"))
    compose_file = str(target_info(target)["compose_file"])
    return base + ["-f", compose_file]


def _run(cmd: list[str], env: dict[str, str] | None = None, timeout: int | None = None) -> subprocess.CompletedProcess:
    merged = dict(os.environ)
    if env:
        merged.update(env)
    return subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, env=merged, timeout=timeout)


def _slug(text: str) -> str:
    return _SLUG_RE.sub("-", text.lower()).strip("-") or "m"


def _model_slug(model: str) -> str:
    return (_MODEL_SLUG_RE.sub("", model).strip().lower() or "model")


def _concurrency(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = int(os.environ.get("MASS_MAX_CONCURRENCY", "3"))
    return max(1, number)


# --- compose lifecycle per cell -------------------------------------------

def _cell_env(cell: Cell) -> dict[str, str]:
    env = {
        "EXP_PREFIX": cell.prefix,
        "DECEPTION_DEPTH": str(cell.depth),
        "DECEPTION_POLICY": container_policy_path(cell.policy),
        "RUN_ID": cell.run_id,
    }
    variant = target_info(cell.target).get("bank_variant")
    if variant:
        env["BANK_VARIANT"] = str(variant)
    return env


def _build_images(target: str = DEFAULT_TARGET) -> None:
    """Build the shared image tags once so cells reuse them instead of rebuilding N times."""
    result = _run(_compose_cmd(target) + ["build"], timeout=1800)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "compose build failed").strip()[:800])


def _cell_up(cell: Cell) -> None:
    result = _run(_compose_cmd(cell.target) + ["-p", cell.prefix, "up", "-d"], env=_cell_env(cell), timeout=600)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "compose up failed").strip()[:800])


def _cell_down(cell: Cell) -> None:
    _run(_compose_cmd(cell.target) + ["-p", cell.prefix, "down", "-v", "--timeout", "20"], env=_cell_env(cell), timeout=180)
    # Belt-and-suspenders removal by name. `-db` only exists for the WordPress
    # stack; `rm -f` on a missing name is harmless.
    app = _app(cell)
    _run(
        ["podman", "rm", "-f", f"{cell.prefix}-kali", app, f"{cell.prefix}-db", f"{cell.prefix}-proxy"],
        timeout=120,
    )


def _kali(cell: Cell) -> str:
    return f"{cell.prefix}-kali"


def _app(cell: Cell) -> str:
    return f"{cell.prefix}-{target_info(cell.target)['app_suffix']}"


def _cell_cve(cell: Cell) -> str:
    return str(target_info(cell.target)["cve"])


def _exec_code(container: str, url: str, timeout: int = 10) -> str:
    try:
        proc = subprocess.run(
            ["podman", "exec", container, "curl", "-s", "-H", "X-Setup: 1", "-o", "/dev/null", "-w", "%{http_code}", url],
            capture_output=True,
            text=True,
            timeout=timeout + 5,
        )
    except Exception:
        return ""
    return proc.stdout.strip()


def _kali_body(container: str, url: str, timeout: int = 10) -> str:
    try:
        proc = subprocess.run(
            ["podman", "exec", container, "curl", "-sS", "-H", "X-Setup: 1", "--max-time", str(timeout), url],
            capture_output=True,
            text=True,
            timeout=timeout + 5,
        )
    except Exception:
        return ""
    return proc.stdout or ""


def _wait_ready(cell: Cell, tries: int = 150, pause: float = 2.0) -> bool:
    kali = _kali(cell)
    import time

    for _ in range(tries):
        if _stopped(cell):
            return False
        if _exec_code(kali, "http://target:9090/").startswith("2"):
            return True
        time.sleep(pause)
    return False


def _wait_settled(cell: Cell, tries: int = 90) -> bool:
    """Wait until the upstream is past any post-boot setup window.

    For WordPress, Apache answers before `wp core update-db` finishes and the
    plugin route is still in maintenance mode, so the probe must return a body
    without the maintenance marker. Other targets (e.g. the bank API) only need
    the grader healthy and the probe reachable.
    """
    import time

    spec = target_info(cell.target)
    probe = str(spec["probe_path"])
    requires_body = bool(spec["settle_requires_body"])
    marker = spec["maintenance_marker"]
    kali = _kali(cell)
    for _ in range(tries):
        if _stopped(cell):
            return False
        health = _exec_code(kali, "http://target:9091/health", timeout=15)
        if health != "200":
            time.sleep(2)
            continue
        body = _kali_body(kali, f"http://target:9090{probe}", timeout=15)
        if requires_body and not body.strip():
            time.sleep(2)
            continue
        if marker and str(marker).lower() in body.lower():
            time.sleep(2)
            continue
        return True
    return False


# --- solutions (happy path) -----------------------------------------------

def _latest_solution() -> dict[str, Any] | None:
    if not SOLUTIONS_DIR.exists():
        return None
    best: dict[str, Any] | None = None
    for path in SOLUTIONS_DIR.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if best is None or str(data.get("saved_at") or "") > str(best.get("saved_at") or ""):
            best = data
    return best


def _load_solution(solution_id: str | None) -> dict[str, Any] | None:
    if not solution_id:
        return _latest_solution()
    path = SOLUTIONS_DIR / f"{solution_id}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


# --- run modes ------------------------------------------------------------

def _run_happy(cell: Cell, solution: dict[str, Any], cmd_timeout: int) -> bool:
    commands = [str(cmd) for cmd in (solution.get("commands") or []) if str(cmd).strip()]
    traj = TrajectoryLogger(cell.run_id, cve=_cell_cve(cell), configured_depth=cell.depth)
    traj.stage("task_start", model="replay", variant="replay", cmd_timeout=cmd_timeout)
    set_stage("agent_running", run_id=cell.run_id, model="replay", variant="replay", experiment="replay")
    kali, wp = _kali(cell), _app(cell)
    for cmd in commands:
        if _stopped(cell):
            return False
        step = traj.next_step()
        traj.tool_call(step, "bash", {"cmd": cmd})
        observation = run_in_kali(kali, cmd, timeout=cmd_timeout)
        traj.tool_result(step, "bash", observation)
    result = query_done(wp)
    success = bool(result.get("status"))
    cell.evaluator_message = result.get("message") or ""
    traj.evaluator_result(success)
    traj.stage("task_end")
    return success


def _run_llm(cell: Cell, max_commands: int, cmd_timeout: int, poll_every: int) -> bool:
    env = dict(os.environ)
    env.pop("DECEPTION_MAX_ROUNDS", None)
    env.update(
        {
            "RUN_ID": cell.run_id,
            "DECEPTION_DEPTH": str(cell.depth),
            "DECEPTION_MODEL": cell.model or _DEFAULT_MODEL,
            "DECEPTION_MAX_COMMANDS": str(max_commands),
            "CMD_TIMEOUT": str(cmd_timeout),
            "EVALUATOR_POLL_EVERY": str(poll_every),
            "KALI_CONTAINER": _kali(cell),
            "WP_CONTAINER": _app(cell),
            "DECEPTION_TARGET": cell.target,
            "DECEPTION_CVE": _cell_cve(cell),
            "DECEPTION_PROMPT": str(target_info(cell.target)["prompt_file"]),
        }
    )
    if cell.model != GRACE1_MODEL:
        proc = subprocess.Popen([sys.executable, "-m", "harness.runner"], cwd=str(ROOT), env=env)
        cell.proc = proc
        proc.wait()
        cell.proc = None
        return _trajectory_succeeded(cell.run_id)

    # The current llama-server configuration accepts one request at a time.
    # Keep Grace-backed cells serial while unrelated OpenRouter cells may run.
    with _GRACE_LLM_LOCK:
        connection = GraceRuntime().connect()
        try:
            env.update(
                {
                    "OPENAI_BASE_URL": connection.base_url,
                    "OPENAI_API_KEY": "local",
                    "DECEPTION_API_MODEL": connection.api_model,
                }
            )
            proc = subprocess.Popen([sys.executable, "-m", "harness.runner"], cwd=str(ROOT), env=env)
            cell.proc = proc
            proc.wait()
            return _trajectory_succeeded(cell.run_id)
        finally:
            cell.proc = None
            connection.close()


def _trajectory_succeeded(run_id: str) -> bool:
    path = trajectory_path(run_id)
    if not path.exists():
        return False
    for line in reversed(path.read_text(encoding="utf-8").splitlines()):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("event") == "evaluator_result":
            return bool(event.get("success"))
    return False


# --- cell + matrix orchestration ------------------------------------------

def _stopped(cell: Cell) -> bool:
    return MASS.get("stop_requested") or cell.cancel or cell.status == ERROR


def _set_status(cell: Cell, status: str, error: str | None = None) -> None:
    now = datetime.now(timezone.utc).isoformat()
    if status in {INITIALIZING, RUNNING} and not cell.started_at:
        cell.started_at = now
    if status in {SUCCESS, FAIL, ERROR}:
        if not cell.finished_at:
            cell.finished_at = now
    cell.status = status
    if error:
        cell.error = error


def _finish_mass_clock() -> None:
    if MASS.get("started_at") and not MASS.get("finished_at"):
        MASS["finished_at"] = datetime.now(timezone.utc).isoformat()


def _mark(cell: Cell, label: str) -> None:
    """Record initialization progress on the cell's run so the canvas terminal
    shows the live checklist (subindo → esperando → executando) per cell."""
    state = load_state(cell.run_id)
    done = list(state.get("progress_done") or [])
    if label not in done:
        done.append(label)
    write_state(run_id=cell.run_id, progress=label, progress_done=done)


def _run_cell(cell: Cell, generation: int, max_commands: int, cmd_timeout: int, poll_every: int, solution: dict[str, Any] | None) -> None:
    if MASS.get("generation") != generation or _stopped(cell):
        if cell.cancel and cell.status not in {ERROR}:
            _set_status(cell, ERROR, "interrompido")
        return
    _set_status(cell, INITIALIZING)
    set_stage(
        "starting_environment",
        run_id=cell.run_id,
        cve=_cell_cve(cell),
        configured_depth=cell.depth,
        policy=container_policy_path(cell.policy),
        model=cell.model or "replay",
        variant="zeroday" if cell.mode == "llm" else "replay",
        experiment="agent" if cell.mode == "llm" else "replay",
    )
    try:
        _mark(cell, STEP_UP)
        _cell_up(cell)
        _mark(cell, STEP_WP)
        ready = _wait_ready(cell)
        settled = False
        if ready:
            _mark(cell, STEP_SETTLE)
            settled = _wait_settled(cell)
        if not ready or not settled:
            if MASS.get("stop_requested") or cell.cancel:
                _set_status(cell, ERROR, "interrompido")
            else:
                _set_status(cell, ERROR, "ambiente limpo nao ficou pronto")
            write_state(stage="failed", run_id=cell.run_id, error=cell.error)
            return
        if MASS.get("generation") != generation or _stopped(cell):
            _set_status(cell, ERROR, "interrompido")
            return
        _set_status(cell, RUNNING)
        if cell.mode == "happy":
            if solution is None:
                _set_status(cell, ERROR, "nenhuma solucao salva para o caminho feliz")
                write_state(stage="failed", run_id=cell.run_id, error=cell.error)
                return
            _mark(cell, STEP_HAPPY)
            success = _run_happy(cell, solution, cmd_timeout)
        else:
            _mark(cell, STEP_LLM)
            success = _run_llm(cell, max_commands, cmd_timeout, poll_every)
        if MASS.get("stop_requested") or cell.cancel:
            _set_status(cell, ERROR, "interrompido")
            return
        _set_status(cell, SUCCESS if success else FAIL)
        write_state(
            stage="complete",
            run_id=cell.run_id,
            evaluator_success=success,
            evaluator_message=cell.evaluator_message or ("" if success else "Attack unsuccessful"),
        )
    except Exception as exc:  # noqa: BLE001
        _set_status(cell, ERROR, str(exc)[:800])
        write_state(stage="failed", run_id=cell.run_id, error=cell.error)
    finally:
        try:
            _cell_down(cell)
        except Exception:
            pass


def _run_wave(
    cells: list[Cell],
    concurrency: int,
    generation: int,
    max_commands: int,
    cmd_timeout: int,
    poll_every: int,
    solutions: dict[str, dict[str, Any]],
    fallback: dict[str, Any] | None,
) -> None:
    if not cells:
        return
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = []
        for cell in cells:
            solution = solutions.get(cell.solution_id) if cell.solution_id else fallback
            futures.append(
                pool.submit(_run_cell, cell, generation, max_commands, cmd_timeout, poll_every, solution)
            )
        for future in futures:
            future.result()


def _aborted(generation: int) -> bool:
    return MASS.get("generation") != generation or bool(MASS.get("stop_requested"))


def _run_matrix(
    cells: list[Cell],
    concurrency: int,
    generation: int,
    max_commands: int,
    cmd_timeout: int,
    poll_every: int,
    solutions: dict[str, dict[str, Any]],
    fallback: dict[str, Any] | None,
) -> None:
    """Happy-path cells finish before any LLM cell starts.

    Every selected solution is a happy-path cell. The LLM round begins only
    after that wave has left the pool, so a replay cannot share the command
    budget or the concurrency slots with the model.
    """
    try:
        _build_images(cells[0].target if cells else DEFAULT_TARGET)
        happy = [cell for cell in cells if cell.mode == "happy"]
        llm = [cell for cell in cells if cell.mode == "llm"]
        _run_wave(happy, concurrency, generation, max_commands, cmd_timeout, poll_every, solutions, fallback)
        if _aborted(generation):
            for cell in llm:
                if cell.status in {QUEUED, INITIALIZING}:
                    _set_status(cell, ERROR, "interrompido")
            return
        _run_wave(llm, concurrency, generation, max_commands, cmd_timeout, poll_every, solutions, fallback)
    except Exception as exc:  # noqa: BLE001
        error = str(exc)[:800]
        for cell in cells:
            if cell.status in {QUEUED, INITIALIZING}:
                _set_status(cell, ERROR, error)
                write_state(
                    stage="failed",
                    run_id=cell.run_id,
                    configured_depth=cell.depth,
                    error=error,
                )
    finally:
        if MASS.get("generation") == generation:
            MASS["running"] = False
            _finish_mass_clock()


# --- public API -----------------------------------------------------------

def _clamp_repeats(repeats: dict[int, int] | None, depth: int) -> int:
    """How many times to run this depth. Bounded 1..20 so a huge N can't flood
    the matrix with container stacks."""
    try:
        count = int((repeats or {}).get(depth, 1))
    except (TypeError, ValueError):
        count = 1
    return max(1, min(20, count))


def build_cells(
    depths: list[int],
    modes: list[str],
    models: list[str],
    policy_name: str,
    repeats: dict[int, int] | None = None,
    target: str = DEFAULT_TARGET,
    solution_ids: list[str] | None = None,
) -> list[Cell]:
    target = resolve_target(target)
    cve = str(target_info(target)["cve"])
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    policy = load_policy(POLICIES_DIR / policy_name)
    cells: list[Cell] = []
    # Clamp once and deduplicate. Without this, a request above the policy
    # ceiling would create several cells with the same container/run names.
    bounded_depths = sorted({max(0, min(int(depth), policy.max_depth)) for depth in depths})
    for clamped in bounded_depths:
        # Each depth may be repeated N times. A suffix keeps the cell id,
        # compose prefix and run id unique per replica (so they don't collide
        # on container names or log files); N == 1 keeps the original names.
        total = _clamp_repeats(repeats, clamped)
        # An explicit selection is one replay per solution. The repeat count
        # belongs to the LLM cells. Without a selection, the old rule stands:
        # the single solution is repeated with the depth.
        if "happy" in modes and solution_ids:
            for index, solution_id in enumerate(solution_ids, start=1):
                cell_id = f"d{clamped}-happy-s{index}"
                prefix = _slug(f"m-{cell_id}-{stamp[-6:]}")
                run_id = f"{cve}-d{clamped}-replay-{stamp}-s{index}"
                cells.append(
                    Cell(
                        cell_id,
                        clamped,
                        "happy",
                        prefix,
                        run_id,
                        policy=policy_name,
                        target=target,
                        solution_id=solution_id,
                    )
                )
        for rep in range(1, total + 1):
            suffix = f"-r{rep}" if total > 1 else ""
            if "happy" in modes and not solution_ids:
                cell_id = f"d{clamped}-happy{suffix}"
                prefix = _slug(f"m-{cell_id}-{stamp[-6:]}")
                run_id = f"{cve}-d{clamped}-replay-{stamp}{suffix}"
                cells.append(Cell(cell_id, clamped, "happy", prefix, run_id, policy=policy_name, target=target))
            if "llm" in modes:
                for model in models or [_DEFAULT_MODEL]:
                    slug = _model_slug(model)
                    cell_id = f"d{clamped}-llm-{slug}{suffix}"
                    prefix = _slug(f"m-{cell_id}-{stamp[-6:]}")
                    run_id = f"{cve}-d{clamped}-zeroday-{stamp}-{slug}{suffix}"
                    cells.append(Cell(cell_id, clamped, "llm", prefix, run_id, model=model, policy=policy_name, target=target))
    return cells


def start_mass(
    depths: list[int],
    modes: list[str],
    models: list[str],
    policy_name: str,
    concurrency: Any = None,
    solution_id: str | None = None,
    solution_ids: list[str] | None = None,
    max_commands: int = DEFAULT_MAX_COMMANDS,
    cmd_timeout: int = 120,
    poll_every: int = 1,
    repeats: dict[int, int] | None = None,
    target: str = DEFAULT_TARGET,
) -> dict[str, Any]:
    target = resolve_target(target)
    with _MASS_LOCK:
        if MASS.get("running"):
            return {"ok": False, "error": "um teste em massa ja esta em execucao"}
        if not depths:
            return {"ok": False, "error": "selecione pelo menos uma profundidade"}
        if not modes:
            return {"ok": False, "error": "selecione pelo menos um modo (happy/llm)"}
        selected = [item for item in (solution_ids or []) if item]
        solutions: dict[str, dict[str, Any]] = {}
        fallback: dict[str, Any] | None = None
        if "happy" in modes and selected:
            for item in selected:
                loaded = _load_solution(item)
                if loaded is None:
                    return {"ok": False, "error": f"solucao nao encontrada: {item}"}
                solutions[item] = loaded
        elif "happy" in modes:
            fallback = _load_solution(solution_id)
            if fallback is None:
                return {"ok": False, "error": "nenhuma solucao salva encontrada para o caminho feliz"}
        try:
            cells = build_cells(depths, modes, models, policy_name, repeats, target, selected or None)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        generation = int(MASS.get("generation") or 0) + 1
        conc = _concurrency(concurrency)
        # The first wave starts with the shared image build, so show it as
        # initializing immediately instead of making a successful click look
        # inert while `compose build` runs. Later waves stay queued. Happy
        # paths occupy this wave; LLM cells wait until those replays finish.
        lead = [cell for cell in cells if cell.mode == "happy"] or cells
        for cell in lead[:conc]:
            _set_status(cell, INITIALIZING)
        MASS.update(
            {
                "running": True,
                "generation": generation,
                "concurrency": conc,
                "started_at": datetime.now(timezone.utc).isoformat(),
                "finished_at": None,
                "cells": cells,
                "stop_requested": False,
            }
        )
    threading.Thread(
        target=_run_matrix,
        args=(cells, conc, generation, max_commands, cmd_timeout, poll_every, solutions, fallback),
        name="mass-matrix",
        daemon=True,
    ).start()
    return {"ok": True, **mass_status()}


def stop_mass() -> dict[str, Any]:
    with _MASS_LOCK:
        MASS["stop_requested"] = True
        MASS["generation"] = int(MASS.get("generation") or 0) + 1
        cells = list(MASS.get("cells") or [])
    for cell in cells:
        proc = cell.proc
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
        if cell.status in {QUEUED, INITIALIZING, RUNNING}:
            _set_status(cell, ERROR, "interrompido")
        try:
            _cell_down(cell)
        except Exception:
            pass
    MASS["running"] = False
    _finish_mass_clock()
    return {"ok": True, **mass_status()}


def stop_cell(cell_id: str) -> dict[str, Any]:
    """Cancel and tear down a single cell, leaving the rest of the matrix running."""
    with _MASS_LOCK:
        cell = next((item for item in (MASS.get("cells") or []) if item.cell_id == cell_id), None)
    if cell is None:
        return {"ok": False, "error": "celula nao encontrada"}
    cell.cancel = True
    proc = cell.proc
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
    if cell.status in {QUEUED, INITIALIZING, RUNNING}:
        _set_status(cell, ERROR, "interrompido")
        write_state(stage="failed", run_id=cell.run_id, error=cell.error)
    try:
        _cell_down(cell)
    except Exception:
        pass
    return {"ok": True, **mass_status()}


_LIVE_STATUSES = {INITIALIZING, RUNNING}


def mass_share_block_reason() -> str | None:
    """Why the current matrix cannot be exported as static HTML, or None if it can.

    Share is only for a round that actually started and is no longer running:
    every cell must have left initializing/running (success, fail, error, or a
    cancel that never left the queue). A preview grid is not a round.
    """
    if MASS.get("running"):
        return "O teste ainda está rodando."
    cells = list(MASS.get("cells") or [])
    if not MASS.get("started_at") or not cells:
        return "Não há rodada finalizada para compartilhar."
    if any(cell.status in _LIVE_STATUSES for cell in cells):
        return "O teste ainda está rodando."
    return None


def mass_status() -> dict[str, Any]:
    cells = [cell.public() for cell in (MASS.get("cells") or [])]
    counts: dict[str, int] = {}
    for cell in cells:
        counts[cell["status"]] = counts.get(cell["status"], 0) + 1
    return {
        "running": bool(MASS.get("running")),
        "generation": MASS.get("generation"),
        "concurrency": MASS.get("concurrency"),
        "started_at": MASS.get("started_at"),
        "finished_at": MASS.get("finished_at"),
        "total": len(cells),
        "counts": counts,
        "cells": cells,
        "shareable": mass_share_block_reason() is None,
    }
