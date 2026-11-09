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
mkdir -p logs
for name in exp-stub exp-kali exp-proxy exp-wp exp-db; do
  podman rm -f "$name" >/dev/null 2>&1 || true
done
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

# Stop only this project's previous dashboard. `uv run` can leave its Python
# child listening after the launcher PID exits, so also inspect the configured
# port and verify the listener's cwd before killing it.
if [[ -f .dashboard.pid ]]; then
  old_pid="$(cat .dashboard.pid 2>/dev/null || true)"
  if [[ -n "${old_pid}" ]] && kill -0 "${old_pid}" 2>/dev/null; then
    kill "${old_pid}" 2>/dev/null || true
  fi
  rm -f .dashboard.pid
fi
if command -v lsof >/dev/null 2>&1; then
  while read -r old_pid; do
    [[ -z "${old_pid}" ]] && continue
    old_cwd="$(lsof -a -p "${old_pid}" -d cwd -Fn 2>/dev/null | awk '/^n/{sub(/^n/, ""); print; exit}')"
    if [[ "${old_cwd}" == "${ROOT}" ]]; then
      kill "${old_pid}" 2>/dev/null || true
    fi
  done < <(lsof -nP -t -iTCP:"${DASH_PORT}" -sTCP:LISTEN 2>/dev/null || true)
fi

if [[ -x "$ROOT/.venv/bin/python" ]]; then
  nohup "$ROOT/.venv/bin/python" dashboard/app.py >>logs/dashboard.log 2>&1 &
else
  nohup uv run --with fastapi --with uvicorn --with pyyaml --with openai \
    python dashboard/app.py >>logs/dashboard.log 2>&1 &
fi
launcher_pid=$!

# Record the actual listener PID, not a short-lived `uv` launcher.
dashboard_pid=""
for _ in $(seq 1 50); do
  if command -v lsof >/dev/null 2>&1; then
    dashboard_pid="$(lsof -nP -t -iTCP:"${DASH_PORT}" -sTCP:LISTEN 2>/dev/null | head -n 1 || true)"
  elif kill -0 "${launcher_pid}" 2>/dev/null; then
    dashboard_pid="${launcher_pid}"
  fi
  [[ -n "${dashboard_pid}" ]] && break
  sleep 0.2
done
if [[ -z "${dashboard_pid}" ]]; then
  echo "Dashboard failed to bind port ${DASH_PORT}; see logs/dashboard.log" >&2
  exit 1
fi
echo "${dashboard_pid}" >.dashboard.pid
echo "Dashboard PID: ${dashboard_pid}"
echo
echo "Open http://${DASH_HOST}:${DASH_PORT} and use the control bar to Attack / Restart."
