from __future__ import annotations

import io
from datetime import datetime

import pandas as pd
import streamlit as st

from utils.db_core import (
    backup_to_bytes,
    get_conn,
    load_sql_script,
    load_sqlite_bytes,
    reset_db,
)
from utils.exec import run_sql
from utils.schema import ascii_er, db_info, foreign_keys, list_objects, table_info
from utils.sql_tools import find_access_parameters, format_sql, is_select_like, split_sql


st.set_page_config(page_title="SQL Tryit (SQLite)", layout="wide")
st.markdown(
    """
<style>
  .block-container { padding-top: 0.75rem; }
  h1 { margin-top: 0rem; }
</style>
""",
    unsafe_allow_html=True,
)


if "history" not in st.session_state:
    st.session_state.history = []
if "editor" not in st.session_state:
    st.session_state.editor = "SELECT * FROM Customers;"
if "pending_parameter_sql" not in st.session_state:
    st.session_state.pending_parameter_sql = ""
if "pending_parameter_names" not in st.session_state:
    st.session_state.pending_parameter_names = []
if "last_result" not in st.session_state:
    st.session_state.last_result = None


def execute_sql(sql: str, parameters: dict[str, str] | None = None):
    res = run_sql(get_conn(), sql, parameters)
    st.session_state.last_result = res
    st.session_state.history.append(
        {
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "sql": sql,
            "msg": res.message,
            "sec": round(res.seconds, 3),
        }
    )
    return res


def render_result(res) -> None:
    st.info(f"{res.message} (in {res.seconds:.3f}s)")
    if res.df is not None and not res.df.empty:
        st.dataframe(res.df, use_container_width=True)


st.title("SQL Tryit - SQLite sandbox")
st.caption("Inspired by W3Schools Tryit")

colL, colR = st.columns([0.4, 0.6], gap="large")

with colL:
    st.subheader("Editor")
    sql_text = st.text_area(
        "Your SQL",
        value=st.session_state.editor,
        height=280,
        label_visibility="collapsed",
    )
    st.session_state.editor = sql_text

    b_run, b_explain, b_format, b_clear = st.columns([0.22, 0.22, 0.22, 0.22])
    do_run = b_run.button("Run", use_container_width=True, type="primary")
    do_explain = b_explain.button("Explain", use_container_width=True)
    do_format = b_format.button("Format", use_container_width=True)
    do_clear = b_clear.button("Clear", use_container_width=True)

    b_reset, b_save, b_dump = st.columns([0.3, 0.3, 0.3])
    do_reset = b_reset.button("Reset DB", use_container_width=True)

    db_bytes = backup_to_bytes(get_conn())
    b_save.download_button(
        "Save DB",
        use_container_width=True,
        data=db_bytes,
        file_name="session.sqlite",
        mime="application/octet-stream",
    )

    sio = io.StringIO()
    for line in get_conn().iterdump():
        sio.write(f"{line}\n")
    dump_text = sio.getvalue()
    b_dump.download_button(
        "Export DB",
        use_container_width=True,
        data=dump_text,
        file_name="dump.sql",
        mime="text/sql",
    )

    st.markdown("---")
    st.subheader("Upload DB / SQL")
    with st.form(key="upload_form", clear_on_submit=True):
        up = st.file_uploader(
            "Load a .sqlite or .sql file to replace current session DB",
            type=["sqlite", "db", "sql"],
            accept_multiple_files=False,
        )
        submitted = st.form_submit_button("Upload & apply")
    if submitted and up is not None:
        name = up.name.lower()
        if name.endswith(".sql"):
            load_sql_script(up.read().decode("utf-8", errors="ignore"))
            st.success("Loaded SQL script into a fresh database.")
        else:
            load_sqlite_bytes(up.read())
            st.success("Loaded SQLite file.")
        st.rerun()

