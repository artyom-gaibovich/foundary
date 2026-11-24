FROM node:22.11.0-bookworm-slim AS frontend
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13.1-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client fonts-noto-core \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 1000 foundary && useradd -u 1000 -g foundary -m foundary
WORKDIR /srv/foundary
COPY --chown=foundary:foundary pyproject.toml ./
COPY --chown=foundary:foundary src ./src
COPY --chown=foundary:foundary migrations/admin ./migrations/admin
COPY --from=frontend --chown=foundary:foundary /build/dist ./frontend
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN pip install --no-cache-dir '.[hh]' \
    && playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /var/lib/foundary/files /var/lib/foundary/backups \
    && chown -R foundary:foundary /srv/foundary /var/lib/foundary
USER foundary
CMD ["uvicorn", "foundary.runtime.api:application", "--factory", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
