"""Shared fixtures. Database tests run in a throwaway database, never in the real warehouse."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import sql

from pipeline.warehouse import connect, init_schema


@pytest.fixture
def empty_db(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Create an empty database, point POSTGRES_DB at it, and drop it after the test.

    Output: the name of the database. A real server is used because COPY and the DDL are
    exactly what is being tested. Without a server the test fails; it is not skipped, so a
    broken setup cannot look like a success.
    """
    name = f"pipeline_test_{uuid.uuid4().hex[:12]}"
    admin = connect()
    admin.autocommit = True  # CREATE DATABASE is not allowed inside a transaction
    admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    monkeypatch.setenv("POSTGRES_DB", name)
    try:
        yield name
    finally:
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
        admin.close()


@pytest.fixture
def conn(empty_db: str) -> Iterator[psycopg.Connection]:
    """An open connection to the throwaway database."""
    with connect() as connection:
        yield connection


@pytest.fixture
def db(conn: psycopg.Connection) -> psycopg.Connection:
    """A connection to a throwaway database that already has all the warehouse tables."""
    init_schema(conn)
    conn.commit()
    return conn
