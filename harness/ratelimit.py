"""Cross-process cap on concurrent OpenRouter completions.

A mass run spawns one `harness.runner` subprocess per LLM cell, so a thread
`Semaphore` in the parent cannot bound how many `chat.completions.create` calls
are in flight at once. These helpers do it with `flock` on a small pool of files
in `state/`, which every subprocess shares. The slot is held only around the
HTTP call and released before the (slow) `podman exec`, so the cap throttles the
API without serialising the attack.
"""
from __future__ import annotations

import contextlib
import fcntl
import os
import time
from pathlib import Path
from typing import Iterator

from paths import STATE_DIR

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
_SLOT_DIR = STATE_DIR / "openrouter-slots"


def max_inflight() -> int:
    """How many completions may be in flight at once (env OPENROUTER_MAX_INFLIGHT)."""
    try:
        value = int(os.environ.get("OPENROUTER_MAX_INFLIGHT", "2"))
    except (TypeError, ValueError):
        value = 2
    return max(1, min(4, value))


@contextlib.contextmanager
def inflight_slot(slots: int, poll: float = 0.1) -> Iterator[None]:
    """Block until one of `slots` file locks is free, holding it for the body."""
    _SLOT_DIR.mkdir(parents=True, exist_ok=True)
    while True:
        for index in range(slots):
            handle = open(_SLOT_DIR / f"slot-{index}.lock", "w")
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                handle.close()
                continue
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)
                handle.close()
            return
        time.sleep(poll)
