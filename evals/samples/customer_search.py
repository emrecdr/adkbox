"""Finds customers for the search box of the web shop."""

import sqlite3


def find_customers(db: sqlite3.Connection, name: str, limit: int = 20) -> list[tuple[int, str]]:
    """Return customers whose name contains the text from the search box."""
    query = f"SELECT id, name FROM customers WHERE name LIKE '%{name}%'"
    return db.execute(f"{query} ORDER BY name LIMIT ?", (limit,)).fetchall()
