# utils/db_core.py
from __future__ import annotations
import io
import os
import sqlite3
import tempfile
from typing import Optional
import streamlit as st

SEED_DIR = os.path.join(os.path.dirname(__file__), "..", "db")
SEED_SQLITE = os.path.abspath(os.path.join(SEED_DIR, "seed.sqlite"))
SEED_SQL = os.path.abspath(os.path.join(SEED_DIR, "Northwind.sql"))

@st.cache_resource(show_spinner=False)
def _load_seed_bytes() -> bytes:
    os.makedirs(SEED_DIR, exist_ok=True)
    if os.path.exists(SEED_SQLITE):
        with open(SEED_SQLITE, "rb") as f:
            return f.read()
    # Побудова з .sql, якщо .sqlite немає
    if os.path.exists(SEED_SQL):
        with sqlite3.connect(":memory:") as tmp:
            sql = open(SEED_SQL, "r", encoding="utf-8", errors="ignore").read()
            tmp.executescript(sql)
            # backup у файл і зчитати байти
            with tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False) as tf:
                tmp_path = tf.name
            try:
                with sqlite3.connect(tmp_path) as dst:
                    tmp.backup(dst)
                with open(tmp_path, "rb") as f:
                    return f.read()
            finally:
                try: os.remove(tmp_path)
                except OSError: pass
    raise FileNotFoundError("Seed DB is missing: add db/seed.sqlite or db/Northwind.sql")

# ——————————————————————————————————————————————————————
# СТВОРЕННЯ СЕСІЙНОГО ПІДКЛЮЧЕННЯ (in‑memory) ЗІ ЗРАЗКА
# ——————————————————————————————————————————————————————

def _harden(conn: sqlite3.Connection) -> None:
    try:
        conn.enable_load_extension(False)
    except Exception:
        pass
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = MEMORY;")


def create_new_session_conn() -> sqlite3.Connection:
    seed = _load_seed_bytes()
    # джерело лише для бекапу → in-memory ціль
    with tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False) as tf:
        tf.write(seed)
        src_path = tf.name
    try:
        src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
        dst = sqlite3.connect(":memory:", check_same_thread=False)
        src.backup(dst)
        src.close()
    finally:
        try: os.remove(src_path)
        except OSError: pass
    _harden(dst)
    # NOTE: прогрес-хендлер тепер ставиться лише в run_sql(), а не глобально,
    # щоб не зривати iterdump/інспекцію схеми.
    return dst


def get_conn() -> sqlite3.Connection:
    if "conn" not in st.session_state or st.session_state.conn is None:
        st.session_state.conn = create_new_session_conn()
    return st.session_state.conn


def reset_db() -> None:
    try:
        if "conn" in st.session_state and st.session_state.conn is not None:
            st.session_state.conn.close()
    except Exception:
        pass
    st.session_state.conn = create_new_session_conn()


def backup_to_bytes(conn: sqlite3.Connection) -> bytes:
    with tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False) as tf:
        tmp_path = tf.name
    try:
        with sqlite3.connect(tmp_path) as dst:
            conn.backup(dst)
        with open(tmp_path, "rb") as f:
            return f.read()
    finally:
        try: os.remove(tmp_path)
        except OSError: pass


def load_sqlite_bytes(db_bytes: bytes) -> None:
    # заміна поточної БД
    try:
        if "conn" in st.session_state and st.session_state.conn is not None:
            st.session_state.conn.close()
    except Exception:
        pass
    with tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False) as tf:
        tf.write(db_bytes)
        src_path = tf.name
    try:
        src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
        dst = sqlite3.connect(":memory:", check_same_thread=False)
        src.backup(dst)
        src.close()
    finally:
        try: os.remove(src_path)
        except OSError: pass
    _harden(dst)
    st.session_state.conn = dst


def load_sql_script(sql_text: str) -> None:
    try:
        if "conn" in st.session_state and st.session_state.conn is not None:
            st.session_state.conn.close()
    except Exception:
        pass
    dst = sqlite3.connect(":memory:", check_same_thread=False)
    _harden(dst)
    dst.executescript(sql_text)
    st.session_state.conn = dst