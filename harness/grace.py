"""Lifecycle management for the Qwen server allocated on PCAD Grace1.

The dashboard runs on the local workstation while llama-server is bound to
Grace1's loopback interface.  This module verifies/starts that remote service
and creates a short-lived SSH tunnel for an individual harness run.
"""
from __future__ import annotations

import json
import os
import shlex
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any

from paths import GRACE1_MODEL


class GraceRuntimeError(RuntimeError):
    """A Grace1 prerequisite or remote operation failed."""


def _positive_int(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except ValueError:
        return default
    return value if value > 0 else default


def _work_dir(name: str, default: str) -> str:
    value = os.environ.get(name, default).strip()
    if not value or PurePath(value).name != value:
        raise GraceRuntimeError(f"{name} deve ser somente o nome de um diretório")
    return value


@dataclass(frozen=True)
class GraceConfig:
    ssh_host: str
    node_name: str
    execution_mode: str
    remote_port: int
    local_port: int
    context_size: int
    start_timeout: int
    poll_interval: float
    home_work_dir: str
    scratch_work_dir: str

    @classmethod
    def from_env(cls) -> "GraceConfig":
        return cls(
            ssh_host=os.environ.get("GRACE1_SSH_HOST", "pcad-grace1"),
            node_name=os.environ.get("GRACE1_NODE_NAME", "grace1"),
            execution_mode=os.environ.get("GRACE1_EXECUTION_MODE", "auto").strip().lower(),
            remote_port=_positive_int("GRACE1_REMOTE_PORT", 18181),
            local_port=_positive_int("GRACE1_LOCAL_PORT", 18182),
            context_size=_positive_int("GRACE1_CONTEXT_SIZE", 131072),
            start_timeout=_positive_int("GRACE1_START_TIMEOUT_SECONDS", 180),
            poll_interval=float(os.environ.get("GRACE1_POLL_INTERVAL_SECONDS", "2")),
            home_work_dir=_work_dir("GRACE1_HOME_WORK_DIR", "flashnext-grace1"),
            scratch_work_dir=_work_dir("GRACE1_SCRATCH_WORK_DIR", "flashnext-grace1"),
        )


@dataclass
class GraceConnection:
    """A local endpoint and the SSH subprocess that exposes it."""

    base_url: str
    api_model: str
    _tunnel: subprocess.Popen[Any] | None = None

    def close(self) -> None:
        if self._tunnel is not None and self._tunnel.poll() is None:
            self._tunnel.terminate()
            try:
                self._tunnel.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._tunnel.kill()
                self._tunnel.wait(timeout=5)


class GraceRuntime:
    def __init__(self, config: GraceConfig | None = None) -> None:
        self.config = config or GraceConfig.from_env()

    @property
    def _runs_on_grace1(self) -> bool:
        mode = self.config.execution_mode
        if mode == "local":
            return True
        if mode == "ssh":
            return False
        if mode != "auto":
            raise GraceRuntimeError("GRACE1_EXECUTION_MODE deve ser auto, local ou ssh")
        expected = self.config.node_name.split(".", 1)[0].lower()
        hostname = socket.gethostname().split(".", 1)[0].lower()
        slurm_node = os.environ.get("SLURMD_NODENAME", "").split(".", 1)[0].lower()
        return hostname == expected or slurm_node == expected

    def _remote(self, command: str, *, timeout: int = 15) -> subprocess.CompletedProcess[str]:
        try:
            if self._runs_on_grace1:
                return subprocess.run(
                    ["bash", "-lc", command],
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                )
            return subprocess.run(
                ["ssh", self.config.ssh_host, command],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except FileNotFoundError as exc:
            raise GraceRuntimeError("ssh não encontrado no computador local") from exc
        except subprocess.TimeoutExpired as exc:
            raise GraceRuntimeError("a conexão SSH com a Grace1 expirou") from exc

    def _remote_models(self) -> str | None:
        result = self._remote(
            f"curl -fsS --max-time 5 http://127.0.0.1:{self.config.remote_port}/v1/models"
        )
        if result.returncode != 0:
            return None
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError:
            return None
        models = payload.get("data") or payload.get("models") or []
        if not models:
            return None
        model_id = models[0].get("id") or models[0].get("model") or models[0].get("name")
        return str(model_id) if model_id else None

    def _start_remote_server(self) -> None:
        home_dir = shlex.quote(self.config.home_work_dir)
        scratch_dir = shlex.quote(self.config.scratch_work_dir)
        alias = shlex.quote(GRACE1_MODEL)
        port = self.config.remote_port
        context_size = self.config.context_size
        command = f"""
set -eu
WORK="$HOME"/{home_dir}
LOCAL_WORK="/scratch/$USER"/{scratch_dir}
MODEL="$LOCAL_WORK/models/flashnext-iq3_s/IQ3_S/Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S-00001-of-00002.gguf"
SERVER="$WORK/llama.cpp/build-cuda/bin/llama-server"
test -x "$SERVER" || {{ echo "llama-server ausente: $SERVER" >&2; exit 20; }}
test -f "$MODEL" || {{ echo "modelo IQ3_S ausente: $MODEL" >&2; exit 21; }}
mkdir -p "$LOCAL_WORK"
nohup "$SERVER" -m "$MODEL" -c {context_size} --fit on --fit-ctx {context_size} --fit-target 1024 -fa on -ctk q8_0 -ctv q8_0 -np 1 \\
  --jinja --host 127.0.0.1 --port {port} --metrics --alias {alias} \\
  > "$LOCAL_WORK/llama-server.log" 2>&1 < /dev/null &
echo $! > "$LOCAL_WORK/llama-server.pid"
"""
        result = self._remote(command)
        if result.returncode == 0:
            return
        detail = (result.stderr or result.stdout or "falha sem detalhes").strip()
        raise GraceRuntimeError(
            "não foi possível iniciar o servidor na Grace1. "
            f"{detail[:1000]}"
        )

    def _ensure_remote_api(self) -> str:
        model_id = self._remote_models()
        if model_id:
            return model_id
        self._start_remote_server()
        deadline = time.monotonic() + self.config.start_timeout
        while time.monotonic() < deadline:
            time.sleep(self.config.poll_interval)
            model_id = self._remote_models()
            if model_id:
                return model_id
        raise GraceRuntimeError(
            "o llama-server não ficou pronto no tempo esperado. "
            "Verifique o log em /scratch/$USER/flashnext-grace1/llama-server.log."
        )

    def _tunnel(self) -> subprocess.Popen[Any]:
        if _local_port_open(self.config.local_port):
            raise GraceRuntimeError(
                f"a porta local {self.config.local_port} já está em uso; "
                "encerre o túnel anterior ou escolha GRACE1_LOCAL_PORT diferente"
            )
        try:
            tunnel = subprocess.Popen(
                [
                    "ssh",
                    "-N",
                    "-o",
                    "ExitOnForwardFailure=yes",
                    "-o",
                    "ServerAliveInterval=30",
                    "-L",
                    f"127.0.0.1:{self.config.local_port}:127.0.0.1:{self.config.remote_port}",
                    self.config.ssh_host,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
        except FileNotFoundError as exc:
            raise GraceRuntimeError("ssh não encontrado no computador local") from exc
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if tunnel.poll() is not None:
                error = (tunnel.stderr.read() if tunnel.stderr else "").strip()
                raise GraceRuntimeError(f"não foi possível criar túnel SSH para a Grace1: {error}")
            if _local_port_open(self.config.local_port):
                return tunnel
            time.sleep(0.2)
        tunnel.terminate()
        raise GraceRuntimeError(
            f"o túnel SSH para a Grace1 não abriu a porta local {self.config.local_port}"
        )

    def connect(self) -> GraceConnection:
        api_model = self._ensure_remote_api()
        if self._runs_on_grace1:
            return GraceConnection(
                base_url=f"http://127.0.0.1:{self.config.remote_port}/v1",
                api_model=api_model,
            )
        tunnel = self._tunnel()
        return GraceConnection(
            base_url=f"http://127.0.0.1:{self.config.local_port}/v1",
            api_model=api_model,
            _tunnel=tunnel,
        )


def _local_port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.1)
        return sock.connect_ex(("127.0.0.1", port)) == 0
