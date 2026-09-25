#!/usr/bin/env python3
"""
CLI Executive KPIs Tool for OpenClaw Skill: northwind-bi
Generates a structured executive performance report for Northwind Trading Co.
"""

import sys
import os
import json
import argparse

# Add project root to sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.tools import get_executive_kpis


def main():
    parser = argparse.ArgumentParser(description="Executive KPIs Report for OpenClaw Agent")
    parser.add_argument("--json", action="store_true", help="Output raw JSON instead of formatted text")
    args = parser.parse_args()

    kpis = get_executive_kpis()

    if args.json:
        print(json.dumps(kpis, indent=2, default=str, ensure_ascii=False))
        return

    fin = kpis.get("financial_summary", {})
    total_rev = fin.get("total_revenue", 0)
    total_orders = fin.get("total_orders", 0)
    avg_ticket = fin.get("avg_ticket", 0)

    print("══════════════════════════════════════════════════════")
    print(" 🏛️ PAINEL EXECUTIVO DE VENDAS - NORTHWIND TRADING CO.")
    print("══════════════════════════════════════════════════════\n")

    print("💰 RESUMO FINANCEIRO GERAL:")
    print(f" • Faturamento Total:   $ {total_rev:,.2f}")
    print(f" • Volume de Pedidos:   {total_orders:,}")
    print(f" • Ticket Médio:        $ {avg_ticket:,.2f}\n")

    print("🏆 TOP 3 PRODUTOS MAIS LUCRATIVOS:")
    for i, p in enumerate(kpis.get("top_products", [])[:3], 1):
        print(f" {i}. {p['ProductName']} ({p['CategoryName']}) -> $ {p['revenue']:,.2f} ({p['total_units_sold']:,} un.)")

    print("\n🏢 TOP 3 PRINCIPAIS CLIENTES:")
    for i, c in enumerate(kpis.get("top_customers", [])[:3], 1):
        print(f" {i}. {c['CompanyName']} ({c['Country']}) -> $ {c['total_spent']:,.2f} em {c['total_orders']} pedidos")

    print("\n👔 VENDEDORES LÍDERES EM FECHAMENTO:")
    for i, e in enumerate(kpis.get("top_employees", [])[:3], 1):
        print(f" {i}. {e['EmployeeName']} ({e['Title']}) -> $ {e['total_sales']:,.2f} ({e['orders_closed']} pedidos)")

    alerts = kpis.get("inventory_alerts", [])
    if alerts:
        print("\n⚠️ ALERTA DE ESTOQUE CRÍTICO:")
        for p in alerts[:3]:
            print(f" • {p['ProductName']}: {p['UnitsInStock']} em estoque (Ponto de Reposição: {p['ReorderLevel']})")

    print("\n══════════════════════════════════════════════════════")


if __name__ == "__main__":
    main()
