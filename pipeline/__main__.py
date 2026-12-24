"""Command line: `python -m pipeline <command>`. Each milestone adds its own commands."""

from __future__ import annotations

import argparse
import sys

import psycopg

from .config import RAW_DIR, ConfigError, load_sources
from .raw_ingestion.api_client import CkanClient
from .raw_ingestion.ingest import run_ingest
from .status import status_report
from .transform.bronze import run_bronze
from .warehouse import connect, init_schema


def cmd_init_db(args: argparse.Namespace) -> int:
    """Create the warehouse schemas and tables.

    Input: the parsed arguments (none are used). Output: exit code 0.
    """
    with connect() as conn:
        init_schema(conn)
        print(f"Schemas and tables are ready in database '{conn.info.dbname}'.")
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    """Download new and changed files from data.gov.ma.

    Input: the parsed arguments `group`, `dataset` and `limit`.
    Output: exit code 0, or 1 if any dataset or file failed. Failures are listed at the end so
    they are not lost among the progress lines.
    """
    with connect() as conn:
        summary = run_ingest(
            conn,
            CkanClient(),
            load_sources(),
            RAW_DIR,
            only_groups=args.group,
            only_datasets=args.dataset,
            limit_per_dataset=args.limit,
        )
    print(
        f"\n{summary.checked} files checked: {summary.new_content} new, "
        f"{summary.downloaded - summary.new_content} downloaded with bytes already stored, "
        f"{summary.unchanged} unchanged, {len(summary.failures)} failed."
    )
    for failure in summary.failures:
        print(f"  failed: {failure}")
    return 1 if summary.failures else 0


def cmd_bronze(args: argparse.Namespace) -> int:
    """Copy the cells and text boxes of downloaded files into bronze.

    Input: the parsed argument `rebuild`. Output: exit code 0, or 1 if any file was unreadable.
    """
    with connect() as conn:
        summary = run_bronze(conn, RAW_DIR, rebuild=args.rebuild)
    return 1 if summary.errors else 0


def cmd_silver(args: argparse.Namespace) -> int:
    """Parse the AMMC files with Spark into the silver tables.

    Output: exit code 0, or 1 if any file was quarantined. Spark is imported here, not at the top
    of the file, so the other commands start without loading it.
    """
    from .transform.spark.session import get_spark
    from .transform.spark.silver_ammc import run_silver

    spark = get_spark("silver_ammc")
    try:
        with connect() as conn:
            summary = run_silver(spark, conn)
    finally:
        spark.stop()
    return 1 if summary.quarantined else 0


def cmd_status(args: argparse.Namespace) -> int:
    """Print what the warehouse holds. Output: exit code 0."""
    with connect() as conn:
        print(status_report(conn))
    return 0


def positive_int(text: str) -> int:
    """argparse type for `--limit`: refuses 0 and negative numbers with a clear message."""
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def build_parser() -> argparse.ArgumentParser:
    """Describe the available commands.

    Output: the argument parser. Each command stores its function in `args.func`, so adding a
    command means adding lines here and never touching `main()`.
    """
    parser = argparse.ArgumentParser(prog="python -m pipeline")
    commands = parser.add_subparsers(dest="command", required=True)

    init_db = commands.add_parser("init-db", help="create schemas and tables")
    init_db.set_defaults(func=cmd_init_db)

    ingest = commands.add_parser("ingest", help="download new and changed files")
    ingest.add_argument("--group", action="append", help="only this group of sources.yml (repeatable)")
    ingest.add_argument("--dataset", action="append", help="only this dataset (repeatable)")
    ingest.add_argument("--limit", type=positive_int, help="only the N most recent files per dataset")
    ingest.set_defaults(func=cmd_ingest)

    bronze = commands.add_parser("bronze", help="copy cells and text boxes of downloaded files")
    bronze.add_argument("--rebuild", action="store_true", help="reload every file, not only new ones")
    bronze.set_defaults(func=cmd_bronze)

    silver = commands.add_parser("silver", help="parse AMMC files into silver tables (Spark)")
    silver.set_defaults(func=cmd_silver)

    status = commands.add_parser("status", help="show what the warehouse holds")
    status.set_defaults(func=cmd_status)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run one command.

    Input: the arguments, or None to use the real command line (tests pass a list).
    Output: exit code, 0 on success and 1 on failure. Configuration and database errors are
    printed as one line, since their message says what to fix. Any other error keeps its full
    traceback, because it is a bug.
    """
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except psycopg.errors.UndefinedTable as exc:
        print(f"error: {exc.diag.message_primary}. Run `python -m pipeline init-db` first.", file=sys.stderr)
        return 1
    except (ConfigError, psycopg.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
