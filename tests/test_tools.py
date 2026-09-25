"""
Unit tests for Northwind BI tools and SQL security layer.
Can be executed with: python3 -m unittest tests/test_tools.py
"""

import unittest
from src.database import db
from src.tools import (
    validate_safe_sql,
    execute_sql,
    get_schema_overview,
    get_executive_kpis,
    format_table_for_telegram
)


class TestNorthwindSecurityAndTools(unittest.TestCase):

    def test_database_connection(self):
        """Verifies database is reachable and contains key tables."""
        schema = db.get_schema()
        self.assertIn("Orders", schema)
        self.assertIn("Products", schema)
        self.assertIn("Customers", schema)
        self.assertIn("Categories", schema)

    def test_sql_validator_allows_safe_queries(self):
        """Valid read-only queries should pass validation."""
        safe, reason = validate_safe_sql("SELECT * FROM Products LIMIT 10;")
        self.assertTrue(safe, f"Safe query failed: {reason}")

        safe, reason = validate_safe_sql("""
            WITH TopCategories AS (
                SELECT CategoryID, COUNT(*) AS count
                FROM Products
                GROUP BY CategoryID
            )
            SELECT * FROM TopCategories;
        """)
        self.assertTrue(safe, f"CTE query failed: {reason}")

    def test_sql_validator_blocks_mutations(self):
        """Destructive and mutation statements must be blocked."""
        dangerous_queries = [
            "DROP TABLE Customers;",
            "DELETE FROM Orders WHERE OrderID = 10248;",
            "UPDATE Products SET UnitPrice = 0;",
            "INSERT INTO Categories (CategoryName) VALUES ('Malicious');",
            "ALTER TABLE Employees ADD COLUMN hacked TEXT;",
            "TRUNCATE TABLE Shippers;",
            "SELECT * FROM Orders; DROP TABLE Customers;",
            "-- malicious comment \n DROP TABLE Orders;",
            "/* block comment */ DELETE FROM Products;"
        ]
        for query in dangerous_queries:
            safe, reason = validate_safe_sql(query)
            self.assertFalse(safe, f"Security failed to block: {query} (Reason: {reason})")

    def test_execute_sql_success(self):
        """Safe execution should return structured results."""
        res = execute_sql("SELECT CategoryID, CategoryName FROM Categories ORDER BY CategoryID LIMIT 3;")
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["row_count"], 3)
        self.assertIn("CategoryID", res["columns"])
        self.assertIn("CategoryName", res["columns"])

    def test_executive_kpis(self):
        """Executive KPIs should contain revenue, orders, and top entities."""
        kpis = get_executive_kpis()
        self.assertIn("financial_summary", kpis)
        self.assertIn("top_products", kpis)
        self.assertIn("top_customers", kpis)
        self.assertIn("top_employees", kpis)
        self.assertGreater(kpis["financial_summary"]["total_revenue"], 1000)

    def test_telegram_table_formatter(self):
        """Formatter should render monospace code blocks."""
        sample_rows = [
            {"Produto": "Chai", "Preco": 18.0},
            {"Produto": "Chang", "Preco": 19.0}
        ]
        formatted = format_table_for_telegram(sample_rows)
        self.assertTrue(formatted.startswith("```"))
        self.assertTrue(formatted.endswith("```"))
        self.assertIn("Chai", formatted)


if __name__ == "__main__":
    unittest.main()
