"""Settings and sources: correct values are read, wrong ones stop with a clear message."""

from pathlib import Path

import pytest
from psycopg.conninfo import conninfo_to_dict

from pipeline.config import ConfigError, load_sources, postgres_settings

ENV = {
    "POSTGRES_HOST": "db.example",
    "POSTGRES_PORT": "5433",
    "POSTGRES_DB": "monitor",
    "POSTGRES_USER": "anyone",
    "POSTGRES_PASSWORD": "it's a secret",
}


@pytest.fixture
def pg_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set the five variables to known values."""
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)


def write(tmp_path: Path, content: str) -> Path:
    """Write a temporary sources file and return its path."""
    path = tmp_path / "sources.yml"
    path.write_text(content, encoding="utf-8")
    return path


def test_conninfo_survives_quotes_and_spaces_in_password(pg_env):
    assert conninfo_to_dict(postgres_settings().conninfo) == {
        "host": "db.example",
        "port": "5433",
        "dbname": "monitor",
        "user": "anyone",
        "password": "it's a secret",
    }


def test_password_is_in_neither_jdbc_url_nor_repr(pg_env):
    settings = postgres_settings()
    assert settings.jdbc_url == "jdbc:postgresql://db.example:5433/monitor"
    assert "secret" not in repr(settings)


def test_all_missing_variables_are_listed(pg_env, monkeypatch):
    monkeypatch.delenv("POSTGRES_HOST")
    monkeypatch.setenv("POSTGRES_PASSWORD", "")
    with pytest.raises(ConfigError, match="POSTGRES_HOST, POSTGRES_PASSWORD"):
        postgres_settings()


def test_port_must_be_a_number(pg_env, monkeypatch):
    monkeypatch.setenv("POSTGRES_PORT", "abc")
    with pytest.raises(ConfigError, match="POSTGRES_PORT"):
        postgres_settings()


def test_project_sources_file():
    groups = {g.key: g for g in load_sources()}
    assert list(groups) == [
        "ammc_weekly_opcvm",
        "bam_credit",
        "bam_credit_quarterly",
        "bam_monetary",
        "bam_fund_balance_sheets",
    ]
    ammc = groups["ammc_weekly_opcvm"]
    assert (ammc.publisher, ammc.parser, ammc.frequency) == ("AMMC", "ammc_weekly", "weekly")
    assert ammc.datasets == tuple(f"stat-hebdo-opcvm-{year}" for year in range(2016, 2027))


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("", "expected source groups"),
        ("g:\n", "'g' has no fields"),
        ("g: {publisher: P, parser: x, datasets: [a]}", "'g' is missing frequency"),
        ("g: {publisher: P, parser: x, frequency: weekly, datasets: []}", "'g' is missing datasets"),
        ("g: {publisher: P, parser: x, frequency: weekly, datasets: abc}", "must be a list"),
    ],
)
def test_malformed_sources_are_refused(tmp_path, content, message):
    with pytest.raises(ConfigError, match=message):
        load_sources(write(tmp_path, content))
