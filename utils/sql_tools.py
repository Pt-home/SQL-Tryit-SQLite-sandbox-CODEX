# utils/sql_tools.py
from __future__ import annotations
import re
import sqlparse
import sqlite3
from typing import Dict, List, Tuple

_DEF_KEYWORDS = ("SELECT", "WITH")

def is_select_like(sql: str) -> bool:
    if not sql:
        return False
    # прибрати коментарі та пробіли на початку
    s = sql.strip()
    # зняти дужки навколо одиночного select
    while s.startswith("(") and s.endswith(")"):
        s = s[1:-1].strip()
    # відсіяти початкові коментарі /* ... */
    s = re.sub(r"^/\*.*?\*/", "", s, flags=re.S)
    # перше слово
    first = sqlparse.parse(s)[0].tokens[0].value.upper() if sqlparse.parse(s) else s.split()[0].upper()
    return any(first.startswith(k) for k in _DEF_KEYWORDS)

def split_sql(sql: str) -> list[str]:
    return [s for s in sqlparse.split(sql) if s.strip()]

def format_sql(sql: str) -> str:
    return sqlparse.format(sql, reindent=True, keyword_case="upper")


_BRACKET_TOKEN_RE = re.compile(r"\[([^\]]+)\]")


def _schema_identifiers(conn: sqlite3.Connection) -> set[str]:
    identifiers: set[str] = set()
    rows = conn.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type IN ('table', 'view', 'trigger', 'index')"
    ).fetchall()
    for (name,) in rows:
        identifiers.add(str(name).lower())
        safe = str(name).replace("'", "''")
        if str(name).lower().startswith("sqlite_"):
            continue
        try:
            for col in conn.execute(f"PRAGMA table_info('{safe}')"):
                identifiers.add(str(col[1]).lower())
        except sqlite3.Error:
            pass
    return identifiers


def find_access_parameters(sql: str, conn: sqlite3.Connection) -> List[str]:
    """Return Access-style [name] parameters that are not known schema identifiers."""
    if not sql:
        return []

    identifiers = _schema_identifiers(conn)
    params: List[str] = []
    seen: set[str] = set()
    for match in _BRACKET_TOKEN_RE.finditer(sql):
        name = match.group(1).strip()
        if not name:
            continue
        if name.lower() in identifiers:
            continue
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        params.append(name)
    return params


def replace_access_parameters(sql: str, param_names: List[str]) -> Tuple[str, Dict[str, str]]:
    """Replace [name] parameters with SQLite named placeholders."""
    name_to_key = {name.lower(): f"access_param_{i}" for i, name in enumerate(param_names)}

    def repl(match: re.Match[str]) -> str:
        name = match.group(1).strip()
        key = name_to_key.get(name.lower())
        if key is None:
            return match.group(0)
        return f":{key}"

    display_to_key = {name: name_to_key[name.lower()] for name in param_names}
    return _BRACKET_TOKEN_RE.sub(repl, sql), display_to_key
