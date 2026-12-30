#!/usr/bin/env python3
"""
Northwind Telegram Bot Runner, Webhook HTTP Server & Interactive Console.
Zero external dependencies required (uses standard library urllib + http.server).
Supports:
  - 24/7 Cloud Webhook + /health HTTP server (Render / Docker / VPS)
  - 24/7 Vercel Serverless Function bridge (via api/webhook.py)
  - Local Telegram Long Polling (with automatic deleteWebhook guard)
  - Interactive CLI Chat mode (--cli)
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional

from src.agent import GeminiNorthwindAgent
from src.database import db, load_env_file
from src.tools import get_executive_kpis, get_schema_overview

load_env_file()

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("northwind.bot")

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_API_BASE = "https://api.telegram.org/bot"
TELEGRAM_MAX_MESSAGE_LENGTH = 4000


def sanitize_token(text: str, token: Optional[str] = None) -> str:
    """Masks Telegram bot tokens so credentials never leak into logs."""
    safe = str(text or "")
    if token:
        safe = safe.replace(token, "[REDACTED_TOKEN]")
    safe = re.sub(r"/bot[0-9]+:[A-Za-z0-9_-]+/", "/bot[REDACTED_TOKEN]/", safe)
    return safe


def split_telegram_message(text: str, max_len: int = TELEGRAM_MAX_MESSAGE_LENGTH) -> List[str]:
    """
    Splits long replies into chunks <= max_len (Telegram hard limit is 4,096 chars),
    preferring paragraph and line breaks so tables and formatting stay readable.
    """
    content = (text or "").strip()
    if not content:
        return ["✅ Operação concluída."]
    if len(content) <= max_len:
        return [content]

    chunks: List[str] = []
    remaining = content
    while len(remaining) > max_len:
        split_at = remaining.rfind("\n\n", 0, max_len)
        if split_at < max_len // 3:
            split_at = remaining.rfind("\n", 0, max_len)
        if split_at < max_len // 3:
            split_at = remaining.rfind(" ", 0, max_len)
        if split_at <= 0:
            split_at = max_len

        chunk = remaining[:split_at].rstrip()
        if chunk:
            chunks.append(chunk)
        remaining = remaining[split_at:].lstrip()

    if remaining:
        chunks.append(remaining)
    return chunks


def telegram_api_call(
    token: str,
    method: str,
    payload: Optional[Dict[str, Any]] = None,
    timeout: int = 15,
) -> Dict[str, Any]:
    """Calls a Telegram Bot API method and returns parsed JSON."""
    url = f"{TELEGRAM_API_BASE}{token}/{method}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8"))


def send_chat_action(token: str, chat_id: int, action: str = "typing") -> None:
    """Best-effort typing indicator so the user knows the bot received their message."""
    if not token:
        return
    try:
        telegram_api_call(token, "sendChatAction", {"chat_id": chat_id, "action": action}, timeout=5)
    except Exception:
        pass


def send_telegram_message(
    token: str,
    chat_id: int,
    text: str,
    parse_mode: str = "Markdown",
) -> bool:
    """
    Sends a text message to a Telegram chat, chunking safely to respect the 4,096-char limit
    and falling back to plain text if Markdown syntax triggers HTTP 400.
    """
    chunks = split_telegram_message(text, max_len=TELEGRAM_MAX_MESSAGE_LENGTH)
    all_ok = True

    for chunk in chunks:
        if not _send_single_telegram_chunk(token, chat_id, chunk, parse_mode=parse_mode):
            all_ok = False

    return all_ok


def _send_single_telegram_chunk(
    token: str,
    chat_id: int,
    chunk: str,
    parse_mode: str = "Markdown",
) -> bool:
    url = f"{TELEGRAM_API_BASE}{token}/sendMessage"
    payload: Dict[str, Any] = {
        "chat_id": chat_id,
        "text": chunk,
    }
    if parse_mode:
        payload["parse_mode"] = parse_mode

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            return res.status == 200
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode("utf-8", errors="replace")
        except Exception:
            err_body = str(e)
        # If Markdown parsing fails due to unescaped characters, retry as plain text
        if parse_mode and e.code == 400:
            logger.info("Markdown rejeitado pelo Telegram (chat_id=%s); reenviando em texto puro.", chat_id)
            return _send_single_telegram_chunk(token, chat_id, chunk, parse_mode="")
        logger.error(
            "Erro ao enviar mensagem Telegram (chat_id=%s, HTTP %s): %s",
            chat_id,
            e.code,
            sanitize_token(err_body, token),
        )
        return False
    except Exception as e:
        logger.error(
            "Erro de conexão com Telegram ao enviar mensagem (chat_id=%s): %s",
            chat_id,
            sanitize_token(str(e), token),
        )
        return False


def set_telegram_webhook(
    token: str,
    webhook_url: str,
    secret_token: Optional[str] = None,
) -> Dict[str, Any]:
    """Registers an HTTPS webhook endpoint with Telegram Bot API."""
    payload: Dict[str, Any] = {
        "url": webhook_url,
        "allowed_updates": ["message", "edited_message"],
    }
    if secret_token:
        payload["secret_token"] = secret_token
    return telegram_api_call(token, "setWebhook", payload, timeout=15)


def delete_telegram_webhook(token: str, drop_pending_updates: bool = False) -> Dict[str, Any]:
    """Removes any active Telegram webhook so Long Polling will not receive HTTP 409 Conflict."""
    return telegram_api_call(
        token,
        "deleteWebhook",
        {"drop_pending_updates": drop_pending_updates},
        timeout=15,
    )


def get_telegram_updates(
    token: str,
    offset: Optional[int] = None,
    timeout: int = 30,
) -> List[Dict[str, Any]]:
    """Polls Telegram updates via long polling with explicit diagnostics (never silent)."""
    url = f"{TELEGRAM_API_BASE}{token}/getUpdates?timeout={timeout}"
    if offset is not None:
        url += f"&offset={offset}"

    req = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(req, timeout=timeout + 10) as res:
            data = json.loads(res.read().decode("utf-8"))
            if data.get("ok"):
                return data.get("result", [])
            logger.warning("Telegram getUpdates retornou ok=false: %s", data)
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode("utf-8", errors="replace")
        except Exception:
            err_body = str(e)
        safe_body = sanitize_token(err_body, token)
        if e.code == 409:
            logger.error(
                "Telegram HTTP 409 Conflict em getUpdates! Já existe um Webhook ativo ou outra instância "
                "do bot rodando. Execute 'python3 bot.py --delete-webhook' ou encerre a outra instância. Detalhe: %s",
                safe_body,
            )
            time.sleep(5)
        elif e.code == 401:
            logger.error(
                "Telegram HTTP 401 Unauthorized! Verifique se TELEGRAM_BOT_TOKEN no .env é válido. Detalhe: %s",
                safe_body,
            )
            time.sleep(10)
        else:
            logger.warning("Erro HTTP %s em getUpdates: %s", e.code, safe_body)
            time.sleep(3)
    except Exception as e:
        logger.warning(
            "Falha de rede/timeout em getUpdates (nova tentativa em 3s): %s",
            sanitize_token(str(e), token),
        )
        time.sleep(3)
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


def format_kpi_reply() -> str:
    kpis = get_executive_kpis()
    fin = kpis.get("financial_summary", {})
    top_products = "\n".join([
        f" {i}. {p['ProductName']} ($ {p['revenue']:,.2f})"
        for i, p in enumerate(kpis.get("top_products", [])[:3], 1)
    ])
    return (
        "🏛️ *PAINEL EXECUTIVO DE VENDAS NORTHWIND (Nível 0 — Zero-LLM)*\n\n"
        f"💰 *Faturamento Total:* $ {fin.get('total_revenue', 0):,.2f}\n"
        f"📦 *Total de Pedidos:* {fin.get('total_orders', 0):,}\n"
        f"🎟️ *Ticket Médio:* $ {fin.get('avg_ticket', 0):,.2f}\n\n"
        f"🏆 *Top 3 Produtos:*\n{top_products}\n\n"
        "_Para relatórios específicos, faça uma pergunta em linguagem natural!_"
    )


def format_schema_reply() -> str:
    schema = get_schema_overview()
    tables = "\n".join([f"• `{t}`" for t in schema["tables"].keys()])
    return f"🗺️ *Tabelas Disponíveis na Northwind:*\n\n{tables}"


def _extract_command(text: str) -> str:
    """Normalizes Telegram commands such as '/kpi@MyNorthwindBot' to '/kpi'."""
    if not text.startswith("/"):
        return ""
    first_token = text.split()[0]
    return first_token.split("@")[0].lower()


def _record_processed_update(
    processed_ids: Optional[OrderedDict],
    upd_id: Optional[int],
    max_entries: int = 2000,
) -> bool:
    """
    Bounded FIFO deduplication guard (Section 4 & 15 of arquitetura-minima-de-um-agente.md).
    Returns True if update was already processed (duplicate), False if fresh.
    """
    if processed_ids is None or upd_id is None:
        return False
    if upd_id in processed_ids:
        return True
    processed_ids[upd_id] = True
    while len(processed_ids) > max_entries:
        processed_ids.popitem(last=False)
    return False


def generate_reply_for_text(text: str, chat_id: Any, agent: GeminiNorthwindAgent) -> str:
    """Routes commands (Level 0 Zero-LLM) or natural-language queries through the Harness Agent."""
    cmd = _extract_command(text)

    if cmd == "/start":
        return handle_start_command()
    if cmd in ("/kpi", "/kpis"):
        agent.classify_and_plan("/kpi", chat_id=str(chat_id))
        return format_kpi_reply()
    if cmd in ("/schema", "/tabelas"):
        agent.classify_and_plan("/schema", chat_id=str(chat_id))
        return format_schema_reply()
    if cmd in ("/harness", "/plano"):
        plan = agent.get_last_routing_plan(chat_id=str(chat_id))
        return (
            "🧭 *Plano de Roteamento do Orquestrador (Harness):*\n"
            f"```json\n{json.dumps(plan, indent=2, ensure_ascii=False)}\n```"
        )
    if cmd in ("/help", "/ajuda"):
        return handle_help_command()

    return agent.ask(text, chat_id=str(chat_id))


def process_telegram_update(
    update: Dict[str, Any],
    token: str,
    agent: GeminiNorthwindAgent,
    processed_ids: Optional[OrderedDict] = None,
    send_fn: Callable[..., bool] = send_telegram_message,
    typing_fn: Optional[Callable[[str, int], None]] = send_chat_action,
) -> Dict[str, Any]:
    """
    Unified Telegram Update handler used by BOTH Long Polling and Webhook (Render + Vercel).
    Guarantees every valid incoming text message receives a reply (never fails silently).
    """
    upd_id = update.get("update_id")
    if _record_processed_update(processed_ids, upd_id):
        return {"handled": False, "duplicate": True, "update_id": upd_id}

    msg = update.get("message") or update.get("edited_message") or {}
    chat_id = msg.get("chat", {}).get("id")
    text = (msg.get("text") or "").strip()
    sender = msg.get("from", {}).get("first_name", "Usuário")

    if not chat_id or not text:
        return {"handled": False, "reason": "no_text_message", "update_id": upd_id}

    logger.info("Mensagem recebida [%s | chat_id=%s]: %s", sender, chat_id, text[:160])

    if typing_fn is not None:
        try:
            typing_fn(token, chat_id)
        except Exception:
            pass

    error_info: Optional[str] = None
    try:
        reply = generate_reply_for_text(text, chat_id=chat_id, agent=agent)
    except Exception as exc:
        error_info = sanitize_token(str(exc), token)
        logger.exception("Erro inesperado ao processar mensagem (chat_id=%s): %s", chat_id, error_info)
        reply = (
            "⚠️ *Desculpe, ocorreu uma instabilidade ao processar sua pergunta.*\n\n"
            "Você pode tentar novamente em alguns segundos ou usar comandos diretos Nível 0:\n"
            "• `/kpi` — Painel Executivo Northwind\n"
            "• `/schema` — Estrutura das tabelas\n"
            "• `/ajuda` — Exemplos de perguntas"
        )

    sent = send_fn(token, chat_id, reply)
    if sent:
        logger.info("Resposta enviada com sucesso para %s (chat_id=%s).", sender, chat_id)
    else:
        logger.error("Falha ao entregar resposta no Telegram para chat_id=%s.", chat_id)

    return {
        "handled": True,
        "update_id": upd_id,
        "chat_id": chat_id,
        "sent": sent,
        "error": error_info,
    }


def build_health_payload(agent: GeminiNorthwindAgent, mode: str) -> Dict[str, Any]:
    token = os.getenv("TELEGRAM_BOT_TOKEN") or ""
    telegram_ok = bool(token and not token.startswith("your_"))
    db_status = db.health_check()
    return {
        "status": "ok" if db_status.get("ok") else "degraded",
        "service": "openclaw-northwind-bot",
        "mode": mode,
        "telegram_configured": telegram_ok,
        "gemini_configured": agent.is_configured(),
        "gemini_model": agent.model,
        "database": db_status,
    }


def verify_webhook_secret(received_secret: Optional[str], expected_secret: Optional[str]) -> bool:
    """Validates Telegram X-Telegram-Bot-Api-Secret-Token when configured."""
    if not expected_secret:
        return True
    if not received_secret:
        return False
    return hmac.compare_digest(received_secret, expected_secret)


def create_http_handler(
    agent: GeminiNorthwindAgent,
    token: str,
    mode: str = "webhook",
    webhook_secret: Optional[str] = None,
    processed_ids: Optional[OrderedDict] = None,
    send_fn: Callable[..., bool] = send_telegram_message,
    typing_fn: Optional[Callable[[str, int], None]] = send_chat_action,
):
    """Builds a stdlib HTTP handler serving GET /health and POST /webhook."""
    dedup_store = processed_ids if processed_ids is not None else OrderedDict()
    dedup_lock = threading.Lock()

    class BotHTTPHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            logger.info("HTTP %s - %s", self.address_string(), format % args)

        def _send_json(self, status_code: int, body: Dict[str, Any]) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
            if path in ("/", "/health", "/api/webhook"):
                payload = build_health_payload(agent, mode=mode)
                self._send_json(200, payload)
                return
            self._send_json(404, {"ok": False, "error": "Not found"})

        def do_POST(self) -> None:
            path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
            if path not in ("/", "/webhook", "/api/webhook"):
                self._send_json(404, {"ok": False, "error": "Not found"})
                return

            received_secret = self.headers.get("X-Telegram-Bot-Api-Secret-Token")
            if not verify_webhook_secret(received_secret, webhook_secret):
                logger.warning("Webhook rejeitado: X-Telegram-Bot-Api-Secret-Token inválido.")
                self._send_json(403, {"ok": False, "error": "Forbidden"})
                return

            try:
                content_length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(content_length) if content_length > 0 else b"{}"
                update = json.loads(raw_body.decode("utf-8"))
                if not isinstance(update, dict):
                    raise ValueError("Payload JSON deve ser um objeto.")
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": f"Invalid JSON: {exc}"})
                return

            with dedup_lock:
                is_dup = _record_processed_update(dedup_store, update.get("update_id"))
            if is_dup:
                self._send_json(200, {"ok": True, "duplicate": True})
                return

            if not token or token.startswith("your_"):
                logger.error("Webhook recebido mas TELEGRAM_BOT_TOKEN não está configurado.")
                self._send_json(500, {"ok": False, "error": "TELEGRAM_BOT_TOKEN not configured"})
                return

            result = process_telegram_update(
                update=update,
                token=token,
                agent=agent,
                processed_ids=None,  # Already deduplicated under dedup_lock
                send_fn=send_fn,
                typing_fn=typing_fn,
            )
            self._send_json(200, {"ok": True, **result})

    return BotHTTPHandler


def resolve_webhook_endpoint_url() -> Optional[str]:
    """Resolves the public HTTPS webhook URL from WEBHOOK_URL or RENDER_EXTERNAL_URL."""
    explicit = (os.getenv("WEBHOOK_URL") or "").strip()
    if explicit:
        return explicit if explicit.rstrip("/").endswith("/webhook") else f"{explicit.rstrip('/')}/webhook"
    render_url = (os.getenv("RENDER_EXTERNAL_URL") or "").strip()
    if render_url:
        return f"{render_url.rstrip('/')}/webhook"
    return None


def start_health_server_thread(agent: GeminiNorthwindAgent, token: str, port: int) -> ThreadingHTTPServer:
    """Starts a background /health HTTP server (useful when running polling inside a PaaS with $PORT)."""
    handler_cls = create_http_handler(agent=agent, token=token, mode="polling")
    server = ThreadingHTTPServer(("0.0.0.0", port), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True, name="health-http-server")
    thread.start()
    logger.info("Servidor HTTP /health ativo em http://0.0.0.0:%s/health (modo polling)", port)
    return server


def run_webhook_server(port: Optional[int] = None) -> None:
    """Runs the 24/7 HTTP Webhook + /health server (Render Web Service / Docker / VPS)."""
    token = os.getenv("TELEGRAM_BOT_TOKEN") or ""
    if not token or token.startswith("your_"):
        print("❌ TELEGRAM_BOT_TOKEN não configurado no ambiente!")
        sys.exit(1)

    listen_port = port or int(os.getenv("PORT", "8080"))
    webhook_secret = (os.getenv("TELEGRAM_WEBHOOK_SECRET") or "").strip() or None
    agent = GeminiNorthwindAgent()

    print("══════════════════════════════════════════════════════")
    print(" 🌐 INICIANDO NORTHWIND TELEGRAM BOT (MODO WEBHOOK 24/7)")
    print("══════════════════════════════════════════════════════")

    try:
        me = telegram_api_call(token, "getMe", timeout=10).get("result", {})
        print(f"✅ Bot Conectado: @{me.get('username')} ({me.get('first_name')})")
    except Exception as e:
        logger.warning("Não foi possível validar getMe na inicialização: %s", sanitize_token(str(e), token))

    webhook_url = resolve_webhook_endpoint_url()
    auto_register = os.getenv("AUTO_SET_WEBHOOK", "1").strip().lower() not in ("0", "false", "no")
    if webhook_url and auto_register:
        try:
            res = set_telegram_webhook(token, webhook_url, secret_token=webhook_secret)
            print(f"🔗 Webhook registrado no Telegram: {webhook_url} (ok={res.get('ok')})")
        except Exception as e:
            logger.error("Falha ao registrar webhook %s: %s", webhook_url, sanitize_token(str(e), token))
    else:
        print("ℹ️ Defina WEBHOOK_URL ou execute `python3 bot.py --set-webhook https://SEU_DOMINIO/webhook` para apontar o Telegram.")

    if agent.is_configured():
        print(f"🧠 Cérebro de IA: Google Gemini ({agent.model}) Ativo!")
    else:
        print("⚠️ GEMINI_API_KEY não configurada — respondendo em contingência local Nível 0.")

    handler_cls = create_http_handler(
        agent=agent,
        token=token,
        mode="webhook",
        webhook_secret=webhook_secret,
    )
    server = ThreadingHTTPServer(("0.0.0.0", listen_port), handler_cls)
    print(f"🚀 Servidor Webhook escutando em 0.0.0.0:{listen_port} (GET /health | POST /webhook)")
    print("══════════════════════════════════════════════════════\n")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n🛑 Encerrando servidor Webhook. Até logo!")
    finally:
        server.server_close()


def run_telegram_bot() -> None:
    """Runs the 24/7 Telegram Long Polling Bot with deleteWebhook guard and explicit diagnostics."""
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token or token.startswith("your_"):
        print("❌ TELEGRAM_BOT_TOKEN não configurado no arquivo .env!")
        print("💡 Para iniciar no modo de teste no terminal, execute: python3 bot.py --cli")
        sys.exit(1)

    print("══════════════════════════════════════════════════════")
    print(" 🚀 INICIANDO NORTHWIND TELEGRAM BOT (LONG POLLING)")
    print("══════════════════════════════════════════════════════")

    # Test bot token and get identity
    try:
        bot_info = telegram_api_call(token, "getMe", timeout=10).get("result", {})
        print(f"✅ Bot Conectado: @{bot_info.get('username')} ({bot_info.get('first_name')})")
    except Exception as e:
        print(f"❌ Falha ao conectar na Telegram API com o token fornecido: {sanitize_token(str(e), token)}")
        sys.exit(1)

    # Guard against 409 Conflict if a cloud webhook was previously active
    try:
        delete_telegram_webhook(token, drop_pending_updates=False)
        print("🔓 Webhook anterior limpo (proteção contra 409 Conflict).")
    except Exception as e:
        logger.warning("Aviso ao limpar webhook anterior: %s", sanitize_token(str(e), token))

    agent = GeminiNorthwindAgent()
    if agent.is_configured():
        print(f"🧠 Cérebro de IA: Google Gemini ({agent.model}) Ativo!")
    else:
        print("⚠️ GEMINI_API_KEY não configurada. O bot responderá em modo local de contingência (/kpi, /schema).")

    # If deployed on a platform exposing $PORT without WEBHOOK_URL, keep /health alive
    health_server = None
    env_port = (os.getenv("PORT") or "").strip()
    if env_port.isdigit():
        health_server = start_health_server_thread(agent, token, int(env_port))

    print("📡 Aguardando mensagens no Telegram... (Pressione Ctrl+C para encerrar)")
    print("══════════════════════════════════════════════════════\n")

    offset: Optional[int] = None
    processed_update_ids: OrderedDict = OrderedDict()

    try:
        while True:
            try:
                updates = get_telegram_updates(token, offset=offset)
                for update in updates:
                    upd_id = update.get("update_id")
                    if upd_id is not None:
                        offset = upd_id + 1
                    process_telegram_update(
                        update=update,
                        token=token,
                        agent=agent,
                        processed_ids=processed_update_ids,
                    )
            except KeyboardInterrupt:
                print("\n🛑 Encerrando Telegram Bot. Até logo!")
                break
            except Exception as e:
                logger.exception("Erro no loop de polling: %s", sanitize_token(str(e), token))
                time.sleep(3)
    finally:
        if health_server is not None:
            health_server.shutdown()
            health_server.server_close()


def run_cli_chat() -> None:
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

            response = generate_reply_for_text(prompt, chat_id="cli_local", agent=agent)
            print(f"\n🤖 Northwind AI >\n{response}\n")
        except (KeyboardInterrupt, EOFError):
            print("\nEncerrando...")
            break


def main(argv: List[str]) -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN") or ""

    if "--set-webhook" in argv:
        idx = argv.index("--set-webhook")
        if idx + 1 >= len(argv):
            print("❌ Uso: python3 bot.py --set-webhook https://SEU_DOMINIO/webhook")
            sys.exit(1)
        if not token or token.startswith("your_"):
            print("❌ TELEGRAM_BOT_TOKEN não configurado no .env!")
            sys.exit(1)
        target_url = argv[idx + 1].strip()
        secret = (os.getenv("TELEGRAM_WEBHOOK_SECRET") or "").strip() or None
        res = set_telegram_webhook(token, target_url, secret_token=secret)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    if "--delete-webhook" in argv:
        if not token or token.startswith("your_"):
            print("❌ TELEGRAM_BOT_TOKEN não configurado no .env!")
            sys.exit(1)
        res = delete_telegram_webhook(token, drop_pending_updates=False)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    if "--cli" in argv or not token or token.startswith("your_"):
        if "--cli" in argv:
            run_cli_chat()
        else:
            print("ℹ️ TELEGRAM_BOT_TOKEN não detectado no arquivo .env.")
            print("👉 Iniciando Console de Teste Interativo automaticamente...\n")
            run_cli_chat()
        return

    if "--webhook" in argv or resolve_webhook_endpoint_url():
        run_webhook_server()
    else:
        run_telegram_bot()


if __name__ == "__main__":
    main(sys.argv[1:])
