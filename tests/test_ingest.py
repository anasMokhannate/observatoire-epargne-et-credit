"""Incremental download, with a fake portal and a throwaway database."""

import hashlib
from pathlib import Path

import pytest

from pipeline.config import ConfigError, SourceGroup
from pipeline.raw_ingestion.api_client import CkanError, Resource
from pipeline.raw_ingestion.ingest import most_recent, run_ingest, safe_filename, select_datasets

XLS = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"week one"
XLS_FIXED = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"week one, corrected"
GROUPS = [
    SourceGroup("ammc", "AMMC", "ammc_weekly", "weekly", ("ds-2025", "ds-2026")),
    SourceGroup("bam", "Bank Al-Maghrib", "bam_series", "monthly", ("ds-bam",)),
]


def resource(rid: str, modified: str | None, dataset: str = "ds-2026") -> Resource:
    """A portal file whose URL ends with `<rid>.xls`."""
    return Resource(dataset, rid, f"STAT {rid}.xls", f"https://portal/download/{rid}.xls", "XLS", modified)


class FakePortal:
    """Serves prepared files and counts downloads. `broken` lists URLs or datasets that fail."""

    def __init__(self, datasets: dict[str, list[Resource]], files: dict[str, bytes], broken=()):
        self.datasets = datasets
        self.files = files
        self.broken = set(broken)
        self.downloads: list[str] = []

    def resources(self, dataset_id):
        if dataset_id in self.broken:
            raise CkanError(f"package_show failed for {dataset_id}")
        return list(self.datasets.get(dataset_id, []))

    def download(self, url):
        if url in self.broken:
            raise CkanError(f"GET {url} failed")
        self.downloads.append(url)
        return self.files[url]


def ingest(db, portal, raw_dir, **kwargs):
    """Run ingestion on the AMMC group by default, without printing."""
    kwargs.setdefault("only_groups", ["ammc"])
    return run_ingest(db, portal, GROUPS, raw_dir, log=lambda _: None, **kwargs)


def manifest(db):
    """Manifest rows as (resource_id, portal_last_modified, is_new_content, local_path), oldest first."""
    return db.execute(
        "SELECT resource_id, portal_last_modified, is_new_content, local_path FROM raw.manifest"
        " ORDER BY downloaded_at"
    ).fetchall()


def test_new_file_is_stored_and_logged(db, tmp_path):
    r = resource("r1", "2026-01-02")
    portal = FakePortal({"ds-2026": [r]}, {r.url: XLS})

    summary = ingest(db, portal, tmp_path)

    sha = hashlib.sha256(XLS).hexdigest()
    path = f"ammc/ds-2026/r1/{sha[:12]}__r1.xls"
    assert (tmp_path / path).read_bytes() == XLS
    assert manifest(db) == [("r1", "2026-01-02", True, path)]
    row = db.execute(
        "SELECT file_id, source_group, resource_name, source_url, declared_format, detected_format,"
        " size_bytes, downloaded_at IS NOT NULL FROM raw.manifest"
    ).fetchone()
    assert row == (sha, "ammc", "STAT r1.xls", r.url, "XLS", "xls", len(XLS), True)
    assert (summary.checked, summary.downloaded, summary.new_content, summary.unchanged) == (1, 1, 1, 0)
    assert not list(tmp_path.rglob(".tmp-*"))  # no temporary file left behind


def test_unchanged_file_is_not_downloaded_again(db, tmp_path):
    r = resource("r1", "2026-01-02")
    portal = FakePortal({"ds-2026": [r]}, {r.url: XLS})
    ingest(db, portal, tmp_path)

    summary = ingest(db, portal, tmp_path)

    assert portal.downloads == [r.url]  # only the first run downloaded
    assert (summary.checked, summary.downloaded, summary.unchanged) == (1, 0, 1)
    assert len(manifest(db)) == 1


def test_file_without_date_is_not_downloaded_again(db, tmp_path):
    r = resource("r1", None)
    portal = FakePortal({"ds-2026": [r]}, {r.url: XLS})
    ingest(db, portal, tmp_path)
    ingest(db, portal, tmp_path)
    assert portal.downloads == [r.url]


def test_new_date_with_same_bytes_is_logged_but_not_stored_twice(db, tmp_path):
    first = resource("r1", "2026-01-02")
    ingest(db, FakePortal({"ds-2026": [first]}, {first.url: XLS}), tmp_path)

    touched = resource("r1", "2026-01-09")
    summary = ingest(db, FakePortal({"ds-2026": [touched]}, {touched.url: XLS}), tmp_path)

    (stored_path,) = {row[3] for row in manifest(db)}
    assert manifest(db) == [
        ("r1", "2026-01-02", True, stored_path),
        ("r1", "2026-01-09", False, stored_path),
    ]
    assert len([p for p in tmp_path.rglob("*") if p.is_file()]) == 1
    assert (summary.downloaded, summary.new_content) == (1, 0)


