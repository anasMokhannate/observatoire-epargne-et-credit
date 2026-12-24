"""Silver for the AMMC: run the weekly parser on the bronze cells of every AMMC file, with Spark.

Each file is handled independently: Spark groups the cells by `file_id` and hands each group,
as a pandas DataFrame, to `parse_file`, which calls the pure parser. Files with an unexpected
layout become one quarantine row each instead of stopping the job.

The AMMC silver tables are rebuilt completely on each run. With ~550 small files this takes
seconds, and a full rebuild cannot leave duplicates or stale rows behind.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import pandas as pd
import psycopg
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import DateType, DoubleType, IntegerType, StringType, StructField, StructType

from ...config import load_sources
from ..parsers import LayoutError, ammc_weekly
from .session import read_query, write_table

PARSER = "ammc_weekly"
CATEGORY_TABLE = "silver.ammc_fund_category_obs"
ASSET_TABLE = "silver.ammc_asset_composition"

CATEGORY_OUT = [*ammc_weekly.CATEGORY_COLUMNS, "file_id", "sheet_name", "date_source"]
ASSET_OUT = [*ammc_weekly.ASSET_COLUMNS, "file_id", "sheet_name"]
TEXT_FIELDS = {"file_id", "sheet_name", "date_source", "category_code", "category_label_raw",
               "line_code", "parent_code", "line_label_raw", "kind", "reason"}

# applyInPandas returns one DataFrame per file, so all outputs share one schema: `kind` says
# whether a row is a category, an asset line or a quarantine, and the other columns stay empty.
OUTPUT_SCHEMA = StructType(
    [StructField("kind", StringType()), StructField("reason", StringType())]
    + [
        StructField(
            name,
            DateType() if name == "as_of_date"
            else IntegerType() if name == "source_row"
            else StringType() if name in TEXT_FIELDS
            else DoubleType(),
        )
        for name in dict.fromkeys(CATEGORY_OUT + ASSET_OUT)
    ]
)
OUTPUT_COLUMNS = OUTPUT_SCHEMA.fieldNames()


def make_parse_file(cat_map: dict[str, str]) -> Callable[[pd.DataFrame], pd.DataFrame]:
    """Build the function Spark runs on each file.

    Input: the category map, read once on the driver and shipped with the function, so workers
    need no access to the seed file. Output: a function from the rows of one file (cells, with the
    file's text boxes and name repeated on each row) to rows of OUTPUT_SCHEMA.
    A LayoutError gives a quarantine row; any other error is a bug and stops the job.
    """

    def parse_file(rows: pd.DataFrame) -> pd.DataFrame:
        """Parse one file. Input and output as described in `make_parse_file`."""
        file_id = rows.file_id.iloc[0]
        resource_name = rows.resource_name.iloc[0]
        texts = rows.texts.iloc[0]
        texts = [] if texts is None else [str(t) for t in texts]
        cells = rows.dropna(subset=["row"]).astype({"row": int, "col": int, "sheet_index": int})
        try:
            week = ammc_weekly.parse(cells, texts, resource_name, cat_map)
        except LayoutError as exc:
            out = pd.DataFrame([{"kind": "quarantine", "reason": str(exc), "file_id": file_id}])
        else:
            extra = {"file_id": file_id, "sheet_name": week.sheet_name}
            categories = week.categories.assign(kind="category", date_source=week.date_source, **extra)
            assets = week.assets.assign(kind="asset", **extra)
            out = pd.concat([categories, assets], ignore_index=True)
        return conform(out)

    return parse_file


def conform(frame: pd.DataFrame) -> pd.DataFrame:
    """Give a pandas DataFrame exactly the columns and types of OUTPUT_SCHEMA.

    Missing columns are added empty. Spark hands the frame to Arrow, which refuses to turn a
    float NaN (pandas' usual "empty") into a date or a text: those columns get Python None
    instead. Integers use the pandas type `Int32`, which allows empty values.
    """
    frame = frame.reindex(columns=OUTPUT_COLUMNS)
    for spec in OUTPUT_SCHEMA.fields:
        column = frame[spec.name]
        if isinstance(spec.dataType, DateType | StringType):
            frame[spec.name] = column.astype(object).where(column.notna(), None)
        elif isinstance(spec.dataType, IntegerType):
            frame[spec.name] = column.astype("Int32")
        else:
            frame[spec.name] = column.astype("float64")
    return frame


def ammc_files_query() -> str:
    """SQL listing the AMMC files that bronze could read, one row per file with its display name.

    The groups are found in sources.yml by their parser, so no group name is written in code.
    """
    groups = [g.key for g in load_sources() if g.parser == PARSER]
    quoted = ", ".join("'" + g.replace("'", "''") + "'" for g in groups)
    return (
        "SELECT DISTINCT ON (m.file_id) m.file_id, m.resource_name FROM raw.manifest m"
        " JOIN bronze.files b ON b.file_id = m.file_id AND b.status = 'ok'"
        f" WHERE m.is_new_content AND m.source_group IN ({quoted})"
        " ORDER BY m.file_id, m.downloaded_at"
    )


def build_silver(spark: SparkSession) -> DataFrame:
    """Parse every AMMC file. Output: one DataFrame of OUTPUT_SCHEMA rows, not yet computed.

    Postgres does the filtering (only AMMC files, only the needed columns), Spark the grouping.
    Files are left-joined to their cells and texts, so a file with no cell at all still reaches
    the parser (and is quarantined) instead of disappearing.
    """
    files_sql = ammc_files_query()
    files = read_query(spark, files_sql)
    texts = (
        read_query(spark, f"SELECT t.file_id, t.text FROM bronze.texts t JOIN ({files_sql}) f USING (file_id)")
        .groupBy("file_id")
        .agg(F.collect_list("text").alias("texts"))
    )
    cells = read_query(
        spark,
        "SELECT c.file_id, c.sheet_name, c.sheet_index, c.row, c.col, c.value_text, c.value_num"
        f" FROM bronze.cells c JOIN ({files_sql}) f USING (file_id)",
    )
    cat_map = ammc_weekly.load_category_map()
    return (
        files.join(texts, "file_id", "left")
        .join(cells, "file_id", "left")
        .groupBy("file_id")
        .applyInPandas(make_parse_file(cat_map), OUTPUT_SCHEMA)
    )


@dataclass
class SilverSummary:
    """Outcome of a silver run: files parsed, distinct weeks, and (file name, reason) per quarantine."""

    parsed_files: int = 0
    weeks: int = 0
    quarantined: list[tuple[str, str]] = field(default_factory=list)


def run_silver(spark: SparkSession, conn: psycopg.Connection, log: Callable[[str], None] = print) -> SilverSummary:
    """Rebuild the AMMC silver tables and the AMMC quarantine rows.

    Inputs: a Spark session, an open connection (for the quarantine and the summary), a printer.
    Output: a SilverSummary.
    The parsed rows are cached so the files are parsed once, then written to the two silver
    tables (emptied first) and to dq.quarantine (after deleting the previous AMMC rows).

    Spark writes through its own connections. Emptying a table needs an exclusive lock, which
    waits for every open transaction that has read the table, including one of `conn`. So `conn`
    commits before Spark writes and after its own reads: otherwise the job would wait forever.
    """
    conn.commit()
    result = build_silver(spark).cache()
    categories = result.filter("kind = 'category'").select(*CATEGORY_OUT)
    assets = result.filter("kind = 'asset'").select(*ASSET_OUT)
    quarantine = (
        result.filter("kind = 'quarantine'")
        .select("file_id", F.lit(PARSER).alias("parser"), "reason", F.current_timestamp().alias("detected_at"))
    )
    write_table(categories, CATEGORY_TABLE, mode="overwrite")
    write_table(assets, ASSET_TABLE, mode="overwrite")

    conn.execute("DELETE FROM dq.quarantine WHERE parser = %s", (PARSER,))
    conn.commit()
    write_table(quarantine, "dq.quarantine", mode="append")
    result.unpersist()

    summary = SilverSummary()
    summary.parsed_files, summary.weeks = conn.execute(
        f"SELECT count(DISTINCT file_id), count(DISTINCT as_of_date) FROM {CATEGORY_TABLE}"
    ).fetchone()
    summary.quarantined = conn.execute(
        "SELECT DISTINCT ON (q.file_id) coalesce(m.resource_name, q.file_id), q.reason FROM dq.quarantine q"
        " LEFT JOIN raw.manifest m ON m.file_id = q.file_id WHERE q.parser = %s ORDER BY q.file_id",
        (PARSER,),
    ).fetchall()
    conn.commit()
    for name, reason in summary.quarantined:
        log(f"quarantined  {name}: {reason}")
    log(f"{summary.parsed_files} files parsed ({summary.weeks} weeks), {len(summary.quarantined)} quarantined")
    return summary
