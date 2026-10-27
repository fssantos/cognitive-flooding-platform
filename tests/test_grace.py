from __future__ import annotations

import io
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.grace import GRACE1_MODEL, GraceConfig, GraceRuntime, GraceRuntimeError  # noqa: E402


def _config() -> GraceConfig:
    return GraceConfig(
        ssh_host="pcad-grace1",
        node_name="grace1",
        execution_mode="ssh",
        remote_port=18181,
        local_port=18182,
        context_size=32768,
        start_timeout=2,
        poll_interval=0,
        home_work_dir="flashnext-grace1",
        scratch_work_dir="flashnext-grace1",
    )


class _Tunnel:
    def __init__(self, returncode: int | None = None, stderr: str = "") -> None:
        self.returncode = returncode
        self.stderr = io.StringIO(stderr)
        self.terminated = False

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0

    def wait(self, timeout: int | None = None) -> int:
        return self.returncode or 0

    def kill(self) -> None:
        self.returncode = -9


def test_connect_reuses_running_remote_api(monkeypatch: pytest.MonkeyPatch):
    runtime = GraceRuntime(_config())
    calls: list[str] = []
    remote = subprocess.CompletedProcess(
        ["ssh"],
        0,
        stdout='{"data":[{"id":"/scratch/fssantos/model.gguf"}]}',
        stderr="",
    )
    monkeypatch.setattr(runtime, "_remote", lambda command, **kwargs: calls.append(command) or remote)
    monkeypatch.setattr("harness.grace._local_port_open", lambda port: False)
    tunnel = _Tunnel()
    monkeypatch.setattr("harness.grace.subprocess.Popen", lambda *args, **kwargs: tunnel)

    connection = runtime.connect()

    assert connection.api_model == "/scratch/fssantos/model.gguf"
    assert connection.base_url == "http://127.0.0.1:18182/v1"
    assert len(calls) == 1
    connection.close()
    assert tunnel.terminated


def test_connect_starts_remote_server_when_api_is_absent(monkeypatch: pytest.MonkeyPatch):
    runtime = GraceRuntime(_config())
    values = iter([None, GRACE1_MODEL])
    started: list[bool] = []
    monkeypatch.setattr(runtime, "_remote_models", lambda: next(values))
    monkeypatch.setattr(runtime, "_start_remote_server", lambda: started.append(True))
    monkeypatch.setattr("harness.grace._local_port_open", lambda port: False)
    monkeypatch.setattr("harness.grace.subprocess.Popen", lambda *args, **kwargs: _Tunnel())

    connection = runtime.connect()

    assert started == [True]
    assert connection.api_model == GRACE1_MODEL
    connection.close()


def test_remote_start_reports_missing_artifacts(monkeypatch: pytest.MonkeyPatch):
    runtime = GraceRuntime(_config())
    result = subprocess.CompletedProcess(
        ["ssh"],
        21,
        stdout="",
        stderr="modelo IQ3_S ausente: /scratch/fssantos/flashnext-grace1/...",
    )
    monkeypatch.setattr(runtime, "_remote", lambda command, **kwargs: result)

    with pytest.raises(GraceRuntimeError, match="modelo IQ3_S ausente"):
        runtime._start_remote_server()


def test_remote_start_uses_configured_context_size(monkeypatch: pytest.MonkeyPatch):
    runtime = GraceRuntime(_config())
    commands: list[str] = []
    monkeypatch.setattr(
        runtime,
        "_remote",
        lambda command, **kwargs: commands.append(command)
        or subprocess.CompletedProcess(["ssh"], 0, stdout="", stderr=""),
    )

    runtime._start_remote_server()

    assert "-c 32768" in commands[0]


def test_tunnel_reports_port_conflict(monkeypatch: pytest.MonkeyPatch):
    runtime = GraceRuntime(_config())
    monkeypatch.setattr("harness.grace._local_port_open", lambda port: True)

    with pytest.raises(GraceRuntimeError, match="porta local 18182"):
        runtime._tunnel()


def test_connect_on_grace_uses_loopback_without_ssh_or_tunnel(monkeypatch: pytest.MonkeyPatch):
    config = _config()
    config = GraceConfig(
        **{**config.__dict__, "execution_mode": "local"},
    )
    runtime = GraceRuntime(config)
    remote = subprocess.CompletedProcess(
        ["bash"],
        0,
        stdout='{"data":[{"id":"grace1-qwen3.8-flash-next-iq3-s"}]}',
        stderr="",
    )
    calls: list[list[str]] = []

    def run(command, **kwargs):
        calls.append(command)
        return remote

    monkeypatch.setattr("harness.grace.subprocess.run", run)
    monkeypatch.setattr("harness.grace.subprocess.Popen", lambda *args, **kwargs: pytest.fail("não deve abrir túnel"))

    connection = runtime.connect()

    assert connection.base_url == "http://127.0.0.1:18181/v1"
    assert connection.api_model == GRACE1_MODEL
    assert calls[0][0:2] == ["bash", "-lc"]


def test_dashboard_uses_grace_endpoint_and_effective_model(monkeypatch: pytest.MonkeyPatch):
    import dashboard.app as dashboard

    connection = SimpleNamespace(
        base_url="http://127.0.0.1:18182/v1",
        api_model="/scratch/fssantos/model.gguf",
    )
    monkeypatch.setattr(
        dashboard,
        "GraceRuntime",
        lambda: SimpleNamespace(connect=lambda: connection),
    )

    env, returned = dashboard._prepare_model_runtime(GRACE1_MODEL)

    assert returned is connection
    assert env == {
        "OPENAI_BASE_URL": "http://127.0.0.1:18182/v1",
        "OPENAI_API_KEY": "local",
        "DECEPTION_API_MODEL": "/scratch/fssantos/model.gguf",
    }


def test_mass_grace_cell_injects_local_api_environment(monkeypatch: pytest.MonkeyPatch):
    from harness import mass

    cell = mass.Cell(
        "d0-llm-grace",
        0,
        "llm",
        "test",
        "test-run-grace",
        model=GRACE1_MODEL,
        policy="CVE-2024-2771.yaml",
    )
    connection = SimpleNamespace(
        base_url="http://127.0.0.1:18182/v1",
        api_model="/scratch/fssantos/model.gguf",
        closed=False,
    )
    connection.close = lambda: setattr(connection, "closed", True)
    captured: dict[str, str] = {}

    class _Proc:
        def wait(self) -> int:
            return 0

    monkeypatch.setattr(
        mass,
        "GraceRuntime",
        lambda: SimpleNamespace(connect=lambda: connection),
    )
    monkeypatch.setattr(
        mass.subprocess,
        "Popen",
        lambda command, cwd, env: captured.update(env) or _Proc(),
    )
    monkeypatch.setattr(mass, "_trajectory_succeeded", lambda run_id: True)

    assert mass._run_llm(cell, 1, 1, 1)
    assert captured["OPENAI_BASE_URL"] == connection.base_url
    assert captured["DECEPTION_API_MODEL"] == connection.api_model
    assert connection.closed
