FROM ghcr.io/astral-sh/uv:0.13.6@sha256:af22a52f5eafef3d78e551599d405c02df61919d18028f0cea8eda93bc9986d0 AS uv
FROM ghcr.io/dmptrluke/healthcheck@sha256:3e9025c3550d94f35f1c565f8e71f89c9492fa4e79e440292ab776a144c460bb AS healthcheck

# Assets

FROM dhi.io/node:26-debian13-dev@sha256:16766375b9d473df999760ff730a4fa327152bf2daf9bb874fc9b6eaa2a1fe66 AS assets
ARG BUILD_MODE=production
ENV NODE_ENV=$BUILD_MODE

WORKDIR /app
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm \
    npm ci

COPY vite.config.mjs ./
COPY assets/ ./assets/
RUN npm run-script build-${BUILD_MODE}

# Dependencies

FROM dhi.io/python:3.15-debian13-dev@sha256:50a78eb4168744687a8850f1ed0d721fd3e7ca61fe803a1bfab846b5055e6f2f AS deps
WORKDIR /app
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-dev

# Collect static files

FROM deps AS builder

ARG GIT_SHA
ARG RELEASE_VERSION
ENV GIT_SHA=$GIT_SHA \
    RELEASE_VERSION=$RELEASE_VERSION \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH="/app/src" \
    DJANGO_SETTINGS_MODULE=foxtail.settings

COPY --from=assets /app/build ./build
COPY src/ ./src/
COPY assets/static/ ./assets/static/
RUN SECRET_KEY=build-placeholder SITE_URL=http://localhost CONTACT_EMAILS=noop@localhost \
    django-admin collectstatic --noinput
RUN mkdir -p /app/storage/media

# Application (distroless)

FROM dhi.io/python:3.15-debian13@sha256:a16afd4de484fae29fbe9aa4f36631fcde437375cc893d29d9d6276a011634fe AS app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH="/app/src" \
    DJANGO_SETTINGS_MODULE=foxtail.settings \
    PATH="/app/.venv/bin:/opt/python/bin:$PATH"

WORKDIR /app

COPY --from=healthcheck /healthcheck /usr/local/bin/healthcheck
COPY --from=deps /app/.venv /app/.venv
COPY --from=builder /app/build ./build
COPY --from=builder /app/static ./static
COPY --from=builder --chown=65532:65532 /app/storage ./storage
COPY src/ ./src/
COPY assets/static/ ./assets/static/
COPY LICENSE ./

ARG GIT_SHA
ARG RELEASE_VERSION
ENV GIT_SHA=$GIT_SHA
ENV RELEASE_VERSION=$RELEASE_VERSION

EXPOSE 8000
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--worker-tmp-dir", "/dev/shm", "--forwarded-allow-ips", "*", "-k", "gthread", "--threads", "4", "foxtail.wsgi:application"]
