#!/usr/bin/env python3
"""
Northwind Telegram Bot Runner & Interactive Console.
Zero external dependencies required (uses standard library urllib).
Supports 24/7 Telegram Polling and Interactive CLI Chat mode.
"""

import os
import sys
import time
import json
import urllib.request
import urllib.error
import urllib.parse
from typing import Dict, Any, List, Optional

from src.database import load_env_file
from src.agent import GeminiNorthwindAgent
from src.tools import get_executive_kpis, get_schema_overview

load_env_file()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_API_BASE = "https://api.telegram.org/bot"


def send_telegram_message(token: str, chat_id: int, text: str, parse_mode: str = "Markdown") -> bool:
    """Sends a text message to a Telegram chat using Telegram Bot API."""
    url = f"{TELEGRAM_API_BASE}{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": parse_mode
    }
    
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )
    
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            return res.status == 200
    except urllib.error.HTTPError as e:
        # If Markdown parsing fails due to special characters, retry with plain text
        if parse_mode == "Markdown":
            return send_telegram_message(token, chat_id, text, parse_mode="")
        print(f"⚠️ Erro ao enviar mensagem Telegram (Status {e.code}): {e.read().decode('utf-8')}")
        return False
    except Exception as e:
        print(f"⚠️ Erro de conexão com Telegram: {e}")
        return False


def get_telegram_updates(token: str, offset: Optional[int] = None, timeout: int = 30) -> List[Dict[str, Any]]:
    """Polls Telegram updates via long polling."""
    url = f"{TELEGRAM_API_BASE}{token}/getUpdates?timeout={timeout}"
    if offset:
        url += f"&offset={offset}"
        
    req = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(req, timeout=timeout + 10) as res:
            data = json.loads(res.read().decode("utf-8"))
            if data.get("ok"):
                return data.get("result", [])
    except Exception as e:
        time.sleep(2)
    return []


def handle_start_command() -> str:
    return (
        "🏛️ *Bem-vindo ao Northwind AI Assistant!* 🚀\n\n"
        "Sou seu consultor sênior de Business Intelligence da *Northwind Trading Co.*, "
        "equipado com IA autônoma para responder dúvidas de negócios, faturamento, estoque e clientes.\n\n"
        "💡 *Comandos Rápidos:*\n"
        "• `/kpi` - Painel Executivo com métricas gerais de receita e pedidos (Zero-LLM).\n"
        "• `/schema` - Visualizar tabelas disponíveis no banco Northwind (Zero-LLM).\n"
        "• `/harness` - Exibir o Plano de Roteamento JSON (Gemini 4 Tier + FinOps) da última pergunta.\n"
        "• `/ajuda` - Sugestões de perguntas estratégicas.\n\n"
        "💬 *Experimente me perguntar algo como:*\n"
        "• _\"Quais são os 5 clientes que mais compraram?\"_\n"
        "• _\"Qual foi a categoria mais vendida e o faturamento dela?\"_\n"
        "• _\"Existe algum produto com estoque zerado ou crítico?\"_\n"
        "• _\"Quem é o vendedor com maior ticket médio?\"_\n\n"
        "Como posso ajudar suas decisões de negócios hoje?"
    )


def handle_help_command() -> str:
    return (
        "💡 *Guia de Perguntas para a Northwind:*\n\n"
        "📈 *Vendas & Faturamento:*\n"
        "• _\"Qual o faturamento total da Northwind?\"_\n"
        "• _\"Mostre as vendas agrupadas por país de destino.\"_\n\n"
        "📦 *Produtos & Estoque:*\n"
        "• _\"Quais produtos precisam de reposição imediata?\"_\n"
        "• _\"Qual produto gerou mais receita na história da empresa?\"_\n\n"
        "👥 *Clientes & Vendedores:*\n"
        "• _\"Quais são nossos top 5 clientes no Reino Unido?\"_\n"
        "• _\"Quantos pedidos Margaret Peacock fechou?\"_\n\n"
        "Basta digitar sua pergunta naturalmente!"
    )


