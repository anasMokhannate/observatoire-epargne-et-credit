# "bookworm" is named because it provides Java 17; newer Debian releases do not,
# and Spark 3.5 supports Java 8, 11 and 17 only.
FROM python:3.11-slim-bookworm

# procps provides `ps`, which Spark's start-up scripts call
RUN apt-get update \
    && apt-get install -y --no-install-recommends openjdk-17-jre-headless procps \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# User 1000 is usually the first user of a Linux computer, so files written to the mounted
# project belong to you and not to root. The Ivy folder is created here so that the volume
# mounted on it is writable.
RUN useradd --uid 1000 --create-home app \
    && install -d -o app -g app /home/app/.ivy2

WORKDIR /app

# Copied before the code so that editing code does not reinstall the packages
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
USER app
CMD ["python", "-m", "pipeline", "--help"]
