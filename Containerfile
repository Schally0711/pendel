# Pendel – single image: SvelteKit SPA built in a Node stage, served by the FastAPI backend.
# Build: docker build -f Containerfile -t pendel .

# The first two stages run on the build machine's own architecture: their results are the same everywhere,
# and Node and uv are slow or hang under emulation.

# --- Frontend build ---
FROM --platform=$BUILDPLATFORM docker.io/library/node:24-alpine@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# --- Hashed requirements file from uv.lock ---
FROM --platform=$BUILDPLATFORM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv
FROM --platform=$BUILDPLATFORM docker.io/library/python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS requirements
WORKDIR /src
COPY --from=uv /uv /usr/local/bin/uv
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv export --quiet --locked --no-dev --no-emit-project --output-file /requirements.txt

# --- Runtime ---
FROM docker.io/library/python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PENDEL_DATA_DIR=/data PENDEL_STATIC_DIR=/app/static PENDEL_PORT=8000 \
    TZ=Europe/Berlin
WORKDIR /app
COPY --from=requirements /requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt
COPY backend/pyproject.toml ./
COPY backend/pendel ./pendel
RUN pip install --no-cache-dir --root-user-action=ignore --no-deps . && mkdir /data
COPY --from=frontend /src/build ./static
COPY deploy/container-entrypoint.sh /usr/local/bin/pendel-entrypoint
RUN chmod 0755 /usr/local/bin/pendel-entrypoint
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f\"http://127.0.0.1:{os.environ.get('PENDEL_PORT', '8000')}/api/health\", timeout=4)"]
ENTRYPOINT ["/usr/local/bin/pendel-entrypoint"]
