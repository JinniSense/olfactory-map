"""Container image for the API/UI and the CLI.

Built as a single stage on purpose: the app has no compiled dependencies beyond
psycopg's binary wheels, so the extra image size buys simpler builds.
"""

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    OLFACTORY_MAP_DATABASE_URL=postgresql+psycopg://olfactory:olfactory@db:5432/olfactory_map

WORKDIR /app

# Only what the build needs; the package itself is installed from source.
COPY pyproject.toml README.md NOTICE LICENSE ./
COPY src ./src

RUN python -m pip install --upgrade pip && \
    python -m pip install ".[postgres]"

# Data directories the CLI writes to; mounted as volumes in compose when needed.
RUN mkdir -p /app/data/raw /app/data/cache /app/data/export

EXPOSE 8000

# Default to the web server; other commands can be given as arguments
# (e.g. `docker run ... image stats`).
ENTRYPOINT ["olfactory-map"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8000"]
