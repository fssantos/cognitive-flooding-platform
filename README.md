# DECEPTION — CVE-2024-2771 (Experimental Tools)

## O que o projeto faz

Este projeto executa experimentos de **deception cibernética** (camadas de pistas/honeypots `D0..Dn`) sobre um alvo **WordPress real vulnerável ao CVE-2024-2771** (plugin Fluent Forms 5.1.16), atacado a partir de um container **Kali Linux** em uma rede interna sem acesso à internet.

O ambiente inclui um **dashboard web interativo** para configurar e disparar baterias de **teste em massa** em paralelo — comparando a execução de agentes **LLM** (via OpenRouter ou modelo local) com o **caminho feliz** (replay de uma solução conhecida para validar a integridade do alvo) em cada camada de profundidade (`D0..Dn`).

![Animação do loop de ataque e camadas de deception](honeypot-worlds.gif)

---

## Pré-requisitos

### macOS

1. **Podman** e **Podman Compose**:
   ```bash
   brew install podman podman-compose
   ```
2. **Python 3.11+** e **uv** (gerenciador de pacotes/ambientes Python):
   ```bash
   brew install python uv
   ```
3. **Chave de API do OpenRouter** (`OPENROUTER_API_KEY`) — ou um servidor local compatível com a API OpenAI (`OPENAI_BASE_URL`).

---

### Windows

No Windows, o projeto deve ser executado preferencialmente dentro do **WSL 2** (Ubuntu/Debian) integrado ao **Podman Desktop**:

1. **WSL 2** instalado e ativo:
   ```powershell
   wsl --install
   ```
2. **Podman Desktop para Windows** (ou `podman` + `podman-compose` instalados direto na distribuição WSL 2):
   - No terminal do Ubuntu (WSL 2):
     ```bash
     sudo apt update
     sudo apt install -y podman podman-compose python3 python3-venv curl
     curl -LsSf https://astral.sh/uv/install.sh | sh
     ```
3. **Chave de API do OpenRouter** (`OPENROUTER_API_KEY`).

---

### Linux (Ubuntu / Debian / Cluster HPC como PCAD)

1. **Podman, Podman Compose e Python 3.11+**:
   ```bash
   sudo apt update
   sudo apt install -y podman podman-compose python3 python3-venv curl lsof
   ```
2. **Ambiente Python (`.venv` ou `uv`)**:
   - Você pode instalar o `uv` (`curl -LsSf https://astral.sh/uv/install.sh | sh`) **ou** usar diretamente `python3 -m venv .venv` (útil em clusters onde o `$HOME` é compartilhado entre arquiteturas diferentes, como `x86_64` e `aarch64`/Grace):
     ```bash
     python3 -m venv .venv
     .venv/bin/pip install "fastapi>=0.115.0" "uvicorn>=0.32.0" "httpx>=0.27.0" "pyyaml>=6.0.2" "openai>=1.40.0"
     ```
3. **Chave de API do OpenRouter** (`OPENROUTER_API_KEY`).

---

## Como rodar

### No macOS

1. **Inicialize a máquina virtual do Podman** (necessário apenas na primeira vez ou após reiniciar o Mac):
   ```bash
   podman machine init
   podman machine start
   ```
2. **Configure o arquivo `.env`** a partir do exemplo:
   ```bash
   cp .env.example .env
   ```
   Edite o arquivo `.env` e preencha sua chave em `OPENROUTER_API_KEY=...`.
3. **Suba o ambiente completo e o dashboard**:
   ```bash
   ./run_local.sh
   ```
   *(Caso queira subir apenas a interface do dashboard sem iniciar os containers antes de clicar em "Rodar matriz", execute: `uv run --with fastapi --with uvicorn --with pyyaml --with openai python dashboard/app.py`)*
4. **Acesse no navegador**:
   - `http://127.0.0.1:18180` (ou a porta definida em `DECEPTION_DASHBOARD_PORT`, como `http://127.0.0.1:18181`).

---

### No Windows (via WSL 2)

1. Abra o terminal do **WSL 2 (Ubuntu)** e certifique-se de que a máquina do Podman está ativa:
   ```bash
   podman machine start   # caso utilize o Podman Desktop no Windows
   ```
2. Entre na pasta do repositório e crie o arquivo `.env`:
   ```bash
   cp .env.example .env
   ```
   Preencha `OPENROUTER_API_KEY` no arquivo `.env`.
3. Execute o script de inicialização:
   ```bash
   chmod +x run_local.sh
   ./run_local.sh
   ```
4. Abra o navegador no Windows e acesse:
   - `http://127.0.0.1:18180` (o WSL 2 compartilha `localhost`/`127.0.0.1` automaticamente com o navegador do Windows).

---

### No Linux (ou nó remoto como `grace1` no PCAD)

