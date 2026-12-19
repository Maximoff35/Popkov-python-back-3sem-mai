FROM python:3.11-slim AS builder

WORKDIR /app
RUN pip install --no-cache-dir uv==0.12.17
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    UV_LINK_MODE=copy uv sync --locked --no-dev --no-install-project

FROM python:3.11-slim AS runtime

WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Give the application write access to the SQLite volume, not to the source tree.
RUN groupadd --gid 10001 course \
    && useradd --uid 10001 --gid course --create-home --shell /usr/sbin/nologin course \
    && install -d -o course -g course /data

COPY --from=builder /app/.venv ./.venv
COPY src/ ./src/
COPY migrations/ ./migrations/
COPY alembic.ini log-config.yaml openapi.yaml ./

USER course
EXPOSE 8000
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
