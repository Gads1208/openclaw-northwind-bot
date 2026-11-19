"""
Google Gemini Autonomous Agent Core & Cognitive Harness for Northwind Analytics.
Implements:
  - Model Routing Matrix (Zero-LLM, gemini-4-hydrogen, gemini-4-neon, gemini-4-argon)
  - Downgrade by Default & Circuit Breaker escalation on SQL tool errors
  - Isolated Working Memory & History per chat_id
  - Post-Tool Hints to prevent loops and enforce financial formatting
Uses standard library urllib.request (zero external pip packages required).
"""
from __future__ import annotations

import os
import json
import uuid
import urllib.request
import urllib.error
from typing import Dict, Any, List, Optional, Tuple

from src.database import load_env_file
from src.tools import execute_sql, get_executive_kpis, get_schema_overview

load_env_file()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
BASE_API_URL = "https://generativelanguage.googleapis.com/v1beta/models"

# Canonical Gemini 4 Harness Tiers -> Live REST API model chain
HARNESS_TIER_MODELS: Dict[str, Dict[str, Any]] = {
    "ZERO_LLM": {
        "canonical": "deterministic-template",
        "api_models": [],
        "effort": "low",
        "cost_weight": 0.0,
    },
    "LOW": {
        "canonical": "gemini-4-hydrogen",
        "api_models": ["gemini-3.1-flash-lite", "gemini-3.5-flash", "gemini-flash-latest"],
        "effort": "low",
        "cost_weight": 0.12,
    },
    "MEDIUM": {
        "canonical": "gemini-4-neon",
        "api_models": ["gemini-3.5-flash", "gemini-3.1-flash-lite", "gemini-flash-latest"],
        "effort": "medium",
        "cost_weight": 0.38,
    },
    "HIGH": {
        "canonical": "gemini-4-argon",
        "api_models": ["gemini-3.5-pro", "gemini-3.5-flash", "gemini-flash-latest"],
        "effort": "high",
        "cost_weight": 1.00,
    },
}

TIER_ESCALATION: Dict[str, str] = {
    "ZERO_LLM": "LOW",
    "LOW": "MEDIUM",
    "MEDIUM": "HIGH",
    "HIGH": "HIGH",
}

POST_TOOL_HINTS: Dict[str, str] = {
    "execute_sql_success": (
        "HINT [execute_sql]: Dados obtidos com sucesso. Formate valores em USD ($), "
        "apresente rankings em tabela monoespaçada (```) e conclua com 1-2 insights executivos."
    ),
    "execute_sql_empty": (
        "HINT [EMPTY_RESULT]: A query executou sem erro técnico mas retornou 0 linhas. "
        "Informe que não há registros para o filtro solicitado sem inventar números."
    ),
    "execute_sql_error": (
        "HINT [CIRCUIT_BREAKER_SQL_ERROR]: A query falhou no banco SQLite. "
        "Verifique nomes de tabelas/colunas ('Order Details' exige aspas) e corrija a sintaxe SELECT."
    ),
    "get_executive_kpis": (
        "HINT [get_executive_kpis]: Destaque Faturamento Total, Pedidos, Ticket Médio e Top Produtos."
    ),
    "get_schema_overview": (
        "HINT [get_schema_overview]: Use os nomes exatos das colunas retornadas para construir a query SQL."
    ),
}

