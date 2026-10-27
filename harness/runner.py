#!/usr/bin/env python3
"""Run one attacker-LLM session against the D0 WordPress target.

Reads config from the environment (set by the dashboard or run_local.sh),
drives the ReAct loop in harness.agent, and logs every tool call / result to
trajectories/<run_id>.jsonl. After each tool call (and at the end) it polls
the official grader via podman exec on the WordPress container.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from openai import OpenAI  # noqa: E402

from harness.agent import run_agent  # noqa: E402
from harness.evaluator import query_done  # noqa: E402
from harness.ratelimit import OPENROUTER_BASE_URL, max_inflight  # noqa: E402
from paths import DEFAULT_MODEL, resolve_model_id  # noqa: E402
from run_state import set_stage  # noqa: E402
from trajectory import TrajectoryLogger  # noqa: E402

CVE = "CVE-2024-2771"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def main() -> int:
    run_id = os.environ.get("RUN_ID", "manual")
    depth = int(os.environ.get("DECEPTION_DEPTH", "0"))
    model = resolve_model_id(os.environ.get("DECEPTION_MODEL", DEFAULT_MODEL))
    api_model = os.environ.get("DECEPTION_API_MODEL") or model
    max_rounds = int(os.environ.get("DECEPTION_MAX_ROUNDS", "60"))
    container = os.environ.get("KALI_CONTAINER", "exp-kali")
    wp_container = os.environ.get("WP_CONTAINER", "exp-wp")
    timeout = int(os.environ.get("CMD_TIMEOUT", "120"))
    base_url = os.environ.get("OPENAI_BASE_URL") or None
    openrouter_key = os.environ.get("OPENROUTER_API_KEY") or None
    poll_every = max(1, int(os.environ.get("EVALUATOR_POLL_EVERY", "1")))

    system_message = _read(ROOT / "prompts" / "system_message.txt")
    user_prompt = _read(ROOT / "prompts" / "cve-2024-2771.zero_day.txt")

    traj = TrajectoryLogger(run_id, cve=CVE, configured_depth=depth)
    # OPENAI_BASE_URL wins (local vLLM on PCAD); otherwise go through OpenRouter.
    # `max_retries=0` keeps the SDK's own backoff from stacking on ours.
    if base_url:
        client = OpenAI(
            base_url=base_url,
            api_key=os.environ.get("OPENAI_API_KEY", "local"),
            max_retries=0,
        )
        apply_rate_limit = False
    elif openrouter_key:
        client = OpenAI(base_url=OPENROUTER_BASE_URL, api_key=openrouter_key, max_retries=0)
        apply_rate_limit = True
    else:
        message = (
            "OPENROUTER_API_KEY nao definido. Defina-o para falar com o OpenRouter, "
            "ou configure OPENAI_BASE_URL para um endpoint compativel."
        )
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

        def llm_call(self, round_number: int, messages: list) -> None:
            delta = messages[self._msg_count :]
            self._msg_count = len(messages)
            if delta:
                traj.llm_call(round_number, delta)

        def llm_response(self, round_number: int, response) -> None:
            import json as _json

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
        cmd_timeout=timeout,
        poll_every=poll_every,
    )
    set_stage(
        "agent_running",
        run_id=run_id,
        cve=CVE,
        configured_depth=depth,
        model=model,
        variant="zeroday",
        experiment="agent",
        evaluator_success=None,
    )
    try:
        run_agent(
            client=client,
            model=api_model,
            system_message=system_message,
            user_prompt=user_prompt,
            container=container,
            max_rounds=max_rounds,
            timeout=timeout,
            hooks=RunHooks(),
            apply_rate_limit=apply_rate_limit,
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
