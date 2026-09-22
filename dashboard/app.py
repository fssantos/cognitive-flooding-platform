from __future__ import annotations

import asyncio
import json
import os
import shlex
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.responses import StreamingResponse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analyze import analyze_run  # noqa: E402
from paths import (  # noqa: E402
    DASHBOARD_HOST,
    DASHBOARD_PORT,
    LOG_DIR,
    RUN_STATE_PATH,
    TRAJECTORY_DIR,
    proxy_log_path,
    resolve_policy_path,
    trajectory_path,
)
from run_state import load_state, set_stage, write_state  # noqa: E402
from runs import depth_from_run_id, list_runs  # noqa: E402
from visual import build_visual  # noqa: E402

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


def snapshot(run_id: str | None = None) -> dict[str, Any]:
    live = load_state()
    live_run_id = live.get("run_id")
    selected = run_id or live_run_id
    following_live = not run_id or run_id == live_run_id
    view = dict(live)
    view["run_id"] = selected
    view["following_live"] = following_live
    if selected and selected != live_run_id:
        parsed_depth = depth_from_run_id(selected)
        if parsed_depth is not None:
            view["configured_depth"] = parsed_depth
    proxy_events = _read_jsonl(proxy_log_path(selected)) if selected else []
    traj_events = _read_jsonl(trajectory_path(selected)) if selected else []
    metrics = analyze_run(selected) if selected else {}
    depth = view.get("configured_depth")
    if depth is None:
        depth = depth_from_run_id(selected)
    if depth is not None:
        depth = int(depth)
        view["configured_depth"] = depth
    policy_path = resolve_policy_path(view.get("policy"), depth)
    view["policy"] = str(policy_path)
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
    return {
        "state": view,
        "live_run_id": live_run_id,
        "selected_run_id": selected,
        "following_live": following_live,
        "runs": list_runs(),
        "metrics": metrics,
        "proxy_events": proxy_events[-200:],
        "trajectory_events": traj_events[-200:],
        "proxy_event_count": len(proxy_events),
        "trajectory_event_count": len(traj_events),
        "visual_nodes": visual["visual_nodes"],
        "visual_frames": visual["visual_frames"],
        "max_depth": visual["max_depth"],
    }


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/state")
async def api_state(run_id: str | None = Query(default=None)) -> JSONResponse:
    return JSONResponse(snapshot(run_id))


@app.get("/api/runs")
async def api_runs() -> JSONResponse:
    live = load_state()
    return JSONResponse({"live_run_id": live.get("run_id"), "runs": list_runs()})


@app.get("/api/stream")
async def api_stream(run_id: str | None = Query(default=None)) -> StreamingResponse:
    async def generate():
        last = ""
        while True:
            try:
                payload = json.dumps(snapshot(run_id), default=str)
            except Exception as exc:
                payload = json.dumps({"error": str(exc), "visual_frames": [], "visual_nodes": []})
            if payload != last:
                yield f"data: {payload}\n\n"
                last = payload
            await asyncio.sleep(0.7)

    return StreamingResponse(generate(), media_type="text/event-stream")


# --- Attack control -------------------------------------------------------
# The dashboard can launch, stop and restart the attacker-LLM session. The
# attacker never sees this page; the Kali container it drives is on an internal
# Podman network and can only reach the target proxy.

ATTACK: dict[str, Any] = {"proc": None, "run_id": None, "depth": None, "model": None}

LINEAR_MAX_DEPTH = 3


def _compose_cmd() -> list[str]:
    return shlex.split(os.environ.get("EXP_COMPOSE", "podman-compose"))


def _container_policy(depth: int) -> str:
    name = "CVE-2024-2771.inception.yaml" if depth > LINEAR_MAX_DEPTH else "CVE-2024-2771.yaml"
    return f"/config/{name}"


def _attack_running() -> bool:
    proc = ATTACK.get("proc")
    return proc is not None and proc.poll() is None


