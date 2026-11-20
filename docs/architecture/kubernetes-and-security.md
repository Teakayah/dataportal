# Kubernetes & Security Topology

Data Portal is packaged as a hardened multi-stage container image (`Dockerfile`) and deployed alongside `datadictionnary` in the `data-dictionary` Kubernetes namespace (`k8s/`).

## Container Build (`Dockerfile`)

1. **Stage 1 (`node:22-slim` AS `frontend-builder`)**: Uses configurable `ARG NODE_IMAGE=node:22-slim` (overridable with `@sha256:<digest>` in CI/CD), copies `frontend/` and `scripts/`, and runs `node scripts/build_frontend.mjs` to emit `frontend/dist/`.
2. **Stage 2 (`python:3.11-slim`)**:
   - Uses configurable `ARG PYTHON_IMAGE=python:3.11-slim` (overridable with `@sha256:<digest>`).
   - Sets `PYTHONDONTWRITEBYTECODE=1`, `PYTHONUNBUFFERED=1`, `ENVIRONMENT=production`, `ENABLE_MOCK_AUTH=false`, `PORT=8000`.
   - Creates non-root UID/GID `10001:10001` (`appuser` / `appgroup`).
   - Installs runtime-only `requirements.txt` (`fastapi`, `uvicorn[standard]`, `pydantic`, `duckdb`, `httpx`, `python-jose[cryptography]`; dev/test packages live separately in `requirements-dev.txt`).
   - Copies `src/`, `locale/`, and built `frontend/dist/` from Stage 1; sets ownership on `/app`, `/data`, and `/tmp` (`.dockerignore` excludes local `.env*`, `data/`, `tests/`, `docs/`, `charts/`, `values*.yaml`, `portal.config*.yaml`, `frontend/node_modules/`, and `frontend/dist/`).
   - Runs as `USER 10001:10001`, exposes `8000`, and starts `uvicorn src.main:app --host 0.0.0.0 --port "${PORT:-8000}" --workers 1` (single worker required by DuckDB's exclusive OS file lock on `USER_DATA_PATH`).

## Kubernetes Manifests (`k8s/`)

All resources reside in `namespace: data-dictionary` with `app.kubernetes.io/part-of: data-dictionary`.

```mermaid
graph LR
    Client[Browser / HTTPS] --> Ingress[dd-portal-ingress & dd-dictionary-ingress\nnginx + cert-manager TLS\ndatadictionary.internal]
    Ingress -->|/dictionary| DDApp[dd-service :8501]
    Ingress -->|/mcp| DDAPI[dd-api-service :8080]
    Ingress -->|/| PortalSvc[dd-portal-service :8000]
    PortalSvc --> PortalPod[dd-portal Pod\nreplicas: 1 / Recreate]
    PortalPod -->|PVC /data| PVC[(dd-data PVC)]
    PortalPod -->|TCP 8080| DDAPI
    PortalPod -->|TCP 443 excl. RFC1918/IMDS| External[Entra JWKS / Graph\nPower BI API / Optional LLM]
```

### Resource Inventory

| File | Kind | Name | Key Configuration |
| :--- | :--- | :--- | :--- |
| `k8s/deployment-portal.yaml` | `Deployment` | `dd-portal` | Image `ghcr.io/org/data-portal:${IMAGE_TAG}` (`imagePullPolicy: Always`), `replicas: 1`, `strategy: Recreate` (for single-writer DuckDB PVC lock), mounts PVC `dd-data` at `/data` and `emptyDir` at `/tmp`. |
| `k8s/service-portal.yaml` | `Service` | `dd-portal-service` | `ClusterIP` on port `8000` -> `targetPort: 8000` selecting `app: dd-portal`. |
| `k8s/ingress-portal.yaml` | `Ingress` (x2) | `dd-portal-ingress` & `dd-dictionary-ingress` | `spec.ingressClassName: nginx` + template `letsencrypt-prod` TLS (`dd-tls-cert`, `datadictionary.internal`), `ssl-redirect` + `force-ssl-redirect`, `limit-rps: "20"`, security headers snippet. `dd-portal-ingress` routes `/mcp` and `/` (`60s` timeouts); `dd-dictionary-ingress` isolates `/dictionary` (`3600s` WebSocket timeouts). |
| `k8s/networkpolicy-portal.yaml` | `NetworkPolicy` | `dd-portal-network-policy` | Restricts ingress and egress for `app: dd-portal`. |
| `k8s/hpa-portal.yaml` | `HorizontalPodAutoscaler` | `dd-portal-hpa` | Capped at `minReplicas: 1`, `maxReplicas: 1` (targeting 65% CPU / 80% memory) while embedded DuckDB backs operational state. |
| `k8s/pdb-portal.yaml` | `PodDisruptionBudget` | `dd-portal-pdb` | Sets `maxUnavailable: 1` so single-replica voluntary node drains are not deadlocked. |

## Helm Chart & Single-File Configuration (`values.yaml`, `charts/data-portal/`, `portal.config.example.yaml`)

- **Helm Chart (`charts/data-portal/` + top-level `values.yaml`)**: `values.yaml` (mirrored identically in `charts/data-portal/values.yaml`) configures both shared `datadictionnary` cluster installs and standalone installs (`configMap.create`, `secrets.create`, `persistence.create`, `ingress.enableSnippetHeaders`, `imagePullSecrets`), preserving single-replica DuckDB constraints, non-root `10001` hardening, explicit `configMapKeyRef`/`secretKeyRef` injection, and SSRF-restricted `NetworkPolicy`.
- **YAML-to-Manifest Renderer (`portal.config.example.yaml` + `scripts/configure_env.py`)**: Renders `.env`, environment-specific `rendered-k8s/*.yaml`, and an optional non-secret `ConfigMap` (`--emit-configmap`) from a single YAML config without requiring Helm.

## Pod & Network Security Controls

### Pod & Container Hardening (`k8s/deployment-portal.yaml`)
- `automountServiceAccountToken: false`
- `seccompProfile.type: RuntimeDefault` (pod and container level)
- `runAsNonRoot: true`, `runAsUser: 10001`, `runAsGroup: 10001`, `fsGroup: 10001`
- `readOnlyRootFilesystem: true` (writable state isolated to `/data` PVC and `/tmp` `emptyDir`)
- `allowPrivilegeEscalation: false`
- `capabilities.drop: ["ALL"]`
- Resource requests (`200m` CPU, `256Mi` memory, `128Mi` ephemeral-storage) and limits (`1000m` CPU, `768Mi` memory, `512Mi` ephemeral-storage).
- Startup (`/health/ready`), liveness (`/health/live`), and readiness (`/health/ready`) probes.
- Environment: Injects `ENVIRONMENT=production`, `ENABLE_MOCK_AUTH=false`, `DEMO_DATA=false`, `DUCKDB_CATALOG_PATH=/data/dict.duckdb`, `USER_DATA_PATH=/data/portal_user_data.duckdb`, `DD_APP_URL=/dictionary`, `DD_API_URL=http://dd-api-service:8080`, `ALLOWED_ORIGINS=https://datadictionary.internal`, explicit `configMapKeyRef` keys from `dd-config`, and explicit `secretKeyRef` keys (`CLIENT_SECRET`, `PBI_CLIENT_SECRET`, `ASSISTANT_LLM_API_KEY`) from `dd-secrets` (no blanket `envFrom`).

### Single-Writer DuckDB Scaling Constraint
- Because `src/main.py` `lifespan` opens `USER_DATA_PATH` (`/data/portal_user_data.duckdb`) in read-write mode and DuckDB acquires an exclusive OS file lock per process, the container image runs `uvicorn --workers 1` and Kubernetes enforces `replicas: 1`, `strategy.type: Recreate`, `hpa` `minReplicas: 1`/`maxReplicas: 1`, and `pdb` `maxUnavailable: 1`. Migrating operational portal tables to a multi-writer database (e.g., PostgreSQL) is required before enabling multi-replica horizontal scaling.

### NetworkPolicy (`k8s/networkpolicy-portal.yaml`)
- **Ingress**: Only pods from namespace `ingress-nginx` on `TCP/8000`.
- **Egress**:
  - `TCP/443` (`ipBlock: 0.0.0.0/0` excluding `169.254.169.254/32` IMDS and RFC1918 private ranges `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16` to prevent SSRF against cloud metadata or internal cluster services).
  - `TCP/8080` to pods matching `app: dd-api`.
  - `UDP/53` and `TCP/53` restricted to CoreDNS pods (`namespaceSelector` `kube-system`, `podSelector` `k8s-app: kube-dns`).

### HTTP Response Headers (`src/main.py`)
`SecurityHeadersMiddleware` sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `X-XSS-Protection: 0`, `Content-Security-Policy` (`default-src 'self'`, `script-src 'self'`, `object-src 'none'`, `base-uri 'self'`, `frame-ancestors 'none'`, Google Fonts `style-src`/`font-src`), `Permissions-Policy: geolocation=(), microphone=(), camera=()`, and (dynamically in production) `Strict-Transport-Security: max-age=31536000; includeSubDomains`.

## CI/CD & Supply-Chain Pipelines (`.github/workflows/`)
- **CI (`.github/workflows/ci.yml`)**: Runs `compileall` + backend/security/config tests, frontend bundle + Playwright `axe-core` WCAG/UI E2E tests, `@pytest.mark.performance` regressions, locale parity & docs link checks, `pip-audit -r requirements.txt`, `bandit -r src -ll -q`, Kubernetes YAML + `kubeconform -strict` validation, and clean runtime container verification.
- **CD (`.github/workflows/cd.yml`)**: Normalizes `github.repository` to lowercase for GHCR image references, builds/pushes images, runs Trivy digest scanning (`CRITICAL`/`HIGH` fail + non-blocking SARIF upload for repos without GHAS), renders/validates Kubernetes manifests with `kubeconform`, and gates production deployment behind the `production` environment (`KUBE_ENABLED` + `KUBE_CONFIG_DATA`).
