"""Access to the PostgreSQL warehouse from plain Python (Spark uses JDBC instead).

No function here commits. The caller decides what belongs together in one transaction, usually
with `with connect() as conn:`, which commits at the end, or rolls back if anything failed.
"""

from __future__ import annotations

import pandas as pd
import psycopg
from psycopg import sql

from .config import SQL_DIR, postgres_settings


def connect() -> psycopg.Connection:
    """Open a connection to the warehouse described by the `POSTGRES_*` variables.

    Output: an open psycopg connection. Use it in a `with` block to commit and close it.
    Raises `ConfigError` if a setting is missing, `psycopg.OperationalError` if the server cannot
    be reached within 10 seconds (without a limit, a wrong host can hang for minutes).
    """
    return psycopg.connect(postgres_settings().conninfo, connect_timeout=10)


def init_schema(conn: psycopg.Connection) -> None:
    """Create the schemas, tables and indexes of `sql/schema.sql`.

    Input: an open connection.
    Safe to repeat: every statement says `IF NOT EXISTS`, so existing tables and their rows are
    left alone. This also means that it does not alter a table whose definition has changed.
    """
    conn.execute((SQL_DIR / "schema.sql").read_text(encoding="utf-8"))


def copy_dataframe(conn: psycopg.Connection, df: pd.DataFrame, table: str) -> int:
    """Append a DataFrame to a table with `COPY`, Postgres's bulk-load command.

    Inputs: an open connection; the DataFrame, whose column names must exist in the table (order
    is free, omitted columns become NULL); the table as `"schema.table"`.
    Output: the number of rows written.

    `COPY` streams all rows in one command, which is far faster than one INSERT per row: a
    single workbook gives thousands of cells. Missing values (NaN, NaT, None) become NULL;
    otherwise Postgres would store NaN as a number and every sum over it would be NaN.

    An integer column with gaps must use the pandas type `Int64`. With the default type, pandas
    turns 1 into 1.0 and Postgres refuses it for an INT column.
    """
    rows = df.astype(object).where(df.notna(), None)
    statement = sql.SQL("COPY {} ({}) FROM STDIN").format(
        sql.Identifier(*table.split(".")),
        sql.SQL(", ").join(sql.Identifier(str(column)) for column in df.columns),
    )
    with conn.cursor() as cur:
        with cur.copy(statement) as copy:
            for row in rows.itertuples(index=False, name=None):
                copy.write_row(row)
        return cur.rowcount
