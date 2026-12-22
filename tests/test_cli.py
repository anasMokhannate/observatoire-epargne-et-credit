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


def test_status_before_init_db_explains_what_to_do(empty_db, capsys):
    assert main(["status"]) == 1
    assert "init-db" in capsys.readouterr().err


def test_ingest_end_to_end_with_fake_portal(empty_db, tmp_path, monkeypatch, capsys):
    import pipeline.__main__ as cli
    from tests.test_ingest import FakePortal, resource

    files = {resource(f"r{year}", "2026-01-02", f"stat-hebdo-opcvm-{year}").url: b"x" for year in (2016, 2026)}
    datasets = {
        f"stat-hebdo-opcvm-{year}": [resource(f"r{year}", "2026-01-02", f"stat-hebdo-opcvm-{year}")]
        for year in (2016, 2026)
    }
    portal = FakePortal(datasets, files, broken={resource("r2026", "x").url})
    monkeypatch.setattr(cli, "CkanClient", lambda: portal)
    monkeypatch.setattr(cli, "RAW_DIR", tmp_path)
    main(["init-db"])

    code = main(["ingest", "--dataset", "stat-hebdo-opcvm-2016", "--dataset", "stat-hebdo-opcvm-2026"])

    out = capsys.readouterr().out
    assert code == 1  # one file failed
    assert "2 files checked: 1 new" in out
    assert "failed: stat-hebdo-opcvm-2026/STAT r2026.xls" in out
    assert main(["status"]) == 0
    assert "ammc_weekly_opcvm" in capsys.readouterr().out


def test_unknown_group_gives_exit_code_1(empty_db, capsys):
    main(["init-db"])
    assert main(["ingest", "--group", "nope"]) == 1
    assert "not in sources.yml: nope" in capsys.readouterr().err