def run_telegram_bot():
    """Runs the 24/7 Telegram Long Polling Bot."""
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token or token.startswith("your_"):
        print("❌ TELEGRAM_BOT_TOKEN não configurado no arquivo .env!")
        print("💡 Para iniciar no modo de teste no terminal, execute: python3 bot.py --cli")
        sys.exit(1)

    print("══════════════════════════════════════════════════════")
    print(" 🚀 INICIANDO NORTHWIND TELEGRAM BOT")
    print("══════════════════════════════════════════════════════")
    
    # Test bot token and get identity
    try:
        req = urllib.request.Request(f"{TELEGRAM_API_BASE}{token}/getMe")
        with urllib.request.urlopen(req, timeout=10) as r:
            bot_info = json.loads(r.read().decode("utf-8")).get("result", {})
            print(f"✅ Bot Conectado: @{bot_info.get('username')} ({bot_info.get('first_name')})")
    except Exception as e:
        print(f"❌ Falha ao conectar na Telegram API com o token fornecido: {e}")
        sys.exit(1)

    agent = GeminiNorthwindAgent()
    if agent.is_configured():
        print(f"🧠 Cérebro de IA: Google Gemini ({agent.model}) Ativo!")
    else:
        print("⚠️ GEMINI_API_KEY não configurada. O bot responderá em modo local de contingência (/kpi, /schema).")

    print("📡 Aguardando mensagens no Telegram... (Pressione Ctrl+C para encerrar)")
    print("══════════════════════════════════════════════════════\n")

    offset = None
    processed_update_ids = set()
    while True:
        try:
            updates = get_telegram_updates(token, offset=offset)
            for update in updates:
                upd_id = update["update_id"]
                offset = upd_id + 1
                # Deduplication guard (Section 4 & 15 of arquitetura-minima-de-um-agente.md)
                if upd_id in processed_update_ids:
                    continue
                processed_update_ids.add(upd_id)
                if len(processed_update_ids) > 2000:
                    processed_update_ids.clear()

                msg = update.get("message", {})
                chat_id = msg.get("chat", {}).get("id")
                text = msg.get("text", "").strip()
                sender = msg.get("from", {}).get("first_name", "Usuário")

                if not chat_id or not text:
                    continue

                print(f"📩 [{sender} | chat_id={chat_id}]: {text}")

                # Process commands (Level 0 Zero-LLM or Harness Inspection)
                if text == "/start":
                    reply = handle_start_command()
                elif text in ["/kpi", "/kpis"]:
                    agent.classify_and_plan(text, chat_id=str(chat_id))
                    kpis = get_executive_kpis()
                    fin = kpis.get("financial_summary", {})
                    reply = (
                        "🏛️ *PAINEL EXECUTIVO DE VENDAS NORTHWIND (Nível 0 — Zero-LLM)*\n\n"
                        f"💰 *Faturamento Total:* $ {fin.get('total_revenue', 0):,.2f}\n"
                        f"📦 *Total de Pedidos:* {fin.get('total_orders', 0):,}\n"
                        f"🎟️ *Ticket Médio:* $ {fin.get('avg_ticket', 0):,.2f}\n\n"
                        "🏆 *Top 3 Produtos:*\n" +
                        "\n".join([f" {i}. {p['ProductName']} ($ {p['revenue']:,.2f})" for i, p in enumerate(kpis.get("top_products", [])[:3], 1)]) +
                        "\n\n_Para relatórios específicos, faça uma pergunta em linguagem natural!_"
                    )
                elif text in ["/schema", "/tabelas"]:
                    agent.classify_and_plan(text, chat_id=str(chat_id))
                    schema = get_schema_overview()
                    tables = "\n".join([f"• `{t}`" for t in schema["tables"].keys()])
                    reply = f"🗺️ *Tabelas Disponíveis na Northwind:*\n\n{tables}"
                elif text in ["/harness", "/plano"]:
                    plan = agent.get_last_routing_plan(chat_id=str(chat_id))
                    reply = f"🧭 *Plano de Roteamento do Orquestrador (Harness):*\n```json\n{json.dumps(plan, indent=2, ensure_ascii=False)}\n```"
                elif text in ["/help", "/ajuda"]:
                    reply = handle_help_command()
                else:
                    # Let the Gemini Harness agent answer with isolated chat_id state
                    reply = agent.ask(text, chat_id=str(chat_id))

                send_telegram_message(token, chat_id, reply)
                print(f"📤 Resposta enviada com sucesso para {sender}.")

        except KeyboardInterrupt:
            print("\n🛑 Encerrando Telegram Bot. Até logo!")
            break
        except Exception as e:
            print(f"⚠️ Erro no loop de polling: {e}")
            time.sleep(3)


def run_cli_chat():
    """Runs interactive terminal chat mode."""
    print("══════════════════════════════════════════════════════")
    print(" 💬 NORTHWIND AI CONSOLE CHAT (Modo de Teste Interativo)")
    print("══════════════════════════════════════════════════════")
    agent = GeminiNorthwindAgent()
    if agent.is_configured():
        print(f"🧠 Cérebro de IA: Google Gemini ({agent.model}) Conectado!")
    else:
        print("⚠️ GEMINI_API_KEY não encontrada em .env (Respostas locais para /kpi e /schema).")
    print("Digite sua pergunta ou 'sair' para encerrar.\n")

    while True:
        try:
            prompt = input("👤 Você > ").strip()
            if not prompt:
                continue
            if prompt.lower() in ["sair", "exit", "quit"]:
                print("Até logo!")
                break
            
            response = agent.ask(prompt)
            print(f"\n🤖 Northwind AI >\n{response}\n")
        except (KeyboardInterrupt, EOFError):
            print("\nEncerrando...")
            break


if __name__ == "__main__":
    if "--cli" in sys.argv or not os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN", "").startswith("your_"):
        if "--cli" in sys.argv:
            run_cli_chat()
        else:
            print("ℹ️ TELEGRAM_BOT_TOKEN não detectado no arquivo .env.")
            print("👉 Iniciando Console de Teste Interativo automaticamente...\n")
            run_cli_chat()
    else:
        run_telegram_bot()
