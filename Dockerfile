# Supply-chain note: override NODE_IMAGE and PYTHON_IMAGE with immutable
# @sha256:<digest> references in CI/CD (e.g. --build-arg PYTHON_IMAGE=python:3.11-slim@sha256:...)
ARG NODE_IMAGE=node:22-slim
ARG PYTHON_IMAGE=python:3.11-slim

# Stage 1: Build frontend assets
FROM ${NODE_IMAGE} AS frontend-builder
WORKDIR /app
COPY frontend ./frontend
COPY locale ./locale
COPY scripts ./scripts
RUN node scripts/build_frontend.mjs

# Stage 2: Production Python runtime (runtime dependencies only; no test/browser packages)
FROM ${PYTHON_IMAGE} AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ENVIRONMENT=production \
    ENABLE_MOCK_AUTH=false \
    PORT=8000

WORKDIR /app

RUN groupadd -g 10001 appgroup && \
    useradd -u 10001 -g 10001 -m -s /bin/false appuser

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src ./src
COPY locale ./locale
COPY --from=frontend-builder /app/frontend/dist ./frontend/dist

RUN mkdir -p /data /tmp && chown -R 10001:10001 /app /data /tmp

USER 10001:10001
EXPOSE 8000

# Single worker is required because embedded DuckDB (USER_DATA_PATH) acquires an
# exclusive OS file lock per process on startup.
CMD ["sh", "-c", "exec uvicorn src.main:app --host 0.0.0.0 --port \"${PORT:-8000}\" --workers 1"]

# Build with --target platform-auth --build-context platform_common=../data-platform-common.
FROM runtime AS platform-auth
USER root
COPY --from=platform_common /packages/platform-core /tmp/platform-core
RUN pip install --no-cache-dir /tmp/platform-core && rm -rf /tmp/platform-core
USER 10001:10001

FROM runtime AS default
