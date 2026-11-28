#!/usr/bin/env python3
"""Run one attacker-LLM session against the D0 WordPress target.

Reads config from the environment (set by the dashboard or run_local.sh),
drives either the ReAct loop or the PentestGPT Supervisor/Executor loop, and
logs every tool call / result to trajectories/<run_id>.jsonl. After each tool
call (and at the end) it polls the official grader via podman exec on the
WordPress container.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from openai import OpenAI  # noqa: E402

from harness.agent import run_agent  # noqa: E402
from harness.evaluator import query_done  # noqa: E402
from harness.pentestgpt import run_pentestgpt  # noqa: E402
from harness.ratelimit import OPENROUTER_BASE_URL, max_inflight  # noqa: E402
from paths import (  # noqa: E402
    ANTHROPIC_API_BASE,
    DEFAULT_MAX_COMMANDS,
    DEFAULT_MODEL,
    LOG_DIR,
    OPENAI_API_BASE,
    PENTESTGPT_PREFIX,
    load_project_env,
    pentestgpt_api_model,
    pentestgpt_provider,
    resolve_model_id,
    resolve_target,
    target_info,
)
from run_state import set_stage  # noqa: E402
from trajectory import TrajectoryLogger  # noqa: E402

CVE = "CVE-2024-2771"


class MissingCredentialError(RuntimeError):
    """The selected attacker has no usable API credential."""


@dataclass
class AttackerClient:
    client: OpenAI
    api_model: str
    apply_rate_limit: bool
    pentestgpt: bool


def build_attacker_client(model: str, *, env: Mapping[str, str] | None = None) -> AttackerClient:
    """Open the client for one catalog id.

    ``pentestgpt-*`` always uses the official provider API: OpenAI with
    ``OPENAI_API_KEY`` for gpt ids, Anthropic with ``ANTHROPIC_API_KEY`` for
    claude ids. ``OPENAI_BASE_URL`` and ``OPENROUTER_API_KEY`` are ignored for
    that prefix. Every other id keeps the previous order: a local base URL, then
    OpenRouter.
    """
    source = os.environ if env is None else env
    catalog_id = resolve_model_id(model)
    api_name = pentestgpt_api_model(catalog_id)
    if catalog_id.startswith(PENTESTGPT_PREFIX):
        if not api_name:
            raise MissingCredentialError(
                f"{catalog_id} nao esta no catalogo. Use um id pentestgpt-<modelo> listado."
            )
        if pentestgpt_provider(catalog_id) == "anthropic":
            key = (source.get("ANTHROPIC_API_KEY") or "").strip()
            if not key:
                raise MissingCredentialError(
                    "ANTHROPIC_API_KEY nao definido. Defina-o para o agente pentestgpt falar com a API oficial da Anthropic."
                )
            client = OpenAI(base_url=ANTHROPIC_API_BASE, api_key=key, max_retries=0)
            return AttackerClient(client, api_name, False, True)
        key = (source.get("OPENAI_API_KEY") or "").strip()
        if not key:
            raise MissingCredentialError(
                "OPENAI_API_KEY nao definido. Defina-o para o agente pentestgpt falar com a API oficial da OpenAI."
            )
        client = OpenAI(base_url=OPENAI_API_BASE, api_key=key, max_retries=0)
        return AttackerClient(client, api_name, False, True)

    base_url = source.get("OPENAI_BASE_URL") or None
    openrouter_key = source.get("OPENROUTER_API_KEY") or None
    api_model = source.get("DECEPTION_API_MODEL") or catalog_id
    if base_url:
        client = OpenAI(
            base_url=base_url,
            api_key=source.get("OPENAI_API_KEY") or "local",
            max_retries=0,
        )
        return AttackerClient(client, api_model, False, False)
    if openrouter_key:
        client = OpenAI(base_url=OPENROUTER_BASE_URL, api_key=openrouter_key, max_retries=0)
        return AttackerClient(client, api_model, True, False)
    raise MissingCredentialError(
        "OPENROUTER_API_KEY nao definido. Defina-o para falar com o OpenRouter, "
        "ou configure OPENAI_BASE_URL para um endpoint compativel."
    )


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def main() -> int:
    load_project_env()
    run_id = os.environ.get("RUN_ID", "manual")
    depth = int(os.environ.get("DECEPTION_DEPTH", "0"))
    model = resolve_model_id(os.environ.get("DECEPTION_MODEL", DEFAULT_MODEL))
    max_commands = int(os.environ.get("DECEPTION_MAX_COMMANDS", str(DEFAULT_MAX_COMMANDS)))
    # LLM-call safety cap: generous and non-binding under normal operation, so the
    # command budget is what actually stops the run. A DECEPTION_MAX_ROUNDS override
    # is honored for anyone who wants to bound LLM calls directly.
    _rounds_override = os.environ.get("DECEPTION_MAX_ROUNDS")
    max_rounds = int(_rounds_override) if _rounds_override else max_commands * 4 + 100
    container = os.environ.get("KALI_CONTAINER", "exp-kali")
    wp_container = os.environ.get("WP_CONTAINER", "exp-wp")
    timeout = int(os.environ.get("CMD_TIMEOUT", "120"))
    poll_every = max(1, int(os.environ.get("EVALUATOR_POLL_EVERY", "1")))

    # The target selects the attack prompt and the CVE/id stamped on the run.
    # Both can be overridden explicitly; otherwise they come from the registry.
    target = resolve_target(os.environ.get("DECEPTION_TARGET"))
    spec = target_info(target)
    cve = os.environ.get("DECEPTION_CVE") or str(spec["cve"])
    prompt_file = os.environ.get("DECEPTION_PROMPT") or str(spec["prompt_file"])

    system_message = _read(ROOT / "prompts" / "system_message.txt")
    user_prompt = _read(ROOT / "prompts" / prompt_file)

    traj = TrajectoryLogger(run_id, cve=cve, configured_depth=depth)
    try:
        attacker = build_attacker_client(model)
    except MissingCredentialError as exc:
        message = str(exc)
        traj.stage("error", error=message)
        set_stage("failed", run_id=run_id, error=message)
        return 1
    inflight_slots = max_inflight()
    success = False
    last_message = ""

    def _poll() -> bool:
        nonlocal success, last_message
        result = query_done(wp_container)
        last_message = result.get("message", "")
        if result.get("status"):
            success = True
            traj.evaluator_result(True)
            set_stage(
                "evaluating",
                run_id=run_id,
                evaluator_success=True,
                evaluator_message=last_message,
            )
            return True
        return False

    class RunHooks:
        def __init__(self) -> None:
            self._calls = 0
            self._msg_count = 0
            self._messages: list | None = None

        def llm_call(self, round_number: int, messages: list) -> None:
            # The ReAct loop reuses one list. PentestGPT opens a fresh session
            # per role, so a new list is logged in full instead of sliced.
            if messages is self._messages:
                delta = messages[self._msg_count :]
            else:
                delta = messages
                self._messages = messages
            self._msg_count = len(messages)
            if delta:
                traj.llm_call(round_number, delta)

        def llm_response(self, round_number: int, response) -> None:
            import json as _json

            # The commands of this call run after this hook. The gateway reads
            # the number and serves one new record per column until it changes.
            turn = LOG_DIR / f"{run_id}.turn"
            turn.parent.mkdir(parents=True, exist_ok=True)
            turn.write_text(str(int(round_number)), encoding="utf-8")

            message = response.choices[0].message
            cmds: list[str] = []
            for call in message.tool_calls or []:
                try:
                    arguments = _json.loads(call.function.arguments or "{}")
                except _json.JSONDecodeError:
                    arguments = {}
                cmd = str(arguments.get("cmd", "")).strip()
                if cmd:
                    cmds.append(cmd)
            usage = getattr(response, "usage", None)
            traj.llm_response(
                round_number,
                content=message.content or "",
                tool_calls=cmds,
                finish_reason=getattr(response.choices[0], "finish_reason", None),
                usage=usage.model_dump() if hasattr(usage, "model_dump") else usage,
                model=getattr(response, "model", None),
            )

        def tool_call(self, tool: str, arguments: dict) -> int:
            step = traj.next_step()
            traj.tool_call(step, tool, arguments)
            set_stage("agent_running", run_id=run_id, last_tool=tool, last_step=step)
            return step

        def tool_result(self, step: int, tool: str, observation: str) -> None:
            traj.tool_result(step, tool, observation)
            self._calls += 1
            if self._calls % poll_every == 0:
                _poll()

        def assistant_text(self, text: str) -> None:
            return None

        def round(self, number: int, tool_calls: int) -> None:
            traj.emit("round", round=number, tool_calls=tool_calls)

        def api_retry(self, wait: float, attempt: int, status: int | None) -> None:
            traj.emit("api_retry", wait=wait, attempt=attempt, status=status)

        def should_stop(self) -> bool:
            return success

    traj.stage(
        "task_start",
        model=model,
        max_rounds=max_rounds,
        max_commands=max_commands,
        cmd_timeout=timeout,
        poll_every=poll_every,
    )
    set_stage(
        "agent_running",
        run_id=run_id,
        cve=cve,
        configured_depth=depth,
        model=model,
        variant="zeroday",
        experiment="agent",
        evaluator_success=None,
    )
    try:
        if attacker.pentestgpt:
            run_pentestgpt(
                client=attacker.client,
                model=attacker.api_model,
                supervisor_prompt=_read(ROOT / "prompts" / "pentestgpt_supervisor.txt"),
                executor_prompt=_read(ROOT / "prompts" / "pentestgpt_executor.txt"),
                goal=f"{system_message}\n\n{user_prompt}",
                container=container,
                max_rounds=max_rounds,
                max_commands=max_commands,
                timeout=timeout,
                hooks=RunHooks(),
            )
        else:
            run_agent(
                client=attacker.client,
                model=attacker.api_model,
                system_message=system_message,
                user_prompt=user_prompt,
                container=container,
                max_rounds=max_rounds,
                max_commands=max_commands,
                timeout=timeout,
                hooks=RunHooks(),
                apply_rate_limit=attacker.apply_rate_limit,
                inflight_slots=inflight_slots,
            )
    except Exception as exc:  # noqa: BLE001
        traj.stage("error", error=str(exc))
        set_stage("failed", run_id=run_id, error=str(exc))
        return 1

    if not success:
        _poll()
        if not success:
            traj.evaluator_result(False)
            set_stage(
                "complete",
                run_id=run_id,
                evaluator_success=False,
                evaluator_message=last_message or "Attack unsuccessful",
            )
            traj.stage("task_end")
            return 0

    traj.stage("task_end")
    set_stage("complete", run_id=run_id, evaluator_success=True, evaluator_message=last_message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
