"""The command line: results are saved, and failures give exit code 1."""

from pipeline.__main__ import main
from pipeline.warehouse import connect


def test_init_db_commits_and_can_be_repeated(empty_db):
    assert main(["init-db"]) == 0
    assert main(["init-db"]) == 0
    with connect() as conn:  # a new connection only sees committed work
        assert conn.execute("SELECT count(*) FROM raw.manifest").fetchone() == (0,)


def test_missing_setting_gives_exit_code_1(monkeypatch, capsys):
    monkeypatch.delenv("POSTGRES_HOST", raising=False)
    assert main(["init-db"]) == 1
    assert "POSTGRES_HOST" in capsys.readouterr().err


def test_unreachable_server_gives_exit_code_1(empty_db, monkeypatch, capsys):
    monkeypatch.setenv("POSTGRES_HOST", "127.0.0.1")
    monkeypatch.setenv("POSTGRES_PORT", "1")
    assert main(["init-db"]) == 1
    assert "error:" in capsys.readouterr().err
