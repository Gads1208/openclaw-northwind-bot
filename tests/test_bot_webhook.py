"""
Automated unit & integration tests for Telegram Bot resilience, Gemini fallback chain,
read-only SQLite protection, and HTTP Webhook / Vercel Serverless handler.
Run with: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import io
import json
import sqlite3
import threading
import unittest
import urllib.error
import urllib.request
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import bot
from api import webhook as vercel_webhook
from src.agent import GeminiNorthwindAgent, _trim_conversation_history
from src.database import db


def _make_http_error(code: int, body: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        url="https://generativelanguage.googleapis.com/v1beta/models/test:generateContent?key=SUPER_SECRET_KEY",
        code=code,
        msg=f"HTTP {code}",
        hdrs={},
        fp=io.BytesIO(body.encode("utf-8")),
    )


class TestBotResilienceAndWebhook(unittest.TestCase):

    def test_database_health_check_and_read_only_enforcement(self):
        """Database health_check must succeed and SQLite connection must block writes."""
        health = db.health_check()
        self.assertTrue(health["ok"])
        self.assertGreater(health["orders_count"], 1000)

        conn = db.get_connection()
        try:
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("CREATE TABLE should_fail_ro (id INT)")
        finally:
            conn.close()

    def test_split_telegram_message_respects_limit(self):
        """Long responses must be split cleanly into chunks <= 4000 characters."""
        long_text = "\n\n".join([f"Linha {i}: " + ("A" * 180) for i in range(60)])
        chunks = bot.split_telegram_message(long_text, max_len=4000)
        self.assertGreater(len(chunks), 2)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 4000)
            self.assertTrue(chunk.strip())

    def test_sanitize_token_masks_credentials(self):
        """Telegram bot token must never appear in sanitized log messages."""
        fake_token = "123456789:ABCdefGHIjklMNOpqrSTUvwxYZ"
        raw = f"HTTPError at https://api.telegram.org/bot{fake_token}/getUpdates"
        sanitized = bot.sanitize_token(raw, fake_token)
        self.assertNotIn(fake_token, sanitized)
        self.assertIn("[REDACTED_TOKEN]", sanitized)

    def test_process_update_never_stays_silent_on_agent_exception(self):
        """If agent.ask raises an unexpected exception, user still receives a friendly reply."""
        agent = GeminiNorthwindAgent(api_key="")
        sent_messages = []

        def fake_send(token, chat_id, text, parse_mode="Markdown"):
            sent_messages.append((chat_id, text))
            return True

        update = {
            "update_id": 5001,
            "message": {
                "chat": {"id": 999001},
                "from": {"first_name": "Guilherme"},
                "text": "Qual o faturamento?",
            },
        }

        with patch.object(agent, "ask", side_effect=RuntimeError("Falha simulada")):
            res = bot.process_telegram_update(
                update=update,
                token="fake:token",
                agent=agent,
                processed_ids=OrderedDict(),
                send_fn=fake_send,
                typing_fn=None,
            )

        self.assertTrue(res["handled"])
        self.assertTrue(res["sent"])
        self.assertEqual(len(sent_messages), 1)
        self.assertEqual(sent_messages[0][0], 999001)
        self.assertIn("/kpi", sent_messages[0][1])

    def test_deduplication_and_command_with_bot_suffix(self):
        """Duplicate update_id must be ignored and /kpi@BotName must work cleanly."""
        agent = GeminiNorthwindAgent(api_key="")
        processed = OrderedDict()
        sent_messages = []

        def fake_send(token, chat_id, text, parse_mode="Markdown"):
            sent_messages.append((chat_id, text))
            return True

        update = {
            "update_id": 7777,
            "message": {
                "chat": {"id": 4242},
                "from": {"first_name": "Tester"},
                "text": "/kpi@NorthwindBot",
            },
        }

        first = bot.process_telegram_update(update, "t", agent, processed, fake_send, None)
        second = bot.process_telegram_update(update, "t", agent, processed, fake_send, None)

        self.assertTrue(first["handled"])
        self.assertFalse(second["handled"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(len(sent_messages), 1)
        self.assertIn("PAINEL EXECUTIVO", sent_messages[0][1])

    def test_deprecated_model_normalized_and_history_trimmed_safely(self):
        """Deprecated model strings should normalize to active aliases and history must start on user."""
        agent_flash = GeminiNorthwindAgent(api_key="", model="gemini-3.5-flash")
        self.assertEqual(agent_flash.model, "gemini-flash-latest")

        agent_pro = GeminiNorthwindAgent(api_key="", model="gemini-3.5-pro")
        self.assertEqual(agent_pro.model, "gemini-pro-latest")

        broken_history = [
            {"role": "function", "parts": [{"text": "orphan"}]},
            {"role": "model", "parts": [{"text": "orphan model"}]},
            {"role": "user", "parts": [{"text": "hello"}]},
            {"role": "model", "parts": [{"text": "world"}]},
        ]
        trimmed = _trim_conversation_history(broken_history, max_items=4)
        self.assertEqual(trimmed[0]["role"], "user")
        self.assertEqual(len(trimmed), 2)

    def test_gemini_fallback_on_400_404_429_500_and_temperature_retry(self):
        """HTTP 400 should retry without temperature; 404/429/500 should fall back to next model."""
        agent = GeminiNorthwindAgent(api_key="test-key-123", model="gemini-flash-latest")
        call_log = []

        def fake_post(model_name, payload):
            has_temp = "temperature" in payload.get("generationConfig", {})
            call_log.append((model_name, has_temp))
            idx = len(call_log)
            if idx == 1:
                raise _make_http_error(400, '{"error":{"message":"temperature not supported"}}')
            if idx == 2:
                raise _make_http_error(404, '{"error":{"message":"model not found"}}')
            if idx == 3:
                raise _make_http_error(429, '{"error":{"message":"quota exceeded"}}')
            if idx == 4:
                raise _make_http_error(500, '{"error":{"message":"internal error"}}')
            return {
                "candidates": [{
                    "content": {
                        "role": "model",
                        "parts": [{"text": "Resposta via fallback com sucesso!"}],
                    }
                }]
            }

        with patch.object(agent, "_post_generate_content", side_effect=fake_post):
            reply = agent.ask("Quais os top 5 clientes por faturamento?", chat_id="chat_fb")

        self.assertEqual(reply, "Resposta via fallback com sucesso!")
        # First call had temperature=True, second call retried same model with temperature=False
        self.assertEqual(call_log[0][0], call_log[1][0])
        self.assertTrue(call_log[0][1])
        self.assertFalse(call_log[1][1])
        plan = agent.get_last_routing_plan("chat_fb")
        self.assertGreaterEqual(len(plan["fallback_events"]), 4)
        self.assertIsNotNone(plan["api_model_used"])

    def test_gemini_auth_error_401_fails_fast_and_returns_level0_data_without_key_leak(self):
        """HTTP 401 should fail fast to deterministic Level-0 fallback and mask API key."""
        secret_key = "AIzaSyFAKE_SECRET_KEY_VALUE_999"
        agent = GeminiNorthwindAgent(api_key=secret_key, model="gemini-flash-latest")
        attempts = []

        def fake_post(model_name, payload):
            attempts.append(model_name)
            raise _make_http_error(401, f"API key not valid: {secret_key}")

        with patch.object(agent, "_post_generate_content", side_effect=fake_post):
            reply = agent.ask("Quais são os top 5 clientes?", chat_id="chat_401")

        self.assertEqual(len(attempts), 1)
        self.assertIn("TOP 5 CLIENTES", reply)
        self.assertNotIn(secret_key, reply)
        plan = agent.get_last_routing_plan("chat_401")
        self.assertEqual(plan.get("fallback_mode"), "ZERO_LLM_CONTINGENCY")
        self.assertNotIn(secret_key, plan.get("api_error", ""))

    def test_gemini_auto_discovery_recovers_from_all_404(self):
        """When all static candidates return 404, auto-discovered model should be tried."""
        agent = GeminiNorthwindAgent(api_key="test-key-404", model="gemini-flash-latest")

        def fake_post(model_name, payload):
            if model_name == "gemini-discovered-live":
                return {
                    "candidates": [{
                        "content": {"role": "model", "parts": [{"text": "Descoberto ao vivo!"}]}
                    }]
                }
            raise _make_http_error(404, "not found")

        with patch.object(agent, "_post_generate_content", side_effect=fake_post), \
             patch.object(agent, "_discover_available_models", return_value=["gemini-discovered-live"]):
            reply = agent.ask("Liste produtos em estoque", chat_id="chat_disc")

        self.assertEqual(reply, "Descoberto ao vivo!")
        self.assertEqual(agent.model, "gemini-discovered-live")

    def test_thought_signature_preserved_on_tool_call(self):
        """Gemini 3.x thoughtSignature on model tool-call parts must be sent back intact."""
        agent = GeminiNorthwindAgent(api_key="test-key-tool", model="gemini-flash-latest")
        seen_contents = []

        def fake_post(model_name, payload):
            seen_contents.append(payload["contents"])
            if len(seen_contents) == 1:
                return {
                    "candidates": [{
                        "content": {
                            "role": "model",
                            "parts": [{
                                "functionCall": {
                                    "name": "execute_sql",
                                    "args": {"query": "SELECT COUNT(*) AS total FROM Categories;"},
                                },
                                "thoughtSignature": "sig_abc_123",
                            }],
                        }
                    }]
                }
            return {
                "candidates": [{
                    "content": {
                        "role": "model",
                        "parts": [{"text": "Existem 8 categorias na Northwind."}],
                    }
                }]
            }

        with patch.object(agent, "_post_generate_content", side_effect=fake_post):
            reply = agent.ask("Quantas categorias existem?", chat_id="chat_sig")

        self.assertIn("8 categorias", reply)
        self.assertEqual(len(seen_contents), 2)
        second_turn_model_msg = seen_contents[1][1]
        self.assertEqual(second_turn_model_msg["role"], "model")
        self.assertEqual(second_turn_model_msg["parts"][0].get("thoughtSignature"), "sig_abc_123")

    def test_live_http_webhook_and_health_endpoints(self):
        """End-to-end local HTTP test covering /health, secret auth, /webhook, and dedup."""
        agent = GeminiNorthwindAgent(api_key="")
        sent_messages = []

        def fake_send(token, chat_id, text, parse_mode="Markdown"):
            sent_messages.append((chat_id, text))
            return True

        handler_cls = bot.create_http_handler(
            agent=agent,
            token="123456:TEST_TOKEN",
            mode="webhook",
            webhook_secret="my_super_secret",
            send_fn=fake_send,
            typing_fn=None,
        )
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        try:
            # 1. GET /health -> 200 OK
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as res:
                self.assertEqual(res.status, 200)
                health = json.loads(res.read().decode("utf-8"))
                self.assertEqual(health["status"], "ok")
                self.assertTrue(health["database"]["ok"])

            update_payload = json.dumps({
                "update_id": 90001,
                "message": {
                    "chat": {"id": 55501},
                    "from": {"first_name": "Guilherme"},
                    "text": "/kpi",
                },
            }).encode("utf-8")

            # 2. POST /webhook without secret -> 403 Forbidden
            req_no_secret = urllib.request.Request(
                f"http://127.0.0.1:{port}/webhook",
                data=update_payload,
                headers={"Content-Type": "application/json"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req_no_secret, timeout=5)
            self.assertEqual(ctx.exception.code, 403)

            # 3. POST /webhook with valid secret -> 200 OK and sends reply
            req_valid = urllib.request.Request(
                f"http://127.0.0.1:{port}/webhook",
                data=update_payload,
                headers={
                    "Content-Type": "application/json",
                    "X-Telegram-Bot-Api-Secret-Token": "my_super_secret",
                },
            )
            with urllib.request.urlopen(req_valid, timeout=5) as res:
                self.assertEqual(res.status, 200)
                body = json.loads(res.read().decode("utf-8"))
                self.assertTrue(body["ok"])
                self.assertTrue(body["handled"])
                self.assertTrue(body["sent"])

            self.assertEqual(len(sent_messages), 1)
            self.assertEqual(sent_messages[0][0], 55501)
            self.assertIn("PAINEL EXECUTIVO", sent_messages[0][1])

            # 4. Duplicate POST /webhook with same update_id -> 200 OK duplicate=True, no extra send
            with urllib.request.urlopen(req_valid, timeout=5) as res:
                body_dup = json.loads(res.read().decode("utf-8"))
                self.assertTrue(body_dup["ok"])
                self.assertTrue(body_dup["duplicate"])
            self.assertEqual(len(sent_messages), 1)

            # 5. Malformed JSON -> 400 Bad Request
            req_bad = urllib.request.Request(
                f"http://127.0.0.1:{port}/webhook",
                data=b"{not-json",
                headers={
                    "Content-Type": "application/json",
                    "X-Telegram-Bot-Api-Secret-Token": "my_super_secret",
                },
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx_bad:
                urllib.request.urlopen(req_bad, timeout=5)
            self.assertEqual(ctx_bad.exception.code, 400)
        finally:
            server.shutdown()
            server.server_close()

    def test_vercel_webhook_module_exports_handler(self):
        """Vercel api/webhook.py must expose a BaseHTTPRequestHandler subclass named handler."""
        self.assertTrue(issubclass(vercel_webhook.handler, BaseHTTPRequestHandler))


if __name__ == "__main__":
    unittest.main()
