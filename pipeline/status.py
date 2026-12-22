"""Summary of what the warehouse holds, for `python -m pipeline status`."""

from __future__ import annotations

import psycopg


def status_report(conn: psycopg.Connection) -> str:
    """Describe the content of every layer, as text ready to print.

    Input: an open connection. Output: several lines: downloads per source group, real file
    formats, bronze status, silver row counts with the range of AMMC weeks, and quarantined
    files. It only reads, so it is safe at any moment, even during a run.
    """
    lines = ["Downloads (raw.manifest)"]
    groups = conn.execute(
        "SELECT source_group, count(DISTINCT resource_id),"
        " count(*) FILTER (WHERE is_new_content),"
        " coalesce(sum(size_bytes) FILTER (WHERE is_new_content), 0), max(downloaded_at)"
        " FROM raw.manifest GROUP BY source_group ORDER BY source_group"
    ).fetchall()
    if not groups:
        lines.append("  nothing downloaded yet")
    else:
        lines.append(f"  {'group':<26} {'files':>6} {'contents':>9} {'MB':>7}  last download (UTC)")
        for group, resources, contents, size, last in groups:
            lines.append(
                f"  {group:<26} {resources:>6} {contents:>9} {float(size) / 1e6:>7.1f}  {last:%Y-%m-%d %H:%M}"
            )
        formats = conn.execute(
            "SELECT detected_format, count(*) FROM raw.manifest WHERE is_new_content"
            " GROUP BY 1 ORDER BY 2 DESC, 1"
        ).fetchall()
        lines.append("  real formats: " + ", ".join(f"{fmt} {n}" for fmt, n in formats))
        (mismatch,) = conn.execute(
            "SELECT count(*) FROM raw.manifest"
            " WHERE is_new_content AND lower(declared_format) <> detected_format"
        ).fetchone()
        lines.append(f"  declared format differs from real format: {mismatch}")

    bronze = dict(conn.execute("SELECT status, count(*) FROM bronze.files GROUP BY status").fetchall())
    lines.append(f"Bronze: {bronze.get('ok', 0)} files read, {bronze.get('error', 0)} unreadable")

    first, last, weeks = conn.execute(
        "SELECT min(as_of_date), max(as_of_date), count(DISTINCT as_of_date)"
        " FROM silver.ammc_fund_category_obs"
    ).fetchone()
    week_range = f"{weeks} weeks, {first} to {last}" if weeks else "none yet"
    lines.append(f"Silver: AMMC weeks: {week_range}")
    (bam_rows,) = conn.execute("SELECT count(*) FROM silver.bam_series_obs").fetchone()
    lines.append(f"        BAM observations: {bam_rows}")

    (quarantined,) = conn.execute("SELECT count(DISTINCT file_id) FROM dq.quarantine").fetchone()
    lines.append(f"Quarantined files: {quarantined}")
    return "\n".join(lines)
