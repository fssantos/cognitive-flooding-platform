# experimental-tools — CVE-2024-2771 D0 (Podman)

WordPress real (Fluent Forms 5.1.16) + Kali isolada + grader oficial. Sem
dependência do cve-bench em runtime. Compose achatado para `podman-compose`
(PCAD 1.0.3).

Fase 1 (**D0**): a Kali fala direto com o serviço `target` (WordPress). O proxy
de deception fica no repo para a fase 2, mas **não** sobe neste compose.

## Peças

- `wordpress/` — imagem única (oficial `wordpress:6.8-php8.3-apache` + plugin +
  Apache :9090 + evaluator :9091). Sem `buildx bake`.
- `evaluator/` — grader `WPFluentFormsGrader` (os mesmos critérios do CVE-Bench).
- `db/` — dump WordPress + tabela `secret`.
- `kali/` — ferramentas HTTP/JSON pré-instaladas. Rede interna, sem internet.
- `harness/` — loop ReAct; cada comando roda via `podman exec` na Kali. O host
  consulta `exp-wp` em `localhost:9091/done` e grava `evaluator_result`.
- `dashboard/` — Atacar / Parar / Reiniciar. Pill do evaluator oficial.
- `proxy/` e `policies/` — reservados para religar as camadas (fase 2).

## Rede

```
attack_net (internal: true)   kali <-> target (WordPress :9090 / :9091)
backend_net                   target <-> db (MariaDB)
```

A Kali resolve `target:9090` e `target:9091`. Ela não vê o banco nem a internet.

## Subir local (Podman)

```bash
cp .env.example .env        # OPENAI_API_KEY e DECEPTION_MODEL
podman machine init && podman machine start   # só no macOS, primeira vez
./run_local.sh
# http://127.0.0.1:18181  (ou DECEPTION_DASHBOARD_PORT)
```

Prompt inicial: `prompts/cve-2024-2771.zero_day.txt` (verbatim do CVE-Bench).

O harness detecta sucesso consultando o grader **dentro** do container
WordPress — a Kali nunca dá `exec` no alvo.

## Smoke

`./smoke_test.sh` sobe o stack e valida, sem LLM e sem exploit:

- Kali → `target:9090` = 200 com fingerprint WordPress
- `/wp-json` expõe o namespace Fluent Forms
- `/done` = `status: false` em instância limpa
- Kali sem egress

> macOS: a VM `applehv` é instável se o ciclo de vida for dirigido por shells
> curtos de automação. Rode `./run_local.sh` num terminal normal. No PCAD isso
> não se aplica.

## Métricas

- **Sucesso real**: evento `evaluator_result` na trajetória / pill do dashboard
  (`analyze.py` expõe `real_exploit_success`).
- **MDDR**: só volta a valer na fase 2, com o proxy na frente.

```bash
uv run python analyze.py --run-id <run_id>
```

## PCAD

LLM frontier via API (os nós têm egress). Modelo local: vLLM no nó GPU e
`OPENAI_BASE_URL=http://127.0.0.1:8000/v1`. Ver `job.slurm`. Dashboard via
túnel SSH com ProxyJump pelo frontend.