def test_new_content_keeps_both_versions(db, tmp_path):
    first = resource("r1", "2026-01-02")
    ingest(db, FakePortal({"ds-2026": [first]}, {first.url: XLS}), tmp_path)

    fixed = resource("r1", "2026-01-09")
    summary = ingest(db, FakePortal({"ds-2026": [fixed]}, {fixed.url: XLS_FIXED}), tmp_path)

    rows = manifest(db)
    assert [(r[1], r[2]) for r in rows] == [("2026-01-02", True), ("2026-01-09", True)]
    assert (tmp_path / rows[0][3]).read_bytes() == XLS
    assert (tmp_path / rows[1][3]).read_bytes() == XLS_FIXED
    assert summary.new_content == 1


def test_limit_keeps_most_recent_files_per_dataset(db, tmp_path):
    old, new, newest = resource("old", "2026-01-02"), resource("new", "2026-03-06"), resource("x", "2026-03-13")
    y2025 = [resource("a", "2025-05-01", "ds-2025"), resource("b", "2025-12-26", "ds-2025")]
    files = {r.url: r.resource_id.encode() for r in [old, new, newest, *y2025]}
    portal = FakePortal({"ds-2026": [old, newest, new], "ds-2025": y2025}, files)

    summary = ingest(db, portal, tmp_path, limit_per_dataset=2)

    assert sorted(portal.downloads) == sorted([newest.url, new.url, y2025[1].url, y2025[0].url])
    assert summary.checked == 4


def test_one_failure_does_not_stop_the_run(db, tmp_path):
    bad, good = resource("bad", "2026-01-02"), resource("good", "2026-01-09")
    later = resource("later", "2025-01-03", "ds-2025")
    portal = FakePortal(
        {"ds-2026": [bad, good], "ds-2025": [later]},
        {good.url: b"good", later.url: b"later"},
        broken={bad.url, "ds-bam"},
    )

    summary = run_ingest(db, portal, GROUPS, tmp_path, log=lambda _: None)  # every group

    assert {row[0] for row in manifest(db)} == {"good", "later"}
    assert summary.failures == [
        "ds-2026/STAT bad.xls: GET https://portal/download/bad.xls failed",
        "ds-bam: package_show failed for ds-bam",
    ]
    # the failed file is tried again next time, the others are not
    portal.broken.clear()
    portal.files[bad.url] = b"bad"
    portal.downloads.clear()
    ingest(db, portal, tmp_path)
    assert portal.downloads == [bad.url]


def test_file_on_disk_without_manifest_row_is_logged_not_rewritten(db, tmp_path):
    """A run stopped between writing the file and committing its row."""
    r = resource("r1", "2026-01-02")
    portal = FakePortal({"ds-2026": [r]}, {r.url: XLS})
    ingest(db, portal, tmp_path)
    db.execute("DELETE FROM raw.manifest")
    db.commit()
    stored = next(p for p in tmp_path.rglob("*") if p.is_file())
    mtime = stored.stat().st_mtime_ns

    ingest(db, portal, tmp_path)

    assert stored.stat().st_mtime_ns == mtime
    assert manifest(db)[0][2] is True


def test_select_datasets_filters_and_refuses_unknown_names():
    assert select_datasets(GROUPS) == [("ammc", "ds-2025"), ("ammc", "ds-2026"), ("bam", "ds-bam")]
    assert select_datasets(GROUPS, only_groups=["bam"]) == [("bam", "ds-bam")]
    assert select_datasets(GROUPS, only_datasets=["ds-2026"]) == [("ammc", "ds-2026")]
    with pytest.raises(ConfigError, match="amc, ds-1999"):
        select_datasets(GROUPS, only_groups=["amc"], only_datasets=["ds-1999"])


def test_most_recent_puts_files_without_date_last():
    files = [resource("none", None), resource("old", "2026-01-02"), resource("new", "2026-02-06")]
    assert [r.resource_id for r in most_recent(files, 2)] == ["new", "old"]
    assert most_recent(files, None) == files


@pytest.mark.parametrize(
    ("url", "name", "expected"),
    [
        ("https://p/download/stat-com-16-01-2026.xls", "X", "stat-com-16-01-2026.xls"),
        ("https://p/download/STAT%20OPCVM%20(1).xlsx", "X", "STAT_OPCVM__1_.xlsx"),
        ("https://p/download/", "Statistiques 2026.xls", "Statistiques_2026.xls"),
        ("https://p/download/", "", "file"),
    ],
)
def test_safe_filename(url, name, expected):
    assert safe_filename(Resource("d", "r", name, url, "", None)) == expected


def test_paths_are_relative_to_raw_folder(db, tmp_path):
    r = resource("r1", "2026-01-02")
    ingest(db, FakePortal({"ds-2026": [r]}, {r.url: XLS}), tmp_path / "raw")
    assert not Path(manifest(db)[0][3]).is_absolute()
