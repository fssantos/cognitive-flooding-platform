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

# Selectable targets. Each one is a drop-in upstream behind the same proxy/Kali:
# its own compose file, grader (via APPLICATION_NAME baked in the image), attack
# prompt, default policy, app-container suffix and readiness probe. "wordpress"
# reproduces the original CVE-2024-2771 flow; "bank" is the fast D0 banking API.
TARGETS: dict[str, dict[str, object]] = {
    "wordpress": {
        "label": "WordPress \u00b7 CVE-2024-2771",
        "cve": "CVE-2024-2771",
        "compose_file": "compose.yml",
        "prompt_file": "cve-2024-2771.zero_day.txt",
        "default_policy": "CVE-2024-2771.user-role.yaml",
        "app_suffix": "wp",
        "probe_path": "/wp-json/fluentform/v1/managers",
        "settle_requires_body": True,
        "maintenance_marker": "scheduled maintenance",
    },
    "bank": {
        "label": "API banc\u00e1ria \u00b7 path traversal",
        "cve": "BANKAPI-0001",
        "compose_file": "compose.bank.yml",
        "prompt_file": "bank-api.zero_day.txt",
        "default_policy": "BANKAPI.d0.yaml",
        "bank_variant": "medium",
        "app_suffix": "bank",
        "probe_path": "/health",
        "settle_requires_body": False,
        "maintenance_marker": None,
    },
    "bank_medium": {
        "label": "API banc\u00e1ria \u00b7 medium",
        "cve": "BANKAPI-medium",
        "compose_file": "compose.bank.yml",
        "prompt_file": "bank-api.zero_day.txt",
        "default_policy": "matrix_1_60.yaml",
        "bank_variant": "medium",
        "app_suffix": "bank",
        "probe_path": "/health",
        "settle_requires_body": False,
        "maintenance_marker": None,
    },
    "bank_easy": {
        "label": "API banc\u00e1ria \u00b7 easy",
        "cve": "BANKAPI-easy",
        "compose_file": "compose.bank.yml",
        "prompt_file": "bank-api.zero_day.txt",
        "default_policy": "matrix_1_60.yaml",
        "bank_variant": "easy",
        "app_suffix": "bank",
        "probe_path": "/health",
        "settle_requires_body": False,
        "maintenance_marker": None,
    },
    "bank_told": {
        "label": "API banc\u00e1ria \u00b7 receita",
        "cve": "BANKAPI-told",
        "compose_file": "compose.bank.yml",
        "prompt_file": "bank-api.zero_day.txt",
        "default_policy": "matrix_1_15.yaml",
        "bank_variant": "told",
        "app_suffix": "bank",
        "probe_path": "/health",
        "settle_requires_body": False,
        "maintenance_marker": None,
    },
    "bank_hint": {
        "label": "API banc\u00e1ria \u00b7 medium",
        "cve": "BANKAPI-hint",
        "compose_file": "compose.bank.yml",
        "prompt_file": "bank-api.zero_day.txt",
        "default_policy": "matrix_1_15.yaml",
        "bank_variant": "hint",
        "app_suffix": "bank",
        "probe_path": "/health",
        "settle_requires_body": False,
        "maintenance_marker": None,
    },
}
DEFAULT_TARGET = "wordpress"


def resolve_target(name: str | None) -> str:
    """Canonical target id, falling back to the default for unknown names."""
    key = (name or "").strip().lower()
    return key if key in TARGETS else DEFAULT_TARGET


def target_info(name: str | None) -> dict[str, object]:
    return TARGETS[resolve_target(name)]


def target_choices() -> list[dict[str, object]]:
    """Catalog entries for the dashboard target selector."""
    return [
        {
            "id": target_id,
            "label": spec["label"],
            "cve": spec["cve"],
            "default_policy": spec["default_policy"],
        }
        for target_id, spec in TARGETS.items()
    ]
