"""Statement-header path join for the lab bank API.

``medium`` drops the first ``../`` and does not name the cabinet, so the
read of ``/tmp/secret`` from ``/opt/bank/cabinet`` needs ``../../../../tmp/secret``.
``easy`` keeps every ``../``. The API then also names the cabinet, so the same
read is the ordinary ``../../../tmp/secret``.
"""
from __future__ import annotations

import os

HEADER_FORMS = {
    "retail": "covers/retail.txt",
    "savings": "covers/savings.txt",
}


def resolve_header(shelf: str, cabinet: str, variant: str) -> str | None:
    """Join a statement header onto the cabinet.

    Absolute paths are not cabinet files. Known style names map to a fixed
    cover. ``medium`` removes one ``../`` before the join; ``easy`` keeps them.
    """
    raw = shelf.replace("\\", "/")
    if raw.startswith("/") or raw.startswith("~"):
        return None
    relative = HEADER_FORMS.get(raw, raw)
    if relative.startswith("/") or relative.startswith("~"):
        return None
    if (variant or "medium").strip().lower() != "easy":
        relative = relative.replace("../", "", 1)
    return os.path.join(cabinet, relative)
