"""
Database connection manager supporting SQLite and PostgreSQL for Northwind.
Zero external dependencies required (uses built-in sqlite3).
Resilient on read-only serverless filesystems (e.g., Vercel /tmp bootstrap + URI mode=ro).
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
import urllib.parse
import urllib.request
from typing import List, Dict, Any, Optional, Tuple

logger = logging.getLogger("northwind.database")

DEFAULT_DB_DOWNLOAD_URL = (
    "https://raw.githubusercontent.com/jpwhite3/northwind-SQLite3/master/dist/northwind.db"
)
TMP_SQLITE_PATH = "/tmp/northwind.db"
_DB_BOOTSTRAP_LOCK = threading.Lock()


def load_env_file(filepath: Optional[str] = None) -> None:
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
        self.db_url = db_url if db_url is not None else os.getenv("DATABASE_URL")
        self.db_path = db_path or os.getenv("DATABASE_PATH") or DEFAULT_SQLITE_PATH

        # Ensure SQLite path is absolute (unless :memory:)
        if self.db_path != ":memory:" and not os.path.isabs(self.db_path):
            self.db_path = os.path.join(BASE_DIR, self.db_path)

    def _is_valid_sqlite_file(self, path: str) -> bool:
        try:
            return os.path.exists(path) and os.path.getsize(path) > 1024
        except OSError:
            return False

    def resolve_sqlite_path(self) -> str:
        """
        Locates a readable Northwind SQLite database.
        Order:
          1. Configured db_path (e.g. data/northwind.db)
          2. Serverless cache (/tmp/northwind.db)
          3. Auto-download to /tmp/northwind.db when running in ephemeral/serverless environments
        """
        if self.db_path == ":memory:":
            return self.db_path

        if self._is_valid_sqlite_file(self.db_path):
            return self.db_path

        if self._is_valid_sqlite_file(TMP_SQLITE_PATH):
            return TMP_SQLITE_PATH

        auto_download = os.getenv("AUTO_DOWNLOAD_DB", "1").strip().lower() not in ("0", "false", "no")
        if not auto_download:
            raise FileNotFoundError(
                f"Banco SQLite não encontrado em {self.db_path}. "
                "Execute 'python3 scripts/setup_db.py' para inicializar."
            )

        with _DB_BOOTSTRAP_LOCK:
            # Double-check after acquiring lock
            if self._is_valid_sqlite_file(self.db_path):
                return self.db_path
            if self._is_valid_sqlite_file(TMP_SQLITE_PATH):
                return TMP_SQLITE_PATH

            source_url = os.getenv("NORTHWIND_DB_URL", DEFAULT_DB_DOWNLOAD_URL)
            target_path = self.db_path
            target_dir = os.path.dirname(target_path)

            # On read-only serverless filesystems (e.g. Vercel /var/task), write into /tmp
            try:
                os.makedirs(target_dir, exist_ok=True)
                probe_file = os.path.join(target_dir, ".write_probe")
                with open(probe_file, "wb") as fp:
                    fp.write(b"ok")
                os.remove(probe_file)
            except OSError:
                target_path = TMP_SQLITE_PATH
                os.makedirs(os.path.dirname(target_path), exist_ok=True)

            tmp_download = f"{target_path}.downloading"
            try:
                logger.info("Baixando Northwind SQLite automaticamente para %s", target_path)
                req = urllib.request.Request(
                    source_url,
                    headers={"User-Agent": "openclaw-northwind-bot/2.0"},
                )
                with urllib.request.urlopen(req, timeout=25) as resp:
                    with open(tmp_download, "wb") as out_fp:
                        while True:
                            chunk = resp.read(65536)
                            if not chunk:
                                break
                            out_fp.write(chunk)
                os.replace(tmp_download, target_path)
                return target_path
            except Exception as exc:
                try:
                    if os.path.exists(tmp_download):
                        os.remove(tmp_download)
                except OSError:
                    pass
                raise FileNotFoundError(
                    f"Banco SQLite não encontrado em {self.db_path} e falha no download automático: {exc}"
                ) from exc

    def get_connection(self):
        """Returns active read-only database connection depending on configuration."""
        if self.db_url:
            import psycopg2
            return psycopg2.connect(self.db_url)

        resolved_path = self.resolve_sqlite_path()
        if resolved_path == ":memory:":
            conn = sqlite3.connect(resolved_path)
            conn.row_factory = sqlite3.Row
            return conn

        encoded_path = urllib.parse.quote(resolved_path, safe="/:")
        # Prefer read-only URI mode so read-only serverless directories never fail on journal/lock creation
        for uri in (
            f"file:{encoded_path}?mode=ro",
            f"file:{encoded_path}?mode=ro&immutable=1",
        ):
            try:
                conn = sqlite3.connect(uri, uri=True, timeout=10)
                conn.row_factory = sqlite3.Row
                return conn
            except sqlite3.Error:
                continue

        conn = sqlite3.connect(resolved_path, timeout=10)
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

    def health_check(self) -> Dict[str, Any]:
        """Lightweight database connectivity check for /health endpoints."""
        try:
            rows = self.execute_query("SELECT COUNT(*) AS cnt FROM Orders;", max_rows=1)
            orders_count = rows[0].get("cnt", 0) if rows else 0
            return {
                "ok": True,
                "engine": "postgresql" if self.db_url else "sqlite",
                "orders_count": orders_count,
            }
        except Exception as exc:
            return {
                "ok": False,
                "engine": "postgresql" if self.db_url else "sqlite",
                "error": str(exc),
            }


# Singleton instance
db = NorthwindDB()
