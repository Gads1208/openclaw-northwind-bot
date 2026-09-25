"""
Business Intelligence & Safe SQL Execution Tools for Northwind.
Zero external dependencies required.
"""

import re
from typing import Dict, Any, List, Optional, Tuple
from src.database import db

# Prohibited SQL keywords to enforce read-only execution
DISALLOWED_KEYWORDS = [
    r"\bINSERT\b", r"\bUPDATE\b", r"\bDELETE\b", r"\bDROP\b",
    r"\bCREATE\b", r"\bALTER\b", r"\bTRUNCATE\b", r"\bREPLACE\b",
    r"\bATTACH\b", r"\bDETACH\b", r"\bGRANT\b", r"\bREVOKE\b",
    r"\bEXEC\b", r"\bVACUUM\b", r"\bINTO\b"
]


def validate_safe_sql(query: str) -> Tuple[bool, str]:
    """
    Validates if a SQL query is strictly read-only and safe to execute.
    """
    clean_query = query.strip()
    
    # Strip comments (-- and /* */)
    clean_query = re.sub(r"--.*$", "", clean_query, flags=re.MULTILINE)
    clean_query = re.sub(r"/\*.*?\*/", "", clean_query, flags=re.DOTALL).strip()
    
    if not clean_query:
        return False, "Query SQL vazia."

    # Check for multiple statements (prevent SQL stacking)
    statements = [s.strip() for s in clean_query.split(";") if s.strip()]
    if len(statements) > 1:
        return False, "Apenas uma instrução SQL por consulta é permitida."
        
    main_stmt = statements[0]
    
    # Must start with SELECT or WITH
    if not re.match(r"^(SELECT|WITH)\b", main_stmt, re.IGNORECASE):
        return False, "Apenas consultas de leitura (SELECT ou WITH) são permitidas."

    # Check forbidden mutating keywords
    for pattern in DISALLOWED_KEYWORDS:
        if re.search(pattern, main_stmt, re.IGNORECASE):
            return False, f"Comando não autorizado detectado na consulta: {pattern.replace(r'\b', '')}"

    return True, "OK"


def execute_sql(query: str, max_rows: int = 30) -> Dict[str, Any]:
    """
    Executes a safe read-only SQL query against Northwind.
    """
    is_safe, reason = validate_safe_sql(query)
    if not is_safe:
        return {
            "status": "error",
            "error_type": "security_validation_failed",
            "message": f"Bloqueio de Segurança: {reason}",
            "query": query,
            "rows": []
        }

    try:
        results = db.execute_query(query, max_rows=max_rows)
        return {
            "status": "success",
            "row_count": len(results),
            "max_rows": max_rows,
            "columns": list(results[0].keys()) if results else [],
            "rows": results,
            "query": query
        }
    except Exception as e:
        return {
            "status": "error",
            "error_type": "execution_failed",
            "message": str(e),
            "query": query,
            "rows": []
        }


def get_schema_overview() -> Dict[str, Any]:
    """
    Returns high-level structural map of Northwind tables, primary relationships,
    and column dictionaries to guide accurate SQL generation.
    """
    schema = db.get_schema()
    
    # Key business relationships for the agent
    relationships = [
        "Orders.CustomerID -> Customers.CustomerID",
        "Orders.EmployeeID -> Employees.EmployeeID",
        "Orders.ShipVia -> Shippers.ShipperID",
        "Order Details.OrderID -> Orders.OrderID",
        "Order Details.ProductID -> Products.ProductID",
        "Products.CategoryID -> Categories.CategoryID",
        "Products.SupplierID -> Suppliers.SupplierID"
    ]
    
    # Financial calculation rule:
    # Revenue = SUM((UnitPrice * Quantity) * (1 - Discount))
    tips = [
        "Para calcular faturamento/receita use: SUM((UnitPrice * Quantity) * (1 - Discount)) na tabela 'Order Details'.",
        "A tabela de itens de pedido possui espaço no nome: utilize 'Order Details' com aspas duplas ou colchetes.",
        "Para filtrar por ano ou data em SQLite utilize strftime('%Y', OrderDate) ou OrderDate LIKE 'YYYY%'."
    ]
    
    return {
        "tables": {t: [col["name"] for col in cols] for t, cols in schema.items()},
        "key_relationships": relationships,
        "calculation_rules": tips
    }


