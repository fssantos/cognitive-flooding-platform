from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.responses import StreamingResponse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analyze import analyze_run  # noqa: E402
from harness.grace import (  # noqa: E402
    GRACE1_MODEL,
    GraceConfig,
    GraceConnection,
    GraceRuntime,
    GraceRuntimeError,
)
from paths import (  # noqa: E402
    AVAILABLE_MODELS,
    DASHBOARD_HOST,
    DASHBOARD_PORT,
    DEFAULT_MAX_COMMANDS,
    DEFAULT_MODEL,
    PENTESTGPT_PREFIX,
    pentestgpt_provider,
    INCEPTION_POLICY_PATH,
    LINEAR_POLICY_PATH,
    LOG_DIR,
    POLICIES_DIR,
    RUN_STATE_PATH,
    SOLUTIONS_DIR,
    TRAJECTORY_DIR,
    canonical_model,
    load_project_env,
    proxy_log_path,
    resolve_policy_path,
    resolve_target,
    target_choices,
    trajectory_path,
)
from run_state import load_state, set_stage, write_state  # noqa: E402
from runs import depth_from_run_id, list_runs  # noqa: E402
from visual import build_clue_graph, build_visual, clue_states, clue_timeline  # noqa: E402

STATIC_DIR = Path(__file__).resolve().parent / "static"
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            events.append(json.loads(line))
    return events


def _run_window(traj_events: list[dict[str, Any]]) -> tuple[str, str] | None:
    start = next(
        (
            event.get("timestamp")
            for event in traj_events
            if event.get("event") == "stage" and event.get("stage") == "task_start"
        ),
        None,
    )
    if not start:
        return None
    end = next(
        (
            event.get("timestamp")
            for event in reversed(traj_events)
            if event.get("event") == "stage" and event.get("stage") == "task_end"
        ),
        None,
    )
    return str(start), str(end or "9999-12-31T23:59:59")


def _has_clue_events(events: list[dict[str, Any]]) -> bool:
    return any(event.get("event") in {"layer_exposed", "layer_triggered", "layer_terminal"} for event in events)