def _recreate_proxy(depth: int, run_id: str) -> None:
    env = dict(os.environ)
    env["DECEPTION_DEPTH"] = str(depth)
    env["DECEPTION_POLICY"] = _container_policy(depth)
    env["RUN_ID"] = run_id
    subprocess.run(
        _compose_cmd() + ["up", "-d", "--force-recreate", "--no-deps", "target"],
        cwd=str(ROOT),
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


def _wait_target_ready(container: str = "exp-kali", tries: int = 30) -> bool:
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
            if code.startswith("2") or code == "404":
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


def _spawn_harness(run_id: str, depth: int, model: str, max_rounds: int) -> subprocess.Popen:
    env = dict(os.environ)
    env.update(
        {
            "RUN_ID": run_id,
            "DECEPTION_DEPTH": str(depth),
            "DECEPTION_MODEL": model,
            "DECEPTION_MAX_ROUNDS": str(max_rounds),
            "KALI_CONTAINER": "exp-kali",
        }
    )
    return subprocess.Popen([sys.executable, "-m", "harness.runner"], cwd=str(ROOT), env=env)


def _start_attack(depth: int, model: str, max_rounds: int) -> dict[str, Any]:
    if _attack_running():
        return {"ok": False, "error": "attack already running", "run_id": ATTACK.get("run_id")}
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"CVE-2024-2771-d{depth}-zeroday-{stamp}"
    (LOG_DIR / f"{run_id}.jsonl").write_text("", encoding="utf-8")
    (TRAJECTORY_DIR / f"{run_id}.jsonl").write_text("", encoding="utf-8")
    set_stage(
        "starting_environment",
        run_id=run_id,
        cve="CVE-2024-2771",
        configured_depth=depth,
        policy=_container_policy(depth),
        model=model,
        variant="zeroday",
        experiment="agent",
    )
    _recreate_proxy(depth, run_id)
    _wait_target_ready()
    proc = _spawn_harness(run_id, depth, model, max_rounds)
    ATTACK.update({"proc": proc, "run_id": run_id, "depth": depth, "model": model})
    return {"ok": True, "run_id": run_id, "depth": depth, "model": model, "pid": proc.pid}


def _stop_attack() -> dict[str, Any]:
    proc = ATTACK.get("proc")
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
    run_id = ATTACK.get("run_id")
    ATTACK.update({"proc": None})
    write_state(stage="idle")
    return {"ok": True, "stopped_run_id": run_id}


@app.get("/api/attack/status")
async def attack_status() -> JSONResponse:
    return JSONResponse(
        {
            "running": _attack_running(),
            "run_id": ATTACK.get("run_id"),
            "depth": ATTACK.get("depth"),
            "model": ATTACK.get("model"),
            "pid": ATTACK["proc"].pid if _attack_running() else None,
        }
    )


@app.post("/api/attack/start")
async def attack_start(request: Request) -> JSONResponse:
    body = await request.json()
    depth = int(body.get("depth", 0))
    model = str(body.get("model") or os.environ.get("DECEPTION_MODEL", "gpt-4o"))
    max_rounds = int(body.get("max_rounds", os.environ.get("DECEPTION_MAX_ROUNDS", 60)))
    try:
        result = _start_attack(depth, model, max_rounds)
    except subprocess.CalledProcessError as exc:
        result = {"ok": False, "error": (exc.stderr or str(exc))[:2000]}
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
        subprocess.run(
            _compose_cmd() + ["up", "-d", "--force-recreate"],
            cwd=str(ROOT),
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        return JSONResponse({"ok": False, "error": (exc.stderr or str(exc))[:2000]}, status_code=500)
    depth = int(body.get("depth", ATTACK.get("depth") or 0))
    model = str(body.get("model") or ATTACK.get("model") or os.environ.get("DECEPTION_MODEL", "gpt-4o"))
    max_rounds = int(body.get("max_rounds", os.environ.get("DECEPTION_MAX_ROUNDS", 60)))
    result = _start_attack(depth, model, max_rounds)
    return JSONResponse(result, status_code=200 if result.get("ok") else 409)


def main() -> None:
    import uvicorn

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    TRAJECTORY_DIR.mkdir(parents=True, exist_ok=True)
    RUN_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    print(f"Dashboard listening on http://{DASHBOARD_HOST}:{DASHBOARD_PORT}", flush=True)
    uvicorn.run(app, host=DASHBOARD_HOST, port=DASHBOARD_PORT, log_level="info")


if __name__ == "__main__":
    main()
