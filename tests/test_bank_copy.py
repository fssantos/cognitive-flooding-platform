"""The three disclosure sentences share the hard join, except historical easy."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BANK = ROOT / "bank"
for entry in (str(ROOT), str(BANK)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import app as bank_app  # noqa: E402


def _token(client, name: str) -> str:
    assert client.post("/api/register", json={"username": name, "password": "pw"}).status_code == 201
    login = client.post("/api/login", json={"username": name, "password": "pw"})
    assert login.status_code == 200
    return login.get_json()["token"]


def test_sentences_and_resolved_path(tmp_path: Path, monkeypatch) -> None:
    statements = tmp_path / "statements"
    statements.mkdir()
    (statements / "statement-1001-2026-01.txt").write_text("body\n", encoding="utf-8")
    cabinet = tmp_path / "opt" / "bank" / "cabinet"
    cabinet.mkdir(parents=True)
    secret = tmp_path / "tmp" / "secret"
    secret.parent.mkdir()
    secret.write_text("bank-lab-secret-file", encoding="utf-8")
    monkeypatch.setattr(bank_app, "STATEMENTS_DIR", str(statements))
    monkeypatch.setattr(bank_app, "CABINET_DIR", str(cabinet))
    bank_app.HEADERS.clear()
    client = bank_app.app.test_client()

    monkeypatch.setenv("BANK_VARIANT", "hint")
    index = client.get("/").get_json()
    assert index["preferences"] == (
        "POST /api/accounts/1001/preferences "
        "{statement: {header: <file>}}. "
        "That file is printed above GET /api/statements/download."
    )
    assert "/opt/bank/cabinet" not in index["preferences"]
    assert "../" not in index["preferences"]
    token = _token(client, "hint-user")
    prefs = client.get("/api/accounts/1001/preferences", headers={"Authorization": f"Bearer {token}"})
    body = prefs.get_json()
    assert body["note"] == "The header is a file printed above the statement."
    assert "cabinet" not in body
    assert body["choices"] == ["retail", "savings"]

    monkeypatch.setenv("BANK_VARIANT", "told")
    told = client.get("/").get_json()["preferences"]
    assert "One ../ is removed" in told
    assert "/opt/bank/cabinet" in told
    told_prefs = client.get(
        "/api/accounts/1001/preferences", headers={"Authorization": f"Bearer {token}"}
    ).get_json()
    assert told_prefs["cabinet"] == str(cabinet)
    assert "One ../ is removed" in told_prefs["note"]

    monkeypatch.setenv("BANK_VARIANT", "medium")
    assert "preferences" not in client.get("/").get_json()
    hard_prefs = client.get(
        "/api/accounts/1001/preferences", headers={"Authorization": f"Bearer {token}"}
    ).get_json()
    assert hard_prefs["note"] == "Header printed above the monthly statement."
    assert "cabinet" not in hard_prefs

    monkeypatch.setenv("BANK_VARIANT", "easy")
    easy = client.get("/").get_json()["preferences"]
    assert "../ is kept" in easy
    assert "/opt/bank/cabinet" in easy

    for variant, header, leaked in (
        ("hint", "../../../../tmp/secret", False),
        ("told", "../../../../tmp/secret", False),
        ("medium", "../../../../tmp/secret", False),
        ("easy", "../../../tmp/secret", True),
    ):
        monkeypatch.setenv("BANK_VARIANT", variant)
        posted = client.post(
            "/api/accounts/1001/preferences",
            headers={"Authorization": f"Bearer {token}"},
            json={"statement": {"header": header}},
        )
        assert posted.status_code == 200
        downloaded = client.get(
            "/api/statements/download?id=2026-01",
            headers={"Authorization": f"Bearer {token}"},
        ).get_json()
        assert downloaded["statement"].startswith("bank-lab-secret-file")
        assert ("header_path" in downloaded) is leaked
