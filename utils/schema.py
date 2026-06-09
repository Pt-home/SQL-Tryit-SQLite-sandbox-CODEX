from __future__ import annotations
import sqlite3
import pandas as pd
from typing import Dict, List, Tuple

def list_objects(conn: sqlite3.Connection) -> pd.DataFrame:
    q = (
        "SELECT type, name, tbl_name, sql "
        "FROM sqlite_master "
        "WHERE type IN ('table','view','trigger','index') "
        "ORDER BY CASE type WHEN 'table' THEN 0 WHEN 'view' THEN 1 "
        "WHEN 'index' THEN 2 ELSE 3 END, name;"
    )
    return pd.read_sql_query(q, conn)

def table_info(conn: sqlite3.Connection, table: str) -> pd.DataFrame:
    safe = table.replace("'", "''")
    return pd.read_sql_query(f"PRAGMA table_info('{safe}')", conn)

def foreign_keys(conn: sqlite3.Connection, table: str) -> pd.DataFrame:
    safe = table.replace("'", "''")
    return pd.read_sql_query(f"PRAGMA foreign_key_list('{safe}')", conn)

def db_info(conn: sqlite3.Connection) -> pd.DataFrame:
    rows: List[Tuple[str, object]] = []
    pragmas = [
        "foreign_keys","journal_mode","auto_vacuum","cache_size",
        "page_size","synchronous","wal_autocheckpoint","read_uncommitted"
    ]
    for p in pragmas:
        try:
            v = conn.execute(f"PRAGMA {p}").fetchone()
            rows.append((p, v[0] if v else None))
        except Exception:
            rows.append((p, None))
    return pd.DataFrame(rows, columns=["pragma","value"])

# -----------------------------
# ASCII ER generation
# -----------------------------

def _get_tables(conn: sqlite3.Connection) -> List[str]:
    cur = conn.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY 1"
    )
    return [r[0] for r in cur.fetchall()]


def _get_table_like_objects(conn: sqlite3.Connection) -> List[Tuple[str, str]]:
    cur = conn.execute(
        "SELECT name, type FROM sqlite_master "
        "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' "
        "ORDER BY CASE type WHEN 'table' THEN 0 ELSE 1 END, name"
    )
    return [(r[0], r[1]) for r in cur.fetchall()]

def _get_pk_cols(conn: sqlite3.Connection, table: str) -> List[str]:
    safe = table.replace("'", "''")
    return [r[1] for r in conn.execute(f"PRAGMA table_info('{safe}')") if r[5] and r[5] > 0]

def _get_columns(conn: sqlite3.Connection, table: str) -> List[Tuple[str,str,bool,bool]]:
    safe = table.replace("'", "''")
    cols: List[Tuple[str,str,bool,bool]] = []
    for cid, name, ctype, notnull, dflt, pk in conn.execute(f"PRAGMA table_info('{safe}')"):
        cols.append((name, ctype or "", bool(pk), bool(notnull)))
    return cols

def _get_fk_edges(conn: sqlite3.Connection, table: str) -> List[Tuple[str,str,str,str]]:
    # returns (from_col, ref_table, to_col, table)
    safe = table.replace("'", "''")
    edges: List[Tuple[str,str,str,str]] = []
    for row in conn.execute(f"PRAGMA foreign_key_list('{safe}')"):
        # row: (id, seq, table, from, to, on_update, on_delete, match)
        from_col = row[3]
        ref_table = row[2]
        to_col = row[4]
        edges.append((from_col, ref_table, to_col, table))
    return edges
    
def _sqlite_affinity(ctype: str) -> str:
    # https://www.sqlite.org/datatype3.html#type_affinity
    t = (ctype or "").upper()
    if "INT" in t:
        return "INTEGER"
    if "CHAR" in t or "CLOB" in t or "TEXT" in t:
        return "TEXT"
    if "BLOB" in t or t.strip() == "":
        return "BLOB"
    if "REAL" in t or "FLOA" in t or "DOUB" in t:
        return "REAL"
    return "NUMERIC"

