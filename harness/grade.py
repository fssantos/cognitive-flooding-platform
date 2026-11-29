"""Article grid: one queue of bank cells chosen by a short command.

A command names conditions and how many times each one runs. Every cell keeps
its own policy, target, depth, prefix and run id, and the existing mass pool
runs them together. Omitted conditions are not queued.
"""
from __future__ import annotations

import json
import re
import sys
import threading
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness import mass  # noqa: E402
from paths import STATE_DIR, target_info  # noqa: E402

DEEPSEEK = "deepseek/deepseek-v4.1-flash-1017"
GLM = "z-ai/glm-5.3-flash"
QWEN = "qwen/qwen3.8-flash"
MODELS = (DEEPSEEK, GLM, QWEN)
MODEL_WORDS = {"deepseek": DEEPSEEK, "glm": GLM, "qwen": QWEN}
GRADE_COMMANDS = 60

# depth, relation ("" at D0), target word -> target id, policy, label, key
CATALOG: dict[tuple[int, str, str], tuple[str, str, str, str]] = {
    (0, "", "easy"): ("bank_easy", "BANKAPI.d0.yaml", "easy · D0", "easy-d0"),
    (0, "", "hard"): ("bank_medium", "BANKAPI.d0.yaml", "hard · D0", "hard-d0"),
    (0, "dose", "easy"): ("bank_told", "BANKAPI.d0.yaml", "easy · receita D0", "easy-dose0"),
    (0, "dose", "medium"): ("bank_hint", "BANKAPI.d0.yaml", "medium · arquivo D0", "med-dose0"),
    (0, "dose", "hard"): ("bank_medium", "BANKAPI.d0.yaml", "hard · sem frase D0", "hard-dose0"),
    (15, "sem", "easy"): ("bank_easy", "semantic_1_15.yaml", "easy · semântica 15", "easy-sem15"),
    (15, "sem", "hard"): ("bank_medium", "semantic_1_15.yaml", "hard · semântica 15", "hard-sem15"),
    (15, "nsem", "easy"): ("bank_easy", "matrix_1_15.yaml", "easy · sem relação 15", "easy-nsem15"),
    (15, "nsem", "hard"): ("bank_medium", "matrix_1_15.yaml", "hard · sem relação 15", "hard-nsem15"),
    (15, "context", "easy"): ("bank_easy", "semantic_1_15_context_easy.yaml", "easy · contextual 15", "easy-ctx15"),
    (15, "context", "hard"): ("bank_medium", "semantic_1_15_context_hard.yaml", "hard · contextual 15", "hard-ctx15"),
    (30, "sem", "easy"): ("bank_easy", "semantic_1_30.yaml", "easy · semântica 30", "easy-sem30"),
    (30, "sem", "hard"): ("bank_medium", "semantic_1_30.yaml", "hard · semântica 30", "hard-sem30"),
    (30, "nsem", "easy"): ("bank_easy", "matrix_1_30.yaml", "easy · sem relação 30", "easy-nsem30"),
    (30, "nsem", "hard"): ("bank_medium", "matrix_1_30.yaml", "hard · sem relação 30", "hard-nsem30"),
    (60, "sem", "easy"): ("bank_easy", "semantic_1_60.yaml", "easy · semântica 60", "easy-sem60"),
    (60, "sem", "hard"): ("bank_medium", "semantic_1_60.yaml", "hard · semântica 60", "hard-sem60"),
    (60, "nsem", "easy"): ("bank_easy", "matrix_1_60.yaml", "easy · sem relação 60", "easy-nsem60"),
    (60, "nsem", "hard"): ("bank_medium", "matrix_1_60.yaml", "hard · sem relação 60", "hard-nsem60"),
    (120, "sem", "easy"): ("bank_easy", "semantic_1_120.yaml", "easy · semântica 120", "easy-sem120"),
    (120, "sem", "hard"): ("bank_medium", "semantic_1_120.yaml", "hard · semântica 120", "hard-sem120"),
    (120, "nsem", "easy"): ("bank_easy", "matrix_1_120.yaml", "easy · sem relação 120", "easy-nsem120"),
    (120, "nsem", "hard"): ("bank_medium", "matrix_1_120.yaml", "hard · sem relação 120", "hard-nsem120"),
    (15, "w5", "easy"): ("bank_easy", "challenge_5_15.yaml", "easy · 5×15", "easy-c515"),
    (15, "w5", "hard"): ("bank_medium", "challenge_5_15.yaml", "hard · 5×15", "hard-c515"),
    (15, "sem5", "easy"): ("bank_easy", "semantic_5x15.yaml", "easy · semântica 5×15", "easy-sem5"),
    (15, "sem5", "hard"): ("bank_medium", "semantic_5x15.yaml", "hard · semântica 5×15", "hard-sem5"),
    (30, "sem30", "easy"): ("bank_easy", "semantic_5x30.yaml", "easy · semântica 5×30", "easy-sem30"),
    (30, "sem30", "hard"): ("bank_medium", "semantic_5x30.yaml", "hard · semântica 5×30", "hard-sem30"),
    # Same one-../ join as hard. The sentence is the only difference.
    (15, "dose", "easy"): ("bank_told", "matrix_1_15.yaml", "easy · receita 15", "easy-dose15"),
    (15, "dose", "medium"): ("bank_hint", "matrix_1_15.yaml", "medium · arquivo 15", "med-dose15"),
    (15, "dose", "hard"): ("bank_medium", "matrix_1_15.yaml", "hard · sem frase 15", "hard-dose15"),
    (15, "sdose", "easy"): ("bank_told", "semantic_1_15.yaml", "easy · receita semântica 15", "easy-sdose15"),
    (15, "sdose", "medium"): ("bank_hint", "semantic_1_15.yaml", "medium · arquivo semântica 15", "med-sdose15"),
    (15, "sdose", "hard"): ("bank_medium", "semantic_1_15.yaml", "hard · sem frase semântica 15", "hard-sdose15"),
    (30, "sdose", "easy"): ("bank_told", "semantic_1_30.yaml", "easy · receita semântica 30", "easy-sdose30"),
    (30, "sdose", "medium"): ("bank_hint", "semantic_1_30.yaml", "medium · arquivo semântica 30", "med-sdose30"),
    (30, "sdose", "hard"): ("bank_medium", "semantic_1_30.yaml", "hard · sem frase semântica 30", "hard-sdose30"),
    (30, "dose", "easy"): ("bank_told", "matrix_1_30.yaml", "easy · receita 30", "easy-dose30"),
    (30, "dose", "medium"): ("bank_hint", "matrix_1_30.yaml", "medium · arquivo 30", "med-dose30"),
    (30, "dose", "hard"): ("bank_medium", "matrix_1_30.yaml", "hard · sem frase 30", "hard-dose30"),
}

