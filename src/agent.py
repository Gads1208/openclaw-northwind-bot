"""
Google Gemini Autonomous Agent Core for Northwind Analytics.
Handles function calling, tool execution, and business analysis generation.
Uses standard library urllib.request (zero external pip packages required).
"""

import os
import json
import urllib.request
import urllib.error
from typing import Dict, Any, List, Optional

from src.database import load_env_file
from src.tools import execute_sql, get_executive_kpis, get_schema_overview

load_env_file()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
BASE_API_URL = "https://generativelanguage.googleapis.com/v1beta/models"

SYSTEM_INSTRUCTION = """
Você é o Assistente Sênior de Business Intelligence & Analytics da Northwind Trading Co., distribuídora internacional de alimentos e bebidas gourmet.
Seu objetivo é responder a perguntas estratégicas de vendas, finanças, clientes, estoque e logística feitas por gestores e diretores no Telegram.

Diretrizes de Resposta:
1. Sempre utilize suas ferramentas (execute_sql, get_executive_kpis, get_schema_overview) para obter dados reais antes de responder.
2. Em consultas SQL, lembre-se:
   - Faturamento = SUM((UnitPrice * Quantity) * (1.0 - Discount)) na tabela 'Order Details'.
   - A tabela 'Order Details' deve conter aspas ou colchetes por ter espaço no nome.
   - Use apenas comandos SELECT ou WITH (consultas de leitura).
3. Formate valores monetários com cifras e separadores de milhar (ex: $ 1.482.900,50).
4. Organize listagens e dados com clareza (tabelas monoespaçadas com ``` ou tópicos numerados).
5. Termine com 1 ou 2 observações analíticas ("💡 Destaque" ou "💡 Insight de Negócio") orientando a tomada de decisão.
6. Mantenha um tom profissional, corporativo, prestativo e com emojis estratégicos (📊, 💰, 📈, 🏆, ⚠️).
"""

TOOL_DEFINITIONS = [
    {
        "name": "execute_sql",
        "description": "Executa uma consulta SQL SELECT segura e somente de leitura no banco de dados SQLite da Northwind.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Consulta SQL SELECT a ser executada no banco Northwind."
                }
            },
            "required": ["query"]
        }
    },
    {
        "name": "get_executive_kpis",
        "description": "Calcula os principais KPIs executivos da Northwind (faturamento total, volume de pedidos, ticket médio, top produtos, clientes e alertas de estoque).",
        "parameters": {
            "type": "object",
            "properties": {}
        }
    },
    {
        "name": "get_schema_overview",
        "description": "Retorna o mapa de tabelas, colunas disponíveis e relacionamentos chave do banco Northwind.",
        "parameters": {
            "type": "object",
            "properties": {}
        }
    }
]


FALLBACK_MODELS = ["gemini-3.5-flash", "gemini-3.1-flash-lite", "gemini-flash-latest"]


