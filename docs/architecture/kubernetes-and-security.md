# Kubernetes & Security Posture (`platform-app` Helm Chart)

## Pure Python 3.11 Container (`Dockerfile`)

- Single-language Python 3.11 runtime (`python:3.11-slim`, zero Node.js/React/Vite stages).
- Installs `platform-core` and `platform-ui` from `data-platform-common` plus `requirements.txt`.
- Runs strictly as non-root `10001:10001` with `AIRGAPPED_MODE=true` (local font stack) and read-only root filesystem compatibility (`/tmp` emptyDir).

## Helm Wrapper Chart (`charts/data-portal/`)

`charts/data-portal/` declares `platform-app` (`data-platform-common/charts/platform-app`) as its dependency and renders:

1. **Streamlit Portal UI (`app`)**: Port `8501`, sticky-cookie Ingress (`PORTAL_AFFINITY`), `/_stcore/health` probes, `readOnly: true` snapshot volume mount.
2. **Stateless Portal API (`api`)**: Port `8000`, `/health/live` & `/health/ready` probes, HorizontalPodAutoscaler (`minReplicas: 2`, `maxReplicas: 6`).
3. **Singleton Sync Worker (`sync-worker`)**: `replicas: 1`, `Recreate` strategy, `python -m src.sync_worker`, `readOnly: false` snapshot mount for atomic `os.replace` snapshot rebuilds.
4. **Redis & Schema Invariants (`values.schema.json`)**:
   - Rejects `envFrom`, root execution (`runAsNonRoot: true`, `allowPrivilegeEscalation: false`, `readOnlyRootFilesystem: true`, `capabilities.drop: ["ALL"]`), `syncWorker.replicas != 1`, and `ingress.stickySession.enabled != true`.
   - Enforces `enableMockAuth: false` and `redis.tls.enabled: true` in `staging` and `production`, plus `redis.auth.enabled: true` and `redis.persistence.appendonly: true` in all environments.

## Configuration Renderer (`scripts/configure_env.py`)

Generates `.env` (`--out-env`) and `platform-app`-compliant Helm values (`--out-helm-values`) from a single YAML config (`portal.config.example.yaml`).
