"""
Database connection manager supporting SQLite and PostgreSQL for Northwind.
Zero external dependencies required (uses built-in sqlite3).
"""

import os
import sqlite3
from typing import List, Dict, Any, Optional, Tuple


def load_env_file(filepath: Optional[str] = None):
    """Fallback .env loader without requiring external libraries."""
    if not filepath:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        filepath = os.path.join(base, ".env")
    if os.path.exists(filepath):
        with open(filepath, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, val = line.split("=", 1)
                    key = key.strip()
                    val = val.strip().strip('"').strip("'")
                    if key not in os.environ:
                        os.environ[key] = val


# Attempt to load .env
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    load_env_file()

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_SQLITE_PATH = os.path.join(BASE_DIR, "data", "northwind.db")


class NorthwindDB:
    def __init__(self, db_path: Optional[str] = None, db_url: Optional[str] = None):
        self.db_url = db_url or os.getenv("DATABASE_URL")
        self.db_path = db_path or os.getenv("DATABASE_PATH") or DEFAULT_SQLITE_PATH
        
        # Ensure SQLite path is absolute
        if not os.path.isabs(self.db_path):
            self.db_path = os.path.join(BASE_DIR, self.db_path)

    def get_connection(self):
        """Returns active database connection depending on configuration."""
        if self.db_url:
            import psycopg2
            return psycopg2.connect(self.db_url)
        else:
            if not os.path.exists(self.db_path):
                raise FileNotFoundError(
                    f"Banco SQLite não encontrado em {self.db_path}. Execute 'python scripts/setup_db.py' para inicializar."
                )
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            return conn

    def execute_query(self, query: str, params: Optional[Tuple] = None, max_rows: int = 50) -> List[Dict[str, Any]]:
        """
        Executes a SQL query and returns results as list of dictionaries.
        Limits results to max_rows to avoid overflowing message payloads.
        """
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            if params:
                cursor.execute(query, params)
            else:
                cursor.execute(query)

            if cursor.description is None:
                return []

            columns = [col[0] for col in cursor.description]
            rows = cursor.fetchmany(max_rows)
            return [dict(zip(columns, row)) for row in rows]
        finally:
            conn.close()

    def get_schema(self) -> Dict[str, List[Dict[str, str]]]:
        """
        Extracts tables, columns, and types from database.
        """
        conn = self.get_connection()
        schema: Dict[str, List[Dict[str, str]]] = {}
        try:
            cursor = conn.cursor()
            if self.db_url:
                cursor.execute("""
                    SELECT table_name, column_name, data_type 
                    FROM information_schema.columns 
                    WHERE table_schema = 'public'
                    ORDER BY table_name, ordinal_position;
                """)
                for table, col, dtype in cursor.fetchall():
                    if table not in schema:
                        schema[table] = []
                    schema[table].append({"name": col, "type": dtype})
            else:
                cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
                tables = [r[0] for r in cursor.fetchall() if not r[0].startswith("sqlite_")]
                for table in tables:
                    cursor.execute(f"PRAGMA table_info('{table}')")
                    cols = cursor.fetchall()
                    schema[table] = [{"name": c[1], "type": c[2]} for c in cols]
            return schema
        finally:
            conn.close()


# Singleton instance
db = NorthwindDB()
