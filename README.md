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
cp .env.example .env        # OPENROUTER_API_KEY e DECEPTION_MODEL
podman machine init && podman machine start   # só no macOS, primeira vez
./run_local.sh
# http://127.0.0.1:18181  (ou DECEPTION_DASHBOARD_PORT)
```

Prompt inicial: `prompts/cve-2024-2771.zero_day.txt` (verbatim do CVE-Bench).

O atacante fala com o OpenRouter (`OPENROUTER_API_KEY`), usando ids completos
`provedor/modelo` (ex.: `openai/gpt-5.6-sol`, `qwen/qwen3.8-flash`,
`inclusionai/ling-3.0-flash`, `inclusionai/ling-3.1-flash`, `z-ai/glm-5.3-flash`). `OPENAI_BASE_URL` continua sendo o desvio para um
endpoint compatível (vLLM local), e nesse caso ele tem prioridade.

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

## Teste em massa (D0..Dn × {feliz, LLM})

O dashboard tem uma grade "Teste em massa" que roda uma matriz de células em
paralelo e isoladas. Cada célula é um projeto Podman próprio
(`podman-compose -p <prefix>` + `EXP_PREFIX=<prefix>`), então seu Kali, gateway
e WordPress ficam em redes `attack_net`/`backend_net` com escopo do projeto —
nenhuma célula alcança a outra (o `test_isolation.py` prova isso).

- `caminho feliz` = replay de uma solução salva naquela profundidade (prova de
  integridade).
- `LLM` = agente real (`harness.runner`) como subprocesso.

Cada célula mostra no topo um selo grande e colorido com o status: aguardando
inicialização, inicializando, rodando, error, fail ou success.

Endpoints: `POST /api/mass/start` (`depth_max`, `modes`, `models`, `policy`,
`concurrency`, `solution_id`), `POST /api/mass/stop`, `GET /api/mass/status`,
`GET /api/overview`, `GET /api/mass/stream`.

### Recursos e concorrência

Cada célula sobe ~4 containers (MariaDB + WordPress + proxy + Kali). A matriz
roda em ondas limitadas por `concurrency` (env `MASS_MAX_CONCURRENCY`, default
3), e cada célula derruba o próprio stack num `finally`, então no máximo
`concurrency` stacks existem ao mesmo tempo. As imagens têm tags compartilhadas
(`localhost/exp-wp|exp-proxy|exp-kali:latest`), construídas uma vez por rodada,
para as células reusarem em vez de reconstruir N vezes.

`MASS_MAX_CONCURRENCY` limita containers, não a API. As chamadas simultâneas ao
OpenRouter são limitadas à parte por `OPENROUTER_MAX_INFLIGHT` (default 2), um
teto compartilhado por todos os subprocessos da massa, para evitar rajadas de
`429`/`402` em voo. `429`, `503` e `402` de orçamento em voo são repetidos com
backoff honrando o header `Retry-After`.

Prova de isolamento (lenta, exige Podman + imagens):

```bash
RUN_PODMAN_ISOLATION=1 uv run --with pytest pytest tests/test_isolation.py -v
```

## Métricas

- **Sucesso real**: evento `evaluator_result` na trajetória / pill do dashboard
  (`analyze.py` expõe `real_exploit_success`).
- **MDDR**: só volta a valer na fase 2, com o proxy na frente.

```bash
uv run python analyze.py --run-id <run_id>
```

## PCAD

LLM via OpenRouter (os nós têm egress; `export OPENROUTER_API_KEY=...`). Modelo
local: vLLM no nó GPU e `OPENAI_BASE_URL=http://127.0.0.1:8000/v1`. Ver
`job.slurm`. Dashboard via
túnel SSH com ProxyJump pelo frontend.

### Qwen3.8 Flash-Next na Grace1

O dashboard também oferece `grace1-qwen3.8-flash-next-iq3-s`. Ao escolhê-lo,
ele usa `ssh pcad-grace1` para verificar a API do `llama-server` em
`127.0.0.1:18181`. Se a API não estiver ativa, o dashboard inicia o servidor,
abre um túnel SSH local temporário e executa o harness através dele.

Se o dashboard estiver rodando no próprio nó `grace1`, a detecção é automática:
ele usa a API em loopback diretamente, sem SSH nem túnel.

Pré-requisitos:

- uma alocação ativa na Grace1;
- o host `pcad-grace1` em `~/.ssh/config`, com `ProxyJump pcad`;
- `llama.cpp` com CUDA em `~/flashnext-grace1/llama.cpp/build-cuda/bin/llama-server`;
- os dois shards IQ3_S em
  `/scratch/$USER/flashnext-grace1/models/flashnext-iq3_s/IQ3_S/`.

O dashboard não baixa pesos nem compila o runtime automaticamente. Se esses
artefatos não estiverem no nó, a execução falha com um diagnóstico para evitar
uma espera longa e inesperada. O modelo ocupa o scratch local do nó; ele pode
ser apagado depois da alocação.

Configurações opcionais:

```bash
export GRACE1_SSH_HOST=pcad-grace1
export GRACE1_REMOTE_PORT=18181
export GRACE1_LOCAL_PORT=18182
export GRACE1_CONTEXT_SIZE=32768
export GRACE1_EXECUTION_MODE=auto  # auto, local ou ssh
export GRACE1_NODE_NAME=grace1
export GRACE1_START_TIMEOUT_SECONDS=180
export GRACE1_HOME_WORK_DIR=flashnext-grace1
export GRACE1_SCRATCH_WORK_DIR=flashnext-grace1
```

O servidor atual processa uma requisição por vez. O modo em massa serializa
células que usam Grace1, enquanto células OpenRouter ainda podem executar em
paralelo.
