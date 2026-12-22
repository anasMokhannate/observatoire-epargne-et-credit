"""Download the files of data.gov.ma incrementally and log every download in raw.manifest.

A file is downloaded only if it is new or changed on the portal, and stored only if its bytes
are new. Stored files are never modified or deleted: a corrected file is kept next to the old
one, so any earlier result can be traced back to the exact bytes it came from.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Protocol
from urllib.parse import unquote, urlparse

import psycopg

from ..config import ConfigError, SourceGroup
from .api_client import Resource
from .fileformat import detect_format


class PortalClient(Protocol):
    """What ingestion needs from the portal. `CkanClient` provides it, and so do test fakes."""

    def resources(self, dataset_id: str) -> list[Resource]: ...

    def download(self, url: str) -> bytes: ...


@dataclass
class IngestSummary:
    """Counts of one run.

    `checked` files were considered; `unchanged` were skipped without download; `downloaded`
    were fetched, of which `new_content` were stored (the others had bytes already stored).
    `failures` holds one message per file or dataset that failed.
    """

    checked: int = 0
    downloaded: int = 0
    new_content: int = 0
    unchanged: int = 0
    failures: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- choosing what to check


def select_datasets(
    groups: Iterable[SourceGroup],
    only_groups: list[str] | None = None,
    only_datasets: list[str] | None = None,
) -> list[tuple[str, str]]:
    """List the (group key, dataset id) pairs to check, in the order of sources.yml.

    Inputs: the groups from `load_sources()`; optional filters by group key and by dataset id.
    Raises `ConfigError` for a name that is not in sources.yml: with a typo, the run would
    otherwise check nothing and still look successful.
    """
    groups = list(groups)
    pairs = [(g.key, d) for g in groups for d in g.datasets]
    unknown = sorted(set(only_groups or []) - {g.key for g in groups})
    unknown += sorted(set(only_datasets or []) - {d for _, d in pairs})
    if unknown:
        raise ConfigError(f"not in sources.yml: {', '.join(unknown)}")
    return [
        (g, d)
        for g, d in pairs
        if (not only_groups or g in only_groups) and (not only_datasets or d in only_datasets)
    ]


def most_recent(resources: list[Resource], limit: int | None) -> list[Resource]:
    """Keep the `limit` most recently modified files, or all of them when `limit` is None.

    The dates are ISO 8601 text, which sorts in time order. Files without a date come last.
    """
    if limit is None:
        return resources
    return sorted(resources, key=lambda r: r.last_modified or "", reverse=True)[:limit]


# ---------------------------------------------------------------- storage


def safe_filename(resource: Resource) -> str:
    """File name to store a resource under, using only letters, digits, `.`, `_` and `-`.

    The name of the uploaded file (end of the URL) is used, since it carries the real
    extension; the display name is the fallback. Other characters become `_`, which keeps the
    name valid on every system and inside a URL once on cloud storage.
    """
    name = unquote(urlparse(resource.url).path).rsplit("/", 1)[-1] or resource.name
    return re.sub(r"[^A-Za-z0-9._-]", "_", name).strip("._") or "file"


def storage_path(group_key: str, resource: Resource, file_id: str) -> PurePosixPath:
    """Where a file is stored, relative to the raw folder.

    Output: `<group>/<dataset>/<resource_id>/<first 12 characters of the hash>__<file name>`.
    The hash in the name means two different contents can never share a path, so a stored file
    never needs to be overwritten.
    """
    return PurePosixPath(
        group_key, resource.dataset_id, resource.resource_id, f"{file_id[:12]}__{safe_filename(resource)}"
    )


def write_atomic(path: Path, data: bytes) -> None:
    """Write a file so that it is either complete or absent, never half-written.

    The bytes go to a temporary file in the same folder, which is then renamed. A rename within
    a folder is atomic: after a crash or Ctrl+C, the target is untouched. The temporary file is
    removed if anything fails.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# ---------------------------------------------------------------- manifest


def already_checked(conn: psycopg.Connection, resource: Resource) -> bool:
    """True if this resource was already downloaded with the same portal modification date.

    `IS NOT DISTINCT FROM` is an equality where two NULLs count as equal; with `=`, a file
    without a date would be downloaded again on every run.
    """
    row = conn.execute(
        "SELECT 1 FROM raw.manifest WHERE resource_id = %s"
        " AND portal_last_modified IS NOT DISTINCT FROM %s LIMIT 1",
        (resource.resource_id, resource.last_modified),
    ).fetchone()
    return row is not None


