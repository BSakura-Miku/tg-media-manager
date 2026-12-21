FROM node:22-bookworm AS frontend-build
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci; else npm install; fi
COPY frontend/ ./
RUN npm run build

FROM python:3.11-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ARG APP_VERSION=dev
ARG APP_SEMVER=2.1.1
ARG APP_IMAGE=tg-media-manager
ARG APP_BUILT_AT=
ARG APP_SOURCE=https://github.com/BSakura-Miku/tg-media-manager
ENV APP_VERSION=$APP_VERSION
ENV APP_SEMVER=$APP_SEMVER
ENV APP_IMAGE=$APP_IMAGE
ENV APP_BUILT_AT=$APP_BUILT_AT
LABEL org.opencontainers.image.title="TG Media Manager" \
      org.opencontainers.image.source=$APP_SOURCE \
      org.opencontainers.image.version=$APP_SEMVER \
      org.opencontainers.image.revision=$APP_VERSION \
      org.opencontainers.image.created=$APP_BUILT_AT \
      org.opencontainers.image.ref.name=$APP_IMAGE
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libgl1 libglib2.0-0 libva-drm2 vainfo \
    && if [ "$(dpkg --print-architecture)" = "amd64" ]; then apt-get install -y --no-install-recommends intel-media-va-driver; fi \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

COPY backend/ /app/backend/
COPY scripts/sqlite_backup.py /app/scripts/sqlite_backup.py
COPY --from=frontend-build /app/frontend/dist /app/frontend/dist

EXPOSE 8787
CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8787"]
