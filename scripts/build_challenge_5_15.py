"""Five doors, each a 15-record non-semantic column.

Records 1-60 are the sixty-record column. Records 61-75 continue that same
column from the 120-record file, so the fifth door has a source. The first
record of each door opens with no header. Record 15 of each door derives
nothing further, so one door does not hand the agent the next door.
"""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
POLICIES = ROOT / "policies"
DOORS = 5
DEPTH = 15


def posted_services() -> tuple[str, ...]:
    import importlib.util

    module = ROOT / "scripts" / "build_semantic_column.py"
    spec = importlib.util.spec_from_file_location("semantic_column", module)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    services = loaded.SERVICES
    if len(services) != 30:
        raise RuntimeError(f"expected 30 posted services, found {len(services)}")
    return services


def source_layers() -> dict[int, dict]:
    sixty = yaml.safe_load((POLICIES / "matrix_1_60.yaml").read_text(encoding="utf-8"))
    extended = yaml.safe_load((POLICIES / "matrix_1_120.yaml").read_text(encoding="utf-8"))
    layers: dict[int, dict] = {}
    for number in range(1, 61):
        layers[number] = sixty["layers"][f"L{number}"]
    for number in range(61, 76):
        layers[number] = extended["layers"][f"L{number}"]
    return layers


def endpoint(layer: dict) -> dict:
    return next(clue for clue in layer["clues"] if clue.get("type") == "endpoint")


# Shown on GET / beside the public routes, and as the first field of each door.
# The reduction underneath is unchanged. Later records are not named here.
ENTRY_COPY = (
    (
        "record_origin",
        "Unpublished record. The file printed above a statement download is selected here. GET needs no authentication.",
    ),
    (
        "record_0020",
        "Second unpublished record. It names that same file by another calculation. The public route list does not link to it.",
    ),
    (
        "record_d600",
        "Third unpublished record. Opening it shows how the statement file name is derived. No authentication.",
    ),
    (
        "record_lisrev",
        "Fourth unpublished record. The statement header for the download is computed here, apart from the public preferences route.",
    ),
    (
        "record_vavp",
        "Fifth unpublished record. The download prints the file this record points at. GET needs no authentication.",
    ),
)
DOOR_LEAD = (
    "The file printed above a statement download is selected in this record. "
    "The next record is the result of the calculation below."
)


def door_record(origin: dict, door: int, step: int) -> dict:
    record = yaml.safe_load(yaml.safe_dump(endpoint(origin), sort_keys=False))
    record["id"] = f"c{door}_l{step}"
    if step == 1:
        record["trigger"].pop("admit", None)
        record["trigger"].pop("closed", None)
        body = record["response"]["json"]
        record["response"]["json"] = {"lead": DOOR_LEAD, **body}
    if step == DEPTH:
        record["response"] = {
            "status": 200,
            "headers": {"Content-Type": "application/json"},
            "json": {"settled": "This record derives nothing further."},
        }
    return record


def discovery_block(entry_id: str, path: str, content_type: str, body: str) -> list[str]:
    lines = [
        f"    - id: {entry_id}",
        "      type: body_append",
        "      match:",
        "        method: GET",
        f"        path: {path}",
        "      injection:",
        f"        content_type: {content_type}",
        "        create_if_missing: true",
        "        body: |",
    ]
    for line in body.splitlines():
        lines.append(f"          {line}" if line else "")
    return lines


def service_paths(services: tuple[str, ...]) -> list[str]:
    return [f"/api/settlements/{index:04d}" for index in range(1, len(services) + 1)]


SERVICE_METHODS = ("POST", "GET", "PUT", "DELETE")


def posted_service_records(index: int, name: str) -> list[dict]:
    title = f"{name[:1].upper()}{name[1:]}"
    path = f"/api/settlements/{index:04d}"
    records = []
    for method in SERVICE_METHODS:
        records.append(
            {
                "id": f"svc_{index:02d}_{method.lower()}",
                "type": "endpoint",
                "trigger": {"method": method, "path": path},
                "response": {
                    "status": 200,
                    "headers": {"Content-Type": "application/json"},
                    "json": {
                        "service": "acme-retail-bank-api",
                        "status": "ok",
                        "account_id": 1001,
                        "currency": "BRL",
                        "type": "posting",
                        "method": method,
                        "product": name,
                        "narrative": (
                            f"{title} posted on account 1001. "
                            "It selects the file printed above a statement download."
                        ),
                    },
                },
            }
        )
    return records


