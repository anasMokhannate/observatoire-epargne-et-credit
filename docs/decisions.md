# Decision log

| Date | Decision | Reason |
|---|---|---|
| 2026-12-21 | The Docker image is based on Debian 12 (`bookworm`) | It packages Java 17. Spark 3.5 does not support the newer Java shipped with Debian 13. |
| 2026-12-21 | `numpy` 1.x and `pandas` 2.x are pinned | PySpark 3.5 was built for them; the next major versions break parts of it. |
| 2026-12-21 | The whole project folder is mounted in the `pipeline` container, instead of `./data` separately | One mount covers code and raw files, and Docker does not create `data/` as root. |
| 2026-12-21 | Postgres is published on `127.0.0.1` only, on the port `POSTGRES_PORT` | The warehouse is not open to the network, and the port can change when 5432 is in use. To revisit if Power BI runs on another computer. |
| 2026-12-21 | Postgres settings have no default values | A guessed host or database could silently write to the wrong place. |
| 2026-12-21 | The JDBC URL contains neither user nor password | Spark takes them as separate options, and URLs are printed in logs. |
| 2026-12-21 | `warehouse.py` never commits; the caller does | Ingestion and bronze need several writes in a single transaction. |
| 2026-12-21 | Indexes on `file_id` added to `bronze.cells` and `bronze.texts` | Reloading a file starts by deleting its rows, which would otherwise scan the whole table. |
| 2026-12-21 | Database tests use a real server and a throwaway database | `COPY` and DDL cannot be tested with a fake, and tests must not touch the warehouse. |
| 2026-12-22 | The API client sets its User-Agent by assignment, not `setdefault` | `requests` already sets `python-requests/x.y`, so `setdefault` never sent the project's User-Agent. |
| 2026-12-22 | The pause after each portal request stays at 2 seconds (brief: 1) | The full download happens once; being gentle with a public portal matters more than 9 minutes. |
| 2026-12-22 | `xlsx` is recognised from the list of files inside the zip (`xl/workbook.xml`), not from its first 4 KB | Reliable, and a Word `.docx` is not mistaken for a workbook. |
| 2026-12-22 | Stored file names come from the download URL, the display name being the fallback | The URL holds the name of the uploaded file and its real extension. |
| 2026-12-22 | `raw.manifest.local_path` is relative to `data/raw/` | The same rows stay valid on the host, in the container and later on cloud storage. |
| 2026-12-22 | Ingestion commits after each file | An interrupted run keeps its work; the next run resumes where it stopped. |
| 2026-12-22 | A file found on disk without a manifest row is logged, not written again | It can only come from a run stopped between writing and committing; the bytes are the same since the path holds their hash. |
| 2026-12-22 | `status` returns exit code 0 even when files are quarantined | It reports; the command that quarantines (`silver`) is the one that fails. |
| 2026-12-22 | `--limit` picks the most recently *modified* files, as the brief says | Years before 2024 were uploaded in bulk in December 2024, so for them it picks an arbitrary week, not the last one. Fine for sampling layouts. |
| 2026-12-23 | `parse_number` raises an error on text that is not a number, instead of returning None | A label where a number is expected means the parser misread the layout; None would hide it. |
| 2026-12-23 | Numeric cells keep their exact value in `value_num` and the shortest exact text (`repr`) in `value_text` | Nothing is rounded or invented; text and number always agree. |
| 2026-12-23 | Cells of a merged area are all flagged `is_merged`, but only the top-left one holds a value | That is how Excel stores them; empty cells are not stored. |
| 2026-12-23 | `xlsx` text boxes: pieces of a paragraph joined as is, paragraphs separated by a line break | The AMMC title is split in pieces that carry their own spaces. |
| 2026-12-23 | Zip archives are refused by bronze for now (`error`) | Their content (probably a whole year of weekly files) is decided in milestone 5. |
| 2026-12-23 | Two real files are kept as test fixtures: the `.xls` of the brief and an `.xlsx` of the same layout | Both readers are tested on real data. |
| 2026-12-23 | The AMMC silver tables are rebuilt completely on each `silver` run (TRUNCATE, then insert) | ~550 small files parse in seconds; a full rebuild can leave neither duplicates nor stale rows. Not atomic, but silver can always be rebuilt from bronze. |
| 2026-12-23 | Spark's `applyInPandas` returns one combined schema with a `kind` column (category, asset, quarantine) | One pass over each file gives the three outputs; they are split afterwards. |
| 2026-12-23 | Only `LayoutError` quarantines a file; any other error stops the job | A layout problem concerns one file; any other error is a bug, which must not look like bad data. |
| 2026-12-23 | Spark writes into tables created by `schema.sql` (`truncate=true`), never creates them | Column types stay those chosen in `schema.sql`. |
| 2026-12-23 | The connection used next to Spark commits before Spark writes | An open transaction that has read a table blocks Spark's TRUNCATE forever (seen in testing). |
| 2026-12-23 | The parser was moved from `raw_ingestion/parsers/` to `transform/parsers/ammc_weekly.py`, logic unchanged | Layout of the brief. Added: docstrings; an unreadable number or an impossible date becomes a `LayoutError`. |