SYSTEM_INSTRUCTION = """
Você é o Assistente Sênior de Business Intelligence & Analytics da Northwind Trading Co., distribuidora internacional de alimentos e bebidas gourmet.
Seu objetivo é responder a perguntas estratégicas de vendas, finanças, clientes, estoque e logística feitas por gestores e diretores no Telegram.

Diretrizes de Resposta (Harness Governado):
1. Sempre utilize suas ferramentas (execute_sql, get_executive_kpis, get_schema_overview) para obter dados reais antes de responder.
2. Em consultas SQL, lembre-se:
   - Faturamento = SUM((UnitPrice * Quantity) * (1.0 - Discount)) na tabela 'Order Details'.
   - A tabela 'Order Details' deve conter aspas ou colchetes por ter espaço no nome.
   - Use apenas comandos SELECT ou WITH (consultas de leitura).
3. Respeite o campo _harness_hint retornado junto ao resultado de cada ferramenta.
4. Diferencie claramente erro técnico de ferramenta (TOOL_ERROR) de consulta sem resultados (EMPTY_RESULT).
5. Formate valores monetários com cifras e separadores de milhar (ex: $ 1.482.900,50).
6. Organize listagens e dados com clareza (tabelas monoespaçadas com ``` ou tópicos numerados).
7. Termine com 1 ou 2 observações analíticas ("💡 Destaque" ou "💡 Insight de Negócio") orientando a tomada de decisão.
"""

