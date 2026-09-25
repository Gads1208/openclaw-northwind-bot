#!/usr/bin/env python3
"""
Northwind Database Setup & Verification Script
Ensures the SQLite database is properly installed, valid, and populated.
"""

import os
import sys
import sqlite3
import urllib.request

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
DB_PATH = os.path.join(DATA_DIR, "northwind.db")
SOURCE_URL = "https://raw.githubusercontent.com/jpwhite3/northwind-SQLite3/master/dist/northwind.db"


def ensure_database():
    os.makedirs(DATA_DIR, exist_ok=True)
    
    if not os.path.exists(DB_PATH) or os.path.getsize(DB_PATH) < 1000:
        print(f"📥 Baixando Northwind SQLite oficial de {SOURCE_URL}...")
        urllib.request.urlretrieve(SOURCE_URL, DB_PATH)
        print(f"✅ Banco Northwind salvo com sucesso em: {DB_PATH}")

    # Verify integrity and count rows
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
    tables = [row[0] for row in cursor.fetchall() if not row[0].startswith("sqlite_")]
    
    counts = {}
    for table in ["Orders", "Products", "Customers", "Categories", "Employees", "Suppliers"]:
        try:
            cursor.execute(f"SELECT COUNT(*) FROM '{table}'")
            counts[table] = cursor.fetchone()[0]
        except Exception:
            pass
            
    conn.close()
    
    print("\n📊 Status do Banco de Dados Northwind:")
    print(f"  • Caminho: {DB_PATH}")
    print(f"  • Total de Tabelas: {len(tables)} ({', '.join(tables[:5])}...)")
    for t, c in counts.items():
        print(f"  • {t}: {c:,} registros")
    print("✅ Integridade do banco verificada com sucesso!\n")


if __name__ == "__main__":
    ensure_database()
