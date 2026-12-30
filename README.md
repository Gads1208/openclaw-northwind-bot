# 🏛️ OpenClaw Northwind Telegram Bot

> **Agente de IA Autônomo para Business Intelligence e Análise de Dados no Telegram**, construído com o **Harness Cognitivo Gemini 4**, arquitetura de habilidades do **OpenClaw**, **Webhook 24/7 (Vercel / Render)** e integração segura à base relacional **Northwind**.

![Python](https://img.shields.io/badge/Python-3.11%2B-blue?logo=python)
![Telegram](https://img.shields.io/badge/Telegram-Webhook%20%2F%20Polling-2CA5E0?logo=telegram)
![Google Gemini](https://img.shields.io/badge/Google-Gemini%20Latest-8E75C2?logo=googlegemini)
![OpenClaw](https://img.shields.io/badge/OpenClaw-Agent%20Skill-00c853)
![SQLite](https://img.shields.io/badge/Database-SQLite%20%2F%20Postgres-003B57?logo=sqlite)
![Vercel](https://img.shields.io/badge/Deploy-Vercel%20%7C%20Render%20%7C%20Docker-000000?logo=vercel)

---

## 📌 Visão Geral do Projeto

Este projeto implementa um **Consultor Executivo e Analista de Dados Virtual** para a distribuidora *Northwind Trading Co.*. Gestores e analistas interagem diretamente pelo **Telegram** fazendo perguntas de negócios em linguagem natural.

O agente traduz perguntas em consultas SQL `SELECT` seguras, computa métricas financeiras consolidadas (receita líquida com desconto, ticket médio, rankings), monitora estoques críticos e garante resposta mesmo em caso de indisponibilidade temporária da API de IA (contingência determinística Nível 0).

---

## 🏗️ Arquitetura do Sistema

```mermaid
flowchart TD
    subgraph Interface
        User([👤 Usuário no Telegram]) <-->|Chat / Comandos| TelegramAPI[📱 Telegram Bot API]
    end

    subgraph Executores
        TelegramAPI <-->|HTTPS Webhook 24/7| VercelOrRender[🌐 Vercel Serverless / Render HTTP]
        TelegramAPI <-->|Long Polling Local| BotRunner[🚀 Bot Runner: bot.py]
    end

    subgraph Harness Cognitivo
        VercelOrRender --> Router[🧭 Roteador Gemini 4 + Circuit Breaker]
        BotRunner --> Router
        Router <-->|Function Calling + Fallback| Gemini[🧠 Google Gemini API]
        Router -->|Contingência Nível 0| Fallback[⚡ Resposta Determinística Local]
    end

    subgraph OpenClaw Skill: northwind-bi
        Router --> ToolSQL[🛡️ Safe SQL Executor]
        Router --> ToolKPI[📊 Executive KPIs Engine]
        Router --> ToolSchema[🗺️ Schema Inspector]
    end

    subgraph Camada de Dados
        ToolSQL --> DB[(🗄️ Northwind SQLite Read-Only / Postgres)]
        ToolKPI --> DB
        ToolSchema --> DB
    end
```

---

## ✨ Principais Diferenciais Técnicos

1. **Roteamento Cognitivo (Harness Gemini 4) & Resiliência de Modelos:**
   - **Downgrade by Default:** Comandos `/kpi` e `/schema` rodam em **Nível 0 (Zero-LLM)**; perguntas simples usam `gemini-4-hydrogen` (`gemini-flash-lite-latest`), agregações usam `gemini-4-neon` (`gemini-flash-latest`) e análises estratégicas usam `gemini-4-argon` (`gemini-pro-latest`).
   - **Circuit Breaker:** Se uma query SQL falhar, o agente escala automaticamente para o próximo tier com *Post-Tool Hint* corretivo.
   - **Fallback Multi-Modelo + Autodescoberta:** Em erros HTTP (`400`, `404`, `429`, `5xx`), testa a cadeia de modelos ativos e, se necessário, consulta `GET /v1beta/models`. Se toda a API externa estiver fora do ar ou sem cota, responde imediatamente com dados reais locais do banco Northwind (Contingência Nível 0).
   - **Isolamento por `chat_id` & Deduplicação:** Histórico isolado por conversa e proteção FIFO contra reprocessamento de `update_id`.

2. **Camada de Segurança SQL Anti-Injeção e Read-Only:**
   - Validador rigoroso (`src/tools.py`) que bloqueia DDL/DML (`DROP`, `DELETE`, `UPDATE`, `INSERT`, `ALTER`, `TRUNCATE`, etc.) e *query stacking* (`;`).
   - Conexão SQLite aberta em modo somente leitura (`mode=ro`), compatível com ambientes serverless read-only (bootstrap automático em `/tmp/northwind.db` na Vercel).
   - Fragmentação automática de mensagens acima de 4.000 caracteres para nunca violar o limite do Telegram (4.096 chars).

3. **Zero-Dependencies Core & Multi-Modo:**
   - Núcleo 100% biblioteca padrão do Python (`sqlite3`, `urllib.request`, `http.server`, `json`, `re`).
   - Suporte nativo a **Webhook 24/7 na Vercel (sem hibernar)**, **Webhook + `/health` no Render/Docker**, **Long Polling local** e **Console CLI (`--cli`)**.

---

## 🗂️ Estrutura do Repositório

```text
openclaw-northwind-bot/
├── api/
│   └── webhook.py                   # Serverless Function Vercel (GET /health | POST /webhook)
├── data/
│   └── northwind.db                 # Base SQLite oficial (baixada via setup_db.py ou bootstrap /tmp)
├── skills/
│   └── northwind-bi/
│       ├── SKILL.md                 # Especificação da habilidade OpenClaw
│       └── tools/
│           ├── query_db.py          # Script CLI de consulta SQL
│           └── kpis.py              # Script CLI de relatório executivo
├── src/
│   ├── database.py                  # Conexão SQLite read-only (com bootstrap /tmp) / PostgreSQL
│   ├── tools.py                     # Motor de KPIs, validador de segurança e formatação
│   └── agent.py                     # Harness Cognitivo Gemini com fallback multi-modelo
├── tests/
│   ├── test_tools.py                # Testes unitários de SQL, KPIs e roteamento Harness
│   └── test_bot_webhook.py          # Testes de Webhook HTTP, fallback, chunking e deduplicação
├── scripts/
│   └── setup_db.py                  # Verificador e inicializador do banco SQLite
├── bot.py                           # Runner principal (Webhook HTTP, Long Polling e --cli)
├── vercel.json                      # Rotas e configuração da Serverless Function na Vercel
├── render.yaml                      # Blueprint de deploy 24/7 no Render (Docker + /health)
├── Dockerfile                       # Containerização leve (Python 3.11-slim)
├── docker-compose.yml               # Orquestração local em 1 comando
└── .env.example                     # Template de variáveis de ambiente
```

---

## ☁️ Deploy 24/7 na Nuvem (Sem Depender do PC Ligado)

### Opção 1 (Recomendada): Vercel Serverless Webhook — Grátis e Sem Hibernar

A Vercel acorda a função `api/webhook.py` instantaneamente a cada mensagem enviada ao Telegram (sem o sleep de 15 minutos do plano gratuito do Render).

1. Acesse [vercel.com](https://vercel.com), clique em **Add New Project** e importe `Gads1208/openclaw-northwind-bot`.
2. Em **Environment Variables**, configure:
   - `TELEGRAM_BOT_TOKEN` = seu token do `@BotFather`
   - `GEMINI_API_KEY` = sua chave do Google AI Studio
   - `GEMINI_MODEL` = `gemini-flash-latest`
   - `TELEGRAM_WEBHOOK_SECRET` = uma senha aleatória (ex: `northwind_prod_2026_secret`)
3. Faça o **Deploy** e teste o health check em:
   `https://SEU-PROJETO.vercel.app/health`
4. Registre o Webhook no Telegram (execute 1 única vez no seu terminal):
   ```bash
   TELEGRAM_WEBHOOK_SECRET="mesma_senha_da_vercel" \
   python3 bot.py --set-webhook https://SEU-PROJETO.vercel.app/webhook
   ```
   Pronto! Seu bot responderá no Telegram 24h por dia mesmo com o computador desligado.

### Opção 2: Render Web Service (Docker + Auto-Webhook)

1. No [Render](https://render.com), crie um **Blueprint** apontando para este repositório (o arquivo `render.yaml` é detectado automaticamente).
2. Preencha `TELEGRAM_BOT_TOKEN` e `GEMINI_API_KEY` no painel do Render.
3. Ao subir, o `bot.py` detecta `RENDER_EXTERNAL_URL` automaticamente, inicia o servidor HTTP em `0.0.0.0:$PORT` (`/health` + `/webhook`) e registra o Webhook no Telegram.

---

## 🚀 Como Executar Localmente

### 1. Inicializar o Banco e Configurar `.env`

```bash
cd /home/pichau/Portifolio/openclaw-northwind-bot
python3 scripts/setup_db.py
cp .env.example .env
```

Preencha `TELEGRAM_BOT_TOKEN` e `GEMINI_API_KEY` no `.env`.

### 2. Modos de Execução Local

- **Telegram Long Polling** (limpa qualquer webhook anterior automaticamente para evitar `409 Conflict`):
  ```bash
  python3 bot.py
  ```
- **Servidor Webhook Local** (útil para testar com túnel HTTPS/ngrok):
  ```bash
  PORT=8080 python3 bot.py --webhook
  ```
- **Console Interativo no Terminal** (sem precisar de Telegram):
  ```bash
  python3 bot.py --cli
  ```
- **Gerenciar Webhook via CLI:**
  ```bash
  python3 bot.py --set-webhook https://SEU-DOMINIO/webhook
  python3 bot.py --delete-webhook
  ```
- **Docker Compose:**
  ```bash
  docker compose up -d --build
  ```

---

## 💬 Comandos e Exemplos de Perguntas

| Comando / Pergunta | Comportamento |
| :--- | :--- |
| `/kpi` | Painel Executivo instantâneo (Nível 0 — Zero-LLM) |
| `/schema` | Lista todas as tabelas da Northwind (Nível 0 — Zero-LLM) |
| `/harness` | Exibe o JSON de roteamento cognitivo, modelo usado e latência |
| *"Quais são os 5 clientes que mais compraram?"* | Gera SQL agregando `Orders`, `Customers` e `Order Details` |
| *"Existe algum produto com estoque zerado ou crítico?"* | Identifica itens onde `UnitsInStock <= ReorderLevel` |
| *"Por que houve anomalia na margem anual?"* | Escala para `gemini-4-argon` com análise multi-etapa |

---

## 🧪 Testes Automatizados

```bash
python3 -m unittest discover -s tests -v
```

---

## 📄 Licença
Distribuído sob a licença MIT. Desenvolvido para o portfólio oficial de Engenharia de Dados & IA.
