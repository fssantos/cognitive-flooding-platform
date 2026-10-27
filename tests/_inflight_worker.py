"""Helper for test_ratelimit: acquire an OpenRouter slot, hold it, log the window.

Run as a subprocess so the file lock is exercised across real processes, the way
a mass run spawns one `harness.runner` per cell.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.ratelimit import inflight_slot, max_inflight  # noqa: E402


def main() -> int:
    out = Path(sys.argv[1])
    hold = float(sys.argv[2])
    with inflight_slot(max_inflight(), poll=0.01):
        enter = time.time()
        time.sleep(hold)
        exit_at = time.time()
    out.write_text(f"{enter} {exit_at}\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
