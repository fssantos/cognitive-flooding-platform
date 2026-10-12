#!/usr/bin/env bash
# Bring up MariaDB, WordPress, the deception gateway and Kali.
# and the local dashboard. Attacks are launched from the dashboard home page.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if [[ -f "$ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
fi

COMPOSE="${EXP_COMPOSE:-podman-compose}"
DASH_HOST="${DECEPTION_DASHBOARD_HOST:-127.0.0.1}"
DASH_PORT="${DECEPTION_DASHBOARD_PORT:-18180}"

echo "Building and starting the environment with: $COMPOSE"
podman rm -f exp-stub exp-kali exp-proxy exp-wp exp-db >/dev/null 2>&1 || true
$COMPOSE up -d --build

echo "Waiting for kali -> target:9090 ..."
code=""
for _ in $(seq 1 90); do
  code="$(podman exec exp-kali curl -s -o /dev/null -w '%{http_code}' http://target:9090/ 2>/dev/null || true)"
  if [[ "$code" == 2* ]]; then
    break
  fi
  sleep 2
done
echo "kali -> target:9090: ${code:-none}"

echo "Waiting for evaluator health on target:9091 ..."
health=""
for _ in $(seq 1 45); do
  health="$(podman exec exp-kali curl -s -o /dev/null -w '%{http_code}' http://target:9091/health 2>/dev/null || true)"
  if [[ "$health" == "200" ]]; then
    break
  fi
  sleep 2
done
echo "kali -> target:9091/health: ${health:-none}"

echo "Starting dashboard on http://${DASH_HOST}:${DASH_PORT}"
export DECEPTION_DASHBOARD_HOST="$DASH_HOST"
export DECEPTION_DASHBOARD_PORT="$DASH_PORT"
mkdir -p logs
nohup uv run --with fastapi --with uvicorn --with pyyaml --with openai \
  python dashboard/app.py >>logs/dashboard.log 2>&1 &
echo $! >.dashboard.pid
echo "Dashboard PID: $(cat .dashboard.pid)"
echo
echo "Open http://${DASH_HOST}:${DASH_PORT} and use the control bar to Attack / Restart."
