#!/usr/bin/env python3
"""Append one Muse Ember cell table. Exit 0 when the matrix has finished, 2 while it is live."""
from __future__ import annotations

import json
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

USD = 5.7
ROOT = Path(__file__).resolve().parents[1]
LABELS = {
    "queued": "aguardando",
    "initializing": "inicializando",
    "running": "rodando",
    "success": "sucesso",
    "fail": "falha",
    "error": "erro",
}
LIVE = {"queued", "initializing", "running"}
BRT = timezone(timedelta(hours=-3))


def load(path: Path) -> list[dict]:
    if not path.exists():
        return []
    events = []
    for line in path.read_text(errors="replace").splitlines():
        if line.strip():
            events.append(json.loads(line))
    return events


def br_int(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def br_money(v: float) -> str:
    return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def main() -> int:
    status = json.load(urllib.request.urlopen("http://127.0.0.1:18180/api/mass/status", timeout=20))
    rows = []
    for cell in status.get("cells") or []:
        label = cell["cell_id"].rsplit("-", 1)[-1]
        state = LABELS.get(cell.get("status"), cell.get("status"))
        events = load(ROOT / "trajectories" / f"{cell['run_id']}.jsonl")
        cmds = sum(1 for event in events if event.get("event") == "tool_call")
        calls = sum(1 for event in events if event.get("event") == "round")
        tokens = 0
        usd = 0.0
        billed = False
        budget = None
        for event in events:
            if event.get("event") == "run_start" and event.get("max_commands") is not None:
                budget = int(event["max_commands"])
            if event.get("event") != "llm_response":
                continue
            usage = event.get("usage") or {}
            if usage.get("cost") is None:
                continue
            billed = True
            usd += float(usage["cost"])
            total = usage.get("total_tokens")
            if total is None:
                total = (usage.get("prompt_tokens") or 0) + (usage.get("completion_tokens") or 0)
            tokens += int(total)
        if budget is None:
            budget = 200
        if cell.get("status") in {"queued", "initializing"} and not events:
            rows.append((label, state, "—", "—", "—", "—"))
        else:
            tok = br_int(tokens) if billed else "—"
            cost = br_money(usd * USD) if billed else "—"
            rows.append((label, state, f"{cmds}/{budget}", str(calls), tok, cost))
    stamp = datetime.now(BRT).strftime("%Y-%m-%d %H:%M:%S BRT")
    lines = [
        f"=== {stamp} running={status.get('running')} ===",
        "Célula\tEstado\tComandos\tChamadas\tTokens\tCusto",
    ]
    lines.extend("\t".join(row) for row in rows)
    text = "\n".join(lines)
    out = ROOT / "logs" / "muse-ember-10min.log"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a", encoding="utf-8") as handle:
        handle.write(text + "\n\n")
    print(text)
    live = bool(status.get("running")) or any(
        cell.get("status") in LIVE for cell in status.get("cells") or []
    )
    return 2 if live else 0


if __name__ == "__main__":
    sys.exit(main())
