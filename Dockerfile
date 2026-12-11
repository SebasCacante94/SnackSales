# ==============================================
# 1. Build stage (Shared dependencies builder)
# ==============================================
FROM python:3.13-slim AS builder

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Install UV binary and build dependencies required for C-extensions (PostgreSQL/Pillow)
COPY --from=ghcr.io/astral-sh/uv:0.8.14 /uv /uvx /bin/

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Copy dependency metadata first to maximize Docker layer caching
COPY pyproject.toml uv.lock .python-version README.md ./

# Install only production dependencies into the virtual environment
RUN uv sync --frozen --no-dev --no-install-project


# ==============================================
# 2. Tailwind stage (Compiled production CSS)
# ==============================================
# Pinned standalone CLI, no Node.js toolchain. The compiled sheet is copied
# into the runtime image before collectstatic, so WhiteNoise fingerprints it
# like every other static asset. Regenerate it whenever a class changes.
FROM alpine:3.20 AS tailwind

ARG TAILWIND_VERSION=3.4.17

RUN apk add --no-cache curl ca-certificates \
    && curl -fsSL -o /usr/local/bin/tailwindcss \
        "https://github.com/tailwindlabs/tailwindcss/releases/download/v${TAILWIND_VERSION}/tailwindcss-linux-x64" \
    && chmod +x /usr/local/bin/tailwindcss

WORKDIR /src
COPY . .

RUN mkdir -p /out \
    && tailwindcss -c tailwind.config.js -i tailwind/input.css -o /out/tailwind.css --minify


# ==============================================
# 3. Development stage (Only for dev)
# ==============================================
FROM python:3.13-slim AS development

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

# Copy UV binary and install PostgreSQL client runtime libraries
COPY --from=ghcr.io/astral-sh/uv:0.8.14 /uv /uvx /bin/

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    postgresql-client \
    && rm -rf /var/lib/apt/lists/*

# Bring over production virtualenv from builder stage as a baseline.
COPY --from=builder /app/.venv /app/.venv
COPY pyproject.toml uv.lock .python-version README.md ./

# Sync all dependency groups (including dev/pytest/ruff/mypy) without main project source
RUN uv sync --frozen --all-groups --no-install-project

# Copy application source code for local development
COPY . .

EXPOSE 8000

# Default command for development (Django dev server)
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]


# ==============================================
# 4. Runtime stage (For actual deployment)
# ==============================================
FROM python:3.13-slim AS runtime

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

# Install runtime dependencies for PostgreSQL
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    && rm -rf /var/lib/apt/lists/*

# Create a dedicated non-root user
RUN useradd \
    --system \
    --create-home \
    --uid 10001 \
    appuser

# Copy the fully resolved virtual environment from builder stage.
COPY --from=builder /app/.venv /app/.venv

# Copy application source and project configuration with proper ownership
COPY --chown=appuser:appuser . .

# The compiled stylesheet from the pinned Tailwind stage. It is written before
# collectstatic so the manifest storage hashes it like any other asset.
COPY --from=tailwind /out/tailwind.css /app/static/css/tailwind.css

# Prepare directories for media files (e.g., product photos) and static assets
RUN mkdir -p /app/media /app/staticfiles && \
    chown -R appuser:appuser /app/media /app/staticfiles

# Generate the manifest/gzip static files during the build. The build settings
# use a dummy database and never send email; SECRET_KEY is generated for this
# single command only and is not persisted as an image ENV or a layer value.
# Static files therefore live in the image, not in a runtime volume.
RUN STATIC_BUILD=1 \
    SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(64))')" \
    POSTGRES_PASSWORD="collectstatic-build-only" \
    DJANGO_SETTINGS_MODULE=config.settings.build \
    python manage.py collectstatic --noinput && \
    chown -R appuser:appuser /app/staticfiles

# Entrypoint script runs migrations before starting the process (gunicorn by
# default). It must be executable and readable before dropping privileges.
RUN chmod +x /app/docker/Entrypoint.sh

USER appuser

EXPOSE 8000

ENTRYPOINT ["/app/docker/Entrypoint.sh"]

# Production WSGI server. The worker count is configuration (docker/
# gunicorn.conf.py, GUNICORN_WORKERS) and defaults to the agreed 3.
CMD ["gunicorn", "--config", "/app/docker/gunicorn.conf.py", "config.wsgi:application"]
