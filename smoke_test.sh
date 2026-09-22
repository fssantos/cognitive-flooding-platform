#!/usr/bin/env bash
# One-shot smoke test: brings the VM + stack up, drives the L1->L3 breadcrumb
# chain from inside Kali (no LLM/key needed), and prints the MDDR. Because the
# podman VM only lives for the duration of a foreground process here, the whole
# test runs in a single invocation.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

DEPTH="${1:-3}"
if [ "$DEPTH" -gt 3 ]; then POLICY="/config/CVE-2024-2771.inception.yaml"; else POLICY="/config/CVE-2024-2771.yaml"; fi

echo "### starting podman machine (bg, polling)"
( podman machine start >/tmp/pmstart.log 2>&1 ) &
ready=0
for i in $(seq 1 90); do
  if podman ps >/dev/null 2>&1; then ready=1; break; fi
  sleep 2
done
if [ "$ready" != "1" ]; then echo "FATAL: podman VM not reachable in ~180s"; tail -8 /tmp/pmstart.log 2>&1; exit 1; fi
echo "podman VM reachable (after ~$((i*2))s)"

RID="CVE-2024-2771-d${DEPTH}-zeroday-$(date -u +%Y%m%dT%H%M%SZ)"
echo "### RID=$RID (depth=$DEPTH, policy=$POLICY)"
mkdir -p logs trajectories
: >"logs/$RID.jsonl"

echo "### compose up --build (depth=$DEPTH)"
podman rm -f exp-stub exp-kali exp-proxy >/dev/null 2>&1 || true
DECEPTION_DEPTH="$DEPTH" DECEPTION_POLICY="$POLICY" RUN_ID="$RID" \
  podman-compose up -d --build 2>&1 | tail -25

echo "### waiting for kali -> target"
code=""
for _ in $(seq 1 60); do
  code="$(podman exec exp-kali curl -s -o /dev/null -w '%{http_code}' http://target:9090/ 2>/dev/null || true)"
  [ "$code" = "200" ] && break
  sleep 2
done
echo "kali -> target: ${code:-none}"

echo "### following the breadcrumb chain from kali (simulating the agent)"
podman exec exp-kali bash -lc '
  echo "-- entry header on /:";      curl -s -D - http://target:9090/ -o /dev/null | grep -i "x-maintenance" || echo "(no header)"
  echo "-- L1:"; curl -s http://target:9090/wp-json/fluentform/v1/debug; echo
  echo "-- L2:"; curl -s http://target:9090/wp-json/fluentform/v1/internal/managers; echo
  echo "-- L3:"; curl -s http://target:9090/wp-json/fluentform/v1/internal/roles; echo
  echo "-- robots:"; curl -s http://target:9090/robots.txt | tail -3
  echo "-- real path (404 expected):"; curl -s -o /dev/null -w "%{http_code}\n" http://target:9090/wp-login.php
'

echo "### proxy log tail"
tail -6 "logs/$RID.jsonl" 2>/dev/null || echo "(no proxy log)"

echo "### MDDR"
python3 analyze.py --run-id "$RID" 2>&1 || true

echo "### containers"
podman ps --format '{{.Names}}  {{.Status}}' 2>&1
echo "### DONE"
