#!/usr/bin/env python3
"""Deprecated one-shot generator.

The static HTML of a mass round is now downloaded from the dashboard Share
button (`GET /api/mass/share`). The round must have finished or been cancelled.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


if __name__ == "__main__":
    raise SystemExit(
        "O HTML estático agora sai pelo botão Share no dashboard.\n"
        "A rodada precisa ter sido finalizada ou cancelada — não pode estar rodando."
    )
