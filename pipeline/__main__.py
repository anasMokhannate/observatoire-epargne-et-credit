"""Command line: `python -m pipeline <command>`. Each milestone adds its own commands."""

from __future__ import annotations

import argparse
import sys

import psycopg

from .config import ConfigError
from .warehouse import connect, init_schema


def cmd_init_db(args: argparse.Namespace) -> int:
    """Create the warehouse schemas and tables.

    Input: the parsed arguments (none are used). Output: exit code 0.
    """
    with connect() as conn:
        init_schema(conn)
        print(f"Schemas and tables are ready in database '{conn.info.dbname}'.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Describe the available commands.

    Output: the argument parser. Each command stores its function in `args.func`, so adding a
    command means adding lines here and never touching `main()`.
    """
    parser = argparse.ArgumentParser(prog="python -m pipeline")
    commands = parser.add_subparsers(dest="command", required=True)
    init_db = commands.add_parser("init-db", help="create schemas and tables")
    init_db.set_defaults(func=cmd_init_db)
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
    except (ConfigError, psycopg.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
