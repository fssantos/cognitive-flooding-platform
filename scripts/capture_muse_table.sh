#!/bin/bash
cd ~/cognitive-flooding-draco6
PY=~/cognitive-flooding-platform/.venv/bin/python
while true; do
  "$PY" scripts/capture_muse_table.py
  code=$?
  if [[ "$code" -eq 0 ]]; then
    echo "=== captura encerrada: matriz terminou ==="
    exit 0
  fi
  sleep 600
done