def stored_path_of(conn: psycopg.Connection, file_id: str) -> str | None:
    """Path where these exact bytes are already stored, or None if they are new."""
    row = conn.execute(
        "SELECT local_path FROM raw.manifest WHERE file_id = %s AND is_new_content LIMIT 1",
        (file_id,),
    ).fetchone()
    return row[0] if row else None


def log_download(
    conn: psycopg.Connection,
    group_key: str,
    resource: Resource,
    data: bytes,
    file_id: str,
    local_path: str,
    is_new_content: bool,
) -> None:
    """Add one row to raw.manifest for a download.

    `downloaded_at` is stored in UTC, without time zone, as the table column expects.
    """
    conn.execute(
        "INSERT INTO raw.manifest (file_id, source_group, dataset_id, resource_id, resource_name,"
        " source_url, declared_format, detected_format, portal_last_modified, downloaded_at,"
        " size_bytes, local_path, is_new_content)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            file_id,
            group_key,
            resource.dataset_id,
            resource.resource_id,
            resource.name,
            resource.url,
            resource.declared_format,
            detect_format(data),
            resource.last_modified,
            datetime.now(UTC).replace(tzinfo=None),
            len(data),
            local_path,
            is_new_content,
        ),
    )


# ---------------------------------------------------------------- one file, whole run


def ingest_resource(
    conn: psycopg.Connection, client: PortalClient, group_key: str, resource: Resource, raw_dir: Path
) -> str:
    """Bring one file up to date and commit its manifest row.

    Output: what happened, `unchanged` (not downloaded), `same_bytes` (downloaded, identical to
    a stored file, only logged) or `new` (stored and logged).

    The file is written before its manifest row is committed. If the run stops in between, the
    next run downloads the file again, finds it already on disk at the same path, and only adds
    the missing row: nothing is lost and nothing is overwritten.
    """
    if already_checked(conn, resource):
        return "unchanged"
    data = client.download(resource.url)
    file_id = hashlib.sha256(data).hexdigest()

    existing = stored_path_of(conn, file_id)
    if existing is not None:
        log_download(conn, group_key, resource, data, file_id, existing, is_new_content=False)
        conn.commit()
        return "same_bytes"

    relative = storage_path(group_key, resource, file_id)
    target = raw_dir / relative
    if not target.exists():
        write_atomic(target, data)
    log_download(conn, group_key, resource, data, file_id, relative.as_posix(), is_new_content=True)
    conn.commit()
    return "new"


def run_ingest(
    conn: psycopg.Connection,
    client: PortalClient,
    groups: Iterable[SourceGroup],
    raw_dir: Path,
    only_groups: list[str] | None = None,
    only_datasets: list[str] | None = None,
    limit_per_dataset: int | None = None,
    log: Callable[[str], None] = print,
) -> IngestSummary:
    """Check every selected dataset and bring its files up to date.

    Inputs: an open connection; the portal client; the groups of sources.yml; the raw folder;
    optional filters (see `select_datasets`) and `limit_per_dataset` (see `most_recent`); a
    function that prints progress.
    Output: an `IngestSummary`.

    Each file is committed on its own, so an interrupted run keeps what it did. A failing
    dataset or file is recorded and the run moves on, so one broken link never blocks the rest.
    Only new files and failures are printed, plus one line per dataset.
    """
    summary = IngestSummary()
    for group_key, dataset_id in select_datasets(groups, only_groups, only_datasets):
        try:
            resources = most_recent(client.resources(dataset_id), limit_per_dataset)
        except Exception as exc:  # noqa: BLE001 (any failure is recorded, the run goes on)
            summary.failures.append(f"{dataset_id}: {exc}")
            log(f"FAILED  {dataset_id}: {exc}")
            continue

        counts = {"unchanged": 0, "same_bytes": 0, "new": 0, "failed": 0}
        for resource in resources:
            summary.checked += 1
            try:
                outcome = ingest_resource(conn, client, group_key, resource, raw_dir)
            except Exception as exc:  # noqa: BLE001 (any failure is recorded, the run goes on)
                conn.rollback()  # an error inside a transaction blocks every later query
                counts["failed"] += 1
                summary.failures.append(f"{dataset_id}/{resource.name}: {exc}")
                log(f"FAILED  {dataset_id}/{resource.name}: {exc}")
                continue
            counts[outcome] += 1
            if outcome == "new":
                log(f"new     {dataset_id}/{resource.name}")

        summary.unchanged += counts["unchanged"]
        summary.downloaded += counts["same_bytes"] + counts["new"]
        summary.new_content += counts["new"]
        log(
            f"{dataset_id}: {len(resources)} checked, {counts['new']} new,"
            f" {counts['same_bytes']} same bytes, {counts['unchanged']} unchanged, {counts['failed']} failed"
        )
    return summary
