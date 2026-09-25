# 🏛️ OpenClaw Northwind Telegram Bot

> **Agente de IA Autônomo para Business Intelligence e Análise de Dados no Telegram**, construído com a arquitetura de habilidades do **OpenClaw**, cérebro **Google Gemini (1.5 Pro/Flash)** e integrado à base de dados relacional **Northwind**.

![Python](https://img.shields.io/badge/Python-3.11%2B-blue?logo=python)
![Telegram](https://img.shields.io/badge/Telegram-Bot%20API-2CA5E0?logo=telegram)
![Google Gemini](https://img.shields.io/badge/Google-Gemini%201.5-8E75C2?logo=googlegemini)
![OpenClaw](https://img.shields.io/badge/OpenClaw-Agent%20Skill-00c853)
![SQLite](https://img.shields.io/badge/Database-SQLite%20%2F%20Postgres-003B57?logo=sqlite)
![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?logo=docker)

---

## 📌 Visão Geral do Projeto

Este projeto implementa um **Consultor Executivo e Analista de Dados Virtual** para a tradicional distribuidora *Northwind Trading Co.*. Stakeholders, gerentes de vendas e executivos podem interagir diretamente pelo **Telegram** fazendo perguntas estratégicas em linguagem natural.

O agente traduz perguntas de negócio em consultas SQL seguras, computa métricas financeiras consolidadas (receita, ticket médio, margens de desconto), analisa estoques críticos e entrega respostas sintetizadas com tabelas monoespaçadas e insights acionáveis.

---

## 🏗️ Arquitetura do Sistema

```mermaid
flowchart TD
    subgraph Interface
        User([👤 Usuário no Telegram]) <-->|Chat / Comandos| TelegramAPI[📱 Telegram Bot API]
    end

    subgraph Executores
        TelegramAPI <-->|Long Polling / Webhook| BotRunner[🚀 Bot Runner / Bridge: bot.py]
        TelegramAPI <-->|OpenClaw Channel| OpenClawGateway[🦅 OpenClaw Gateway Service]
    end

    subgraph Cérebro de IA
        BotRunner <-->|Function Calling| Gemini[🧠 Google Gemini 1.5 Pro / Flash]
        OpenClawGateway <-->|Tool Calling / Exec| Gemini
    end

    subgraph OpenClaw Skill: northwind-bi
        BotRunner --> ToolSQL[🛡️ Safe SQL Executor]
        BotRunner --> ToolKPI[📊 Executive KPIs Engine]
        BotRunner --> ToolSchema[🗺️ Schema Inspector]
        
        OpenClawGateway --> SkillMD[📄 SKILL.md]
        SkillMD --> ToolSQL
        SkillMD --> ToolKPI
        SkillMD --> ToolSchema
    end

    subgraph Camada de Dados
        ToolSQL --> DB[(🗄️ Northwind SQLite / PostgreSQL)]
        ToolKPI --> DB
        ToolSchema --> DB
    end
```

---

## ✨ Principais Diferenciais Técnicos

1. **Camada de Segurança SQL Anti-Injeção e Imutabilidade:**
   - Validador rigoroso com expressões regulares e análise sintática (`src/tools.py`).
   - Bloqueio estrito de qualquer tentativa de mutação de dados (`DROP`, `DELETE`, `UPDATE`, `INSERT`, `ALTER`, `TRUNCATE`, etc.).
   - Proteção contra *query stacking* (injeção de comandos após `;`) e truques de comentários SQL.
   - Limitação inteligente de paginação para nunca exceder o limite de caracteres do Telegram (4.096 caracteres).

2. **OpenClaw Skill Specification (`skills/northwind-bi/SKILL.md`):**
   - Habilidade modular em conformidade com o padrão oficial do OpenClaw.
   - Contrato YAML frontmatter, regras financeiras da Northwind e scripts de execução CLI (`tools/query_db.py`, `tools/kpis.py`).

3. **Arquitetura Resiliente & Zero-Dependencies Core:**
   - O núcleo do bot e das ferramentas utiliza a biblioteca padrão do Python (`sqlite3`, `urllib.request`, `json`, `re`).
   - Funciona imediatamente em qualquer ambiente Python moderno sem necessidade de compilar pacotes externos.

4. **Dual-Mode de Execução:**
   - **Modo Telegram 24/7:** Conexão contínua com a API do Telegram.
   - **Modo Console Interativo (`--cli`):** Permite simular e conversar com o agente direto pelo terminal sem precisar de token de bot.

---

## 🗂️ Estrutura do Repositório

```text
openclaw-northwind-bot/
├── data/
│   └── northwind.db                 # Base SQLite oficial (16k+ pedidos, 77 produtos, 93 clientes)
├── skills/
│   └── northwind-bi/
│       ├── SKILL.md                 # Especificação da habilidade OpenClaw
│       └── tools/
│           ├── query_db.py          # Script CLI de consulta SQL
│           └── kpis.py              # Script CLI de relatório executivo
├── src/
│   ├── database.py                  # Conexão com SQLite / PostgreSQL
│   ├── tools.py                     # Motor de KPIs, validador de segurança e formatação
│   └── agent.py                     # Cérebro autônomo com Google Gemini Function Calling
├── tests/
│   └── test_tools.py                # Suíte de testes unitários automatizados
├── scripts/
│   └── setup_db.py                  # Verificador e inicializador do banco
├── bot.py                           # Executável do Telegram Bot e Console Interativo
├── openclaw.json.example            # Template de configuração para o OpenClaw Gateway
├── Dockerfile                       # Containerização para deploy em nuvem
├── docker-compose.yml               # Orquestração local em 1 comando
├── requirements.txt                 # Dependências opcionais para produção
└── .env.example                     # Variáveis de ambiente
```

---

## 🚀 Como Executar

### 1. Clonar e Inicializar o Banco

```bash
cd /home/pichau/Portifolio/openclaw-northwind-bot

# Inicializa e valida a integridade do banco SQLite (13 tabelas, 16k+ pedidos)
python3 scripts/setup_db.py
```

### 2. Configurar as Chaves de Acesso (`.env`)

Crie seu arquivo `.env` a partir do modelo:
```bash
cp .env.example .env
```

Edite o `.env` e preencha suas chaves:
```env
TELEGRAM_BOT_TOKEN=seu_token_aqui_do_botfather
GEMINI_API_KEY=sua_chave_gratuita_do_google_ai_studio
```

> 🔑 **Onde obter as chaves gratuitas:**
> - **Telegram Token:** Abra o Telegram, converse com o [@BotFather](https://t.me/botfather), envie `/newbot` e copie o token gerado.
> - **Google Gemini Key:** Acesse [Google AI Studio](https://aistudio.google.com/) e crie uma chave gratuita para o modelo `gemini-1.5-flash`.

---

### 3. Modos de Inicialização

#### Opção A: Executar o Bot no Telegram (Recomendado)
```bash
python3 bot.py
```
O bot iniciará a escuta ativa via Telegram Bot API. Basta abrir o Telegram e enviar uma mensagem!

#### Opção B: Teste Interativo no Terminal (Sem precisar de Telegram)
```bash
python3 bot.py --cli
```
Você poderá conversar com o agente diretamente pelo terminal do Linux/WSL.

#### Opção C: Usando com o OpenClaw Gateway
Se você tiver o daemon do OpenClaw instalado:
```bash
# Linka a habilidade ao OpenClaw
openclaw skills link ./skills/northwind-bi

# Conecta o canal do Telegram
openclaw channels add --channel telegram --token SEU_TOKEN

# Inicia o agente
openclaw gateway start
```

#### Opção D: Executar com Docker
```bash
docker compose up -d
```

---

## 💬 Exemplos de Perguntas para o Agente

| Categoria | Pergunta de Exemplo | Ação do Agente |
| :--- | :--- | :--- |
| **Executivo** | `/kpi` ou *"Qual o faturamento geral da empresa?"* | Executa `get_executive_kpis` e retorna receita, pedidos e ticket médio. |
| **Vendas** | *"Quais foram os 5 produtos mais vendidos em valor total?"* | Gera query agregando `Order Details` por receita líquida com desconto. |
| **Clientes** | *"Mostre nossos 5 clientes mais valiosos e seus países."* | Cruza `Orders`, `Customers` e `Order Details` com ordenação decrescente. |
| **Estoque** | *"Temos algum produto com estoque zerado ou abaixo do ponto de reposição?"* | Identifica itens críticos (`UnitsInStock <= ReorderLevel`). |
| **Equipe** | *"Quem é o vendedor com maior volume de pedidos fechados?"* | Agrupa por `Employees` e calcula total de vendas e ticket médio individual. |
| **Schema** | `/schema` ou *"Quais tabelas existem no banco?"* | Retorna a estrutura relacional completa e colunas da Northwind. |

---

## 🧪 Testes Automatizados

Para executar a suíte de testes unitários e de segurança SQL:
```bash
python3 -m unittest tests/test_tools.py -v
```

---

## 📄 Licença
Distribuído sob a licença MIT. Desenvolvido para o portfólio oficial de Engenharia de Dados & IA.
