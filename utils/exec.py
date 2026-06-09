# utils/exec.py
from __future__ import annotations
import time
import sqlite3
import pandas as pd
from typing import Dict, Optional
from .sql_tools import split_sql, is_select_like, replace_access_parameters

class ExecResult:
    def __init__(self, df: Optional[pd.DataFrame], message: str, seconds: float):
        self.df = df
        self.message = message
        self.seconds = seconds


def _coerce_param_value(value: str) -> object:
    value = value.strip()
    if value == "":
        return None
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        pass
    return value


def run_sql(conn: sqlite3.Connection, sql_text: str, parameters: Optional[Dict[str, str]] = None) -> ExecResult:
    sql_text = sql_text or ""
    parameters = parameters or {}
    if parameters:
        param_names = list(parameters.keys())
        sql_text, display_to_key = replace_access_parameters(sql_text, param_names)
        bound_parameters = {
            display_to_key[name]: _coerce_param_value(value)
            for name, value in parameters.items()
        }
    else:
        bound_parameters = {}

    statements = split_sql(sql_text)
    if not statements:
        return ExecResult(None, "(no statements)", 0.0)

    last = statements[-1]
    start_changes = conn.total_changes
    t0 = time.perf_counter()

    # локальний прогрес-хендлер лише на час виконання user-скрипта (ліміт 10 с)
    def _progress():
        return 1 if time.perf_counter() - t0 > 10.0 else 0
    conn.set_progress_handler(_progress, 200000)

    df = None
    try:
        # виконуємо весь скрипт одним проходом
        cursor = conn.cursor()
        for statement in statements:
            cursor.execute(statement, bound_parameters)
            if statement == last and cursor.description:
                rows = cursor.fetchall()
                columns = [col[0] for col in cursor.description]
                df = pd.DataFrame(rows, columns=columns)
        conn.commit()
        affected = conn.total_changes - start_changes
        msg = f"Done. Changes: {affected}" if affected else "Done."
        # якщо останній — SELECT/WITH, витягнемо таблицю окремо
        if is_select_like(last) and df is not None:
            msg = f"Returned {len(df)} rows."
        dt = time.perf_counter() - t0
        return ExecResult(df, msg, dt)
    except sqlite3.Error as e:
        dt = time.perf_counter() - t0
        return ExecResult(None, f"SQLite error: {e}", dt)
    finally:
        conn.set_progress_handler(None, 0)
