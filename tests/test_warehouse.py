"""Schema creation and bulk loading, against a real Postgres server."""

import datetime as dt

import pandas as pd
import psycopg
import pytest

from pipeline.warehouse import copy_dataframe, init_schema

TABLES = {
    "raw.manifest",
    "bronze.files",
    "bronze.cells",
    "bronze.texts",
    "silver.ammc_fund_category_obs",
    "silver.ammc_asset_composition",
    "silver.bam_series_obs",
    "dq.quarantine",
    "dq.results",
}


def test_init_schema_creates_all_schemas_and_tables(conn):
    init_schema(conn)
    schemas = {name for (name,) in conn.execute("SELECT nspname FROM pg_namespace")}
    assert {"raw", "bronze", "silver", "gold", "dq"} <= schemas
    tables = conn.execute(
        "SELECT schemaname || '.' || tablename FROM pg_tables"
        " WHERE schemaname IN ('raw', 'bronze', 'silver', 'gold', 'dq')"
    )
    assert {name for (name,) in tables} == TABLES


def test_init_schema_twice_keeps_existing_rows(conn):
    init_schema(conn)
    conn.execute("INSERT INTO raw.manifest (file_id) VALUES ('abc')")
    init_schema(conn)
    assert conn.execute("SELECT file_id FROM raw.manifest").fetchall() == [("abc",)]


def test_copy_dataframe_keeps_values_and_turns_missing_into_null(conn):
    init_schema(conn)
    tricky = "Diversifiés\t1\nl'État \\N \"x\""
    df = pd.DataFrame(
        {
            # not in the table's column order; the omitted columns must become NULL
            "value_num": [815559864306.6233, float("nan")],
            "value_text": [tricky, None],
            "row": pd.array([28, None], dtype="Int64"),
            "is_merged": [True, False],
            "file_id": ["f1", "f1"],
        }
    )
    assert copy_dataframe(conn, df, "bronze.cells") == 2
    rows = conn.execute(
        "SELECT file_id, row, value_text, value_num, is_merged, sheet_name FROM bronze.cells ORDER BY row"
    ).fetchall()
    assert rows == [
        ("f1", 28, tricky, 815559864306.6233, True, None),
        ("f1", None, None, None, False, None),
    ]


def test_copy_dataframe_handles_dates_and_timestamps(conn):
    init_schema(conn)
    moment = dt.datetime(2026, 11, 27, 9, 30)
    files = pd.DataFrame({"file_id": ["a", "b"], "processed_at": [moment, None]})
    copy_dataframe(conn, files, "bronze.files")
    query = "SELECT processed_at FROM bronze.files ORDER BY file_id"
    assert conn.execute(query).fetchall() == [(moment,), (None,)]

    obs = pd.DataFrame({"as_of_date": [dt.date(2026, 11, 27)]})
    copy_dataframe(conn, obs, "silver.ammc_fund_category_obs")
    stored = conn.execute("SELECT as_of_date FROM silver.ammc_fund_category_obs").fetchone()
    assert stored == (dt.date(2026, 11, 27),)


def test_copy_dataframe_with_no_rows(conn):
    init_schema(conn)
    assert copy_dataframe(conn, pd.DataFrame({"file_id": []}), "bronze.files") == 0


def test_copy_dataframe_refuses_unknown_column(conn):
    init_schema(conn)
    with pytest.raises(psycopg.errors.UndefinedColumn):
        copy_dataframe(conn, pd.DataFrame({"nope": [1]}), "bronze.files")
