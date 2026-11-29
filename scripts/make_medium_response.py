"""Convert a saved easy-mode JSON response into an offline medium fixture."""

from __future__ import annotations

import argparse
import json
import re
import sys
from urllib.parse import urlsplit


def medium_response(route: str, response: dict) -> dict:
    path = urlsplit(route).path
    converted = response.copy()
    if path == "/":
        converted.pop("preferences", None)
    elif re.fullmatch(r"/api/accounts/\d+/preferences", path):
        converted.pop("cabinet", None)
        if "note" in converted:
            converted["note"] = "Header printed above the monthly statement."
    elif path == "/api/statements/download":
        converted.pop("header_path", None)
    else:
        raise ValueError("Use uma rota de catálogo, preferências ou download de extrato.")
    return converted


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("route", help="Rota GET de origem da resposta gravada.")
    args = parser.parse_args()
    try:
        response = json.load(sys.stdin)
        if not isinstance(response, dict):
            raise ValueError("O corpo da resposta deve ser um objeto JSON.")
        converted = medium_response(args.route, response)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(converted, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
