"""
Google Gemini Autonomous Agent Core & Cognitive Harness for Northwind Analytics.
Implements:
  - Model Routing Matrix (Zero-LLM, gemini-4-hydrogen, gemini-4-neon, gemini-4-argon)
  - Downgrade by Default & Circuit Breaker escalation on SQL tool errors
  - Isolated Working Memory & History per chat_id
  - Post-Tool Hints to prevent loops and enforce financial formatting
  - Resilient multi-model fallback chain + dynamic model discovery + Level-0 business fallback
Uses standard library urllib.request (zero external pip packages required).
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Dict, List, Optional, Tuple

from src.database import load_env_file
from src.tools import execute_sql, get_executive_kpis, get_schema_overview

load_env_file()

logger = logging.getLogger("northwind.agent")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
DEFAULT_GEMINI_MODEL = "gemini-flash-latest"
GEMINI_MODEL = os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
BASE_API_URL = "https://generativelanguage.googleapis.com/v1beta/models"

# Known deprecated or retired Gemini model IDs that should be normalized automatically
DEPRECATED_MODEL_PREFIXES = (
    "gemini-1.0",
    "gemini-1.5",
    "gemini-2.0",
    "gemini-3.5-flash",
    "gemini-3.5-pro",
)

# Canonical Gemini 4 Harness Tiers -> Live REST API model chain (rolling aliases + pinned active models)
HARNESS_TIER_MODELS: Dict[str, Dict[str, Any]] = {
    "ZERO_LLM": {
        "canonical": "deterministic-template",
        "api_models": [],
        "effort": "low",
        "cost_weight": 0.0,
    },
    "LOW": {
        "canonical": "gemini-4-hydrogen",
        "api_models": [
            "gemini-flash-lite-latest",
            "gemini-3.1-flash-lite",
            "gemini-3.5-flash-lite",
            "gemini-flash-latest",
        ],
        "effort": "low",
        "cost_weight": 0.12,
    },
    "MEDIUM": {
        "canonical": "gemini-4-neon",
        "api_models": [
            "gemini-flash-latest",
            "gemini-3.6-flash",
            "gemini-3.8-flash",
            "gemini-flash-lite-latest",
            "gemini-3.1-flash-lite",
        ],
        "effort": "medium",
        "cost_weight": 0.38,
    },
    "HIGH": {
        "canonical": "gemini-4-argon",
        "api_models": [
            "gemini-pro-latest",
            "gemini-flash-latest",
            "gemini-3.8-flash",
            "gemini-3.6-flash",
        ],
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

FALLBACK_MODELS: List[str] = [
    "gemini-flash-latest",
    "gemini-flash-lite-latest",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-pro-latest",
]

# HTTP status codes that justify falling back to another model candidate
FALLBACK_HTTP_CODES = (400, 404, 429, 500, 502, 503, 504)
# HTTP status codes that indicate invalid/unauthorized credentials (fail fast to fallback responder)
AUTH_ERROR_HTTP_CODES = (401, 403)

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


def _normalize_model_name(model_name: Optional[str]) -> str:
    """Normalizes deprecated/blank Gemini model IDs to active rolling aliases."""
    cleaned = (model_name or "").strip()
    if cleaned.startswith("models/"):
        cleaned = cleaned[len("models/"):]
    if not cleaned:
        return DEFAULT_GEMINI_MODEL
    if cleaned in ("gemini-3.5-flash", "gemini-3.5-pro"):
        return DEFAULT_GEMINI_MODEL if "flash" in cleaned else "gemini-pro-latest"
    for prefix in ("gemini-1.0", "gemini-1.5", "gemini-2.0"):
        if cleaned.startswith(prefix):
            return DEFAULT_GEMINI_MODEL
    return cleaned


def _trim_conversation_history(contents: List[Dict[str, Any]], max_items: int = 8) -> List[Dict[str, Any]]:
    """
    Trims session history while guaranteeing it always starts with a 'user' turn
    so Gemini never rejects orphaned 'model' or 'function' turns with HTTP 400.
    """
    if len(contents) <= max_items:
        trimmed = list(contents)
    else:
        trimmed = list(contents[-max_items:])

    while trimmed and trimmed[0].get("role") != "user":
        trimmed.pop(0)
    return trimmed


class GeminiNorthwindAgent:
    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None):
        if api_key is not None:
            self.api_key = api_key
        else:
            self.api_key = os.getenv("GEMINI_API_KEY")

        raw_model = model if model is not None else os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
        self.model = _normalize_model_name(raw_model)

        # Isolated conversation memory and routing plans indexed by chat_id
        self.sessions_by_chat: Dict[str, List[Dict[str, Any]]] = {"default": []}
        self.routing_plans_by_chat: Dict[str, Dict[str, Any]] = {}
        self._discovered_models_cache: Optional[List[str]] = None

    @property
    def chat_history(self) -> List[Dict[str, Any]]:
        """Backwards-compatible property for default session history."""
        return self.sessions_by_chat.setdefault("default", [])

    @chat_history.setter
    def chat_history(self, value: List[Dict[str, Any]]) -> None:
        self.sessions_by_chat["default"] = value

    def is_configured(self) -> bool:
        return bool(self.api_key and self.api_key.strip() and not self.api_key.startswith("your_"))

    def _sanitize_error(self, text: str) -> str:
        """Removes API keys or query-string credentials from logs and error diagnostics."""
        safe = str(text or "")
        if self.api_key:
            safe = safe.replace(self.api_key, "[REDACTED]")
        safe = re.sub(r"([?&]key=)[^&\s\"']+", r"\1[REDACTED]", safe)
        return safe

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
        elif any(kw in q for kw in (
            "por que", "causa", "anomalia", "comparativo anual",
            "tendência", "tendencia", "estrategia", "estratégia", "margem",
        )):
            tier = "HIGH"
            reason = "Análise estratégica multi-etapas exige raciocínio denso do gemini-4-argon."
            skill = "northwind_strategic_reasoning"
            validator = "Gate AST SELECT-only + consistência financeira multi-tabela"
            savings = 25
        # Medium complexity: multi-table joins, revenue aggregations, rankings, delays
        elif any(kw in q for kw in (
            "faturamento", "receita", "top", "mais compraram",
            "mais vendida", "vendedor", "ticket", "país", "pais", "categoria", "atraso",
        )):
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
            "fallback_events": [],
            "api_model_used": None,
            "latency_ms": None,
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

    def _discover_available_models(self, tier: str = "MEDIUM") -> List[str]:
        """
        Queries GET /v1beta/models once to discover active generateContent models
        for this API key when static candidates return 404.
        """
        if self._discovered_models_cache is not None:
            return list(self._discovered_models_cache)

        if not self.is_configured():
            return []

        url = f"{BASE_API_URL}?key={self.api_key}"
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            logger.warning("Falha na autodescoberta de modelos Gemini: %s", self._sanitize_error(str(exc)))
            self._discovered_models_cache = []
            return []

        excluded_tokens = ("embedding", "imagen", "veo", "aqa", "tts", "audio", "robotics", "computer-use")
        discovered: List[str] = []
        for item in payload.get("models", []):
            methods = item.get("supportedGenerationMethods", [])
            if "generateContent" not in methods:
                continue
            raw_name = item.get("name", "")
            short_name = raw_name[len("models/"):] if raw_name.startswith("models/") else raw_name
            lower_name = short_name.lower()
            if not lower_name.startswith("gemini-"):
                continue
            if any(tok in lower_name for tok in excluded_tokens):
                continue
            discovered.append(short_name)

        def _rank(name: str) -> Tuple[int, str]:
            low = name.lower()
            if tier == "LOW":
                if "flash-lite" in low:
                    return (0, low)
                if "flash" in low:
                    return (1, low)
                return (2, low)
            if tier == "HIGH":
                if "pro" in low:
                    return (0, low)
                if "flash" in low:
                    return (1, low)
                return (2, low)
            # MEDIUM default: prefer flash
            if "flash" in low and "lite" not in low:
                return (0, low)
            if "flash-lite" in low:
                return (1, low)
            return (2, low)

        ranked = sorted(discovered, key=_rank)
        self._discovered_models_cache = ranked[:6]
        return list(self._discovered_models_cache)

    def _build_payload(
        self,
        contents: List[Dict[str, Any]],
        tier: str,
        include_temperature: bool = True,
    ) -> Dict[str, Any]:
        generation_config: Dict[str, Any] = {"maxOutputTokens": 2048}
        if include_temperature:
            generation_config["temperature"] = 0.15 if tier == "LOW" else 0.2

        return {
            "contents": contents,
            "systemInstruction": {
                "parts": [{"text": SYSTEM_INSTRUCTION}]
            },
            "tools": [{"functionDeclarations": TOOL_DEFINITIONS}],
            "generationConfig": generation_config,
        }

    def _post_generate_content(self, model_name: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        url = f"{BASE_API_URL}/{model_name}:generateContent?key={self.api_key}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=25) as response:
            return json.loads(response.read().decode("utf-8"))

    def _send_gemini_request(
        self,
        contents: List[Dict[str, Any]],
        tier: str = "MEDIUM",
        routing_plan: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Sends HTTP request to Gemini REST API using the routed tier's model priority list.
        Handles:
          - HTTP 400 retry without deprecated `temperature` parameter
          - Multi-model fallback across (400, 404, 429, 500, 502, 503, 504) and network timeouts
          - Fast fail on 401/403 (invalid API key)
          - Dynamic GET /v1beta/models discovery if all static candidates return 404
        """
        tier_models = HARNESS_TIER_MODELS.get(tier, HARNESS_TIER_MODELS["MEDIUM"])["api_models"]
        models_to_try = list(dict.fromkeys(tier_models + [self.model] + FALLBACK_MODELS))
        last_error: Optional[str] = None
        saw_not_found = False

        def _try_models(candidates: List[str]) -> Optional[Dict[str, Any]]:
            nonlocal last_error, saw_not_found
            for current_model in candidates:
                for include_temp in (True, False):
                    payload = self._build_payload(contents, tier=tier, include_temperature=include_temp)
                    try:
                        data = self._post_generate_content(current_model, payload)
                        self.model = current_model
                        if routing_plan is not None:
                            routing_plan["api_model_used"] = current_model
                        return data
                    except urllib.error.HTTPError as e:
                        try:
                            err_body = e.read().decode("utf-8", errors="replace")
                        except Exception:
                            err_body = str(e)
                        safe_err = self._sanitize_error(err_body[:400])
                        last_error = f"Erro na API Gemini ({current_model} - HTTP {e.code}): {safe_err}"
                        logger.warning("%s", last_error)

                        if routing_plan is not None:
                            routing_plan.setdefault("fallback_events", []).append({
                                "model": current_model,
                                "http_status": e.code,
                                "without_temperature": not include_temp,
                            })

                        if e.code in AUTH_ERROR_HTTP_CODES:
                            raise RuntimeError(last_error) from e

                        if e.code == 400 and include_temp:
                            # Retry same model once without temperature (Gemini 3.x strict params)
                            continue

                        if e.code == 404:
                            saw_not_found = True

                        if e.code in FALLBACK_HTTP_CODES:
                            break

                        raise RuntimeError(last_error) from e
                    except (urllib.error.URLError, TimeoutError, OSError) as e:
                        safe_err = self._sanitize_error(str(e))
                        last_error = f"Falha de rede ao chamar Gemini ({current_model}): {safe_err}"
                        logger.warning("%s", last_error)
                        if routing_plan is not None:
                            routing_plan.setdefault("fallback_events", []).append({
                                "model": current_model,
                                "error": "network_or_timeout",
                            })
                        break
            return None

        result = _try_models(models_to_try)
        if result is not None:
            return result

        # If static candidates returned 404, auto-discover active models for this API key once
        if saw_not_found:
            discovered = [m for m in self._discover_available_models(tier=tier) if m not in models_to_try]
            if discovered:
                result = _try_models(discovered)
                if result is not None:
                    return result

        raise RuntimeError(last_error or "Não foi possível conectar com nenhum modelo Gemini disponível.")

    def _deterministic_fallback_answer(
        self,
        user_message: str,
        routing_plan: Dict[str, Any],
        reason: str,
    ) -> str:
        """
        Level-0 deterministic business fallback when Gemini API is unavailable,
        unconfigured, or quota-exhausted. Never leaves the user without grounded data.
        """
        q = (user_message or "").lower()
        tier_model = routing_plan["plano_execucao"][0]["modelo_selecionado"]

        try:
            if any(kw in q for kw in ("tabela", "schema", "coluna", "estrutura")):
                schema = get_schema_overview()
                tables_list = "\n".join([f"• `{t}` ({len(cols)} colunas)" for t, cols in schema["tables"].items()])
                return (
                    f"🗺️ *Tabelas Disponíveis na Northwind (Modo Contingência Nível 0)*\n\n"
                    f"{tables_list}\n\n"
                    f"_Nota: {reason}_"
                )

            kpis = get_executive_kpis()
            fin = kpis.get("financial_summary", {})

            if any(kw in q for kw in ("estoque", "reposição", "reposicao", "zerado", "crítico", "critico")):
                alerts = kpis.get("inventory_alerts", [])
                lines = [
                    f" {i}. *{p['ProductName']}* — Estoque: `{p['UnitsInStock']}` | Ponto Reposição: `{p['ReorderLevel']}`"
                    for i, p in enumerate(alerts, 1)
                ]
                return (
                    "📦 *ALERTAS DE ESTOQUE CRÍTICO (Modo Contingência Nível 0)*\n\n"
                    + ("\n".join(lines) if lines else "_Nenhum produto em nível crítico._")
                    + f"\n\n_Nota: {reason}_"
                )

            if any(kw in q for kw in ("cliente", "clientes", "compraram")):
                custs = kpis.get("top_customers", [])
                lines = [
                    f" {i}. *{c['CompanyName']}* ({c['Country']}) — $ {c['total_spent']:,.2f} ({c['total_orders']} pedidos)"
                    for i, c in enumerate(custs, 1)
                ]
                return (
                    "👥 *TOP 5 CLIENTES NORTHWIND (Modo Contingência Nível 0)*\n\n"
                    + "\n".join(lines)
                    + f"\n\n_Nota: {reason}_"
                )

            if any(kw in q for kw in ("vendedor", "vendedores", "funcionário", "funcionario", "margaret")):
                emps = kpis.get("top_employees", [])
                lines = [
                    f" {i}. *{e['EmployeeName']}* ({e['Title']}) — $ {e['total_sales']:,.2f} ({e['orders_closed']} pedidos)"
                    for i, e in enumerate(emps, 1)
                ]
                return (
                    "🏅 *TOP VENDEDORES NORTHWIND (Modo Contingência Nível 0)*\n\n"
                    + "\n".join(lines)
                    + f"\n\n_Nota: {reason}_"
                )

            if any(kw in q for kw in ("produto", "produtos", "vendido", "vendidos", "categoria")):
                prods = kpis.get("top_products", [])
                lines = [
                    f" {i}. *{p['ProductName']}* ({p['CategoryName']}) — $ {p['revenue']:,.2f} ({p['total_units_sold']:,} un.)"
                    for i, p in enumerate(prods, 1)
                ]
                return (
                    "🏆 *TOP 5 PRODUTOS POR RECEITA (Modo Contingência Nível 0)*\n\n"
                    + "\n".join(lines)
                    + f"\n\n_Nota: {reason}_"
                )

            top_prods = "\n".join([
                f" {i}. {p['ProductName']} ($ {p['revenue']:,.2f})"
                for i, p in enumerate(kpis.get("top_products", [])[:3], 1)
            ])
            return (
                "🏛️ *PAINEL EXECUTIVO NORTHWIND (Modo Contingência Nível 0 — Zero-LLM)*\n\n"
                f"💰 *Faturamento Total:* $ {fin.get('total_revenue', 0):,.2f}\n"
                f"📦 *Volume de Pedidos:* {fin.get('total_orders', 0):,}\n"
                f"🎟️ *Ticket Médio:* $ {fin.get('avg_ticket', 0):,.2f}\n\n"
                f"🏆 *Top 3 Produtos:*\n{top_prods}\n\n"
                f"🧭 *Roteador Harness:* `{tier_model}` (Economia: `{routing_plan['economia_estimada_pct']}%`)\n"
                f"💡 Use `/kpi`, `/schema` ou `/ajuda` para comandos diretos.\n"
                f"_Nota: {reason}_"
            )
        except Exception as db_exc:
            logger.error("Erro no fallback local Nível 0: %s", db_exc)
            return (
                "⚠️ *Serviço temporariamente indisponível.*\n\n"
                f"Motivo: {reason}\n"
                "Tente novamente em instantes ou utilize `/kpi` e `/schema`."
            )

    def ask(self, user_message: str, chat_id: str = "default") -> str:
        """
        Main Harness Loop:
        1. Classifies task and emits JSON Routing Plan (Downgrade by Default).
        2. Isolates conversation state by chat_id.
        3. Runs tool loop with Post-Tool Hints and Circuit Breaker tier escalation on SQL failure.
        4. Guarantees a grounded fallback response if Gemini API is temporarily unreachable.
        """
        started = time.monotonic()
        chat_key = str(chat_id)
        active_tier, routing_plan = self.classify_and_plan(user_message, chat_id=chat_key)

        if not self.is_configured():
            routing_plan["latency_ms"] = round((time.monotonic() - started) * 1000, 1)
            return self._deterministic_fallback_answer(
                user_message,
                routing_plan,
                reason="GEMINI_API_KEY não configurada no ambiente.",
            )

        session_history = _trim_conversation_history(self.sessions_by_chat.setdefault(chat_key, []))
        contents = list(session_history)
        contents.append({
            "role": "user",
            "parts": [{"text": user_message}]
        })

        # Tool calling loop (max 5 iterations) with Circuit Breaker
        try:
            for iteration in range(5):
                res = self._send_gemini_request(contents, tier=active_tier, routing_plan=routing_plan)
                candidates = res.get("candidates", [])
                if not candidates:
                    routing_plan["latency_ms"] = round((time.monotonic() - started) * 1000, 1)
                    return "❌ Nenhuma resposta gerada pelo modelo. Tente reformular sua pergunta ou use `/kpi`."

                model_content = candidates[0].get("content", {})
                parts = model_content.get("parts", [])

                func_calls = [p["functionCall"] for p in parts if "functionCall" in p]
                text_response = "".join(p.get("text", "") for p in parts if "text" in p and not p.get("thought"))

                if not func_calls:
                    contents.append({"role": "model", "parts": parts})
                    self.sessions_by_chat[chat_key] = _trim_conversation_history(contents, max_items=8)
                    routing_plan["latency_ms"] = round((time.monotonic() - started) * 1000, 1)
                    return text_response.strip() or "✅ Consulta concluída sem texto adicional."

                # Preserve full model parts (including Gemini 3.x thoughtSignature if present)
                contents.append({"role": "model", "parts": parts})

                function_response_parts: List[Dict[str, Any]] = []
                for func_call in func_calls:
                    fn_name = func_call.get("name", "")
                    fn_args = func_call.get("args", {}) or {}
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

                    function_response_parts.append({
                        "functionResponse": {
                            "name": fn_name,
                            "response": {"output": tool_output}
                        }
                    })

                contents.append({
                    "role": "function",
                    "parts": function_response_parts,
                })

            routing_plan["latency_ms"] = round((time.monotonic() - started) * 1000, 1)
            return "⚠️ Limite de chamadas de ferramentas atingido pelo guardrail do orquestrador. Tente ser mais específico ou use `/kpi`."
        except Exception as exc:
            safe_exc = self._sanitize_error(str(exc))
            logger.error("Falha na execução do agente Gemini (chat_id=%s): %s", chat_key, safe_exc)
            routing_plan["api_error"] = safe_exc
            routing_plan["fallback_mode"] = "ZERO_LLM_CONTINGENCY"
            routing_plan["latency_ms"] = round((time.monotonic() - started) * 1000, 1)
            return self._deterministic_fallback_answer(
                user_message,
                routing_plan,
                reason="API Gemini temporariamente indisponível ou sem cota — exibindo dados reais locais do banco Northwind.",
            )
