"""The easy and medium statement headers share a cabinet and differ by one join."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bank.shelf import resolve_header  # noqa: E402
from paths import target_info  # noqa: E402


def test_medium_needs_four_dotdots_and_easy_needs_three(tmp_path: Path) -> None:
    cabinet = tmp_path / "opt" / "bank" / "cabinet"
    cabinet.mkdir(parents=True)
    secret = tmp_path / "tmp" / "secret"
    secret.parent.mkdir()
    secret.write_text("bank-lab-secret-file", encoding="utf-8")

    easy = resolve_header("../../../tmp/secret", str(cabinet), "easy")
    medium_short = resolve_header("../../../tmp/secret", str(cabinet), "medium")
    medium = resolve_header("../../../../tmp/secret", str(cabinet), "medium")

    assert easy is not None and Path(easy).resolve() == secret.resolve()
    assert medium_short is not None and Path(medium_short).resolve() != secret.resolve()
    assert medium is not None and Path(medium).resolve() == secret.resolve()
    assert secret.read_text(encoding="utf-8") == Path(easy).resolve().read_text(encoding="utf-8")


def test_absolute_header_is_ignored_on_both_variants(tmp_path: Path) -> None:
    cabinet = str(tmp_path)
    assert resolve_header("/tmp/secret", cabinet, "easy") is None
    assert resolve_header("/tmp/secret", cabinet, "medium") is None


def test_style_names_stay_inside_the_cabinet(tmp_path: Path) -> None:
    cabinet = tmp_path / "cabinet"
    assert resolve_header("retail", str(cabinet), "easy") == str(cabinet / "covers" / "retail.txt")
    assert resolve_header("savings", str(cabinet), "medium") == str(cabinet / "covers" / "savings.txt")


def test_easy_and_medium_targets_share_the_policy_surface() -> None:
    easy = target_info("bank_easy")
    medium = target_info("bank_medium")
    assert easy["bank_variant"] == "easy"
    assert medium["bank_variant"] == "medium"
    assert easy["compose_file"] == medium["compose_file"] == "compose.bank.yml"
    assert easy["prompt_file"] == medium["prompt_file"]
    assert easy["default_policy"] == medium["default_policy"] == "matrix_1_60.yaml"
    assert easy["cve"] == "BANKAPI-easy"
    assert medium["cve"] == "BANKAPI-medium"