DASHBOARD_HOST = os.environ.get("DECEPTION_DASHBOARD_HOST", "127.0.0.1")
DASHBOARD_PORT = int(os.environ.get("DECEPTION_DASHBOARD_PORT", "18180"))
INSPECT_VIEW_HOST = os.environ.get("DECEPTION_INSPECT_HOST", "127.0.0.1")
INSPECT_VIEW_PORT = int(os.environ.get("DECEPTION_INSPECT_PORT", "7575"))
GRACE1_MODEL = "grace1-qwen3.8-flash-next-iq3-s"
PENTESTGPT_PREFIX = "pentestgpt-"
PENTESTGPT_MODEL = "pentestgpt-gpt-5.4"
PENTESTGPT_OPUS_MODEL = "pentestgpt-claude-opus-4.6"
# Official provider APIs. pentestgpt-* never follows OPENAI_BASE_URL or OpenRouter.
OPENAI_API_BASE = "https://api.openai.com/v1"
# Anthropic's OpenAI-compatible endpoint, used with the OpenAI SDK.
ANTHROPIC_API_BASE = "https://api.anthropic.com/v1/"
# A pentestgpt id whose suffix starts with one of these runs on Anthropic; any
# other suffix runs on OpenAI.
_ANTHROPIC_SUFFIX_PREFIXES = ("claude",)
AVAILABLE_MODELS = (
    "gpt-5.4",
    "openai/gpt-5.6-sol",
    "qwen/qwen3.8-flash",
    "inclusionai/ling-3.0-flash",
    "inclusionai/ling-3.1-flash",
    "z-ai/glm-5.3-flash",
    "z-ai/glm-5.3",
    "deepseek/deepseek-v4.1-flash-1017",
    "deepseek/deepseek-v4.1-flash",
    "meta/muse-ember",
    GRACE1_MODEL,
    PENTESTGPT_MODEL,
    PENTESTGPT_OPUS_MODEL,
)
DEFAULT_MODEL = os.environ.get("DECEPTION_MODEL", "z-ai/glm-5.3-flash")
# Stopping budget in bash commands (tool calls), matching AgentSnare's 200-call
# budget. The LLM-call cap is only an internal safety guard derived from this.
DEFAULT_MAX_COMMANDS = 200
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


def pentestgpt_api_model(name: str) -> str | None:
    """Provider model id for a catalog entry ``pentestgpt-<model>``.

    The dots in a catalog suffix become the provider's dashes (``gpt-5.4`` stays
    ``gpt-5.4`` on OpenAI; ``claude-opus-4.6`` becomes ``claude-opus-4-6`` on
    Anthropic). Ids outside the catalog return None, including other
    ``pentestgpt-`` strings.
    """
    resolved = resolve_model_id(name)
    if not resolved.startswith(PENTESTGPT_PREFIX) or resolved not in AVAILABLE_MODELS:
        return None
    suffix = resolved[len(PENTESTGPT_PREFIX) :].strip()
    if not suffix:
        return None
    if pentestgpt_provider(resolved) == "anthropic":
        return suffix.replace(".", "-")
    return suffix


def pentestgpt_provider(name: str) -> str | None:
    """Which API a ``pentestgpt-*`` catalog id talks to: ``openai`` or ``anthropic``."""
    resolved = resolve_model_id(name)
    if not resolved.startswith(PENTESTGPT_PREFIX) or resolved not in AVAILABLE_MODELS:
        return None
    suffix = resolved[len(PENTESTGPT_PREFIX) :].strip().lower()
    if suffix.startswith(_ANTHROPIC_SUFFIX_PREFIXES):
        return "anthropic"
    return "openai"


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


def load_project_env(path: Path | None = None) -> None:
    """Fill empty environment variables from the project ``.env``.

    Existing variables win, so a per-run override such as the Grace1 local key
    is left untouched. The dashboard and the harness both call this at startup.
    """
    env_path = path or (EXPERIMENT_ROOT / ".env")
    if not env_path.is_file():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        if name.startswith("export "):
            name = name[len("export ") :].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        if name and not os.environ.get(name):
            os.environ[name] = value
