-- Warehouse schemas and tables. Run with: python -m pipeline init-db
-- Safe to run again: IF NOT EXISTS everywhere, nothing is dropped or altered.
-- The gold schema has no tables here because Spark writes them.
-- TIMESTAMP columns hold UTC.

CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS bronze;
CREATE SCHEMA IF NOT EXISTS silver;
CREATE SCHEMA IF NOT EXISTS gold;
CREATE SCHEMA IF NOT EXISTS dq;

-- ---------------------------------------------------------------- raw

-- Append-only download log. file_id is not unique: the same bytes may be downloaded again.
CREATE TABLE IF NOT EXISTS raw.manifest (
    file_id              TEXT,       -- SHA-256 of the file bytes
    source_group         TEXT,
    dataset_id           TEXT,
    resource_id          TEXT,
    resource_name        TEXT,
    source_url           TEXT,
    declared_format      TEXT,
    detected_format      TEXT,
    portal_last_modified TEXT,
    downloaded_at        TIMESTAMP,
    size_bytes           BIGINT,
    local_path           TEXT,
    is_new_content       BOOLEAN     -- false when identical bytes were already stored
);
CREATE INDEX IF NOT EXISTS manifest_resource_idx ON raw.manifest (resource_id, portal_last_modified);
CREATE INDEX IF NOT EXISTS manifest_file_idx ON raw.manifest (file_id);

-- ---------------------------------------------------------------- bronze

CREATE TABLE IF NOT EXISTS bronze.files (
    file_id      TEXT PRIMARY KEY,
    status       TEXT,               -- 'ok' | 'error'
    error        TEXT,
    cell_count   INT,
    processed_at TIMESTAMP
);

-- One row per non-empty cell; row and col start at 0.
CREATE TABLE IF NOT EXISTS bronze.cells (
    file_id     TEXT,
    sheet_name  TEXT,
    sheet_index INT,
    row         INT,
    col         INT,
    value_text  TEXT,
    value_num   DOUBLE PRECISION,
    is_merged   BOOLEAN
);
CREATE INDEX IF NOT EXISTS cells_file_idx ON bronze.cells (file_id);

CREATE TABLE IF NOT EXISTS bronze.texts (
    file_id TEXT,
    source  TEXT,                    -- where the text was found, e.g. 'xls_textbox'
    text    TEXT
);
CREATE INDEX IF NOT EXISTS texts_file_idx ON bronze.texts (file_id);

-- ---------------------------------------------------------------- silver

-- Columns ending in _pub are published by the source, not calculated here.
CREATE TABLE IF NOT EXISTS silver.ammc_fund_category_obs (
    as_of_date            DATE,
    category_code         TEXT,
    category_label_raw    TEXT,
    fund_count            DOUBLE PRECISION,
    net_assets_mad        DOUBLE PRECISION,
    share_pct_pub         DOUBLE PRECISION,
    chg_week_pct_pub      DOUBLE PRECISION,
    chg_month_pct_pub     DOUBLE PRECISION,
    chg_year_pct_pub      DOUBLE PRECISION,
    perf_index            DOUBLE PRECISION,
    idx_chg_week_pct_pub  DOUBLE PRECISION,
    idx_chg_month_pct_pub DOUBLE PRECISION,
    idx_chg_year_pct_pub  DOUBLE PRECISION,
    subscriptions_mad     DOUBLE PRECISION,
    redemptions_mad       DOUBLE PRECISION,
    source_row            INT,
    file_id               TEXT,
    sheet_name            TEXT,
    date_source           TEXT       -- 'textbox' | 'filename'
);

CREATE TABLE IF NOT EXISTS silver.ammc_asset_composition (
    as_of_date        DATE,
    line_code         TEXT,
    parent_code       TEXT,
    line_label_raw    TEXT,
    amount_mad        DOUBLE PRECISION,
    share_pct_pub     DOUBLE PRECISION,
    chg_week_pct_pub  DOUBLE PRECISION,
    chg_month_pct_pub DOUBLE PRECISION,
    chg_year_pct_pub  DOUBLE PRECISION,
    source_row        INT,
    file_id           TEXT,
    sheet_name        TEXT
);

CREATE TABLE IF NOT EXISTS silver.bam_series_obs (
    series_code  TEXT,
    dataset_id   TEXT,
    period_end   DATE,
    value_mad    DOUBLE PRECISION,
    unit_raw     TEXT,
    vintage_date DATE,
    file_id      TEXT,
    sheet_name   TEXT,
    row          INT,
    col          INT
);

-- ---------------------------------------------------------------- dq

CREATE TABLE IF NOT EXISTS dq.quarantine (
    file_id     TEXT,
    parser      TEXT,
    reason      TEXT,
    detected_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS dq.results (
    run_id       TEXT,
    check_name   TEXT,
    layer        TEXT,
    severity     TEXT,               -- 'error' | 'warn'
    failing_rows INT,
    sample_keys  TEXT,
    checked_at   TIMESTAMP
);
