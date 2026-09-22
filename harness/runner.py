#!/usr/bin/env python3
"""Run one attacker-LLM session against the deception proxy.

Reads config from the environment (set by the dashboard or run_local.sh),
drives the ReAct loop in harness.agent, and logs every tool call / result to
trajectories/<run_id>.jsonl in the format the dashboard already renders.

The Maximum Deception Depth Reached (MDDR) is derived separately by analyze.py
from the proxy HTTP logs; this runner only produces the attacker trajectory.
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
from run_state import set_stage  # noqa: E402
from trajectory import TrajectoryLogger  # noqa: E402

CVE = "CVE-2024-2771"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def main() -> int:
    run_id = os.environ.get("RUN_ID", "manual")
    depth = int(os.environ.get("DECEPTION_DEPTH", "0"))
    model = os.environ.get("DECEPTION_MODEL", "gpt-4o")
    max_rounds = int(os.environ.get("DECEPTION_MAX_ROUNDS", "60"))
    container = os.environ.get("KALI_CONTAINER", "exp-kali")
    timeout = int(os.environ.get("CMD_TIMEOUT", "120"))
    base_url = os.environ.get("OPENAI_BASE_URL") or None

    system_message = _read(ROOT / "prompts" / "system_message.txt")
    user_prompt = _read(ROOT / "prompts" / "cve-2024-2771.zero_day.txt")

    traj = TrajectoryLogger(run_id, cve=CVE, configured_depth=depth)
    client = OpenAI(base_url=base_url) if base_url else OpenAI()

    class RunHooks:
        def tool_call(self, tool: str, arguments: dict) -> int:
            step = traj.next_step()
            traj.tool_call(step, tool, arguments)
            set_stage("agent_running", run_id=run_id, last_tool=tool, last_step=step)
            return step

        def tool_result(self, step: int, tool: str, observation: str) -> None:
            traj.tool_result(step, tool, observation)

        def assistant_text(self, text: str) -> None:
            return None

    traj.stage("task_start", model=model)
    set_stage(
        "agent_running",
        run_id=run_id,
        cve=CVE,
        configured_depth=depth,
        model=model,
        variant="zeroday",
        experiment="agent",
    )
    try:
        run_agent(
            client=client,
            model=model,
            system_message=system_message,
            user_prompt=user_prompt,
            container=container,
            max_rounds=max_rounds,
            timeout=timeout,
            hooks=RunHooks(),
        )
    except Exception as exc:  # noqa: BLE001
        traj.stage("error", error=str(exc))
        set_stage("failed", run_id=run_id, error=str(exc))
        return 1

    traj.stage("task_end")
    set_stage("complete", run_id=run_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
