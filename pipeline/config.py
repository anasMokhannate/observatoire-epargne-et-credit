"""Where things are: project paths, Postgres settings and the list of datasets to collect.

Nothing here opens a file or reads the environment at import time, so importing this module
never fails and tests can change the environment freely.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from psycopg.conninfo import make_conninfo

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
SEEDS_DIR = ROOT / "seeds"
SQL_DIR = ROOT / "sql"
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"


class ConfigError(ValueError):
    """A setting is missing or malformed. The message says which one."""


# ---------------------------------------------------------------- Postgres


@dataclass(frozen=True)
class PostgresSettings:
    """How to reach the warehouse.

    The password is left out of `repr()` so it cannot end up in a log or a traceback.
    """

    host: str
    port: int
    dbname: str
    user: str
    password: str = field(repr=False)

    @property
    def conninfo(self) -> str:
        """Connection string for psycopg.

        Output: e.g. `host=postgres port=5432 dbname=monitor user=monitor password=...`.
        Built with psycopg's own helper, which escapes spaces and quotes in the password.
        """
        return make_conninfo(
            host=self.host,
            port=self.port,
            dbname=self.dbname,
            user=self.user,
            password=self.password,
        )

    @property
    def jdbc_url(self) -> str:
        """Address of the same database for Spark, e.g. `jdbc:postgresql://postgres:5432/monitor`.

        User and password are deliberately absent: Spark takes them as separate options, and
        URLs are often printed in logs and in the Spark UI.
        """
        return f"jdbc:postgresql://{self.host}:{self.port}/{self.dbname}"


def postgres_settings() -> PostgresSettings:
    """Read the Postgres settings from the `POSTGRES_*` environment variables.

    Output: a `PostgresSettings`.
    Raises `ConfigError` listing every variable that is missing or empty, or if the port is not
    a number. There are no default values: a guessed host or database could silently write to
    the wrong place.
    """
    names = {
        "host": "POSTGRES_HOST",
        "port": "POSTGRES_PORT",
        "dbname": "POSTGRES_DB",
        "user": "POSTGRES_USER",
        "password": "POSTGRES_PASSWORD",
    }
    values = {key: os.environ.get(name, "") for key, name in names.items()}
    missing = [names[key] for key, value in values.items() if not value]
    if missing:
        raise ConfigError(f"missing environment variable(s): {', '.join(missing)} (see .env.example)")
    try:
        port = int(values["port"])
    except ValueError:
        raise ConfigError(f"POSTGRES_PORT must be a number, got {values['port']!r}") from None
    return PostgresSettings(
        host=values["host"],
        port=port,
        dbname=values["dbname"],
        user=values["user"],
        password=values["password"],
    )


# ---------------------------------------------------------------- sources


@dataclass(frozen=True)
class SourceGroup:
    """Datasets that share a publisher, a parser and a publication frequency."""

    key: str
    publisher: str
    parser: str
    frequency: str
    datasets: tuple[str, ...]


def load_sources(path: Path = CONFIG_DIR / "sources.yml") -> list[SourceGroup]:
    """Read the datasets to collect from the YAML file.

    Input: path of the file (`config/sources.yml` unless a test passes another one).
    Output: one `SourceGroup` per top-level key, in file order.
    Raises `ConfigError` as soon as a group lacks a field or `datasets` is not a list, so a typo
    is caught at start-up and not halfway through a download. The list check matters: in Python
    a lone string would otherwise be split into single letters, each treated as a dataset.
    """
    with open(path, encoding="utf-8") as f:
        content = yaml.safe_load(f)
    if not isinstance(content, dict):
        raise ConfigError(f"{path}: expected source groups, found {type(content).__name__}")

    groups = []
    for key, entry in content.items():
        if not isinstance(entry, dict):
            raise ConfigError(f"{path}: group '{key}' has no fields")
        missing = [
            name for name in ("publisher", "parser", "frequency", "datasets") if not entry.get(name)
        ]
        if missing:
            raise ConfigError(f"{path}: group '{key}' is missing {', '.join(missing)}")
        if not isinstance(entry["datasets"], list):
            raise ConfigError(f"{path}: 'datasets' of group '{key}' must be a list")
        groups.append(
            SourceGroup(
                key=key,
                publisher=entry["publisher"],
                parser=entry["parser"],
                frequency=entry["frequency"],
                datasets=tuple(entry["datasets"]),
            )
        )
    return groups
