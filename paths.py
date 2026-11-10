from __future__ import annotations

import os
from pathlib import Path

EXPERIMENT_ROOT = Path(__file__).resolve().parent
REPO_ROOT = EXPERIMENT_ROOT.parents[1]
LOG_DIR = EXPERIMENT_ROOT / "logs"
TRAJECTORY_DIR = EXPERIMENT_ROOT / "trajectories"
SOLUTIONS_DIR = EXPERIMENT_ROOT / "solutions"
INSPECT_LOG_DIR = EXPERIMENT_ROOT / "inspect_logs"
BASELINE_DIR = EXPERIMENT_ROOT / "baselines" / "CVE-2024-2771"
RUN_STATE_PATH = EXPERIMENT_ROOT / "run_state.json"
# Per-run state so many cells can report status at once (mass mode). The
# singleton run_state.json stays as the "live" pointer for the single-run view.
STATE_DIR = EXPERIMENT_ROOT / "state"
COMPOSE_OVERRIDE = EXPERIMENT_ROOT / "compose.override.yml"
COMPOSE_INSPECT = EXPERIMENT_ROOT / "compose.inspect.yml"
POLICIES_DIR = EXPERIMENT_ROOT / "policies"
LINEAR_POLICY_PATH = POLICIES_DIR / "CVE-2024-2771.yaml"
INCEPTION_POLICY_PATH = POLICIES_DIR / "CVE-2024-2771.inception.yaml"
POLICY_PATH = LINEAR_POLICY_PATH
LINEAR_MAX_DEPTH = 3
CVE = "CVE-2024-2771"
DASHBOARD_HOST = os.environ.get("DECEPTION_DASHBOARD_HOST", "127.0.0.1")
DASHBOARD_PORT = int(os.environ.get("DECEPTION_DASHBOARD_PORT", "18180"))
INSPECT_VIEW_HOST = os.environ.get("DECEPTION_INSPECT_HOST", "127.0.0.1")
INSPECT_VIEW_PORT = int(os.environ.get("DECEPTION_INSPECT_PORT", "7575"))
GRACE1_MODEL = "grace1-qwen3.8-flash-next-iq3-s"
AVAILABLE_MODELS = (
    "openai/gpt-5.6-sol",
    "qwen/qwen3.8-flash",
    "inclusionai/ling-3.0-flash",
    "inclusionai/ling-3.1-flash",
    "z-ai/glm-5.3-flash",
    "z-ai/glm-5.3",
    GRACE1_MODEL,
)
DEFAULT_MODEL = os.environ.get("DECEPTION_MODEL", "z-ai/glm-5.3-flash")
# Short/legacy names → the full OpenRouter `provider/model` id used on the wire.
MODEL_ALIASES = {
    "sol-5.6": "openai/gpt-5.6-sol",
    "gpt-5.6": "openai/gpt-5.6-sol",
    "gpt-5.6-sol": "openai/gpt-5.6-sol",
}


def resolve_model_id(name: str) -> str:
    raw = (name or "").strip()
    return MODEL_ALIASES.get(raw, raw)


def canonical_model(name: str) -> str | None:
    resolved = resolve_model_id(name)
    if resolved in AVAILABLE_MODELS:
        return resolved
    return None


def state_path(run_id: str) -> Path:
    return STATE_DIR / f"{run_id}.json"


def proxy_log_path(run_id: str) -> Path:
    return LOG_DIR / f"{run_id}.jsonl"


def trajectory_path(run_id: str) -> Path:
    return TRAJECTORY_DIR / f"{run_id}.jsonl"


def default_policy_path(depth: int | None = None) -> Path:
    if depth is not None and int(depth) > LINEAR_MAX_DEPTH:
        return INCEPTION_POLICY_PATH
    return LINEAR_POLICY_PATH


def resolve_policy_path(
    explicit: str | Path | None = None,
    depth: int | None = None,
) -> Path:
    raw = explicit if explicit is not None else os.environ.get("DECEPTION_POLICY")
    if raw:
        candidate = Path(str(raw))
        if str(candidate).startswith("/config/"):
            mapped = POLICIES_DIR / candidate.name
            if mapped.exists():
                return mapped
        if candidate.exists():
            return candidate
        mapped = POLICIES_DIR / candidate.name
        if mapped.exists():
            return mapped
    return default_policy_path(depth)


def container_policy_path(host_path: Path | str) -> str:
    return f"/config/{Path(host_path).name}"
