"""The Spark silver job, end to end: bronze rows in a throwaway database -> silver and quarantine."""

from pathlib import Path

import pytest

from pipeline.transform.bronze import load_file
from pipeline.transform.spark.session import get_spark
from pipeline.transform.spark.silver_ammc import run_silver

FIXTURES = Path(__file__).parent / "fixtures" / "ammc"


@pytest.fixture(scope="module")
def spark():
    """One Spark session for the module: starting Spark takes several seconds."""
    session = get_spark("tests")
    yield session
    session.stop()


def add_file(db, file_id, name, path=None, group="ammc_weekly_opcvm"):
    """A manifest row, plus bronze rows read from `path` (or an empty but readable file)."""
    db.execute(
        "INSERT INTO raw.manifest (file_id, source_group, resource_name, is_new_content, downloaded_at)"
        " VALUES (%s, %s, %s, true, now())",
        (file_id, group, name),
    )
    if path is not None:
        load_file(db, file_id, path)
    else:
        db.execute("INSERT INTO bronze.files (file_id, status, cell_count) VALUES (%s, 'ok', 0)", (file_id,))
    db.commit()


def table_counts(db):
    return tuple(
        db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        for table in ("silver.ammc_fund_category_obs", "silver.ammc_asset_composition", "dq.quarantine")
    )


def test_silver_job(db, spark):
    add_file(db, "xls", "STAT_OPCVM_HEBDO_AMMC_27-11-2026.xls", FIXTURES / "stat_opcvm_hebdo_ammc_27-11-2026.xls")
    add_file(db, "xlsx", "STAT_OPCVM_HEBDO_AMMC_04-12-2026.xlsx", FIXTURES / "stat_opcvm_hebdo_ammc_04-12-2026.xlsx")
    add_file(db, "empty", "STAT_OPCVM_HEBDO_AMMC_11-12-2026.xls")
    add_file(db, "bam", "credit.xlsx", FIXTURES / "stat_opcvm_hebdo_ammc_27-11-2026.xls", group="bam_credit")
    quiet = {"log": lambda _: None}

    summary = run_silver(spark, db, **quiet)

    assert (summary.parsed_files, summary.weeks) == (2, 2)
    assert summary.quarantined == [
        ("STAT_OPCVM_HEBDO_AMMC_11-12-2026.xls", "expected one sheet with 'actif net par categorie opcvm', found 0")
    ]
    assert table_counts(db) == (14, 24, 1)  # 7 categories and 12 asset lines per file; bam ignored
    row = db.execute(
        "SELECT as_of_date::text, net_assets_mad, fund_count, source_row, sheet_name, date_source"
        " FROM silver.ammc_fund_category_obs WHERE file_id = 'xls' AND category_code = 'total'"
    ).fetchone()
    assert row == ("2026-11-27", 815559864306.6233, 637.0, 28, "Français ", "textbox")
    parent = db.execute(
        "SELECT parent_code FROM silver.ammc_asset_composition WHERE file_id = 'xlsx' AND line_code = 'vc_actions'"
    ).fetchone()
    assert parent == ("valeurs_cotees_vc",)

    run_silver(spark, db, **quiet)  # a second run gives the same rows, not twice as many
    assert table_counts(db) == (14, 24, 1)
