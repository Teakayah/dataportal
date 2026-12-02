"""Deployment manifests, Helm schema, CI/CD workflows, and environment config tests."""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import jsonschema
import yaml

from scripts import configure_env
from src import config

ROOT = Path(__file__).resolve().parent.parent

# Env vars read directly inside platform_core.config helpers used by src/config.py
PLATFORM_CORE_ENV_VARS = {
    "ENVIRONMENT",
    "ENABLE_MOCK_AUTH",
    "TENANT_ID",
    "CLIENT_ID",
    "API_AUDIENCE",
    "REDIS_URL",
    "AIRGAPPED_MODE",
    "CORS_ORIGINS",
}


def _parse_env_example(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE entries from ``.env.example``, ignoring comments and blanks."""
    entries: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, val = stripped.split("=", 1)
        entries[key.strip()] = val.strip()
    return entries


def _extract_config_env_vars(path: Path) -> set[str]:
    """Extract all environment variable names read via ``os.getenv(...)`` in ``src/config.py``."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    env_vars: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "getenv"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "os"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            env_vars.add(node.args[0].value)
    return env_vars


def test_legacy_frontend_and_k8s_directories_deleted():
    """Phase 4 must have zero Node/React/TS/Vite frontend or duplicate k8s manifests."""
    assert not (ROOT / "frontend").exists(), "frontend/ directory must be deleted"
    assert not (ROOT / "k8s").exists(), "duplicate k8s/ directory must be deleted"
    assert not (ROOT / "scripts" / "build_frontend.mjs").exists(), "build_frontend.mjs must be deleted"
    assert (ROOT / "app.py").is_file(), "Streamlit entrypoint app.py must exist"


def test_env_example_aligns_with_config_py():
    """Every env var read in ``src/config.py`` and platform_core must appear in ``.env.example``."""
    env_example = _parse_env_example(ROOT / ".env.example")
    config_vars = _extract_config_env_vars(ROOT / "src" / "config.py") | PLATFORM_CORE_ENV_VARS

    missing_in_example = config_vars - set(env_example)
    assert not missing_in_example, f"Undocumented env vars in .env.example: {missing_in_example}"

    assert env_example["ENVIRONMENT"] == "development"
    assert env_example["ENABLE_MOCK_AUTH"] == "true"
    assert env_example["DEMO_DATA"] == "true"
    assert env_example["ADMIN_GROUPS"] == "admin_group,mock_admin_group"
    assert env_example["EDITOR_GROUPS"] == (
        "editor_group,finance_group,research_group,hr_group,it_group,admin_group,mock_admin_group"
    )
    assert env_example["ALLOWED_ORIGINS"] != "*"
    assert "http://localhost:8000" in env_example["ALLOWED_ORIGINS"]
    assert "http://localhost:8501" in env_example["ALLOWED_ORIGINS"]
    assert "REDIS_URL" in env_example
    assert "PORTAL_SNAPSHOT_PATH" in env_example


def test_config_parsers_and_fallbacks(monkeypatch):
    """Verify group parsing, API audience fallback, allowed origins, and trailing slash stripping."""
    assert config.parse_group_set(" a , , b ,c ") == frozenset({"a", "b", "c"})

    monkeypatch.delenv("ADMIN_GROUPS", raising=False)
    assert config.get_admin_groups() == frozenset({"admin_group", "mock_admin_group"})
    assert "it_group" not in config.get_admin_groups()
    monkeypatch.delenv("EDITOR_GROUPS", raising=False)
    assert config.get_editor_groups() == frozenset(
        {"editor_group", "finance_group", "research_group", "hr_group", "it_group", "admin_group", "mock_admin_group"}
    )

    monkeypatch.setenv("CLIENT_ID", "client-123")
    monkeypatch.setenv("API_AUDIENCE", "")
    assert config.get_api_audience() == "client-123"
    monkeypatch.setenv("API_AUDIENCE", "api://custom-aud")
    assert config.get_api_audience() == "api://custom-aud"

    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("ALLOWED_ORIGINS", "")
    monkeypatch.setenv("CORS_ORIGINS", "")
    assert config.get_allowed_origins() == [
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "http://localhost:8501",
        "http://127.0.0.1:8501",
    ]
    monkeypatch.setenv("ALLOWED_ORIGINS", "*")
    assert config.get_allowed_origins() == []
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ALLOWED_ORIGINS", "")
    assert config.get_allowed_origins() == []
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://a.internal, *, https://b.internal ")
    assert config.get_allowed_origins() == []
    monkeypatch.setenv("ENVIRONMENT", "development")
    assert config.get_allowed_origins() == ["https://a.internal", "https://b.internal"]

    monkeypatch.setenv("DD_APP_URL", "http://localhost:8501/")
    monkeypatch.setenv("DD_API_URL", "http://localhost:8080/")
    assert config.get_dd_app_url() == "http://localhost:8501"
    assert config.get_dd_api_url() == "http://localhost:8080"


def test_requirements_and_dockerfile_standardized():
    """Verify Python 3.11-only Dockerfile and dependency lists aligned with common platform."""
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "python:3.11-slim" in dockerfile
    assert "node" not in dockerfile.lower()
    assert "npm" not in dockerfile.lower()
    assert "USER 10001:10001" in dockerfile
    assert "STREAMLIT_SERVER_HEADLESS=true" in dockerfile
    assert "EXPOSE 8000 8501" in dockerfile
    assert "requirements.txt" in dockerfile
    assert "requirements-dev.txt" not in dockerfile

    runtime_reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    runtime_lower = runtime_reqs.lower()
    assert "python-jose" not in runtime_lower
    for dev_pkg in ("pytest", "playwright", "axe-playwright-python"):
        assert dev_pkg not in runtime_lower
    for required_pkg in (
        "platform-core",
        "platform-ui",
        "streamlit",
        "redis",
        "msal",
        "PyJWT[crypto]",
        "httpx",
        "duckdb",
        "fastapi",
        "uvicorn",
        "pydantic",
        "python-multipart",
        "PyYAML",
    ):
        assert required_pkg.lower() in runtime_lower, f"Missing {required_pkg} in requirements.txt"

    dev_reqs = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8").lower()
    assert "-r requirements.txt" in dev_reqs
    assert "pytest" in dev_reqs


def test_ci_cd_workflows_call_common_reusable_workflows():
    """Verify CI and CD GitHub workflows delegate to data-platform-common reusable workflows."""
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    ci_job = ci["jobs"]["python-ci"]
    assert "data-platform-common/.github/workflows/reusable-python-ci.yml" in ci_job["uses"]
    assert ci_job["with"]["python-version"] == "3.11"
    assert ci_job["with"]["requirements-file"] == "requirements.txt"
    assert ci_job["with"]["locale-dir"] == "locale"

    cd = yaml.safe_load((ROOT / ".github" / "workflows" / "cd.yml").read_text(encoding="utf-8"))
    cd_job = cd["jobs"]["helm-and-container-cd"]
    assert "data-platform-common/.github/workflows/reusable-helm-cd.yml" in cd_job["uses"]
    assert cd_job["with"]["chart-path"] == "charts/data-portal"
    assert cd_job["with"]["values-file"] == "values.yaml"
    assert cd_job["with"]["values-prefix"] == "platform-app."


def test_configure_env_renders_env_and_helm_values(tmp_path: Path):
    """Verify ``configure_env.py`` renders valid `.env` and `platform-app` Helm values without ``k8s/``."""
    example_cfg = configure_env.load_config(ROOT / "portal.config.example.yaml")
    env_map = configure_env.build_env_map(example_cfg)
    assert "REDIS_URL" in env_map
    assert "PORTAL_SNAPSHOT_PATH" in env_map
    assert "ENABLE_MOCK_AUTH" in env_map

    env_text = configure_env.render_env_file(example_cfg)
    assert "http://localhost:8501" in env_text
    assert "ENABLE_MOCK_AUTH=true" in env_text

    custom_cfg = {
        "app": {
            "environment": "production",
            "port": 8000,
            "enable_mock_auth": False,
            "demo_data": False,
            "airgapped_mode": True,
            "allowed_origins": ["https://portal.example.org"],
        },
        "auth": {
            "tenant_id": "tenant-abc",
            "client_id": "client-xyz",
            "api_audience": "api://portal-prod",
            "redirect_uri": "https://portal.example.org/api/v1/auth/callback",
            "admin_groups": ["00000000-0000-0000-0000-000000000001"],
            "editor_groups": ["00000000-0000-0000-0000-000000000002"],
        },
        "redis": {
            "url_secret": "portal-redis-secret",
            "password_secret": "portal-redis-secret",
            "tls_enabled": True,
        },
        "storage": {
            "duckdb_catalog_path": "/var/data/snapshots/dict.duckdb",
            "portal_snapshot_path": "/var/data/snapshots/portal_snapshot.duckdb",
        },
        "datadictionary": {"app_url": "/dictionary", "api_url": "http://dd-api:8080"},
        "helm": {
            "image_repository": "ghcr.io/org/data-portal",
            "image_tag": "2.1.0",
            "replicas": 2,
            "ingress_host": "portal.example.org",
            "tls_secret_name": "portal-tls",
            "pvc_size": "10Gi",
        },
    }

    out_env = tmp_path / "rendered.env"
    out_values = tmp_path / "rendered-values.yaml"
    exit_code = configure_env.main(
        [
            str(ROOT / "portal.config.example.yaml"),
            "--out-env",
            str(out_env),
            "--out-helm-values",
            str(out_values),
        ]
    )
    assert exit_code == 0
    assert out_env.is_file()
    assert out_values.is_file()

    helm_vals = configure_env.build_helm_values(custom_cfg)
    pa = helm_vals["platform-app"]
    assert pa["environment"] == "production"
    assert pa["auth"]["enableMockAuth"] is False
    assert pa["ingress"]["stickySession"]["enabled"] is True
    assert pa["redis"]["tls"]["enabled"] is True
    assert pa["redis"]["persistence"]["appendonly"] is True
    assert pa["syncWorker"]["replicas"] == 1

    warnings = configure_env.validate_config(
        {
            "app": {"environment": "production", "enable_mock_auth": True, "allowed_origins": ["*"]},
            "auth": {"tenant_id": "", "client_id": ""},
            "redis": {"tls_enabled": False},
            "helm": {"ingress_host": "portal.internal", "cert_manager_cluster_issuer": "letsencrypt-prod"},
        }
    )
    assert any("enable_mock_auth" in w for w in warnings)
    assert any("tenant_id" in w for w in warnings)
    assert any("tls_enabled" in w for w in warnings)
    assert any("'*'" in w for w in warnings)
    assert any(".internal" in w for w in warnings)


def test_helm_chart_platform_app_wrapper_and_schema_validation():
    """Verify ``charts/data-portal`` wraps ``platform-app`` and enforces strict security schema rules."""
    chart_dir = ROOT / "charts" / "data-portal"
    root_values_raw = (ROOT / "values.yaml").read_text(encoding="utf-8")
    chart_values_raw = (chart_dir / "values.yaml").read_text(encoding="utf-8")
    assert root_values_raw == chart_values_raw

    chart_meta = yaml.safe_load((chart_dir / "Chart.yaml").read_text(encoding="utf-8"))
    assert chart_meta["apiVersion"] == "v2"
    assert chart_meta["name"] == "data-portal"
    assert chart_meta["type"] == "application"
    deps = {d["name"]: d for d in chart_meta["dependencies"]}
    assert "platform-app" in deps

    templates_dir = chart_dir / "templates"
    actual_templates = {p.name for p in templates_dir.iterdir() if p.is_file()}
    assert actual_templates == {"platform.yaml"}

    platform_tpl = (templates_dir / "platform.yaml").read_text(encoding="utf-8")
    assert "envFrom" not in platform_tpl
    assert platform_tpl.count("{{") == platform_tpl.count("}}")
    for helper in (
        "platform-app.deployment",
        "platform-app.service",
        "platform-app.ingress",
        "platform-app.networkpolicy",
        "platform-app.pdb",
        "platform-app.pvc",
        "platform-app.configmap",
        "platform-app.serviceaccount",
        "platform-app.hpa",
    ):
        assert helper in platform_tpl, f"Missing {helper} include in platform.yaml"
    assert "allowedIngressComponents" in platform_tpl
    assert '"denyIngress" true' in platform_tpl
    assert "extraIngressPaths" in platform_tpl
    assert '"/api"' in platform_tpl
    assert '"targetPort" .Values.api.port' in platform_tpl

    schema = json.loads((chart_dir / "values.schema.json").read_text(encoding="utf-8"))
    base_values = yaml.safe_load(chart_values_raw)
    jsonschema.validate(instance=base_values, schema=schema)

    def _mutate(fn):
        import copy

        clone = copy.deepcopy(base_values)
        fn(clone)
        return clone

    # Invalid security / topology overrides must fail schema validation
    invalid_cases = [
        _mutate(lambda v: v["platform-app"]["auth"].__setitem__("enableMockAuth", True)),
        _mutate(lambda v: v["platform-app"].__setitem__("environment", "staging") or v["platform-app"]["auth"].__setitem__("enableMockAuth", True)),
        _mutate(lambda v: v.__setitem__("envFrom", [])),
        _mutate(lambda v: v["platform-app"].__setitem__("envFrom", [])),
        _mutate(lambda v: v["platform-app"]["securityContext"].__setitem__("runAsNonRoot", False)),
        _mutate(lambda v: v["platform-app"]["securityContext"].__setitem__("readOnlyRootFilesystem", False)),
        _mutate(lambda v: v["platform-app"]["syncWorker"].__setitem__("replicas", 2)),
        _mutate(lambda v: v["platform-app"]["redis"]["tls"].__setitem__("enabled", False)),
        _mutate(lambda v: v["platform-app"]["redis"]["persistence"].__setitem__("appendonly", False)),
        _mutate(lambda v: v["platform-app"]["ingress"]["stickySession"].__setitem__("enabled", False)),
    ]
    for idx, bad_values in enumerate(invalid_cases):
        try:
            jsonschema.validate(instance=bad_values, schema=schema)
        except jsonschema.ValidationError:
            continue
        raise AssertionError(f"Expected schema validation failure for case #{idx}")
