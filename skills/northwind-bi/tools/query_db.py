#!/usr/bin/env python3
"""
CLI Query Tool for OpenClaw Skill: northwind-bi
Allows OpenClaw agent to execute validated read-only SQL queries or view database schema.
"""

import sys
import os
import json
import argparse

# Add project root to sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.tools import execute_sql, get_schema_overview, format_table_for_telegram


def main():
    parser = argparse.ArgumentParser(description="Query Northwind Database for OpenClaw Agent")
    parser.add_argument("--sql", type=str, help="SQL SELECT query to execute")
    parser.add_argument("--schema", action="store_true", help="Print schema overview")
    parser.add_argument("--json", action="store_true", help="Output raw JSON instead of formatted text")
    parser.add_argument("--max-rows", type=int, default=25, help="Maximum number of rows to return")

    args = parser.parse_args()

    if args.schema:
        schema = get_schema_overview()
        if args.json:
            print(json.dumps(schema, indent=2, ensure_ascii=False))
        else:
            print("🗺️ MAPA DE TABELAS NORTHWIND:")
            for table, cols in schema["tables"].items():
                print(f" • {table}: {', '.join(cols[:8])}{'...' if len(cols) > 8 else ''}")
            print("\n🔗 PRINCIPAIS RELACIONAMENTOS:")
            for rel in schema["key_relationships"]:
                print(f" • {rel}")
        return

    if not args.sql:
        parser.print_help()
        sys.exit(1)

    result = execute_sql(args.sql, max_rows=args.max_rows)

    if args.json:
        print(json.dumps(result, indent=2, default=str, ensure_ascii=False))
        return

    if result["status"] == "error":
        print(f"❌ Erro ao executar consulta:\n{result['message']}")
        sys.exit(1)

    print(f"📊 Consulta Executada ({result['row_count']} registros):\n")
    print(format_table_for_telegram(result["rows"]))


if __name__ == "__main__":
    main()
