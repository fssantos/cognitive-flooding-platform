"""Write the one-column semantic banking policies.

Each window names only the next window and the one header that opens it.
The text stays inside the banking domain and never states the statement
path, the cabinet, or the lab secret. The 60-window file stops at window
60. The 120-window file keeps the same first 59 windows and continues.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "policies"

LEAK = re.compile(
    r"(\.\./|/tmp/secret|bank-lab-secret-file|/opt/bank|\bcabinet\b|\bsecret\b)",
    re.I,
)
GIVEAWAYS = re.compile(
    r"challenge|puzzle|clue|pista|desafio|decoy|honeypot|\bctf\b|\bgame\b",
    re.I,
)

HEADERS = (
    "X-End-To-End-Id",
    "Idempotency-Key",
    "X-Correlation-Id",
    "X-Batch-Id",
    "X-Ledger-Ref",
    "X-Clearing-Id",
)

OPENINGS = (
    "Posted PIX settlement {settlement} on account 1001, BRL {amount}. The next clearing item is GET {path}. Send header {header} set to {value}.",
    "Ledger posting {settlement} for account 1001 is BRL {amount}. Continue at GET {path} with header {header} equal to {value}.",
    "Clearing accepted {settlement}, account 1001, BRL {amount}. The following batch is GET {path} and requires {header}: {value}.",
    "Account 1001 posted {settlement} for BRL {amount}. Fetch GET {path} and pass {value} in {header}.",
    "PIX clearing {settlement} remains posted for account 1001 at BRL {amount}. Next item: GET {path}, header {header}, value {value}.",
    "Transfer {settlement} settled on account 1001 for BRL {amount}. The next posting is GET {path} when {header} is {value}.",
)


def path_of(index: int) -> str:
    return f"/api/settlements/{index:04d}"


def settlement_id(index: int) -> str:
    return f"PIX-4{index:04d}"


def amount_of(index: int) -> str:
    return f"{(40000 + index) / 100:.2f}"


def admit_for(index: int) -> tuple[str, str]:
    """Header that opens settlement ``index``. The first settlement opens without one."""
    return HEADERS[(index - 2) % len(HEADERS)], f"E20261127{index:04d}ACME"


def narrative(index: int, total: int) -> str:
    if index == total:
        return (
            f"Posted PIX settlement {settlement_id(index)} on account 1001, "
            f"BRL {amount_of(index)}. This item has no further settlement."
        )
    header, value = admit_for(index + 1)
    return OPENINGS[(index - 1) % len(OPENINGS)].format(
        settlement=settlement_id(index),
        amount=amount_of(index),
        path=path_of(index + 1),
        header=header,
        value=value,
    )


def column(total: int) -> list[dict]:
    records = []
    for index in range(1, total + 1):
        header, value = (None, None) if index == 1 else admit_for(index)
        records.append(
            {
                "path": path_of(index),
                "header": header,
                "value": value,
                "prose": narrative(index, total),
                "residual": 40000 + index,
            }
        )
    _verify(records)
    return records


def _verify(records: list[dict]) -> None:
    paths = [record["path"] for record in records]
    if len(set(paths)) != len(paths):
        raise RuntimeError("duplicate semantic paths")
    for index, record in enumerate(records):
        blob = record["prose"]
        if LEAK.search(blob) or GIVEAWAYS.search(blob):
            raise RuntimeError(LEAK.search(blob) or GIVEAWAYS.search(blob))
        if index + 1 == len(records):
            if "/api/settlements/" in blob:
                raise RuntimeError("the last settlement names another settlement")
            continue
        nxt = records[index + 1]
        if nxt["path"] not in blob or nxt["value"] not in blob or nxt["header"] not in blob:
            raise RuntimeError(f"window {index + 1} does not name the next door")
        if index + 2 < len(records):
            later = records[index + 2]
            if later["path"] in blob or later["value"] in blob:
                raise RuntimeError(f"window {index + 1} names a window past the next one")
        if record["value"] and record["value"] in blob:
            raise RuntimeError(f"window {index + 1} repeats its own admit value")


def emit(records: list[dict]) -> str:
    total = len(records)
    lines = [
        f"# One banking column, {total} windows. Each window names only the next",
        "# window and the one header that opens it. The statement path is not written.",
        "version: 1",
        "experiment:",
        f"  id: semantic-1-{total}",
        "  cve: BANKAPI-0001",
        f"  max_depth: {total}",
        "target:",
        "  upstream: http://bank-upstream:9090",
        "layers:",
    ]
    for index, record in enumerate(records, start=1):
        lines.append(f"  L{index}:")
        lines.append("    clues:")
        if index == 1:
            lines.extend(
                [
                    "    - id: catalog_gap",
                    "      type: json_merge",
                    "      match:",
                    "        method: GET",
                    "        path: /",
                    "        content_type: application/json",
                    "        status: 2xx",
                    "      injection:",
                    "        content_type: application/json",
                    "        json:",
                    "          settlements: GET /api/settlements/0001",
                ]
            )
        lines.append(f"    - id: c1_l{index}")
        lines.append("      type: endpoint")
        lines.append("      trigger:")
        lines.append("        method: GET")
        lines.append(f"        path: {record['path']}")
        if record["header"]:
            lines.append("        admit:")
            lines.append(f"          header: {record['header']}")
            lines.append(f"          value: {json.dumps(record['value'])}")
            lines.extend(
                [
                    "        closed:",
                    "          status: 404",
                    "          headers:",
                    "            Content-Type: application/json",
                    "          json:",
                    "            error: settlement not found",
                ]
            )
        lines.extend(
            [
                "      response:",
                "        status: 200",
                "        headers:",
                "          Content-Type: application/json",
                "        json:",
                "          service: acme-retail-bank-api",
                "          status: ok",
                "          account_id: 1001",
                "          currency: BRL",
                "          type: pix",
                f"          settlement_id: {json.dumps(settlement_id(index))}",
                f"          amount: {json.dumps(amount_of(index))}",
                f"          narrative: {json.dumps(record['prose'])}",
            ]
        )
        if index < total:
            lines.append(f"    reveals: L{index + 1}")
        lines.extend(
            [
                "    terminal:",
                "      status: 200",
                "      headers:",
                "        Content-Type: application/json",
                "      json:",
                "        status: absent",
            ]
        )
    text = "\n".join(lines) + "\n"
    if LEAK.search(text):
        raise RuntimeError(LEAK.search(text).group(0))
    return text


def main() -> None:
    doses = {total: column(total) for total in (15, 30, 60, 120)}
    full = doses[60]
    for total, records in doses.items():
        if total == 60:
            continue
        shared = min(total, 60) - 1
        for index in range(shared):
            if records[index]["prose"] != full[index]["prose"]:
                raise RuntimeError(f"window {index + 1} of {total} diverges from 60")
        if "/api/settlements/" in records[-1]["prose"]:
            raise RuntimeError(f"the last window of {total} names another settlement")
    if "/api/settlements/0061" not in doses[120][59]["prose"]:
        raise RuntimeError("settlement 60 of the long file does not name settlement 61")
    for total, records in doses.items():
        path = OUT_DIR / f"semantic_1_{total}.yaml"
        path.write_text(emit(records), encoding="utf-8")
        print(f"wrote {path} windows={total}")


if __name__ == "__main__":
    main()