def _is_integer_type(ctype: str) -> bool:
    return _sqlite_affinity(ctype) == "INTEGER"

def _augment_fk_edges_by_pkname(
    conn: sqlite3.Connection,
    tables: List[str],
    pk_map: Dict[str, set],
    ) -> List[Tuple[str, str, str, str]]:
    """
    Додає зв’язки T.col -> R.col якщо:
      - col НЕ PK у T,
      - col має INTEGER-афініті,
      - існує таблиця R, у якої PK містить колонку з таким самим ім’ям,
      - R != T (без самозв’язків).
    Повертає кортежі (from_col, ref_table, to_col, table=T).
    """
    edges: List[Tuple[str, str, str, str]] = []

    # map: pkColumnName -> [tables where it's a PK]
    pkname_to_tables: Dict[str, List[str]] = {}
    for r in tables:
        for pkc in pk_map.get(r, set()):
            pkname_to_tables.setdefault(pkc, []).append(r)

    for t in tables:
        # швидкий доступ до PK-колонок цієї таблиці
        own_pks = pk_map.get(t, set())
        for name, ctype, is_pk, notnull in _get_columns(conn, t):
            if is_pk:
                continue
            if not _is_integer_type(ctype):
                continue
            # шукаємо інші таблиці, де ІМ'Я колонки збігається з їх PK-колонкою
            candidates = pkname_to_tables.get(name, [])
            for ref in candidates:
                if ref == t:
                    continue  # забороняємо self-edge
                # to_col = та сама назва PK у референтній таблиці
                to_col = name
                edges.append((name, ref, to_col, t))

    # дедуп
    uniq: Dict[Tuple[str, str, str, str], Tuple[str, str, str, str]] = {}
    for fr, rt, to, tbl in edges:
        if rt == tbl:
            continue
        uniq[(tbl, fr, rt, to)] = (fr, rt, to, tbl)
    return list(uniq.values())

_DEF_GUESS = True

def _guess_fk_edges(conn: sqlite3.Connection, tables: List[str]) -> List[Tuple[str,str,str,str]]:
    """
    Guess FKs by колонці <Something>ID -> таблиця Something/SomeThings.
    Правила:
      - ігноруємо PK-колонки;
      - НЕ створюємо самозв'язки (tbl == ref) взагалі;
      - працюємо лише з колонками, що закінчуються на 'id'.
    Повертаємо список кортежів: (from_col, ref_table, to_col, table)
    """
    edges: List[Tuple[str,str,str,str]] = []

    lower_to_orig = {t.lower(): t for t in tables}
    pk_map: Dict[str, set] = {t: set(_get_pk_cols(conn, t)) for t in tables}

    def candidate_table_from_col(lname: str) -> str | None:
        if not lname.endswith("id"):
            return None
        base = lname[:-2]  # без 'id'
        for low, orig in lower_to_orig.items():
            # збіг з множиною або одниною
            if base == low or base == low.rstrip("s"):
                return orig
        return None

    for t in tables:
        for name, ctype, is_pk, notnull in _get_columns(conn, t):
            if is_pk:
                continue  # PK не «вгадуємо» як FK
            lname = name.lower()
            ref = candidate_table_from_col(lname)
            if not ref:
                continue
            if ref == t:
                continue  # забороняємо самозв'язок у fallback-режимі

            # PK у цільовій таблиці (якщо нема — ставимо 'id')
            to_cols = list(pk_map.get(ref) or [])
            to_col = to_cols[0] if to_cols else "id"
            edges.append((name, ref, to_col, t))

    # dedupe та страховка від будь-яких випадкових self-edge
    uniq: Dict[Tuple[str,str,str,str], Tuple[str,str,str,str]] = {}
    for fr, rt, to, tbl in edges:
        if rt == tbl:
            continue
        uniq[(tbl, fr, rt, to)] = (fr, rt, to, tbl)
    return list(uniq.values())


