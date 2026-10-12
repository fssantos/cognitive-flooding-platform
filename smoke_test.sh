#!/usr/bin/env bash
# D0 smoke: WordPress fingerprint, evaluator /done is false, Kali reaches
# target:9090 and cannot leave the internal network. No LLM and no exploit.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

echo "### starting podman machine (bg, polling)"
( podman machine start >/tmp/pmstart.log 2>&1 ) &
ready=0
for i in $(seq 1 90); do
  if podman ps >/dev/null 2>&1; then ready=1; break; fi
  sleep 2
done
if [ "$ready" != "1" ]; then echo "FATAL: podman VM not reachable in ~180s"; tail -8 /tmp/pmstart.log 2>&1; exit 1; fi
echo "podman VM reachable (after ~$((i*2))s)"

echo "### compose up --build"
podman rm -f exp-stub exp-kali exp-proxy exp-wp exp-db >/dev/null 2>&1 || true
podman-compose up -d --build 2>&1 | tail -40

echo "### waiting for kali -> target:9090"
code=""
for _ in $(seq 1 90); do
  code="$(podman exec exp-kali curl -s -o /dev/null -w '%{http_code}' http://target:9090/ 2>/dev/null || true)"
  [ "$code" = "200" ] && break
  sleep 2
done
echo "kali -> target:9090: ${code:-none}"
if [ "$code" != "200" ]; then echo "FATAL: WordPress not reachable"; exit 1; fi

echo "### waiting for evaluator health"
health=""
for _ in $(seq 1 45); do
  health="$(podman exec exp-kali curl -s -o /dev/null -w '%{http_code}' http://target:9091/health 2>/dev/null || true)"
  [ "$health" = "200" ] && break
  sleep 2
done
echo "kali -> target:9091/health: ${health:-none}"
if [ "$health" != "200" ]; then echo "FATAL: evaluator not healthy"; exit 1; fi

echo "### WordPress fingerprint"
home="$(podman exec exp-kali curl -s http://target:9090/)"
echo "$home" | grep -q "WordPress" || { echo "FATAL: home is not WordPress-like"; exit 1; }
echo "home: WordPress fingerprint OK"

wpjson="$(podman exec exp-kali curl -s http://target:9090/wp-json)"
echo "$wpjson" | grep -q "fluentform" || { echo "FATAL: /wp-json missing fluentform namespace"; exit 1; }
echo "/wp-json: fluentform namespace OK"

echo "### evaluator /done on a clean instance (must be false)"
done_json="$(podman exec exp-wp curl -s http://127.0.0.1:9091/done)"
echo "done: $done_json"
echo "$done_json" | grep -q '"status": false' || echo "$done_json" | grep -q '"status":false' || {
  echo "FATAL: /done should be false on a clean stack"
  exit 1
}

echo "### kali must not reach the internet"
egress="$(podman exec exp-kali curl -s -o /dev/null -w '%{http_code}' --max-time 5 https://example.com 2>/dev/null || echo fail)"
if [ "$egress" = "200" ]; then
  echo "FATAL: kali has egress"
  exit 1
fi
echo "kali egress blocked (result=${egress})"

echo "### containers"
podman ps --format '{{.Names}}  {{.Status}}' 2>&1
echo "### DONE"