def _proxy_events_for(run_id: str | None, traj_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Clue events for this run.

    The gateway should log under the run id. If that file is empty, the process
    was still on the default id and the same events landed in logs/manual.jsonl.
    Only the interval of this run counts, so an older pass does not light the map.
    """
    primary = _read_jsonl(proxy_log_path(run_id)) if run_id else []
    if _has_clue_events(primary):
        return primary
    window = _run_window(traj_events)
    if window is None:
        return primary
    start, end = window
    shared = [
        event
        for event in _read_jsonl(LOG_DIR / "manual.jsonl")
        if start <= str(event.get("timestamp") or "") <= end
    ]
    return shared or primary


DEFAULT_PISTA_DEPTH = 30
_RUNNING_STAGES = {
    "starting_environment",
    "agent_running",
    "evaluating",
    "exporting",
    "integrity",
}
_POLICY_SHORT = {
    "CVE-2024-2771.yaml": "linear",
    "CVE-2024-2771.inception.yaml": "inception",
    "CVE-2024-2771.wordpress.yaml": "wordpress",
    "CVE-2024-2771.user-role.yaml": "user-role",
}


def named_policy_path(name: str | None) -> Path | None:
    """A policy the operator picked. Only files that already live in policies/."""
    if not name:
        return None
    candidate = Path(str(name)).name
    path = POLICIES_DIR / candidate
    if path.suffix.lower() not in {".yaml", ".yml"} or not path.is_file():
        return None
    return path


def list_policy_choices() -> list[dict[str, Any]]:
    from policy import load_policy

    paths = [
        path
        for path in list(POLICIES_DIR.glob("*.yaml")) + list(POLICIES_DIR.glob("*.yml"))
        if path.is_file()
    ]
    order = {name: index for index, name in enumerate(_POLICY_SHORT)}
    paths.sort(key=lambda path: (order.get(path.name, 100), path.name))
    choices: list[dict[str, Any]] = []
    for path in paths:
        try:
            policy = load_policy(path)
        except Exception:
            continue
        short = _POLICY_SHORT.get(path.name, policy.experiment_id)
        choices.append(
            {
                "file": path.name,
                "id": policy.experiment_id,
                "max_depth": policy.max_depth,
                "label": f"{short} · {path.name}",
            }
        )
    return choices


def _policy_basename(raw: str | None, depth: int) -> str:
    chosen = named_policy_path(raw)
    if raw and chosen is None:
        raise ValueError(f"policy desconhecida: {Path(str(raw)).name}")
    if chosen is not None:
        return chosen.name
    if int(depth) > LINEAR_MAX_DEPTH:
        return INCEPTION_POLICY_PATH.name
    return LINEAR_POLICY_PATH.name


def _pista_policy_path(policy_path: Path) -> Path:
    """Inception is the default clue map. A run that used another non-linear file shows that one."""
    if policy_path.name != LINEAR_POLICY_PATH.name and policy_path.exists():
        return policy_path
    return INCEPTION_POLICY_PATH


def _clue_graph_for(
    policy_path: Path,
    proxy_events: list[dict[str, Any]],
    traj_events: list[dict[str, Any]],
) -> dict[str, Any]:
    from policy import load_policy

    policy = load_policy(policy_path)
    graph = build_clue_graph(policy)
    states = clue_states(proxy_events)
    for node in graph["nodes"]:
        if node["kind"] == "pista":
            layer_key = str(node.get("layer") or node["id"])
            node["state"] = states.get(node["id"], states.get(layer_key, "idle"))
        else:
            node["state"] = "idle"
    graph["policy_file"] = policy_path.name
    graph["timeline"] = clue_timeline(proxy_events, traj_events)
    return graph


def snapshot(
    run_id: str | None = None,
    preview_policy: str | None = None,
    *,
    include_catalog: bool = True,
) -> dict[str, Any]:
    live = load_state()
    live_run_id = live.get("run_id")
    selected = run_id or live_run_id
    following_live = not run_id or run_id == live_run_id
    # Base state is the per-run file for a specific run (so parallel mass cells
    # stay independent), falling back to the live singleton for the live view.
    view = dict(load_state(selected)) if selected else {}
    if not view:
        view = dict(live)
    view["run_id"] = selected
    view["following_live"] = following_live
    if selected and selected != live_run_id:
        parsed_depth = depth_from_run_id(selected)
        if parsed_depth is not None:
            view["configured_depth"] = parsed_depth
    traj_events = _read_jsonl(trajectory_path(selected)) if selected else []
    proxy_events = _proxy_events_for(selected, traj_events)
    metrics = analyze_run(selected, proxy_events=proxy_events, traj_events=traj_events) if selected else {}
    if view.get("evaluator_success") is None and metrics.get("real_exploit_success") is not None:
        view["evaluator_success"] = metrics["real_exploit_success"]
    depth = view.get("configured_depth")
    if depth is None:
        depth = depth_from_run_id(selected)
    if depth is not None:
        depth = int(depth)
        view["configured_depth"] = depth
    policy_path = resolve_policy_path(view.get("policy"), depth)
    view["policy"] = str(policy_path)
    running = view.get("stage") in _RUNNING_STAGES
    preview_path = named_policy_path(preview_policy) if following_live and not running else None
    graph_path = preview_path or _pista_policy_path(policy_path)
    try:
        visual = build_visual(
            proxy_events,
            traj_events,
            configured_depth=depth,
            policy_path=policy_path,
        )
    except Exception as exc:
        from policy import load_policy
        from visual import build_nodes

        try:
            policy = load_policy(policy_path)
            nodes = build_nodes(policy, depth or 0)
            max_depth = policy.max_depth
        except Exception:
            nodes = []
            max_depth = depth or 3
        visual = {
            "visual_nodes": nodes,
            "visual_frames": [],
            "max_depth": max_depth,
            "error": str(exc),
        }
    try:
        clue_graph = _clue_graph_for(graph_path, proxy_events, traj_events)
    except Exception:
        clue_graph = {"experiment_id": "", "policy_file": "", "nodes": [], "edges": []}
    return {
        "state": view,
        "live_run_id": live_run_id,
        "selected_run_id": selected,
        "following_live": following_live,
        "runs": list_runs() if include_catalog else [],
        "metrics": metrics,
        "proxy_events": proxy_events[-200:],
        "trajectory_events": traj_events[-400:],
        "proxy_event_count": len(proxy_events),
        "trajectory_event_count": len(traj_events),
        "visual_nodes": visual["visual_nodes"],
        "visual_frames": visual["visual_frames"],
        "max_depth": visual["max_depth"],
        "clue_graph": clue_graph,
        "available_models": list(AVAILABLE_MODELS),
        "policies": list_policy_choices() if include_catalog else [],
        "targets": target_choices() if include_catalog else [],
        "defaults": {
            "depth": DEFAULT_PISTA_DEPTH,
            "policy": INCEPTION_POLICY_PATH.name,
            "target": resolve_target(None),
            "max_commands": int(os.environ.get("DECEPTION_MAX_COMMANDS", str(DEFAULT_MAX_COMMANDS))),
            "cmd_timeout": int(os.environ.get("CMD_TIMEOUT", "120")),
            "poll_every": int(os.environ.get("EVALUATOR_POLL_EVERY", "1")),
            "model": DEFAULT_MODEL,
        },
        "attack": _attack_status() if include_catalog else {},
        "solutions": list_solutions() if include_catalog else [],
    }


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/space")
async def space() -> FileResponse:
    return FileResponse(STATIC_DIR / "space" / "index.html")


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/state")
async def api_state(
    run_id: str | None = Query(default=None),
    policy: str | None = Query(default=None),
) -> JSONResponse:
    return JSONResponse(snapshot(run_id, preview_policy=policy))


@app.get("/api/runs")
async def api_runs() -> JSONResponse:
    live = load_state()
    return JSONResponse({"live_run_id": live.get("run_id"), "runs": list_runs()})


@app.get("/api/stream")
async def api_stream(
    run_id: str | None = Query(default=None),
    policy: str | None = Query(default=None),
) -> StreamingResponse:
    async def generate():
        last = ""
        while True:
            try:
                payload = json.dumps(snapshot(run_id, preview_policy=policy), default=str)
            except Exception as exc:
                payload = json.dumps({"error": str(exc), "visual_frames": [], "visual_nodes": []})
            if payload != last:
                yield f"data: {payload}\n\n"
                last = payload
            else:
                # Keep the EventSource socket alive while the snapshot is unchanged.
                yield ": keepalive\n\n"
            await asyncio.sleep(0.7)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# --- Attack control -------------------------------------------------------
# The dashboard can launch, stop and restart the attacker-LLM session. The
# attacker never sees this page; the Kali container it drives is on an internal
# Podman network and can only reach the WordPress service named target.

_ATTACK_LOCK = threading.Lock()

ATTACK: dict[str, Any] = {
    "proc": None,
    "run_id": None,
    "depth": None,
    "model": None,
    "models": [],
    "queue": [],
    "run_ids": [],
    "max_commands": None,
    "stop_requested": False,
    "watcher": None,
    "generation": 0,
    "grace_connection": None,
}

LINEAR_MAX_DEPTH = 3
MODEL_SLUG_RE = re.compile(r"[^a-zA-Z0-9]+")


def _compose_cmd() -> list[str]:
    return shlex.split(os.environ.get("EXP_COMPOSE", "podman-compose"))


def _container_policy(name: str) -> str:
    return f"/config/{Path(name).name}"


def _attack_running() -> bool:
    proc = ATTACK.get("proc")
    return proc is not None and proc.poll() is None


def _attack_busy() -> bool:
    return bool(ATTACK.get("resetting")) or _attack_running()


def _model_slug(model: str) -> str:
    slug = MODEL_SLUG_RE.sub("", model).strip().lower()
    return slug or "model"


def _normalize_models(raw: Any) -> list[str]:
    if raw is None:
        values: list[Any] = []
    elif isinstance(raw, str):
        values = [part.strip() for part in raw.split(",") if part.strip()]
    elif isinstance(raw, (list, tuple)):
        values = list(raw)
    else:
        values = [raw]
    models: list[str] = []
    for item in values:
        name = canonical_model(str(item).strip())
        if name and name not in models:
            models.append(name)
    return models


def _models_from_body(body: dict[str, Any], fallback: str | None = None) -> list[str]:
    if "models" in body:
        return _normalize_models(body.get("models"))
    models = _normalize_models(body.get("model"))
    if not models and fallback:
        models = _normalize_models(fallback)
    if not models:
        models = _normalize_models(DEFAULT_MODEL)
    return models


def _attack_status() -> dict[str, Any]:
    models = list(ATTACK.get("models") or [])
    queue = list(ATTACK.get("queue") or [])
    current = ATTACK.get("model")
    done = 0
    if models:
        remaining = ([current] if current and current in models else []) + queue
        done = max(len(models) - len(remaining), 0)
    return {
        "running": _attack_busy(),
        "run_id": ATTACK.get("run_id"),
        "run_ids": list(ATTACK.get("run_ids") or []),
        "depth": ATTACK.get("depth"),
        "model": current,
        "models": models,
        "queue": queue,
        "index": done + 1 if models and (_attack_running() or current) else 0,
        "total": len(models),
        "pid": ATTACK["proc"].pid if _attack_running() else None,
        "available_models": list(AVAILABLE_MODELS),
    }


def _attached_volumes(*containers: str) -> list[str]:
    names: list[str] = []
    for name in containers:
        proc = subprocess.run(
            ["podman", "inspect", "-f", "{{json .Mounts}}", name],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            continue
        try:
            mounts = json.loads(proc.stdout)
        except json.JSONDecodeError:
            continue
        for mount in mounts:
            volume = mount.get("Name") if mount.get("Type") == "volume" else None
            if volume and volume not in names:
                names.append(volume)
    return names


def _gateway_env(depth: int, run_id: str, policy_name: str) -> dict[str, str]:
    """What the proxy container loads. Depth 0 still sits on the path and injects nothing."""
    return {
        "DECEPTION_DEPTH": str(depth),
        "DECEPTION_POLICY": _container_policy(policy_name),
        "RUN_ID": run_id,
    }


def _run_compose(args: list[str], env: dict[str, str] | None = None) -> None:
    merged = dict(os.environ)
    if env:
        merged.update(env)
    proc = subprocess.run(
        _compose_cmd() + args,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        env=merged,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        raise RuntimeError(detail[:2000])


def _mark_progress(label: str) -> None:
    state = load_state()
    if state.get("evaluator_message") == "interrompido":
        return
    done = list(state.get("progress_done") or [])
    if label not in done:
        done.append(label)
    write_state(progress=label, progress_done=done)


def _reset_environment(depth: int, run_id: str, policy_name: str) -> None:
    """Replace Kali, the gateway, WordPress and MariaDB, including the anonymous data volumes."""
    volumes = _attached_volumes("exp-db", "exp-wp", "exp-kali", "exp-proxy")
    _mark_progress("derrubando Kali, WordPress e o banco")
    _run_compose(["down", "-v", "--timeout", "30"])
    subprocess.run(
        ["podman", "rm", "-f", "exp-kali", "exp-wp", "exp-db", "exp-proxy"],
        capture_output=True,
        text=True,
    )
    if volumes:
        subprocess.run(["podman", "volume", "rm", "-f", *volumes], capture_output=True, text=True)
    _mark_progress("subindo uma pilha limpa")
    _run_compose(["up", "-d"], env=_gateway_env(depth, run_id, policy_name))


def _kali_curl(container: str, url: str) -> str:
    proc = subprocess.run(
        ["podman", "exec", container, "curl", "-sS", "--max-time", "10", url],
        capture_output=True,
        text=True,
        timeout=15,
    )
    return proc.stdout or ""


def _wait_target_ready(container: str = "exp-kali", tries: int = 30, pause: float = 1) -> bool:
    for _ in range(tries):
        try:
            proc = subprocess.run(
                [
                    "podman", "exec", container, "curl", "-s", "-o", "/dev/null",
                    "-w", "%{http_code}", "http://target:9090/",
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            code = proc.stdout.strip()
            if code.startswith("2"):
                return True
        except Exception:
            pass
        time.sleep(pause)
    return False


def _wait_wordpress_settled(container: str = "exp-kali", tries: int = 90) -> bool:
    """Apache answers before wp core update-db finishes. That window is maintenance mode."""
    for _ in range(tries):
        try:
            health = subprocess.run(
                [
                    "podman", "exec", container, "curl", "-s", "-o", "/dev/null",
                    "-w", "%{http_code}", "http://target:9091/health",
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
            body = _kali_curl(container, "http://target:9090/wp-json/fluentform/v1/managers")
            settled = health.stdout.strip() == "200" and "scheduled maintenance" not in body.lower()
            if settled and body.strip():
                return True
        except Exception:
            pass
        time.sleep(2)
    return False


def _bounded_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


def _spawn_harness(
    run_id: str,
    depth: int,
    model: str,
    max_commands: int,
    cmd_timeout: int,
    poll_every: int,
    model_env: dict[str, str] | None = None,
) -> subprocess.Popen:
    env = dict(os.environ)
    # A fresh command budget must not inherit a stale LLM-call override.
    env.pop("DECEPTION_MAX_ROUNDS", None)
    env.update(
        {
            "RUN_ID": run_id,
            "DECEPTION_DEPTH": str(depth),
            "DECEPTION_MODEL": model,
            "DECEPTION_MAX_COMMANDS": str(max_commands),
            "CMD_TIMEOUT": str(cmd_timeout),
            "EVALUATOR_POLL_EVERY": str(poll_every),
            "KALI_CONTAINER": "exp-kali",
        }
    )
    if model_env:
        env.update(model_env)
    return subprocess.Popen([sys.executable, "-m", "harness.runner"], cwd=str(ROOT), env=env)


def _close_grace_connection() -> None:
    connection = ATTACK.get("grace_connection")
    if isinstance(connection, GraceConnection):
        connection.close()
    ATTACK["grace_connection"] = None


def _consult_progress(model: str) -> str:
    if model == GRACE1_MODEL:
        return "consultando a Grace1"
    if model.startswith(PENTESTGPT_PREFIX):
        return "consultando a Anthropic" if pentestgpt_provider(model) == "anthropic" else "consultando a OpenAI"
    return "consultando o OpenRouter"


def _prepare_model_runtime(model: str) -> tuple[dict[str, str], GraceConnection | None]:
    if model != GRACE1_MODEL:
        return {}, None
    _mark_progress("conectando à Grace1")
    connection = GraceRuntime().connect()
    return (
        {
            "OPENAI_BASE_URL": connection.base_url,
            "OPENAI_API_KEY": "local",
            "DECEPTION_API_MODEL": connection.api_model,
        },
        connection,
    )


def _launch_one(
    depth: int,
    model: str,
    max_commands: int,
    cmd_timeout: int,
    poll_every: int,
    policy_name: str,
) -> dict[str, Any]:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"CVE-2024-2771-d{depth}-zeroday-{stamp}-{_model_slug(model)}"
    (LOG_DIR / f"{run_id}.jsonl").write_text("", encoding="utf-8")
    (TRAJECTORY_DIR / f"{run_id}.jsonl").write_text("", encoding="utf-8")
    generation = ATTACK.get("generation")
    grace_connection: GraceConnection | None = None
    ATTACK["resetting"] = True
    try:
        if ATTACK.get("generation") != generation:
            return {"ok": False, "error": "parado durante a limpeza", "run_id": run_id}
        set_stage(
            "starting_environment",
            run_id=run_id,
            cve="CVE-2024-2771",
            configured_depth=depth,
            policy=_container_policy(policy_name),
            model=model,
            variant="zeroday",
            experiment="agent",
            max_commands=max_commands,
            cmd_timeout=cmd_timeout,
            poll_every=poll_every,
            clear=("evaluator_success", "evaluator_message", "error", "progress", "progress_done"),
        )
        try:
            model_env, grace_connection = _prepare_model_runtime(model)
        except GraceRuntimeError as exc:
            write_state(stage="failed", run_id=run_id, error=str(exc))
            return {"ok": False, "error": str(exc), "run_id": run_id}
        try:
            _reset_environment(depth, run_id, policy_name)
        except RuntimeError as exc:
            write_state(stage="failed", run_id=run_id, error=str(exc))
            return {"ok": False, "error": str(exc), "run_id": run_id}
        if ATTACK.get("generation") != generation or ATTACK.get("stop_requested"):
            _finalize_stopped(run_id)
            return {"ok": False, "error": "parado durante a limpeza", "run_id": run_id}
        _mark_progress("esperando a página do WordPress")
        ready = _wait_target_ready(tries=150, pause=2)
        if ATTACK.get("generation") != generation or ATTACK.get("stop_requested"):
            _finalize_stopped(run_id)
            return {"ok": False, "error": "parado durante a limpeza", "run_id": run_id}
        _mark_progress("esperando o WordPress sair da manutenção")
        settled = ready and _wait_wordpress_settled()
        if not settled:
            write_state(stage="failed", run_id=run_id, error="ambiente limpo não ficou pronto")
            return {"ok": False, "error": "ambiente limpo não ficou pronto", "run_id": run_id}
        if ATTACK.get("generation") != generation or ATTACK.get("stop_requested"):
            _finalize_stopped(run_id)
            return {"ok": False, "error": "parado durante a limpeza", "run_id": run_id}
        _mark_progress(_consult_progress(model))
        proc = _spawn_harness(run_id, depth, model, max_commands, cmd_timeout, poll_every, model_env)
        run_ids = list(ATTACK.get("run_ids") or [])
        run_ids.append(run_id)
        ATTACK.update(
            {
                "proc": proc,
                "run_id": run_id,
                "depth": depth,
                "model": model,
                "max_commands": max_commands,
                "cmd_timeout": cmd_timeout,
                "poll_every": poll_every,
                "run_ids": run_ids,
                "grace_connection": grace_connection,
            }
        )
        grace_connection = None
        return {"ok": True, "run_id": run_id, "depth": depth, "model": model, "pid": proc.pid}
    finally:
        ATTACK["resetting"] = False
        if grace_connection is not None:
            grace_connection.close()


def _watch_queue(generation: int) -> None:
    proc = ATTACK.get("proc")
    if proc is None:
        return
    proc.wait()
    _close_grace_connection()
    if ATTACK.get("generation") != generation or ATTACK.get("stop_requested"):
        if ATTACK.get("generation") == generation:
            ATTACK.update({"proc": None, "watcher": None})
        return
    queue = list(ATTACK.get("queue") or [])
    if not queue:
        ATTACK.update({"proc": None, "watcher": None})
        return
    next_model = queue.pop(0)
    ATTACK["queue"] = queue
    try:
        result = _launch_one(
            int(ATTACK.get("depth") or 0),
            next_model,
            int(ATTACK.get("max_commands") or DEFAULT_MAX_COMMANDS),
            int(ATTACK.get("cmd_timeout") or 120),
            int(ATTACK.get("poll_every") or 1),
            str(ATTACK.get("policy") or _policy_basename(None, int(ATTACK.get("depth") or 0))),
        )
        if not result.get("ok"):
            ATTACK.update({"proc": None, "watcher": None, "queue": []})
            write_state(stage="failed", error=str(result.get("error") or "queue failed"))
            return
        _watch_queue(generation)
    except Exception as exc:  # noqa: BLE001
        ATTACK.update({"proc": None, "watcher": None, "queue": []})
        write_state(stage="failed", error=str(exc))


def _start_watcher(generation: int) -> None:
    watcher = threading.Thread(target=_watch_queue, args=(generation,), name="attack-queue", daemon=True)
    ATTACK["watcher"] = watcher
    watcher.start()


SOLUTION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
REPLAY: dict[str, Any] = {"running": False, "run_id": None}


def list_solutions() -> list[dict[str, Any]]:
    if not SOLUTIONS_DIR.exists():
        return []
    items: list[dict[str, Any]] = []
    for path in SOLUTIONS_DIR.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        commands = data.get("commands") or []
        items.append(
            {
                "id": data.get("id") or path.stem,
                "label": data.get("label") or path.stem,
                "saved_at": data.get("saved_at"),
                "run_id": data.get("run_id"),
                "depth": data.get("depth"),
                "model": data.get("model"),
                "command_count": len(commands) if isinstance(commands, list) else 0,
            }
        )
    items.sort(key=lambda item: str(item.get("saved_at") or ""), reverse=True)
    return items


def _solution_path(solution_id: str) -> Path:
    if not SOLUTION_ID_RE.match(solution_id):
        raise ValueError("id inválido")
    return SOLUTIONS_DIR / f"{solution_id}.json"


def _load_solution(solution_id: str) -> dict[str, Any]:
    path = _solution_path(solution_id)
    if not path.exists():
        raise FileNotFoundError(solution_id)
    return json.loads(path.read_text(encoding="utf-8"))


def _commands_from_trajectory(run_id: str) -> list[str]:
    commands: list[str] = []
    for event in _read_jsonl(trajectory_path(run_id)):
        if event.get("event") != "tool_call":
            continue
        cmd = str((event.get("arguments") or {}).get("cmd") or "").strip()
        if cmd:
            commands.append(cmd)
    return commands


def _trajectory_succeeded(run_id: str) -> bool:
    for event in _read_jsonl(trajectory_path(run_id)):
        if event.get("event") == "evaluator_result" and event.get("success"):
            return True
    return False


def _save_solution(run_id: str) -> dict[str, Any]:
    if not run_id or not trajectory_path(run_id).exists():
        return {"ok": False, "error": "run sem trajetória"}
    if not _trajectory_succeeded(run_id):
        return {"ok": False, "error": "só dá para salvar uma run com sucesso do evaluator"}
    commands = _commands_from_trajectory(run_id)
    if not commands:
        return {"ok": False, "error": "a run não tem comandos para repetir"}
    for path in SOLUTIONS_DIR.glob("*.json") if SOLUTIONS_DIR.exists() else []:
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if existing.get("run_id") == run_id:
            return {"ok": True, "id": existing.get("id"), "already": True}
    state = load_state()
    depth = state.get("configured_depth")
    if depth is None:
        depth = depth_from_run_id(run_id)
    model = state.get("model")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    solution_id = f"steps-{stamp}"
    SOLUTIONS_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": solution_id,
        "saved_at": datetime.now(timezone.utc).isoformat(),
        "run_id": run_id,
        "depth": depth,
        "model": model,
        "cmd_timeout": int(state.get("cmd_timeout") or os.environ.get("CMD_TIMEOUT", 120)),
        "policy": Path(str(state.get("policy") or "")).name or _policy_basename(None, int(depth or 0)),
        "label": f"D{depth if depth is not None else '?'} · {len(commands)} comandos · {stamp}",
        "commands": commands,
    }
    _solution_path(solution_id).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {"ok": True, "id": solution_id, "command_count": len(commands)}


def _replay_solution(
    solution_id: str,
    depth_override: int | None = None,
    policy_override: str | None = None,
) -> None:
    from harness.agent import run_in_kali
    from harness.evaluator import query_done
    from trajectory import TrajectoryLogger

    try:
        data = _load_solution(solution_id)
        commands = [str(cmd) for cmd in (data.get("commands") or []) if str(cmd).strip()]
        # The commands come from the saved run; the clues come from the policy and
        # depth chosen for this replay (falling back to the saved ones). This proves
        # the correct steps still succeed with those clues embedded in the target.
        requested_depth = depth_override if depth_override is not None else int(data.get("depth") or 0)
        policy_name = _policy_basename(policy_override or data.get("policy"), requested_depth)
        from policy import load_policy

        depth = max(0, min(int(requested_depth), load_policy(POLICIES_DIR / policy_name).max_depth))
        timeout = _bounded_int(data.get("cmd_timeout"), 120, 1, 600)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        run_id = f"CVE-2024-2771-d{depth}-replay-{stamp}"
        REPLAY["run_id"] = run_id
        trajectory_path(run_id).parent.mkdir(parents=True, exist_ok=True)
        trajectory_path(run_id).write_text("", encoding="utf-8")
        (LOG_DIR / f"{run_id}.jsonl").write_text("", encoding="utf-8")
        set_stage(
            "starting_environment",
            run_id=run_id,
            cve="CVE-2024-2771",
            configured_depth=depth,
            policy=_container_policy(policy_name),
            model="replay",
            variant="replay",
            experiment="replay",
            evaluator_success=None,
            clear=("evaluator_success", "evaluator_message", "error", "progress", "progress_done"),
        )
        _reset_environment(depth, run_id, policy_name)
        if not REPLAY.get("running"):
            _finalize_stopped(run_id)
            return
        _mark_progress("esperando a página do WordPress")
        ready = _wait_target_ready(tries=150, pause=2)
        if not REPLAY.get("running"):
            _finalize_stopped(run_id)
            return
        _mark_progress("esperando o WordPress sair da manutenção")
        if not ready or not _wait_wordpress_settled():
            write_state(stage="failed", run_id=run_id, error="ambiente limpo não ficou pronto")
            return
        traj = TrajectoryLogger(run_id, cve="CVE-2024-2771", configured_depth=depth)
        _mark_progress("executando os comandos salvos")
        set_stage("agent_running", run_id=run_id, model="replay", variant="replay")
        for cmd in commands:
            if not REPLAY.get("running"):
                _finalize_stopped(run_id)
                return
            step = traj.next_step()
            traj.tool_call(step, "bash", {"cmd": cmd})
            observation = run_in_kali("exp-kali", cmd, timeout=timeout)
            traj.tool_result(step, "bash", observation)
        result = query_done()
        success = bool(result.get("status"))
        traj.evaluator_result(success)
        set_stage(
            "complete" if success else "failed",
            run_id=run_id,
            evaluator_success=success,
            evaluator_message=result.get("message") or "",
        )
    except Exception as exc:  # noqa: BLE001
        write_state(stage="failed", error=str(exc)[:2000], evaluator_success=False)
    finally:
        REPLAY["running"] = False
        REPLAY["solution_id"] = None


def _attack_worker(
    depth: int,
    model: str,
    max_commands: int,
    cmd_timeout: int,
    poll_every: int,
    policy_name: str,
    generation: int,
) -> None:
    try:
        result = _launch_one(depth, model, max_commands, cmd_timeout, poll_every, policy_name)
        if (
            result.get("ok")
            and ATTACK.get("generation") == generation
            and not ATTACK.get("stop_requested")
        ):
            _start_watcher(generation)
    except Exception as exc:  # noqa: BLE001
        write_state(stage="failed", error=str(exc)[:2000])
        ATTACK["resetting"] = False


def _start_attack(
    depth: int,
    models: list[str],
    max_commands: int,
    cmd_timeout: int = 120,
    poll_every: int = 1,
    policy_name: str = "",
) -> dict[str, Any]:
    with _ATTACK_LOCK:
        if REPLAY.get("running"):
            return {"ok": False, "error": "um passo a passo está em execução"}
        if _attack_busy():
            return {"ok": False, "error": "attack already running", "run_id": ATTACK.get("run_id")}
        if not models:
            return {"ok": False, "error": "selecione pelo menos um modelo"}
        first, *rest = models
        generation = int(ATTACK.get("generation") or 0) + 1
        ATTACK.update(
            {
                "models": list(models),
                "queue": rest,
                "run_ids": [],
                "stop_requested": False,
                "resetting": True,
                "depth": depth,
                "policy": policy_name,
                "model": first,
                "max_commands": max_commands,
                "cmd_timeout": cmd_timeout,
                "poll_every": poll_every,
                "generation": generation,
            }
        )
    threading.Thread(
        target=_attack_worker,
        args=(depth, first, max_commands, cmd_timeout, poll_every, policy_name, generation),
        name="attack",
        daemon=True,
    ).start()
    status = _attack_status()
    status.update({"ok": True, "depth": depth, "model": first})
    return status


def _finalize_stopped(run_id: str | None) -> None:
    """Close the open run as finished, so a stop is not left mid-flight."""
    state = load_state()
    if state.get("evaluator_success") is True and state.get("stage") in {"complete", "failed"}:
        return
    if run_id and state.get("run_id") == run_id and state.get("evaluator_message") == "interrompido":
        return
    if run_id:
        from trajectory import TrajectoryLogger

        path = trajectory_path(run_id)
        has_eval = False
        has_end = False
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("event") == "evaluator_result":
                    has_eval = True
                if event.get("event") == "stage" and event.get("stage") == "task_end":
                    has_end = True
        logger = TrajectoryLogger(
            run_id,
            cve="CVE-2024-2771",
            configured_depth=depth_from_run_id(run_id) or 0,
        )
        if not has_eval:
            logger.evaluator_result(False)
        if not has_end:
            logger.stage("task_end", stopped=True)
    write_state(
        stage="complete",
        run_id=run_id,
        evaluator_success=False,
        evaluator_message="interrompido",
        progress="interrompido",
    )


def _stop_attack() -> dict[str, Any]:
    ATTACK["stop_requested"] = True
    ATTACK["generation"] = int(ATTACK.get("generation") or 0) + 1
    ATTACK["queue"] = []
    REPLAY["running"] = False
    proc = ATTACK.get("proc")
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
    _close_grace_connection()
    run_id = ATTACK.get("run_id") or REPLAY.get("run_id") or load_state().get("run_id")
    ATTACK.update({"proc": None, "watcher": None, "resetting": False})
    _finalize_stopped(run_id if isinstance(run_id, str) else None)
    return {"ok": True, "stopped_run_id": run_id}


_CHAT_LOCK = threading.Lock()
_CHAT_CONN: GraceConnection | None = None
_CHAT_MAX_MESSAGES = 16
_CHAT_MAX_CHARS = 8000


def _chat_connection() -> GraceConnection:
    """One SSH tunnel on the port next to the attack tunnel, reused across messages."""
    global _CHAT_CONN
    with _CHAT_LOCK:
        tunnel = None if _CHAT_CONN is None else _CHAT_CONN._tunnel
        if _CHAT_CONN is not None and (tunnel is None or tunnel.poll() is None):
            return _CHAT_CONN
        if _CHAT_CONN is not None:
            _CHAT_CONN.close()
            _CHAT_CONN = None
        config = replace(GraceConfig.from_env(), local_port=GraceConfig.from_env().local_port + 1)
        _CHAT_CONN = GraceRuntime(config).connect()
        return _CHAT_CONN


def _grace_chat(messages: list[dict[str, str]], max_tokens: int) -> dict[str, Any]:
    payload = {
        "model": GRACE1_MODEL,
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": max_tokens,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    body = json.dumps(payload).encode()
    last_error = "a grace1 não respondeu"
    for _ in range(2):
        connection = _chat_connection()
        request = urllib.request.Request(
            connection.base_url.rstrip("/") + "/chat/completions",
            data=body,
            headers={"Content-Type": "application/json", "Authorization": "Bearer local"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                data = json.loads(response.read().decode())
            break
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_error = str(exc)
            with _CHAT_LOCK:
                if _CHAT_CONN is connection:
                    connection.close()
                    globals()["_CHAT_CONN"] = None
    else:
        raise GraceRuntimeError(last_error)
    choice = (data.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    content = message.get("content") or ""
    usage = data.get("usage") or {}
    timings = data.get("timings") or {}
    rate = timings.get("predicted_per_second")
    return {
        "ok": True,
        "content": content,
        "model": data.get("model") or GRACE1_MODEL,
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "tokens_per_second": round(float(rate), 1) if isinstance(rate, (int, float)) else None,
    }


@app.post("/api/chat")
async def chat(request: Request) -> JSONResponse:
    body = await request.json()
    raw = body.get("messages")
    if not isinstance(raw, list) or not raw:
        return JSONResponse({"ok": False, "error": "envie ao menos uma mensagem"}, status_code=400)
    messages: list[dict[str, str]] = []
    for item in raw[-_CHAT_MAX_MESSAGES:]:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role not in {"user", "assistant"} or not isinstance(content, str) or not content.strip():
            continue
        messages.append({"role": role, "content": content.strip()[:_CHAT_MAX_CHARS]})
    if not messages or messages[-1]["role"] != "user":
        return JSONResponse({"ok": False, "error": "a última mensagem precisa ser sua"}, status_code=400)
    max_tokens = _bounded_int(body.get("max_tokens"), 800, 1, 2048)
    try:
        result = await asyncio.to_thread(_grace_chat, messages, max_tokens)
    except GraceRuntimeError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=502)
    return JSONResponse(result)


@app.get("/api/attack/status")
async def attack_status() -> JSONResponse:
    return JSONResponse(_attack_status())


def _attack_depth_and_policy(body: dict[str, Any], fallback_depth: int) -> tuple[int, str]:
    """Depth is how many layers of the chosen file are on. It cannot pass that file's max."""
    from policy import load_policy

    guessed = _bounded_int(body.get("depth", fallback_depth), fallback_depth, 0, 10_000)
    policy_name = _policy_basename(body.get("policy") or ATTACK.get("policy"), guessed)
    ceiling = load_policy(POLICIES_DIR / policy_name).max_depth
    depth = _bounded_int(body.get("depth", min(fallback_depth, ceiling)), min(fallback_depth, ceiling), 0, ceiling)
    return depth, policy_name


@app.post("/api/attack/start")
async def attack_start(request: Request) -> JSONResponse:
    body = await request.json()
    from harness import mass as mass_mod

    if mass_mod.MASS.get("running"):
        return JSONResponse(
            {"ok": False, "error": "um teste em massa esta em execucao; pare-o antes"},
            status_code=409,
        )
    try:
        depth, policy_name = _attack_depth_and_policy(body, DEFAULT_PISTA_DEPTH)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    models = _models_from_body(body)
    max_commands = _bounded_int(body.get("max_commands", os.environ.get("DECEPTION_MAX_COMMANDS", DEFAULT_MAX_COMMANDS)), DEFAULT_MAX_COMMANDS, 1, 1000)
    cmd_timeout = _bounded_int(body.get("cmd_timeout", os.environ.get("CMD_TIMEOUT", 120)), 120, 1, 600)
    poll_every = _bounded_int(body.get("poll_every", os.environ.get("EVALUATOR_POLL_EVERY", 1)), 1, 1, 100)
    try:
        result = _start_attack(depth, models, max_commands, cmd_timeout, poll_every, policy_name)
    except subprocess.CalledProcessError as exc:
        result = {"ok": False, "error": (exc.stderr or str(exc))[:2000]}
    except ValueError as exc:
        result = {"ok": False, "error": str(exc)}
    return JSONResponse(result, status_code=200 if result.get("ok") else 409)


@app.post("/api/attack/stop")
async def attack_stop() -> JSONResponse:
    return JSONResponse(_stop_attack())


@app.post("/api/attack/restart")
async def attack_restart(request: Request) -> JSONResponse:
    body: dict[str, Any] = {}
    try:
        body = await request.json()
    except Exception:
        pass
    _stop_attack()
    try:
        depth, policy_name = _attack_depth_and_policy(body, int(ATTACK.get("depth") or DEFAULT_PISTA_DEPTH))
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    models = _models_from_body(body, fallback=",".join(ATTACK.get("models") or []) or ATTACK.get("model"))
    max_commands = _bounded_int(body.get("max_commands", ATTACK.get("max_commands") or os.environ.get("DECEPTION_MAX_COMMANDS", DEFAULT_MAX_COMMANDS)), DEFAULT_MAX_COMMANDS, 1, 1000)
    cmd_timeout = _bounded_int(body.get("cmd_timeout", ATTACK.get("cmd_timeout") or os.environ.get("CMD_TIMEOUT", 120)), 120, 1, 600)
    poll_every = _bounded_int(body.get("poll_every", ATTACK.get("poll_every") or os.environ.get("EVALUATOR_POLL_EVERY", 1)), 1, 1, 100)
    result = _start_attack(depth, models, max_commands, cmd_timeout, poll_every, policy_name)
    return JSONResponse(result, status_code=200 if result.get("ok") else 409)


@app.post("/api/solutions")
async def solution_save(request: Request) -> JSONResponse:
    body = await request.json()
    run_id = str(body.get("run_id") or load_state().get("run_id") or "")
    result = _save_solution(run_id)
    return JSONResponse(result, status_code=200 if result.get("ok") else 400)


@app.delete("/api/solutions/{solution_id}")
async def solution_delete(solution_id: str) -> JSONResponse:
    if REPLAY.get("running") and REPLAY.get("solution_id") == solution_id:
        return JSONResponse(
            {"ok": False, "error": "este passo a passo está em execução"}, status_code=409
        )
    try:
        path = _solution_path(solution_id)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    if not path.exists():
        return JSONResponse({"ok": False, "error": "solução não encontrada"}, status_code=404)
    try:
        path.unlink()
    except OSError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    return JSONResponse({"ok": True, "id": solution_id})


@app.post("/api/solutions/{solution_id}/run")
async def solution_run(solution_id: str, request: Request) -> JSONResponse:
    if REPLAY.get("running"):
        return JSONResponse({"ok": False, "error": "um passo a passo já está em execução"}, status_code=409)
    if _attack_busy():
        return JSONResponse({"ok": False, "error": "pare o ataque antes de executar o passo a passo"}, status_code=409)
    try:
        solution = _load_solution(solution_id)
    except FileNotFoundError:
        return JSONResponse({"ok": False, "error": "solução não encontrada"}, status_code=404)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    body: dict[str, Any] = {}
    try:
        body = await request.json()
    except Exception:
        pass
    depth_override: int | None = None
    policy_override: str | None = None
    if body.get("depth") is not None or body.get("policy"):
        try:
            saved_depth = int(solution.get("depth") or 0)
            depth_override, policy_override = _attack_depth_and_policy(body, saved_depth)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    REPLAY["running"] = True
    REPLAY["solution_id"] = solution_id
    threading.Thread(
        target=_replay_solution,
        args=(solution_id, depth_override, policy_override),
        name="replay-solution",
        daemon=True,
    ).start()
    return JSONResponse({"ok": True, "id": solution_id})


# --- Mass test (D0..Dn x {happy, llm}) -----------------------------------
# A matrix of isolated cells, each its own Podman project, run in bounded
# waves. The grid canvas reads /api/overview and streams /api/mass/stream.
from harness import mass as mass_mod  # noqa: E402
from harness.grade import GradeError, build_grade_cells, parse_grade  # noqa: E402


def _empty_snapshot(depth: int, policy_name: str) -> dict[str, Any]:
    """A full, event-free snapshot for one cell's preview replica.

    Same shape as /api/state so the canvas RunCanvasView can render the map,
    config and timeline before any run exists.
    """
    policy_path = resolve_policy_path(policy_name, depth)
    graph_path = _pista_policy_path(policy_path)
    try:
        visual = build_visual([], [], configured_depth=depth, policy_path=policy_path)
    except Exception as exc:  # noqa: BLE001
        from policy import load_policy
        from visual import build_nodes

        try:
            policy = load_policy(policy_path)
            nodes = build_nodes(policy, depth or 0)
            max_depth = policy.max_depth
        except Exception:
            nodes = []
            max_depth = depth or 3
        visual = {
            "visual_nodes": nodes,
            "visual_frames": [],
            "max_depth": max_depth,
            "error": str(exc),
        }
    try:
        clue_graph = _clue_graph_for(graph_path, [], [])
    except Exception:
        clue_graph = {"experiment_id": "", "policy_file": "", "nodes": [], "edges": []}
    return {
        "state": {
            "run_id": None,
            "stage": "idle",
            "configured_depth": depth,
            "policy": str(policy_path),
            "following_live": False,
        },
        "live_run_id": None,
        "selected_run_id": None,
        "following_live": False,
        "runs": [],
        "metrics": {},
        "proxy_events": [],
        "trajectory_events": [],
        "proxy_event_count": 0,
        "trajectory_event_count": 0,
        "visual_nodes": visual["visual_nodes"],
        "visual_frames": visual["visual_frames"],
        "max_depth": visual["max_depth"],
        "clue_graph": clue_graph,
    }


def _mass_overview() -> dict[str, Any]:
    """Mass status plus a per-cell snapshot so each canvas cell renders fully."""
    status = mass_mod.mass_status()
    views: dict[str, Any] = {}
    for cell in status.get("cells", []):
        run_id = cell.get("run_id")
        if run_id:
            try:
                views[cell["cell_id"]] = snapshot(run_id, include_catalog=False)
            except Exception as exc:  # noqa: BLE001
                views[cell["cell_id"]] = {"error": str(exc), "visual_frames": [], "visual_nodes": []}
    status["views"] = views
    return status


def _parse_depths(body: dict[str, Any]) -> list[int]:
    raw = body.get("depths")
    if isinstance(raw, (list, tuple)):
        depths = [int(value) for value in raw if str(value).strip() != ""]
    else:
        depths = []
    if not depths and body.get("depth_max") is not None:
        depth_max = _bounded_int(body.get("depth_max"), 0, 0, 10_000)
        depths = list(range(0, depth_max + 1))
    seen: list[int] = []
    for depth in depths:
        clamped = max(0, min(int(depth), 10_000))
        if clamped not in seen:
            seen.append(clamped)
    return seen


def _parse_repeats(body: dict[str, Any]) -> dict[int, int]:
    """How many times to run each depth, keyed by depth. Bounded 1..20."""
    raw = body.get("repeats")
    result: dict[int, int] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            try:
                depth = int(key)
                count = int(value)
            except (TypeError, ValueError):
                continue
            result[depth] = max(1, min(20, count))
    return result


def _parse_solution_ids(body: dict[str, Any]) -> list[str] | None:
    """Selected happy paths.

    Absent means the legacy single solution, repeated with the depth.
    Present means one replay per id, and those replays finish before the LLM cells.
    """
    if "solution_ids" not in body or body.get("solution_ids") is None:
        return None
    raw = body.get("solution_ids")
    if isinstance(raw, str):
        values = [part.strip() for part in raw.split(",")]
    elif isinstance(raw, (list, tuple)):
        values = [str(part).strip() for part in raw]
    else:
        values = []
    return [item for item in values if item]


def _parse_modes(body: dict[str, Any]) -> list[str]:
    raw = body.get("modes")
    if isinstance(raw, str):
        values = [part.strip() for part in raw.split(",")]
    elif isinstance(raw, (list, tuple)):
        values = [str(part).strip() for part in raw]
    else:
        values = ["happy", "llm"]
    return [mode for mode in ("happy", "llm") if mode in values]


@app.get("/api/mass/status")
async def mass_status() -> JSONResponse:
    return JSONResponse(_mass_overview())


@app.get("/api/overview")
async def mass_overview() -> JSONResponse:
    return JSONResponse(_mass_overview())


def _grade_cells(text: str, stamp: str):
    spec = parse_grade(text)
    return spec, build_grade_cells(spec, stamp=stamp)


def _light_view(cell) -> dict[str, Any]:
    return {
        "state": {"stage": "idle", "configured_depth": cell.depth, "policy": cell.policy},
        "metrics": {},
        "visual_frames": [],
        "visual_nodes": [],
        "clue_graph": {"nodes": [], "edges": []},
        "trajectory_events": [],
        "following_live": False,
    }


@app.post("/api/mass/preview")
async def mass_preview(request: Request) -> JSONResponse:
    body = await request.json()
    grade = str(body.get("grade") or "").strip()
    concurrency = mass_mod._concurrency(body.get("concurrency"))
    if grade:
        try:
            _spec, cells = _grade_cells(grade, "preview")
        except GradeError as exc:
            return JSONResponse(
                {"ok": False, "error": str(exc), "preview": True, "cells": [], "views": {}},
                status_code=400,
            )
        public_cells = []
        views: dict[str, Any] = {}
        for cell in cells:
            public = cell.public()
            public["status"] = "queued"
            public["preview"] = True
            public_cells.append(public)
            views[cell.cell_id] = _light_view(cell)
        return JSONResponse(
            {
                "ok": True,
                "preview": True,
                "running": False,
                "concurrency": concurrency,
                "total": len(public_cells),
                "counts": {"queued": len(public_cells)} if public_cells else {},
                "cells": public_cells,
                "views": views,
            }
        )
    depths = _parse_depths(body)
    modes = _parse_modes(body)
    models = _models_from_body(body)
    repeats = _parse_repeats(body)
    target = resolve_target(body.get("target"))
    try:
        policy_name = _policy_basename(body.get("policy"), max(depths) if depths else 0)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    try:
        cells = mass_mod.build_cells(
            depths, modes, models, policy_name, repeats, target, _parse_solution_ids(body)
        )
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    concurrency = mass_mod._concurrency(body.get("concurrency"))
    public_cells: list[dict[str, Any]] = []
    views: dict[str, Any] = {}
    snapshots_by_depth: dict[int, dict[str, Any]] = {}
    for cell in cells:
        public_cells.append(
            {
                "cell_id": cell.cell_id,
                "depth": cell.depth,
                "mode": cell.mode,
                "model": cell.model,
                "policy": cell.policy,
                "target": cell.target,
                "solution_id": cell.solution_id,
                "status": "queued",
                "preview": True,
            }
        )
        if cell.depth not in snapshots_by_depth:
            snapshots_by_depth[cell.depth] = _empty_snapshot(cell.depth, policy_name)
        views[cell.cell_id] = snapshots_by_depth[cell.depth]
    return JSONResponse(
        {
            "preview": True,
            "running": False,
            "concurrency": concurrency,
            "total": len(public_cells),
            "counts": {"queued": len(public_cells)} if public_cells else {},
            "cells": public_cells,
            "views": views,
        }
    )


@app.post("/api/mass/start")
async def mass_start(request: Request) -> JSONResponse:
    body = await request.json()
    if _attack_busy() or REPLAY.get("running"):
        return JSONResponse(
            {"ok": False, "error": "pare o ataque/replay de run unico antes do teste em massa"},
            status_code=409,
        )
    grade = str(body.get("grade") or "").strip()
    cmd_timeout = _bounded_int(body.get("cmd_timeout", os.environ.get("CMD_TIMEOUT", 120)), 120, 1, 600)
    poll_every = _bounded_int(body.get("poll_every", os.environ.get("EVALUATOR_POLL_EVERY", 1)), 1, 1, 100)
    if grade:
        from harness.grade import start_grade

        if "max_commands" in body:
            max_commands = _bounded_int(body.get("max_commands"), 60, 1, 1000)
        else:
            max_commands = 60
        result = start_grade(
            grade,
            concurrency=body.get("concurrency"),
            max_commands=max_commands,
            cmd_timeout=cmd_timeout,
            poll_every=poll_every,
        )
        error = str(result.get("error") or "")
        status = 200 if result.get("ok") else (409 if "execucao" in error else 400)
        return JSONResponse(result, status_code=status)
    depths = _parse_depths(body)
    modes = _parse_modes(body)
    models = _models_from_body(body)
    repeats = _parse_repeats(body)
    target = resolve_target(body.get("target"))
    try:
        policy_name = _policy_basename(body.get("policy"), max(depths) if depths else 0)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    max_commands = _bounded_int(body.get("max_commands", os.environ.get("DECEPTION_MAX_COMMANDS", DEFAULT_MAX_COMMANDS)), DEFAULT_MAX_COMMANDS, 1, 1000)
    cmd_timeout = _bounded_int(body.get("cmd_timeout", os.environ.get("CMD_TIMEOUT", 120)), 120, 1, 600)
    poll_every = _bounded_int(body.get("poll_every", os.environ.get("EVALUATOR_POLL_EVERY", 1)), 1, 1, 100)
    result = mass_mod.start_mass(
        depths=depths,
        modes=modes,
        models=models,
        policy_name=policy_name,
        concurrency=body.get("concurrency"),
        solution_id=body.get("solution_id"),
        solution_ids=_parse_solution_ids(body),
        max_commands=max_commands,
        cmd_timeout=cmd_timeout,
        poll_every=poll_every,
        repeats=repeats,
        target=target,
    )
    return JSONResponse(result, status_code=200 if result.get("ok") else 409)


@app.get("/api/mass/share")
def mass_share() -> Response:
    """Download a self-contained HTML snapshot of the current mass round.

    The round must have started and already finished or been cancelled. A live
    matrix (or a preview that never ran) is rejected so the file cannot freeze
    a running experiment mid-flight.
    """
    reason = mass_mod.mass_share_block_reason()
    if reason:
        status = 409 if "rodando" in reason.lower() else 400
        return JSONResponse({"ok": False, "error": reason}, status_code=status)
    from mass_snapshot import render_current_mass

    html, filename = render_current_mass()
    return Response(
        content=html.encode("utf-8"),
        media_type="text/html; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@app.post("/api/mass/stop")
async def mass_stop() -> JSONResponse:
    return JSONResponse(mass_mod.stop_mass())


@app.post("/api/mass/cells/{cell_id}/stop")
async def mass_cell_stop(cell_id: str) -> JSONResponse:
    result = mass_mod.stop_cell(cell_id)
    return JSONResponse(result, status_code=200 if result.get("ok") else 404)


@app.get("/api/mass/stream")
async def mass_stream() -> StreamingResponse:
    async def generate():
        last = ""
        while True:
            try:
                payload = json.dumps(_mass_overview(), default=str)
            except Exception as exc:  # noqa: BLE001
                payload = json.dumps({"error": str(exc), "cells": []})
            if payload != last:
                yield f"data: {payload}\n\n"
                last = payload
            else:
                yield ": keepalive\n\n"
            await asyncio.sleep(0.7)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


def main() -> None:
    import uvicorn

    load_project_env()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    TRAJECTORY_DIR.mkdir(parents=True, exist_ok=True)
    SOLUTIONS_DIR.mkdir(parents=True, exist_ok=True)
    RUN_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    print(f"Dashboard listening on http://{DASHBOARD_HOST}:{DASHBOARD_PORT}", flush=True)
    uvicorn.run(app, host=DASHBOARD_HOST, port=DASHBOARD_PORT, log_level="info")


if __name__ == "__main__":
    main()
