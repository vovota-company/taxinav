# The official postgis image has no arm64 build, so PostGIS is added to the official PostgreSQL image.
FROM postgres:17-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-17-postgis-3 && rm -rf /var/lib/apt/lists/*
