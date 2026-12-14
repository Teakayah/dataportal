# Supply-chain note: override PYTHON_IMAGE with an immutable @sha256:<digest> reference in CI/CD.
ARG PYTHON_IMAGE=python:3.11-slim

FROM ${PYTHON_IMAGE} AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ENVIRONMENT=production \
    ENABLE_MOCK_AUTH=false \
    AIRGAPPED_MODE=true \
    PORT=8000 \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_SERVER_FILE_WATCHER_TYPE=none \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

WORKDIR /app

RUN groupadd -g 10001 appgroup && \
    useradd -u 10001 -g 10001 -m -s /bin/false appuser

COPY requirements.txt .
COPY --from=platform_common /packages/platform-core /tmp/platform-core
COPY --from=platform_common /packages/platform-ui /tmp/platform-ui
COPY --from=platform_common /constraints/platform-constraints.txt /tmp/platform-constraints.txt
RUN pip install --no-cache-dir -c /tmp/platform-constraints.txt -r requirements.txt \
        /tmp/platform-core /tmp/platform-ui \
    && rm -rf /tmp/platform-core /tmp/platform-ui /tmp/platform-constraints.txt

COPY app.py .
COPY src ./src
COPY locale ./locale

RUN mkdir -p /data /var/data/snapshots /tmp && \
    chown -R 10001:10001 /data /var/data/snapshots /tmp

USER 10001:10001
EXPOSE 8000 8501

# Default command runs the stateless Portal API; Streamlit UI and Sync Worker override CMD in Helm/Compose.
CMD ["sh", "-c", "exec uvicorn src.main:app --host 0.0.0.0 --port \"${PORT:-8000}\""]

# Compatibility target used by the authentication pilot.
FROM runtime AS platform-auth
