FROM ghcr.io/astral-sh/uv:0.13.17@sha256:8378047194bd6f361220fb1a9af9cebb3f348ae967f2c7d5997d47fc3dd64fe9 AS uv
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

FROM dhi.io/python:3.15-debian13-dev@sha256:c4d84501e4a49ce54b2175597de6b5a79974fe4718f254587af336b5d3e96ba8 AS deps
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

FROM dhi.io/python:3.15-debian13@sha256:404f224b8cd786c97582f346b37ad4ad4db88adf50854a2806f491a5b9e5d23f AS app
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
