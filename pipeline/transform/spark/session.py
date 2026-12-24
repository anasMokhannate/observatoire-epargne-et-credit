"""Spark in local mode, connected to the warehouse over JDBC.

Local mode runs Spark inside this Python process, using the cores of the machine: no cluster to
install. The same jobs run unchanged on Databricks, where only this file would change.
"""

from __future__ import annotations

import os

from pyspark.sql import DataFrame, SparkSession

from ...config import ROOT, postgres_settings

JDBC_PACKAGE = "org.postgresql:postgresql:42.7.4"


def get_spark(app_name: str = "pipeline") -> SparkSession:
    """Start (or reuse) a local Spark session able to talk to Postgres.

    Input: a name shown in Spark's logs. Output: the session.
    - `local[*]`: one worker thread per CPU core.
    - 4 shuffle partitions instead of Spark's default 200, which suits a few MB of data.
    - The Postgres JDBC driver is downloaded once by Spark (`spark.jars.packages`) and cached.
    - Everything in UTC, so timestamps never shift with the machine's time zone.
    The project folder is added to PYTHONPATH so the Python workers Spark starts can import
    `pipeline` (the parser runs inside them).
    """
    paths = [str(ROOT), *filter(None, [os.environ.get("PYTHONPATH")])]
    os.environ["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(paths))
    spark = (
        SparkSession.builder.appName(app_name)
        .master("local[*]")
        .config("spark.sql.shuffle.partitions", "4")
        .config("spark.jars.packages", JDBC_PACKAGE)
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.driver.extraJavaOptions", "-Duser.timezone=UTC")
        .config("spark.ui.showConsoleProgress", "false")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("WARN")
    return spark


def jdbc_options() -> dict[str, str]:
    """Connection options for Spark's JDBC reader and writer, read from the environment each time.

    The password goes in its own option, never in the URL.
    """
    settings = postgres_settings()
    return {
        "url": settings.jdbc_url,
        "user": settings.user,
        "password": settings.password,
        "driver": "org.postgresql.Driver",
    }


def read_table(spark: SparkSession, table: str) -> DataFrame:
    """A whole table, `"schema.table"`, as a Spark DataFrame. Nothing is read until an action runs."""
    return spark.read.format("jdbc").options(**jdbc_options()).option("dbtable", table).load()


def read_query(spark: SparkSession, query: str) -> DataFrame:
    """The result of a SELECT, run by Postgres: only the rows needed travel to Spark."""
    return spark.read.format("jdbc").options(**jdbc_options()).option("query", query).load()


def write_table(df: DataFrame, table: str, mode: str = "append") -> None:
    """Write a DataFrame into an existing table, matching columns by name.

    `mode="append"` adds rows. `mode="overwrite"` empties the table with TRUNCATE first and keeps
    its definition from sql/schema.sql (without `truncate`, Spark would drop it and recreate it
    with types of its own choosing).
    """
    (
        df.write.format("jdbc")
        .options(**jdbc_options())
        .option("dbtable", table)
        .option("truncate", "true")
        .mode(mode)
        .save()
    )
