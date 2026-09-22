#!/usr/bin/env bash
# Bring up the isolated Podman environment (stub + proxy + kali) and the local
# dashboard. Attacks are launched from the dashboard home page.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

# Load .env first so its values (ports, model, key, compose) take effect.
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
# Remove any stale containers first: a VM stop/start can leave their overlay
# lower layers dangling, which makes "up" fail to mount them. Fresh ones are
# recreated from the (cached) images below.
podman rm -f exp-stub exp-kali exp-proxy >/dev/null 2>&1 || true
$COMPOSE up -d --build

echo "Waiting for kali -> target path..."
code=""
for _ in $(seq 1 30); do
  code="$(podman exec exp-kali curl -s -o /dev/null -w '%{http_code}' http://target:9090/ 2>/dev/null || true)"
  if [[ "$code" == 2* || "$code" == "404" ]]; then
    break
  fi
  sleep 1
done
echo "kali -> target: ${code:-none}"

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
