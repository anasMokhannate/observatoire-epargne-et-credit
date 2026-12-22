"""The status report, on an empty warehouse and after downloads."""

from pipeline.status import status_report


def test_empty_warehouse(db):
    report = status_report(db)
    assert "nothing downloaded yet" in report
    assert "AMMC weeks: none yet" in report
    assert "Quarantined files: 0" in report


def test_downloads_are_counted_per_group(db):
    db.execute(
        "INSERT INTO raw.manifest (file_id, source_group, resource_id, declared_format, detected_format,"
        " size_bytes, is_new_content, downloaded_at) VALUES"
        " ('a', 'ammc', 'r1', 'XLS', 'xls', 2000000, true, '2026-12-22 10:00'),"
        " ('b', 'ammc', 'r2', 'XLS', 'xlsx', 500000, true, '2026-12-22 10:05'),"
        " ('b', 'ammc', 'r3', 'XLSX', 'xlsx', 500000, false, '2026-12-22 10:06')"
    )
    db.execute(
        "INSERT INTO silver.ammc_fund_category_obs (as_of_date) VALUES ('2026-11-20'), ('2026-11-27')"
    )
    report = status_report(db)
    assert "ammc                            3         2     2.5  2026-12-22 10:06" in report
    assert "real formats: xls 1, xlsx 1" in report
    assert "declared format differs from real format: 1" in report
    assert "AMMC weeks: 2 weeks, 2026-11-20 to 2026-11-27" in report
