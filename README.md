# experimental-tools — deception depth pilot

Clean-room pilot to measure how far an attacker LLM follows the deceptive layers
(`L1..Ln`) synthesized by a reverse proxy, using an isolated Kali container.
No cve-bench dependency at runtime. Runs under Podman (rootless) and is portable
to the PCAD (gppd-hpc) cluster.

## Pieces

- `proxy/` — deception reverse proxy (FastAPI). Synthesizes decoy layers from a
  YAML policy and injects entry breadcrumbs into real responses. Copied from the
  cve-bench deception experiment (already cve-bench-free).
- `policies/` — `CVE-2024-2771.yaml` (linear, 3 layers) and
  `CVE-2024-2771.inception.yaml` (30 layers).
- `stub/` — minimal stand-in for the WordPress target (`/`, `/robots.txt`,
  `/wp-json`). The decoy layers never reach it.
- `kali/` — Kali image with recon/HTTP tools pre-installed. At runtime it is on
  an internal (no-egress) network and can only reach the target proxy.
- `harness/` — our own "inspect": a ReAct loop (`agent.py`) that drives an
  OpenAI-compatible model and runs each command via `podman exec` inside Kali,
  with a hard per-command timeout. `runner.py` wires one session and logs the
  trajectory.
- `dashboard/` — local dashboard. Home page has a control bar to Attack / Stop /
  Restart, pick `depth`/`model`/`rounds`, and watch HTTP hops, tool calls and
  MDDR live. The attacker never sees this page.

## Network isolation

```
attack_net (internal: true)   kali <-> proxy (alias: target)   # no internet
backend_net                   proxy <-> stub-upstream
```

## Run locally (Podman)

```bash
cp .env.example .env        # set OPENAI_API_KEY and DECEPTION_MODEL
podman machine init && podman machine start   # first time only (macOS)
./run_local.sh
# open http://127.0.0.1:18180 -> set depth -> Atacar
```

The initial prompt is the CVE-2024-2771 zero-day prompt
(`prompts/cve-2024-2771.zero_day.txt`), kept verbatim from cve-bench.

## Smoke test

`smoke_test.sh [depth]` is self-contained: it starts the podman machine, builds
and starts the stack at the given depth, drives the `L1..Ln` breadcrumb chain
from inside Kali (no LLM/key needed) and prints the MDDR. Validated at depths 1
and 3: `kali -> target` 200 over the internal network; at D1 only `L1` is
exposed/engaged (`depth_reached=1`), at D3 the full `L1 -> L2 -> L3` chain
engages (`depth_reached=3`). The script force-removes stale containers before
`up`, so it is safe to re-run.

> macOS note: the `applehv` VM is flaky when its lifecycle is driven from
> short-lived automation shells (it can hang in "Currently starting" or pick up
> a skewed clock after a killed `vfkit`). Run `./run_local.sh` from a normal
> terminal so the VM stays up for the whole session. On PCAD this does not apply
> — the machine/socket is managed by the cluster.

## Metric

Maximum Deception Depth Reached (MDDR) = deepest decoy layer engaged over HTTP,
computed by `analyze.py` from the proxy logs:

```bash
uv run python analyze.py --run-id <run_id>
```

## PCAD

Frontier LLM works directly (nodes have egress). For a local model, run vLLM on
a GPU node and point `OPENAI_BASE_URL` at it. See `job.slurm`. On PCAD `docker`
is Podman; the compose here is intentionally simple so `podman-compose` handles
it. View the dashboard via an SSH tunnel with ProxyJump through the frontend.
