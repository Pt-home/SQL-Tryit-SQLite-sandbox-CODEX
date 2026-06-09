# tools/build_seed.py
"""
Конвертує db/Northwind.sql → db/seed.sqlite.
Запуск:
    python tools/build_seed.py
"""
from __future__ import annotations
import os, sqlite3

ROOT = os.path.dirname(os.path.dirname(__file__))
DB_DIR = os.path.join(ROOT, "db")
SQL_IN = os.path.join(DB_DIR, "Northwind.sql")
SQLITE_OUT = os.path.join(DB_DIR, "seed.sqlite")

os.makedirs(DB_DIR, exist_ok=True)

with open(SQL_IN, "r", encoding="utf-8", errors="ignore") as f:
    sql = f.read()

if os.path.exists(SQLITE_OUT):
    os.remove(SQLITE_OUT)

conn = sqlite3.connect(SQLITE_OUT)
try:
    conn.executescript(sql)
    conn.commit()
finally:
    conn.close()

print("OK →", SQLITE_OUT)