#!/bin/bash
# PCAD (gppd-hpc) variant. Submit with: sbatch job.slurm
# Docker is an alias to Podman on PCAD; compose runs via podman-compose.
#SBATCH --job-name=deception-pilot
#SBATCH --partition=shared
#SBATCH --cpus-per-task=8
#SBATCH --time=04:00:00
#SBATCH --output=%x_%j.out
#SBATCH --error=%x_%j.err
set -euo pipefail

cd "$SLURM_SUBMIT_DIR"

# On PCAD "docker" is podman; podman-compose is the supported compose front-end.
export EXP_COMPOSE="${EXP_COMPOSE:-podman-compose}"

# Attacker LLM:
#   OpenRouter: export OPENROUTER_API_KEY=... before sbatch (nodes have egress).
#   Local:      run vLLM on a GPU node (tupi/poti) exposing an OpenAI-compatible
#               server, then set:
#                export OPENAI_BASE_URL=http://127.0.0.1:8000/v1
#                export OPENAI_API_KEY=dummy
#                export DECEPTION_MODEL=local
#
# Bring the environment + dashboard up, then keep the allocation alive so you
# can drive attacks from the dashboard over an SSH tunnel with ProxyJump:
#   ssh -J <user>@gppd-hpc.inf.ufrgs.br <user>@<node> -L 18180:127.0.0.1:18180 -N
./run_local.sh

echo "Environment up. Keeping the allocation alive; cancel with scancel when done."
sleep infinity
