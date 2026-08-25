# ==============================================
# 1. Build stage (Shared dependencies builder)
# ==============================================
FROM python:3.13-slim AS builder

WORKDIR /build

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
# 2. Development stage (Only for dev)
# ==============================================
FROM python:3.13-slim AS development

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH="/app:/app/apps:$PYTHONPATH"

# Copy UV binary and install PostgreSQL client runtime libraries
COPY --from=ghcr.io/astral-sh/uv:0.8.14 /uv /uvx /bin/

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    postgresql-client \
    && rm -rf /var/lib/apt/lists/*

# Bring over production virtualenv from builder stage as a baseline
COPY --from=builder /build/.venv /app/.venv
COPY pyproject.toml uv.lock .python-version README.md ./

# Sync all dependency groups (including dev/pytest/ruff/mypy) without main project source
RUN uv sync --frozen --all-groups --no-install-project

# Copy application source code for local development
COPY . .

# Default command for development (Django dev server)
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]


# ==============================================
# 3. Runtime stage (For actual deployment)
# ==============================================
FROM python:3.13-slim AS runtime

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH="/app:/app/apps:$PYTHONPATH"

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

# Copy the fully resolved virtual environment from builder stage
COPY --from=builder /build/.venv /app/.venv

# Copy application source and project configuration with proper ownership
COPY --chown=appuser:appuser . .

# Prepare directories for media files (e.g., product photos) and static assets
RUN mkdir -p /app/media /app/staticfiles && \
    chown -R appuser:appuser /app/media /app/staticfiles

USER appuser

EXPOSE 8000

# Production WSGI server
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "3", "config.wsgi:application"]