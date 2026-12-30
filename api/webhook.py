"""
Vercel Serverless Function for 24/7 Free Telegram Bot Hosting (Zero Sleep).
Configured via pyproject.toml ([tool.vercel] entrypoint = "api.webhook:handler").
Endpoints:
  - GET  /, /health, /webhook, /api/webhook -> Health check JSON
  - POST /, /webhook, /api/webhook          -> Telegram Webhook receiver (synchronous reply)
"""
from __future__ import annotations

import json
import os
import sys
import threading
import urllib.parse
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler
from typing import Any, Dict

# Ensure repository root is importable inside Vercel Serverless Function runtime
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from bot import (  # noqa: E402
    _record_processed_update,
    build_health_payload,
    process_telegram_update,
    verify_webhook_secret,
)
from src.agent import GeminiNorthwindAgent  # noqa: E402

# Reused across warm Vercel invocations
_AGENT = GeminiNorthwindAgent()
_PROCESSED_IDS: OrderedDict = OrderedDict()
_DEDUP_LOCK = threading.Lock()


class handler(BaseHTTPRequestHandler):
    """Vercel Python Runtime Serverless HTTP Handler."""

    def _send_json(self, status_code: int, payload: Dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
        if path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        if path in ("/", "/health", "/webhook", "/api/webhook"):
            payload = build_health_payload(_AGENT, mode="vercel-webhook")
            self._send_json(200, payload)
            return
        self._send_json(404, {"ok": False, "error": "Not found"})

    def do_POST(self) -> None:
        path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
        if path not in ("/", "/webhook", "/api/webhook"):
            self._send_json(404, {"ok": False, "error": "Not found"})
            return

        expected_secret = (os.getenv("TELEGRAM_WEBHOOK_SECRET") or "").strip() or None
        received_secret = self.headers.get("X-Telegram-Bot-Api-Secret-Token")
        if not verify_webhook_secret(received_secret, expected_secret):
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

        with _DEDUP_LOCK:
            is_dup = _record_processed_update(_PROCESSED_IDS, update.get("update_id"))
        if is_dup:
            self._send_json(200, {"ok": True, "duplicate": True})
            return

        token = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
        if not token or token.startswith("your_"):
            self._send_json(500, {"ok": False, "error": "TELEGRAM_BOT_TOKEN not configured"})
            return

        # Re-read GEMINI_API_KEY in case environment changed between invocations
        if not _AGENT.is_configured():
            _AGENT.api_key = os.getenv("GEMINI_API_KEY")

        result = process_telegram_update(
            update=update,
            token=token,
            agent=_AGENT,
            processed_ids=None,
        )
        self._send_json(200, {"ok": True, **result})