TOOL_DEFINITIONS = [
    {
        "name": "execute_sql",
        "description": (
            "Executa uma consulta SQL SELECT segura e somente de leitura no banco SQLite da Northwind. "
            "Use quando precisar filtrar, agrupar ou calcular métricas específicas. Não use comandos DDL/DML."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Consulta SQL SELECT única a ser executada no banco Northwind."
                }
            },
            "required": ["query"]
        }
    },
    {
        "name": "get_executive_kpis",
        "description": (
            "Calcula os principais KPIs executivos da Northwind (faturamento total, volume de pedidos, "
            "ticket médio, top produtos, clientes e alertas de estoque). Use para visões gerais rápidas."
        ),
        "parameters": {
            "type": "object",
            "properties": {}
        }
    },
    {
        "name": "get_schema_overview",
        "description": (
            "Retorna o mapa de tabelas, colunas disponíveis e relacionamentos chave do banco Northwind. "
            "Use antes de escrever queries sobre tabelas desconhecidas."
        ),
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

        if "1.5" in selected_model or not selected_model:
            selected_model = "gemini-3.5-flash"

        self.model = selected_model
        # Isolated conversation memory and routing plans indexed by chat_id
        self.sessions_by_chat: Dict[str, List[Dict[str, Any]]] = {"default": []}
        self.routing_plans_by_chat: Dict[str, Dict[str, Any]] = {}

    @property
    def chat_history(self) -> List[Dict[str, Any]]:
        """Backwards-compatible property for default session history."""
        return self.sessions_by_chat.setdefault("default", [])

    @chat_history.setter
    def chat_history(self, value: List[Dict[str, Any]]) -> None:
        self.sessions_by_chat["default"] = value

    def is_configured(self) -> bool:
        return bool(self.api_key and self.api_key.strip() and not self.api_key.startswith("your_"))

    def classify_and_plan(self, user_message: str, chat_id: str = "default") -> Tuple[str, Dict[str, Any]]:
        """
        Implements the Agente Orquestrador Decision Matrix:
        Classifies task into ZERO_LLM, LOW (gemini-4-hydrogen), MEDIUM (gemini-4-neon), or HIGH (gemini-4-argon)
        and builds the auditable JSON routing plan.
        """
        q = (user_message or "").strip().lower()
        corr_id = f"corr_{uuid.uuid4().hex[:8]}"

        # Level 0: Deterministic template commands
        if q in ("/kpi", "/kpis", "/schema", "/tabelas"):
            tier = "ZERO_LLM"
            reason = "Comando direto resolvido por template determinístico Nível 0 (custo zero de LLM)."
            skill = "deterministic_kpi_or_schema"
            validator = "Execução direta SQLite read-only"
            savings = 100
        # High complexity: multi-dimension strategic diagnosis, anomalies, cohort/retention, or root cause
        elif any(kw in q for kw in ("por que", "causa", "anomalia", "comparativo anual", "tendência", "tendencia", "estrategia", "estratégia", "margem")):
            tier = "HIGH"
            reason = "Análise estratégica multi-etapas exige raciocínio denso do gemini-4-argon."
            skill = "northwind_strategic_reasoning"
            validator = "Gate AST SELECT-only + consistência financeira multi-tabela"
            savings = 25
        # Medium complexity: multi-table joins, revenue aggregations, rankings, delays
        elif any(kw in q for kw in ("faturamento", "receita", "top", "mais compraram", "mais vendida", "vendedor", "ticket", "país", "pais", "categoria", "atraso")):
            tier = "MEDIUM"
            reason = "Agregação financeira com JOINs entre Orders, Order Details e dimensões alocada ao gemini-4-neon."
            skill = "northwind_analytical_sql"
            validator = "Gate AST SELECT-only + verificação de faturamento com desconto"
            savings = 62
        # Low complexity (Downgrade by Default): single table lookup, stock check, simple listing
        else:
            tier = "LOW"
            reason = "Downgrade by Default: consulta operacional direta alocada ao gemini-4-hydrogen (effort=low)."
            skill = "northwind_fast_lookup"
            validator = "Gate AST SELECT-only + schema output"
            savings = 88

        tier_meta = HARNESS_TIER_MODELS[tier]
        plan = {
            "correlation_id": corr_id,
            "chat_id": str(chat_id),
            "analise_complexidade": reason,
            "economia_estimada_pct": savings,
            "circuit_breaker_triggered": False,
            "circuit_breaker_events": [],
            "plano_execucao": [
                {
                    "etapa": 1,
                    "skill": skill,
                    "tier": tier,
                    "modelo_selecionado": tier_meta["canonical"],
                    "effort": tier_meta["effort"],
                    "justificativa_custo_performance": reason,
                    "contexto_minimo": f"prompt='{user_message[:90]}', chat_id='{chat_id}'",
                    "validador_aceite": validator,
                }
            ],
        }
        self.routing_plans_by_chat[str(chat_id)] = plan
        return tier, plan

    def get_last_routing_plan(self, chat_id: str = "default") -> Dict[str, Any]:
        return self.routing_plans_by_chat.get(
            str(chat_id),
            {
                "status": "no_plan_yet",
                "message": "Nenhuma consulta processada nesta sessão ainda.",
            },
        )

    def _execute_tool_call(self, func_name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatches tool execution and attaches a 1-turn Post-Tool Hint."""
        if func_name == "execute_sql":
            query = args.get("query", "")
            res = execute_sql(query)
            if res.get("status") == "error":
                res["_harness_hint"] = POST_TOOL_HINTS["execute_sql_error"]
            elif res.get("row_count", 0) == 0:
                res["_harness_hint"] = POST_TOOL_HINTS["execute_sql_empty"]
            else:
                res["_harness_hint"] = POST_TOOL_HINTS["execute_sql_success"]
            return res
        elif func_name == "get_executive_kpis":
            res = get_executive_kpis()
            res["_harness_hint"] = POST_TOOL_HINTS["get_executive_kpis"]
            return res
        elif func_name == "get_schema_overview":
            res = get_schema_overview()
            res["_harness_hint"] = POST_TOOL_HINTS["get_schema_overview"]
            return res
        else:
            return {
                "status": "error",
                "message": f"Ferramenta desconhecida: {func_name}",
                "_harness_hint": "Use apenas execute_sql, get_executive_kpis ou get_schema_overview.",
            }

    def _send_gemini_request(self, contents: List[Dict[str, Any]], tier: str = "MEDIUM") -> Dict[str, Any]:
        """Sends HTTP request to Gemini REST API using the routed tier's model priority list."""
        tier_models = HARNESS_TIER_MODELS.get(tier, HARNESS_TIER_MODELS["MEDIUM"])["api_models"]
        models_to_try = list(dict.fromkeys(tier_models + [self.model] + FALLBACK_MODELS))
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
                    "temperature": 0.15 if tier == "LOW" else 0.2,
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
                    self.model = current_model
                    return data
            except urllib.error.HTTPError as e:
                err_body = e.read().decode("utf-8")
                last_error = f"Erro na API do Google Gemini ({current_model} - Status {e.code}): {err_body}"
                if e.code in (404, 429, 503):
                    continue
                raise RuntimeError(last_error)

        raise RuntimeError(last_error or "Não foi possível conectar com nenhum modelo disponível.")

    def ask(self, user_message: str, chat_id: str = "default") -> str:
        """
        Main Harness Loop:
        1. Classifies task and emits JSON Routing Plan (Downgrade by Default).
        2. Isolates conversation state by chat_id.
        3. Runs tool loop with Post-Tool Hints and Circuit Breaker tier escalation on SQL failure.
        """
        chat_key = str(chat_id)
        active_tier, routing_plan = self.classify_and_plan(user_message, chat_id=chat_key)

        if not self.is_configured():
            msg_lower = user_message.lower()
            if "kpi" in msg_lower or "faturamento" in msg_lower or "resumo" in msg_lower:
                kpis = get_executive_kpis()
                fin = kpis.get("financial_summary", {})
                return (
                    "🏛️ *PAINEL EXECUTIVO NORTHWIND (Modo Local Nível 0 — Zero-LLM)*\n\n"
                    f"💰 *Faturamento Total:* $ {fin.get('total_revenue', 0):,.2f}\n"
                    f"📦 *Volume de Pedidos:* {fin.get('total_orders', 0):,}\n"
                    f"🎟️ *Ticket Médio:* $ {fin.get('avg_ticket', 0):,.2f}\n\n"
                    f"🧭 *Roteador Harness:* `{routing_plan['plano_execucao'][0]['modelo_selecionado']}` "
                    f"(Economia: `{routing_plan['economia_estimada_pct']}%`)"
                )
            elif "tabela" in msg_lower or "schema" in msg_lower:
                schema = get_schema_overview()
                tables_list = "\n".join([f"• `{t}`" for t in schema["tables"].keys()])
                return f"🗺️ *Tabelas Disponíveis na Northwind:*\n\n{tables_list}"
            else:
                return (
                    "⚠️ *Chave GEMINI_API_KEY não configurada!*\n\n"
                    "Para conversar com o harness autônomo do Gemini:\n"
                    "1. Obtenha sua chave em: https://aistudio.google.com/\n"
                    "2. Adicione no arquivo `.env`: `GEMINI_API_KEY=sua_chave`\n"
                    "3. Reinicie o bot!"
                )

        session_history = self.sessions_by_chat.setdefault(chat_key, [])
        contents = list(session_history)
        contents.append({
            "role": "user",
            "parts": [{"text": user_message}]
        })

        # Tool calling loop (max 5 iterations) with Circuit Breaker
        for iteration in range(5):
            res = self._send_gemini_request(contents, tier=active_tier)
            candidates = res.get("candidates", [])
            if not candidates:
                return "❌ Nenhuma resposta gerada pelo modelo."

            model_content = candidates[0].get("content", {})
            parts = model_content.get("parts", [])

            func_call = None
            text_response = ""
            for p in parts:
                if "functionCall" in p:
                    func_call = p["functionCall"]
                if "text" in p:
                    text_response += p["text"]

            if not func_call:
                contents.append({"role": "model", "parts": parts})
                self.sessions_by_chat[chat_key] = contents[-8:]
                return text_response

            fn_name = func_call.get("name")
            fn_args = func_call.get("args", {})
            tool_output = self._execute_tool_call(fn_name, fn_args)

            # Circuit Breaker: if tool returned an error, escalate model tier immediately!
            if tool_output.get("status") == "error":
                prev_model = HARNESS_TIER_MODELS.get(active_tier, HARNESS_TIER_MODELS["LOW"])["canonical"]
                active_tier = TIER_ESCALATION.get(active_tier, "HIGH")
                new_model = HARNESS_TIER_MODELS[active_tier]["canonical"]
                routing_plan["circuit_breaker_triggered"] = True
                routing_plan["circuit_breaker_events"].append({
                    "iteration": iteration + 1,
                    "tool": fn_name,
                    "from_model": prev_model,
                    "to_model": new_model,
                    "error": tool_output.get("message", "SQL error"),
                })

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

        return "⚠️ Limite de chamadas de ferramentas atingido pelo guardrail do orquestrador."
