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
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

WORKDIR /app

RUN groupadd -g 10001 appgroup && \
    useradd -u 10001 -g 10001 -m -s /bin/false appuser

COPY requirements.txt .
RUN --mount=type=bind,from=platform_common,source=/packages/platform-core,target=/tmp/platform-core \
    --mount=type=bind,from=platform_common,source=/packages/platform-ui,target=/tmp/platform-ui \
    pip install --no-cache-dir /tmp/platform-core /tmp/platform-ui && \
    grep -v -E '^(platform-core|platform-ui)' requirements.txt > /tmp/reqs.txt && \
    pip install --no-cache-dir -r /tmp/reqs.txt && \
    rm -f /tmp/reqs.txt

COPY app.py .
COPY src ./src
COPY locale ./locale

RUN mkdir -p /data /var/data/snapshots /tmp && \
    chown -R 10001:10001 /app /data /var/data/snapshots /tmp

USER 10001:10001
EXPOSE 8000 8501

# Default command runs the stateless Portal API; Streamlit UI and Sync Worker override CMD in Helm/Compose.
CMD ["sh", "-c", "exec uvicorn src.main:app --host 0.0.0.0 --port \"${PORT:-8000}\""]