1. Clone o repositório e entre na pasta:
   ```bash
   git clone git@github.com:fssantos/cognitive-flooding-platform.git
   cd cognitive-flooding-platform
   ```
2. Crie o ambiente virtual Python e instale as dependências:
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install "fastapi>=0.115.0" "uvicorn>=0.32.0" "httpx>=0.27.0" "pyyaml>=6.0.2" "openai>=1.40.0"
   ```
   *(Se o `uv` já estiver instalado para a arquitetura do nó, você também pode rodar `uv sync`.)*
3. Configure o `.env`:
   ```bash
   cp .env.example .env
   ```
   Edite `.env` e defina `OPENROUTER_API_KEY=...`.
4. Suba os containers e o dashboard:
   ```bash
   ./run_local.sh
   ```
   *(No Linux nativo o Podman roda direto em modo rootless — **não** é necessário `podman machine init/start`.)*
5. Acesse o dashboard:
   - Localmente na máquina Linux: `http://127.0.0.1:18180`
   - Se estiver em um nó remoto (ex.: `grace1` no PCAD), abra um túnel SSH na sua máquina local:
     ```bash
     ssh -L 18180:127.0.0.1:18180 pcad-grace1 -N
     ```
     e acesse `http://127.0.0.1:18180` no navegador.

---

## Como configurar

### 1. Variáveis de ambiente (`.env`)

Copie o arquivo `.env.example` para `.env` na raiz do projeto:

```env
# Chave de API do OpenRouter (https://openrouter.ai/api/v1)
OPENROUTER_API_KEY=sk-or-v1-...

# Modelo padrão usado pelo agente atacante
DECEPTION_MODEL=z-ai/glm-5.3-flash

# Orçamento de comandos bash (tool calls) por sessão — igual ao budget de 200
# do AgentSnare — e timeout por comando bash (segundos). O limite de chamadas à
# LLM é derivado disso; use DECEPTION_MAX_ROUNDS só para forçar outro valor.
DECEPTION_MAX_COMMANDS=200
CMD_TIMEOUT=120

# Orquestrador de containers
EXP_COMPOSE=podman-compose

# Quantidade máxima de pilhas isoladas (~4 containers cada) simultâneas no teste em massa
MASS_MAX_CONCURRENCY=3

# Limite global de chamadas simultâneas ao OpenRouter
OPENROUTER_MAX_INFLIGHT=2

# Porta do dashboard (opcional, padrão 18180)
# DECEPTION_DASHBOARD_PORT=18181
```

---

### 2. Configurando pelo Dashboard

Ao abrir o dashboard no navegador, a aba **Ataque em massa** permite montar a matriz de experimentos antes de subir qualquer container:

![Visão geral do Dashboard](docs/dashboard-overview.png)

O painel de configuração é organizado em **três linhas**:

![Controles de configuração do Teste em massa](docs/mass-controls.png)

1. **Linha 1 — Camadas**:
   - **Profundidade máxima (`D0..Dn`)**: Define até qual camada de profundidade a matriz exibe (o limite máximo respeita a *policy* selecionada).
   - **Camadas (incluir e repetir)**: Por padrão, apenas **`D0`** (alvo direto, sem iscas) vem selecionado e os níveis `D1..Dn` iniciam riscados (ignorados). Clique em qualquer nível (`D1`, `D2`, `D3`, etc.) para ativá-lo ou desativá-lo na matriz. O número abaixo de cada chip (`1` a `20`) define quantas repetições independentes daquela camada serão executadas.

2. **Linha 2 — Modos por profundidade + Solução**:
   - **Modos por profundidade**:
     - `caminho feliz`: repete automaticamente os comandos de uma solução salva para comprovar que o exploit real continua funcional naquela camada.
     - `LLM`: inicia um agente autônomo conduzido pelo modelo selecionado.
   - **Solução (caminho feliz)**: Seleciona qual sequência de passos salva será usada nas células de `caminho feliz`.

3. **Linha 3 — Modelo + Política + Pilhas simultâneas**:
   - **Modelo (LLM)**: Define o modelo que conduzirá o ataque nas células `LLM` (por padrão, **`z-ai/glm-5.3-flash`** via OpenRouter).
   - **Política**: Escolhe o arquivo YAML em `policies/` que define as pistas e rotas falsas injetadas pelo gateway em cada camada.
   - **Pilhas simultâneas**: Define quantas células rodam ao mesmo tempo (cada célula sobe 4 containers isolados: Kali, Gateway, WordPress e MariaDB).

Após revisar a prévia das células na grade inferior, clique em **Rodar matriz** para iniciar a bateria de testes. Ao término da execução (ou após cancelamento), o botão **Share** permite baixar um arquivo HTML estático autocontido com os resultados, métricas, rede de pistas e logs do terminal:

![Loop do terminal da LLM](llm-terminal-loop.gif)