class GeminiNorthwindAgent:
    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None):
        self.api_key = api_key or os.getenv("GEMINI_API_KEY")
        selected_model = model or os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
        
        # Automatically upgrade deprecated 1.5 models to active 3.5 series
        if "1.5" in selected_model or not selected_model:
            selected_model = "gemini-3.5-flash"
            
        self.model = selected_model
        self.chat_history: List[Dict[str, Any]] = []

    def is_configured(self) -> bool:
        return bool(self.api_key and self.api_key.strip() and not self.api_key.startswith("your_"))

    def _execute_tool_call(self, func_name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatches tool execution to the appropriate Python function."""
        if func_name == "execute_sql":
            query = args.get("query", "")
            return execute_sql(query)
        elif func_name == "get_executive_kpis":
            return get_executive_kpis()
        elif func_name == "get_schema_overview":
            return get_schema_overview()
        else:
            return {"status": "error", "message": f"Ferramenta desconhecida: {func_name}"}

    def _send_gemini_request(self, contents: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Sends HTTP request to Gemini REST API with automatic model fallback."""
        models_to_try = [self.model] + [m for m in FALLBACK_MODELS if m != self.model]
        last_error = None

        for current_model in models_to_try:
            url = f"{BASE_API_URL}/{current_model}:generateContent?key={self.api_key}"
            payload = {
                "contents": contents,
                "systemInstruction": {
                    "parts": [{"text": SYSTEM_INSTRUCTION}]
                },
                "tools": [{"functionDeclarations": TOOL_DEFINITIONS}],
                "generationConfig": {
                    "temperature": 0.2,
                    "maxOutputTokens": 2048
                }
            }

            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"}
            )

            try:
                with urllib.request.urlopen(req, timeout=30) as response:
                    data = json.loads(response.read().decode("utf-8"))
                    self.model = current_model  # persist successful model
                    return data
            except urllib.error.HTTPError as e:
                err_body = e.read().decode("utf-8")
                last_error = f"Erro na API do Google Gemini ({current_model} - Status {e.code}): {err_body}"
                # If model is deprecated (404) or busy (503), try next fallback model
                if e.code in (404, 503):
                    continue
                raise RuntimeError(last_error)

        raise RuntimeError(last_error or "Não foi possível conectar com nenhum modelo disponível.")

    def ask(self, user_message: str) -> str:
        """
        Main query loop:
        1. Sends message to Gemini.
        2. If Gemini requests a function call, runs it locally and returns result.
        3. Repeats until final natural language answer is generated.
        """
        if not self.is_configured():
            # If no API key configured, provide a smart fallback with direct KPI/Schema answers
            msg_lower = user_message.lower()
            if "kpi" in msg_lower or "faturamento" in msg_lower or "resumo" in msg_lower:
                kpis = get_executive_kpis()
                fin = kpis.get("financial_summary", {})
                return (
                    "🏛️ *PAINEL EXECUTIVO NORTHWIND (Modo Local Offline)*\n\n"
                    f"💰 *Faturamento Total:* $ {fin.get('total_revenue', 0):,.2f}\n"
                    f"📦 *Volume de Pedidos:* {fin.get('total_orders', 0):,}\n"
                    f"🎟️ *Ticket Médio:* $ {fin.get('avg_ticket', 0):,.2f}\n\n"
                    "💡 *Nota:* Configure sua chave `GEMINI_API_KEY` no `.env` para habilitar consultas em linguagem natural arbitrárias!"
                )
            elif "tabela" in msg_lower or "schema" in msg_lower:
                schema = get_schema_overview()
                tables_list = "\n".join([f"• `{t}`" for t in schema["tables"].keys()])
                return f"🗺️ *Tabelas Disponíveis na Northwind:*\n\n{tables_list}"
            else:
                return (
                    "⚠️ *Chave GEMINI_API_KEY não configurada!*\n\n"
                    "Para conversar com o cérebro autônomo do Gemini 1.5:\n"
                    "1. Obtenha sua chave gratuita em: https://aistudio.google.com/\n"
                    "2. Adicione no arquivo `.env`: `GEMINI_API_KEY=sua_chave`\n"
                    "3. Reinicie o bot!"
                )

        # Build contents conversation list
        contents = list(self.chat_history)
        contents.append({
            "role": "user",
            "parts": [{"text": user_message}]
        })

        # Tool calling loop (max 5 iterations)
        for _ in range(5):
            res = self._send_gemini_request(contents)
            candidates = res.get("candidates", [])
            if not candidates:
                return "❌ Nenhuma resposta gerada pelo modelo."

            model_content = candidates[0].get("content", {})
            parts = model_content.get("parts", [])
            
            # Check for function call
            func_call = None
            text_response = ""
            for p in parts:
                if "functionCall" in p:
                    func_call = p["functionCall"]
                if "text" in p:
                    text_response += p["text"]

            if not func_call:
                # No more tools needed, final text arrived
                contents.append({"role": "model", "parts": parts})
                self.chat_history = contents[-8:]  # keep recent conversation window
                return text_response

            # Execute tool
            fn_name = func_call.get("name")
            fn_args = func_call.get("args", {})
            tool_output = self._execute_tool_call(fn_name, fn_args)

            # Append model request and tool response to conversation
            contents.append({"role": "model", "parts": [p for p in parts if "functionCall" in p]})
            contents.append({
                "role": "function",
                "parts": [{
                    "functionResponse": {
                        "name": fn_name,
                        "response": {"output": tool_output}
                    }
                }]
            })

        return "⚠️ Limite de chamadas de ferramentas atingido."