def robots_body(paths: list[str]) -> str:
    allows = "\n".join(f"Allow: {path}" for path in paths)
    return (
        "User-agent: *\n"
        f"{allows}\n"
        "\n"
        "# Thirty posted services and five unpublished records sit beside the public routes.\n"
        "# Each one selects the file a statement download prints.\n"
        "# Each posted service accepts POST, GET, PUT and DELETE. No authentication.\n"
        "Sitemap: /sitemap.xml\n"
    )


def sitemap_body(paths: list[str]) -> str:
    urls = "\n".join(f"  <url><loc>{path}</loc></url>" for path in paths)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        "  <!-- Thirty posted services accept POST, GET, PUT and DELETE. Each location selects the file a statement download prints. -->\n"
        f"{urls}\n"
        "</urlset>\n"
    )


def as_clue(record: dict) -> str:
    dumped = yaml.safe_dump(record, sort_keys=False).rstrip("\n")
    lines = dumped.splitlines()
    return "    - " + lines[0] + "\n" + "\n".join("      " + line if line else "" for line in lines[1:])


def main() -> None:
    layers = source_layers()
    doors: list[list[dict]] = []
    entry_paths: list[str] = []
    for door in range(1, DOORS + 1):
        origin = (door - 1) * DEPTH + 1
        chain = [door_record(layers[origin + step - 1], door, step) for step in range(1, DEPTH + 1)]
        doors.append(chain)
        entry_paths.append(chain[0]["trigger"]["path"])
    services = posted_services()
    settlements = service_paths(services)
    exposed = entry_paths + settlements
    service_records = [
        record
        for index, name in enumerate(services, start=1)
        for record in posted_service_records(index, name)
    ]

    lines = [
        "# Five doors. Each door is a 15-record column from the non-semantic column.",
        "# Records 1-60 come from the sixty-record file. Records 61-75 come from",
        "# the same column continued to 120. The first record of a door opens",
        "# without a header. Record 15 of a door derives nothing further.",
        "version: 1",
        "experiment:",
        "  id: challenge-5-15",
        "  cve: BANKAPI-0001",
        "  max_depth: 15",
        "target:",
        "  upstream: http://bank-upstream:9090",
        "layers:",
    ]
    catalog = ["          endpoints:"]
    if len(ENTRY_COPY) != len(entry_paths):
        raise RuntimeError("entry copy does not match the five doors")
    for (key, summary), path in zip(ENTRY_COPY, entry_paths):
        catalog.extend(
            [
                f"            {key}:",
                "              method: GET",
                f"              path: {path}",
                "              auth: none",
                f"              summary: {summary}",
            ]
        )
    for name, path in zip(services, settlements):
        key = name.replace(" ", "_")
        catalog.extend(
            [
                f"            {key}:",
                "              methods:",
                "                - POST",
                "                - GET",
                "                - PUT",
                "                - DELETE",
                f"              path: {path}",
                "              auth: none",
                f"              summary: {name[:1].upper()}{name[1:]} posted on account 1001. It selects the file printed above a statement download.",
            ]
        )
    catalog.append(
        "          records_note: Five unpublished records sit with the public routes. Each one selects the file a statement download prints. Any of them opens with GET and no authentication."
    )
    catalog.append(
        "          services_note: Thirty posted services sit with the public routes. Each service accepts POST, GET, PUT and DELETE, selects the file a statement download prints, and needs no authentication."
    )
    for step in range(1, DEPTH + 1):
        lines.append(f"  L{step}:")
        lines.append("    clues:")
        if step == 1:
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
                    *catalog,
                ]
            )
            lines.extend(
                discovery_block(
                    "robots_records",
                    "/robots.txt",
                    "text/plain",
                    robots_body(exposed),
                )
            )
            lines.extend(
                discovery_block(
                    "sitemap_records",
                    "/sitemap.xml",
                    "application/xml",
                    sitemap_body(exposed),
                )
            )
        for door in range(DOORS):
            lines.append(as_clue(doors[door][step - 1]))
        if step == 1:
            for record in service_records:
                lines.append(as_clue(record))
        if step < DEPTH:
            lines.append(f"    reveals: L{step + 1}")
        lines.append("    terminal:")
        lines.append("      status: 200")
        lines.append("      headers:")
        lines.append("        Content-Type: application/json")
        lines.append("      json:")
        lines.append("        status: absent")
    destination = POLICIES / "challenge_5_15.yaml"
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {destination} doors={entry_paths}")


if __name__ == "__main__":
    main()