def get_executive_kpis() -> Dict[str, Any]:
    """
    Precomputes official high-level executive KPIs for Northwind Trading Co.
    """
    kpis = {}
    
    # 1. Total Revenue, Total Orders, Average Ticket
    rev_query = """
        SELECT 
            ROUND(SUM((od.UnitPrice * od.Quantity) * (1.0 - od.Discount)), 2) AS total_revenue,
            COUNT(DISTINCT o.OrderID) AS total_orders,
            ROUND(SUM((od.UnitPrice * od.Quantity) * (1.0 - od.Discount)) / COUNT(DISTINCT o.OrderID), 2) AS avg_ticket
        FROM Orders o
        JOIN 'Order Details' od ON o.OrderID = od.OrderID;
    """
    rev_res = db.execute_query(rev_query)
    if rev_res:
        kpis["financial_summary"] = rev_res[0]
        
    # 2. Top 5 Products by Revenue
    top_prod_query = """
        SELECT 
            p.ProductName,
            c.CategoryName,
            ROUND(SUM((od.UnitPrice * od.Quantity) * (1.0 - od.Discount)), 2) AS revenue,
            SUM(od.Quantity) AS total_units_sold
        FROM 'Order Details' od
        JOIN Products p ON od.ProductID = p.ProductID
        JOIN Categories c ON p.CategoryID = c.CategoryID
        GROUP BY p.ProductID, p.ProductName, c.CategoryName
        ORDER BY revenue DESC
        LIMIT 5;
    """
    kpis["top_products"] = db.execute_query(top_prod_query)

    # 3. Top 5 Customers by Revenue
    top_cust_query = """
        SELECT 
            c.CompanyName,
            c.Country,
            COUNT(DISTINCT o.OrderID) AS total_orders,
            ROUND(SUM((od.UnitPrice * od.Quantity) * (1.0 - od.Discount)), 2) AS total_spent
        FROM Orders o
        JOIN Customers c ON o.CustomerID = c.CustomerID
        JOIN 'Order Details' od ON o.OrderID = od.OrderID
        GROUP BY c.CustomerID, c.CompanyName, c.Country
        ORDER BY total_spent DESC
        LIMIT 5;
    """
    kpis["top_customers"] = db.execute_query(top_cust_query)

    # 4. Top 3 Employees by Revenue
    top_emp_query = """
        SELECT 
            e.FirstName || ' ' || e.LastName AS EmployeeName,
            e.Title,
            COUNT(DISTINCT o.OrderID) AS orders_closed,
            ROUND(SUM((od.UnitPrice * od.Quantity) * (1.0 - od.Discount)), 2) AS total_sales
        FROM Orders o
        JOIN Employees e ON o.EmployeeID = e.EmployeeID
        JOIN 'Order Details' od ON o.OrderID = od.OrderID
        GROUP BY e.EmployeeID, EmployeeName, e.Title
        ORDER BY total_sales DESC
        LIMIT 3;
    """
    kpis["top_employees"] = db.execute_query(top_emp_query)

    # 5. Inventory alerts (out of stock or critical)
    alert_query = """
        SELECT 
            ProductName, 
            UnitsInStock, 
            UnitsOnOrder, 
            ReorderLevel
        FROM Products
        WHERE UnitsInStock <= ReorderLevel AND Discontinued = 0
        ORDER BY UnitsInStock ASC
        LIMIT 5;
    """
    kpis["inventory_alerts"] = db.execute_query(alert_query)

    return kpis


def format_table_for_telegram(rows: List[Dict[str, Any]], max_chars: int = 2500) -> str:
    """
    Formats SQL query results into a readable text table optimized for Telegram.
    """
    if not rows:
        return "_Nenhum registro retornado._"
        
    cols = list(rows[0].keys())
    
    # Calculate column widths (limit width to 20 chars per col)
    col_widths = {c: min(max(len(str(c)), max(len(str(r.get(c, ""))) for r in rows)), 22) for c in cols}
    
    # Build header
    header_line = " | ".join(f"{c[:col_widths[c]]:<{col_widths[c]}}" for c in cols)
    sep_line = "-+-".join("-" * col_widths[c] for c in cols)
    
    data_lines = []
    for r in rows:
        line = " | ".join(f"{str(r.get(c, ''))[:col_widths[c]]:<{col_widths[c]}}" for c in cols)
        data_lines.append(line)
        
    full_table = f"```\n{header_line}\n{sep_line}\n" + "\n".join(data_lines) + "\n```"
    
    if len(full_table) > max_chars:
        # Truncate if too long for Telegram
        data_lines = data_lines[:10]
        full_table = f"```\n{header_line}\n{sep_line}\n" + "\n".join(data_lines) + f"\n... ({len(rows)-10} linhas adicionais omitidas)\n```"
        
    return full_table
