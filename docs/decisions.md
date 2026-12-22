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
