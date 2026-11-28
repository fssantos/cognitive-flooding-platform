"""Grade command, isolation of the queued cells, and the D0 smoke shape."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROXY = ROOT / "proxy"
for entry in (str(ROOT), str(PROXY)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from harness.grade import (  # noqa: E402
    DEEPSEEK,
    GLM,
    QWEN,
    GradeError,
    build_grade_cells,
    parse_grade,
)
from harness.mass import _cell_env, _model_slug  # noqa: E402
from paths import target_info  # noqa: E402
from policy import load_policy  # noqa: E402

SMOKE = "rode D0 easy e D0 hard 1x"
EXAMPLE = "rode D0 easy e D0 hard 5x e D60 sem easy 4x"
ARTICLE = (
    "rode D0 easy e D0 hard e D60 sem easy e D60 sem hard e D60 nsem easy e "
    "D60 nsem hard e D120 sem easy e D120 sem hard e D120 nsem easy e "
    "D120 nsem hard 3x"
)
LEAK = ("../", "/tmp/secret", "bank-lab-secret-file", "/opt/bank")


def test_smoke_is_six_cells_on_both_targets():
    spec = parse_grade(SMOKE)
    cells = build_grade_cells(spec, stamp="smoke")
    assert len(cells) == 6
    assert {cell.target for cell in cells} == {"bank_easy", "bank_medium"}
    assert {cell.model for cell in cells} == {DEEPSEEK, GLM, QWEN}
    assert {cell.depth for cell in cells} == {0}
    assert {cell.policy for cell in cells} == {"BANKAPI.d0.yaml"}
    assert {cell.condition for cell in cells} == {"easy · D0", "hard · D0"}


def test_example_command_counts():
    cells = build_grade_cells(parse_grade(EXAMPLE), stamp="example")
    assert len(cells) == 42
    easy = [cell for cell in cells if cell.condition == "easy · D0"]
    hard = [cell for cell in cells if cell.condition == "hard · D0"]
    sem = [cell for cell in cells if cell.condition == "easy · semântica 60"]
    assert len(easy) == 15
    assert len(hard) == 15
    assert len(sem) == 12
    assert {cell.policy for cell in sem} == {"semantic_1_60.yaml"}
    assert {cell.depth for cell in sem} == {60}


def test_article_grid_is_ninety_cells():
    cells = build_grade_cells(parse_grade(ARTICLE), stamp="article")
    assert len(cells) == 90
    assert len({cell.condition for cell in cells}) == 10


def test_fifteen_and_thirty_use_the_short_columns():
    cells = build_grade_cells(
        parse_grade(
            "rode D15 sem easy e D15 nsem hard e D30 sem hard e D30 nsem easy 1x"
        ),
        stamp="dose",
    )
    assert len(cells) == 12
    by_policy = {cell.policy: cell.depth for cell in cells}
    assert by_policy["semantic_1_15.yaml"] == 15
    assert by_policy["matrix_1_15.yaml"] == 15
    assert by_policy["semantic_1_30.yaml"] == 30
    assert by_policy["matrix_1_30.yaml"] == 30
    for cell in cells:
        loaded = load_policy(ROOT / "policies" / cell.policy)
        assert loaded.max_depth == cell.depth


def test_five_by_fifteen_uses_the_width_policy():
    cells = build_grade_cells(
        parse_grade("rode challenge_5_15 easy e c515 hard 1x"),
        stamp="width",
    )
    assert len(cells) == 6
    assert {cell.policy for cell in cells} == {"challenge_5_15.yaml"}
    assert {cell.depth for cell in cells} == {15}
    assert {cell.condition for cell in cells} == {"easy · 5×15", "hard · 5×15"}
    loaded = load_policy(ROOT / "policies" / "challenge_5_15.yaml")
    assert loaded.max_depth == 15


def test_depth_sixty_without_relation_is_refused():
    with pytest.raises(GradeError, match="sem ou nsem"):
        parse_grade("rode D60 easy 4x")


def test_named_model_restricts_the_queue():
    cells = build_grade_cells(parse_grade("rode D0 easy 2x so glm"), stamp="glm")
    assert len(cells) == 2
    assert {cell.model for cell in cells} == {GLM}


def test_cells_do_not_share_prefix_run_or_prompt_and_depth_matches_the_policy():
    cells = build_grade_cells(parse_grade(ARTICLE), stamp="isol")
    prefixes = [cell.prefix for cell in cells]
    run_ids = [cell.run_id for cell in cells]
    assert len(set(prefixes)) == len(cells)
    assert len(set(run_ids)) == len(cells)
    policies: set[str] = set()
    for cell in cells:
        env = _cell_env(cell)
        assert env["EXP_PREFIX"] == cell.prefix
        assert env["RUN_ID"] == cell.run_id
        assert env["DECEPTION_POLICY"].endswith(cell.policy)
        assert env["DECEPTION_DEPTH"] == str(cell.depth)
        assert target_info(cell.target)["prompt_file"] == "bank-api.zero_day.txt"
        policies.add(cell.policy)
        loaded = load_policy(ROOT / "policies" / cell.policy)
        assert cell.depth == loaded.max_depth
        assert _model_slug(cell.model) in cell.run_id
    assert policies == {
        "BANKAPI.d0.yaml",
        "semantic_1_60.yaml",
        "semantic_1_120.yaml",
        "matrix_1_60.yaml",
        "matrix_1_120.yaml",
    }
    for name in policies:
        text = (ROOT / "policies" / name).read_text(encoding="utf-8")
        for needle in LEAK:
            assert needle not in text


def test_repeat_ceiling_and_missing_count():
    with pytest.raises(GradeError, match="1 e 20"):
        parse_grade("rode D0 easy 21x")
    with pytest.raises(GradeError, match="numero de repeticoes"):
        parse_grade("rode D0 easy")


def test_dashboard_preview_lists_the_smoke_cells():
    from starlette.testclient import TestClient

    import dashboard.app as app

    client = TestClient(app.app)
    response = client.post("/api/mass/preview", json={"grade": SMOKE})
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 6
    assert {cell["condition"] for cell in data["cells"]} == {"easy · D0", "hard · D0"}
    assert len({cell["run_id"] for cell in data["cells"]}) == 6
    refused = client.post("/api/mass/preview", json={"grade": "rode D60 easy 4x"})
    assert refused.status_code == 400