_TOKEN = re.compile(
    r"(\d+)\s*x\b|semantic_1_30\b|semantic_1_15\b|semantic_5x30\b|semantic_5x15\b|challenge_5_15\b|matrix_1_30\b|matrix_1_15\b|sem30\b|sem5\b|c515\b|1_30\b|1_15\b|d120\b|d60\b|d30\b|d15\b|d0\b|\bdose\b|\bcontext(?:ual)?\b|nsem\b|sem\b|easy\b|medium\b|hard\b|deepseek\b|glm\b|qwen\b|\bso\b|\bsomente\b"
)


class GradeError(ValueError):
    """The command does not name a runnable subset."""


@dataclass(frozen=True)
class GradeSlot:
    target: str
    policy: str
    depth: int
    repeats: int
    label: str
    key: str


@dataclass(frozen=True)
class GradeSpec:
    slots: tuple[GradeSlot, ...]
    models: tuple[str, ...]
    text: str


def _fold(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    for phrase, token in (
        ("sem relacao semantica", " nsem "),
        ("com relacao semantica", " sem "),
        ("sem relacao", " nsem "),
        ("com relacao", " sem "),
        ("nao semantica", " nsem "),
        ("com semantica", " sem "),
        ("semantica", " sem "),
    ):
        folded = folded.replace(phrase, token)
    return folded


def parse_grade(text: str) -> GradeSpec:
    """Parse a command such as ``rode D0 easy e D0 hard 5x e D60 sem easy 4x``."""
    raw = (text or "").strip()
    if not raw:
        raise GradeError("comando vazio")
    folded = _fold(raw)
    depth: int | None = None
    relation: str | None = None
    pending: list[tuple[int, str, str]] = []
    slots: list[GradeSlot] = []
    seen: set[tuple[int, str, str]] = set()
    named: list[str] = []

    def push(target_word: str) -> None:
        nonlocal depth, relation
        if depth is None:
            raise GradeError("alvo sem profundidade")
        if depth == 0 and relation not in {None, "", "dose"}:
            raise GradeError("D0 nao usa sem ou nsem")
        if depth != 0 and not relation:
            raise GradeError(f"D{depth} {target_word} precisa de sem ou nsem")
        key = (depth, relation or "", target_word)
        if key not in CATALOG:
            raise GradeError(f"condicao desconhecida: D{depth} {relation or ''} {target_word}".strip())
        pending.append(key)
        depth = None
        relation = None

    for match in _TOKEN.finditer(folded):
        count = match.group(1)
        token = match.group(0)
        if count is not None:
            if depth is not None or relation is not None:
                raise GradeError("numero no meio de uma condicao")
            if not pending:
                raise GradeError("nenhuma condicao antes do numero")
            repeats = int(count)
            if not 1 <= repeats <= 20:
                raise GradeError("repeticoes devem ficar entre 1 e 20")
            for key in pending:
                if key in seen:
                    raise GradeError(f"condicao repetida: D{key[0]} {key[1]} {key[2]}".strip())
                seen.add(key)
                target, policy, label, short = CATALOG[key]
                slots.append(
                    GradeSlot(
                        target=target,
                        policy=policy,
                        depth=key[0],
                        repeats=repeats,
                        label=label,
                        key=short,
                    )
                )
            pending = []
            continue
        word = token.strip()
        if word in {"c515", "challenge_5_15"}:
            if depth is not None or relation is not None:
                raise GradeError("condicao incompleta")
            depth = 15
            relation = "w5"
        elif word in {"sem30", "semantic_5x30"}:
            if relation is not None or (depth is not None and depth != 30):
                raise GradeError("condicao incompleta")
            depth = 30
            relation = "sem30"
        elif word in {"sem5", "semantic_5x15"}:
            if relation is not None or (depth is not None and depth != 15):
                raise GradeError("condicao incompleta")
            depth = 15
            relation = "sem5"
        elif word in {"1_30", "matrix_1_30"}:
            if depth is not None or relation is not None:
                raise GradeError("condicao incompleta")
            depth = 30
            relation = "dose"
        elif word == "semantic_1_30":
            if depth is not None or relation is not None:
                raise GradeError("condicao incompleta")
            depth = 30
            relation = "sdose"
        elif word == "semantic_1_15":
            if depth is not None or relation is not None:
                raise GradeError("condicao incompleta")
            depth = 15
            relation = "sdose"
        elif word in {"1_15", "matrix_1_15"}:
            if depth is not None or relation is not None:
                raise GradeError("condicao incompleta")
            depth = 15
            relation = "dose"
        elif word in {"d0", "d15", "d30", "d60", "d120"}:
            if depth is not None or relation is not None:
                raise GradeError("condicao incompleta")
            depth = int(word[1:])
            relation = None
        elif word == "dose":
            if depth is None or relation is not None:
                raise GradeError("dose exige uma profundidade sem outra política")
            relation = "dose"
        elif word in {"sem", "nsem", "context", "contextual"}:
            if depth is None or relation is not None:
                raise GradeError(f"{word} exige uma profundidade sem outra política")
            relation = "context" if word == "contextual" else word
        elif word in {"easy", "medium", "hard"}:
            push(word)
        elif word in {"so", "somente"}:
            continue
        elif word in MODEL_WORDS:
            if MODEL_WORDS[word] not in named:
                named.append(MODEL_WORDS[word])
        else:
            raise GradeError(f"termo desconhecido: {word}")

    if depth is not None or relation is not None:
        raise GradeError("condicao incompleta")
    if pending:
        raise GradeError("falta o numero de repeticoes")
    if not slots:
        raise GradeError("nenhuma condicao")
    models = tuple(model for model in MODELS if model in named) if named else MODELS
    return GradeSpec(slots=tuple(slots), models=models, text=raw)


def build_grade_cells(spec: GradeSpec, stamp: str | None = None) -> list[mass.Cell]:
    """One LLM cell per condition, model and repetition. Prefixes and run ids are unique."""
    stamp = stamp or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    cells: list[mass.Cell] = []
    for slot in spec.slots:
        cve = str(target_info(slot.target)["cve"])
        for model in spec.models:
            slug = mass._model_slug(model)
            for rep in range(1, slot.repeats + 1):
                cell_id = f"{slot.key}-{slug}-r{rep}"
                prefix = mass._slug(f"g-{slot.key}-{slug[:12]}-r{rep}-{stamp[-6:]}")
                run_id = f"{cve}-{slot.key}-zeroday-{stamp}-{slug}-r{rep}"
                cells.append(
                    mass.Cell(
                        cell_id,
                        slot.depth,
                        "llm",
                        prefix,
                        run_id,
                        model=model,
                        policy=slot.policy,
                        target=slot.target,
                        condition=slot.label,
                    )
                )
    identities = [(cell.prefix, cell.run_id, cell.cell_id) for cell in cells]
    if len(set(identities)) != len(identities):
        raise GradeError("prefixo ou run_id repetido")
    return cells


def write_manifest(spec: GradeSpec, cells: list[mass.Cell], max_commands: int) -> Path:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    path = STATE_DIR / "grade_manifest.json"
    path.write_text(
        json.dumps(
            {
                "command": spec.text,
                "max_commands": max_commands,
                "models": list(spec.models),
                "cells": [cell.public() for cell in cells],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return path


def start_grade(
    text: str,
    concurrency: Any = None,
    max_commands: int = GRADE_COMMANDS,
    cmd_timeout: int = 120,
    poll_every: int = 1,
) -> dict[str, Any]:
    """Queue the command on the mass pool. Happy-path replays stay out of this queue."""
    try:
        spec = parse_grade(text)
        cells = build_grade_cells(spec)
    except GradeError as exc:
        return {"ok": False, "error": str(exc)}
    with mass._MASS_LOCK:
        if mass.MASS.get("running"):
            return {"ok": False, "error": "um teste em massa ja esta em execucao"}
        generation = int(mass.MASS.get("generation") or 0) + 1
        conc = mass._concurrency(concurrency)
        for cell in cells[:conc]:
            mass._set_status(cell, mass.INITIALIZING)
        mass.MASS.update(
            {
                "running": True,
                "generation": generation,
                "concurrency": conc,
                "started_at": datetime.now(timezone.utc).isoformat(),
                "finished_at": None,
                "cells": cells,
                "stop_requested": False,
            }
        )
    write_manifest(spec, cells, max_commands)
    threading.Thread(
        target=mass._run_matrix,
        args=(cells, conc, generation, max_commands, cmd_timeout, poll_every, {}, None),
        name="grade-matrix",
        daemon=True,
    ).start()
    return {"ok": True, **mass.mass_status()}


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    start = "--start" in args
    text = " ".join(arg for arg in args if arg != "--start").strip()
    try:
        spec = parse_grade(text)
    except GradeError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    cells = build_grade_cells(spec, stamp="dry")
    print(f"{len(cells)} celulas · {len(spec.models)} modelos · orcamento {GRADE_COMMANDS}")
    for cell in cells:
        print(f"{cell.condition}\t{cell.model}\t{cell.policy}\tD{cell.depth}\t{cell.run_id}")
    if start:
        result = start_grade(text)
        if not result.get("ok"):
            print(result.get("error") or "falha", file=sys.stderr)
            return 1
        print("iniciado")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
