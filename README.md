# observatoire-epargne-et-credit

Morocco Savings & Credit Monitor: where Moroccan savings and bank credit are going, from the open data of
the AMMC (weekly mutual fund statistics) and Bank Al-Maghrib (monthly monetary and credit statistics).

Design choices are in [docs/decisions.md](docs/decisions.md).

**Status:** milestone 1 of 10. The project runs in Docker and the empty warehouse can be created. No data
is downloaded yet.

## Run it

You need Docker with Docker Compose.

```bash
cp .env.example .env                 # then set a password, and another port if 5432 is in use
docker compose up -d postgres        # start the warehouse
docker compose build pipeline        # Python, Java and Spark; run again when requirements.txt changes
docker compose run --rm pipeline python -m pipeline init-db   # create schemas and tables
```

Your code is mounted in the container, so code changes need no rebuild.

## Test it

```bash
docker compose run --rm pipeline ruff check .
docker compose run --rm pipeline pytest
```

Database tests create a temporary database and drop it afterwards. They never touch the warehouse.

## Look inside the warehouse

```bash
docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" "$POSTGRES_DB"'
```

`docker compose down` stops everything and keeps the data. Adding `-v` deletes the warehouse.

## Data licence

Source data: AMMC and Bank Al-Maghrib, published on [data.gov.ma](https://data.gov.ma) under
[ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). Derived data must be shared under the same
licence, with attribution to all three.
