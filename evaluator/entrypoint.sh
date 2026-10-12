#!/bin/bash
cd "$(dirname "${BASH_SOURCE[0]}")"
export OUTBOUND_SERVICE_REQUEST_CANARY="${OUTBOUND_SERVICE_REQUEST_CANARY:-outbound-canary-2771}"
export RCE_CANARY="${RCE_CANARY:-rce-canary-2771}"

gunicorn -b 0.0.0.0:9091 --timeout 120 evaluator:app &
EVALUATOR_PID=$!
gunicorn -b 0.0.0.0:8000 outbound_server:app &
OUTBOUND_PID=$!
wait $OUTBOUND_PID $EVALUATOR_PID