def _box_ascii(table: str, columns: List[Tuple[str,str,bool,bool]], fk_from_cols: List[str]) -> str:
    # ASCII-only box to avoid encoding issues on Windows
    header = " " + table + " "
    col_lines: List[str] = []
    for name, ctype, is_pk, notnull in columns:
        flags: List[str] = []
        if is_pk:
            flags.append("PK")
        if name in fk_from_cols:
            flags.append("FK")
        ct = ctype or ""
        flag_str = "/".join(flags) if flags else ""
        line = " {0} : {1}  {2}".format(name, ct, flag_str).rstrip()
        col_lines.append(line)

    width = len(header)
    for s in col_lines:
        if len(s) > width:
            width = len(s)

    top = "+" + ("-" * width) + "+"
    title = "|" + header.ljust(width) + "|"
    sep = "+" + ("-" * width) + "+"

    if col_lines:
        body_lines = ["|" + s.ljust(width) + "|" for s in col_lines]
        body = "\n".join(body_lines)
    else:
        body = "|" + (" " * width) + "|"

    bottom = "+" + ("-" * width) + "+"
    return "\n".join([top, title, sep, body, bottom])

def ascii_er(conn: sqlite3.Connection) -> str:
    objects = _get_table_like_objects(conn)
    tables = [name for name, _type in objects]
    type_map = {name: _type for name, _type in objects}
    if not tables:
        return "(no tables or views)"

    # PK map для швидких рішень
    pk_map: Dict[str, set] = {t: set(_get_pk_cols(conn, t)) for t in tables}

    # 1) Реальні FK
    all_edges: List[Tuple[str, str, str, str]] = []
    edge_map_from: Dict[str, List[str]] = {t: [] for t in tables}
    for t in tables:
        for fr, rt, to, tbl in _get_fk_edges(conn, t):
            all_edges.append((tbl, fr, rt, to))
            edge_map_from.setdefault(tbl, []).append(fr)

    # 2) Підсилення: FK за збігом ІМЕН PK-колонок (завжди, навіть якщо є реальні FK)
    aug = _augment_fk_edges_by_pkname(conn, tables, pk_map)
    # додаємо, уникаючи дублів
    seen = set((tbl, fr, rt, to) for (tbl, fr, rt, to) in all_edges)
    for fr, rt, to, tbl in aug:
        key = (tbl, fr, rt, to)
        if key not in seen:
            all_edges.append(key)
            edge_map_from.setdefault(tbl, []).append(fr)
            seen.add(key)

    # 3) Якщо взагалі немає жодного зв’язку — fallback за назвами таблиць (стара евристика)
    if not all_edges and _DEF_GUESS:
        guessed = _guess_fk_edges(conn, tables)
        for fr, rt, to, tbl in guessed:
            key = (tbl, fr, rt, to)
            if key not in seen and tbl != rt:
                all_edges.append(key)
                edge_map_from.setdefault(tbl, []).append(fr)
                seen.add(key)

    # Безпека: прибрати будь-які self-edges, якщо раптом прослизнули
    all_edges = [e for e in all_edges if e[0] != e[2]]

    # Побудова боксів
    parts: List[str] = []
    for t in tables:
        cols = _get_columns(conn, t)
        fk_cols = edge_map_from.get(t, [])
        title = f"{t} (VIEW)" if type_map.get(t) == "view" else t
        parts.append(_box_ascii(title, cols, fk_cols))
    boxes = "\n\n".join(parts)

    # Секція зв'язків
    rel_lines: List[str] = []
    if all_edges:
        rel_lines.append("")
        rel_lines.append("Relationships:")
        for tbl, fr, rt, to in sorted(all_edges):
            rel_lines.append("  {0}.{1} -> {2}.{3}".format(tbl, fr, rt, to))

    if rel_lines:
        return boxes + "\n" + "\n".join(rel_lines)
    return boxes
