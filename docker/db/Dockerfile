# PostGIS 16 with pgvector, for the assistant's guidance search (Stage 17).
# postgis/postgis:16-3.4 runs on Debian bullseye, which apt.postgresql.org has moved to its
# archive server; pgvector comes from there.
FROM postgis/postgis:16-3.4
RUN sed -i 's|apt.postgresql.org/pub/repos/apt|apt-archive.postgresql.org/pub/repos/apt|' \
        /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-16-pgvector \
    && rm -rf /var/lib/apt/lists/*