with colR:
    st.subheader("Results")
    tabs = st.tabs(["Results", "Schema", "History", "ASCII ER", "Info"])

    if do_reset:
        reset_db()
        st.session_state.last_result = None
        st.session_state.pending_parameter_sql = ""
        st.session_state.pending_parameter_names = []
        st.toast("Database restored from seed.")
        st.rerun()

    if do_clear:
        st.session_state.editor = ""
        st.session_state.last_result = None
        st.session_state.pending_parameter_sql = ""
        st.session_state.pending_parameter_names = []
        st.rerun()

    if do_format and st.session_state.editor.strip():
        st.session_state.editor = format_sql(st.session_state.editor)
        st.rerun()

    if do_run and st.session_state.editor.strip():
        param_names = find_access_parameters(st.session_state.editor, get_conn())
        if param_names:
            st.session_state.pending_parameter_sql = st.session_state.editor
            st.session_state.pending_parameter_names = param_names
            st.session_state.last_result = None
        else:
            st.session_state.pending_parameter_sql = ""
            st.session_state.pending_parameter_names = []
            with tabs[0]:
                render_result(execute_sql(st.session_state.editor))
    elif do_explain and st.session_state.editor.strip():
        statements = split_sql(st.session_state.editor)
        last = statements[-1] if statements else ""
        with tabs[0]:
            if is_select_like(last):
                q = "EXPLAIN QUERY PLAN " + last
                try:
                    df = pd.read_sql_query(q, get_conn())
                    st.dataframe(df, use_container_width=True)
                except Exception as e:
                    st.error(str(e))
            else:
                st.warning("EXPLAIN is available only for SELECT/WITH.")

    with tabs[0]:
        if st.session_state.pending_parameter_names:
            st.info("This query has Access-style parameters. Enter values to run it.")
            with st.form("parameter_form"):
                values = {}
                for name in st.session_state.pending_parameter_names:
                    values[name] = st.text_input(name, key=f"param_{name}")
                submitted_params = st.form_submit_button("Run with parameters", type="primary")
            if submitted_params:
                res = execute_sql(st.session_state.pending_parameter_sql, values)
                st.session_state.pending_parameter_sql = ""
                st.session_state.pending_parameter_names = []
                render_result(res)
        elif st.session_state.last_result is not None and not (do_run or do_explain):
            render_result(st.session_state.last_result)

    with tabs[1]:
        objs = list_objects(get_conn())
        st.dataframe(objs, use_container_width=True, height=280)
        inspectable = objs.query("type in ['table', 'view']")[["type", "name"]]
        object_options = [
            f"{row.name} ({row.type})" for row in inspectable.itertuples(index=False)
        ]
        if object_options:
            selected = st.selectbox("Inspect object", object_options)
            object_name = selected.rsplit(" (", 1)[0]
            object_type = selected.rsplit(" (", 1)[1].rstrip(")")
            st.write("**Columns**")
            st.dataframe(table_info(get_conn(), object_name), use_container_width=True)
            if object_type == "table":
                st.write("**Foreign keys**")
                st.dataframe(foreign_keys(get_conn(), object_name), use_container_width=True)
            else:
                st.caption("Views do not store foreign keys, but their columns are shown here.")

    with tabs[3]:
        er = ascii_er(get_conn())
        st.code(er, language="text")
        st.download_button(
            "Download ASCII ER (.txt)",
            data=er,
            file_name="er_diagram.txt",
            mime="text/plain",
        )

    with tabs[2]:
        if not st.session_state.history:
            st.caption("No history yet.")
        else:
            for i, h in enumerate(reversed(st.session_state.history[-200:]), start=1):
                with st.expander(f"{h['ts']} - {h['msg']} ({h['sec']}s)"):
                    st.code(h["sql"], language="sql")
                    if st.button("Load into editor", key=f"load_{i}"):
                        st.session_state.editor = h["sql"]
                        st.rerun()

    with tabs[4]:
        st.dataframe(db_info(get_conn()), use_container_width=True)
        st.caption("Session-backed in-memory SQLite with safe defaults. Reset restores seed DB.")
