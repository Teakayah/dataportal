"""Deployment manifest, environment configuration, and Kubernetes invariant tests."""
from __future__ import annotations

import ast
import re
from pathlib import Path

import yaml

from src import config
from scripts import configure_env

ROOT = Path(__file__).resolve().parent.parent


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


def test_env_example_aligns_with_config_py():
    """Every env var read in ``src/config.py`` must be documented in ``.env.example`` and vice versa."""
    env_example = _parse_env_example(ROOT / ".env.example")
    config_vars = _extract_config_env_vars(ROOT / "src" / "config.py")

    missing_in_example = config_vars - set(env_example)
    extra_in_example = set(env_example) - config_vars
    assert not missing_in_example, f"Undocumented env vars in .env.example: {missing_in_example}"
    assert not extra_in_example, f"Unused env vars in .env.example: {extra_in_example}"

    assert env_example["ENVIRONMENT"] == "development"
    assert env_example["ENABLE_MOCK_AUTH"] == "true"
    assert env_example["DEMO_DATA"] == "true"
    assert env_example["ADMIN_GROUPS"] == "admin_group,mock_admin_group"
    assert env_example["EDITOR_GROUPS"] == "editor_group,finance_group,research_group,hr_group,it_group,admin_group,mock_admin_group"
    assert env_example["ALLOWED_ORIGINS"] != "*"
    assert "http://localhost:8000" in env_example["ALLOWED_ORIGINS"]


def test_config_parsers_and_fallbacks(monkeypatch):
    """Verify group parsing, admin defaults, API audience fallback, allowed origins, and trailing slash stripping."""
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
    assert config.get_allowed_origins() == [
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
    monkeypatch.setenv("ALLOWED_ORIGINS", "*")
    assert config.get_allowed_origins() == []
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ALLOWED_ORIGINS", "")
    assert config.get_allowed_origins() == []
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://a.internal, *, https://b.internal ")
    assert config.get_allowed_origins() == ["https://a.internal", "https://b.internal"]

    monkeypatch.setenv("DD_APP_URL", "http://localhost:8501/")
    monkeypatch.setenv("DD_API_URL", "http://localhost:8080/")
    assert config.get_dd_app_url() == "http://localhost:8501"
    assert config.get_dd_api_url() == "http://localhost:8080"


def test_k8s_deployment_security_probes_and_ports():
    """Verify Kubernetes Deployment enforces single-writer DuckDB replica, non-root UID 10001, read-only rootfs, explicit secretKeyRef, and probes."""
    dep = yaml.safe_load((ROOT / "k8s" / "deployment-portal.yaml").read_text(encoding="utf-8"))
    assert dep["kind"] == "Deployment"
    assert dep["metadata"]["name"] == "dd-portal"
    assert dep["metadata"]["namespace"] == "data-dictionary"
    assert dep["spec"]["replicas"] == 1
    assert dep["spec"]["strategy"]["type"] == "Recreate"

    pod_spec = dep["spec"]["template"]["spec"]
    assert pod_spec["automountServiceAccountToken"] is False

    pod_sc = pod_spec["securityContext"]
    assert pod_sc["runAsNonRoot"] is True
    assert pod_sc["runAsUser"] == 10001
    assert pod_sc["runAsGroup"] == 10001
    assert pod_sc["fsGroup"] == 10001
    assert pod_sc["seccompProfile"]["type"] == "RuntimeDefault"

    container = pod_spec["containers"][0]
    assert container["imagePullPolicy"] == "Always"
    assert container["ports"][0]["containerPort"] == 8000
    assert "envFrom" not in container

    c_sc = container["securityContext"]
    assert c_sc["runAsNonRoot"] is True
    assert c_sc["runAsUser"] == 10001
    assert c_sc["runAsGroup"] == 10001
    assert c_sc["readOnlyRootFilesystem"] is True
    assert c_sc["allowPrivilegeEscalation"] is False
    assert c_sc["capabilities"]["drop"] == ["ALL"]
    assert c_sc["seccompProfile"]["type"] == "RuntimeDefault"

    env_map = {item["name"]: item["value"] for item in container["env"] if "value" in item}
    assert env_map["ENVIRONMENT"] == "production"
    assert env_map["ENABLE_MOCK_AUTH"] == "false"
    assert env_map["DEMO_DATA"] == "false"
    assert env_map["DUCKDB_CATALOG_PATH"] == "/data/dict.duckdb"
    assert env_map["USER_DATA_PATH"] == "/data/portal_user_data.duckdb"
    assert env_map["ALLOWED_ORIGINS"] == "https://datadictionary.internal"

    secret_refs = {
        item["name"]: item["valueFrom"]["secretKeyRef"]["key"]
        for item in container["env"]
        if "valueFrom" in item and "secretKeyRef" in item["valueFrom"]
    }
    assert set(secret_refs) == {"CLIENT_SECRET", "PBI_CLIENT_SECRET", "ASSISTANT_LLM_API_KEY"}

    mounts = {m["mountPath"]: m["name"] for m in container["volumeMounts"]}
    assert mounts["/data"] == "data"
    assert mounts["/tmp"] == "tmp"

    assert container["livenessProbe"]["httpGet"]["path"] == "/health/live"
    assert container["livenessProbe"]["httpGet"]["port"] == 8000
    assert container["readinessProbe"]["httpGet"]["path"] == "/health/ready"
    assert container["readinessProbe"]["httpGet"]["port"] == 8000
    assert container["startupProbe"]["httpGet"]["path"] == "/health/ready"
    assert container["startupProbe"]["httpGet"]["port"] == 8000


def test_k8s_service_ingress_hpa_pdb_networkpolicy_consistency():
    """Verify Service, split Ingresses, HPA, PDB, NetworkPolicy, Dockerfile, and runtime requirements consistency."""
    ns = "data-dictionary"
    svc = yaml.safe_load((ROOT / "k8s" / "service-portal.yaml").read_text(encoding="utf-8"))
    assert svc["metadata"]["namespace"] == ns
    assert svc["spec"]["selector"] == {"app": "dd-portal"}
    assert svc["spec"]["ports"][0]["port"] == 8000
    assert svc["spec"]["ports"][0]["targetPort"] == 8000

    ing_docs = list(yaml.safe_load_all((ROOT / "k8s" / "ingress-portal.yaml").read_text(encoding="utf-8")))
    assert len(ing_docs) == 2
    ing_by_name = {doc["metadata"]["name"]: doc for doc in ing_docs}
    portal_ing = ing_by_name["dd-portal-ingress"]
    dict_ing = ing_by_name["dd-dictionary-ingress"]
    assert portal_ing["metadata"]["namespace"] == ns
    assert dict_ing["metadata"]["namespace"] == ns
    assert portal_ing["spec"]["ingressClassName"] == "nginx"
    assert dict_ing["spec"]["ingressClassName"] == "nginx"

    assert portal_ing["metadata"]["annotations"]["nginx.ingress.kubernetes.io/force-ssl-redirect"] == "true"
    assert portal_ing["metadata"]["annotations"]["nginx.ingress.kubernetes.io/proxy-read-timeout"] == "60"
    assert "nginx.ingress.kubernetes.io/limit-rps" in portal_ing["metadata"]["annotations"]
    assert dict_ing["metadata"]["annotations"]["nginx.ingress.kubernetes.io/force-ssl-redirect"] == "true"
    assert dict_ing["metadata"]["annotations"]["nginx.ingress.kubernetes.io/proxy-read-timeout"] == "3600"

    portal_paths = {
        p["path"]: (p["backend"]["service"]["name"], p["backend"]["service"]["port"]["number"])
        for p in portal_ing["spec"]["rules"][0]["http"]["paths"]
    }
    dict_paths = {
        p["path"]: (p["backend"]["service"]["name"], p["backend"]["service"]["port"]["number"])
        for p in dict_ing["spec"]["rules"][0]["http"]["paths"]
    }
    assert portal_paths["/"] == ("dd-portal-service", 8000)
    assert portal_paths["/mcp"] == ("dd-api-service", 8080)
    assert dict_paths["/dictionary"] == ("dd-service", 8501)

    hpa = yaml.safe_load((ROOT / "k8s" / "hpa-portal.yaml").read_text(encoding="utf-8"))
    assert hpa["metadata"]["namespace"] == ns
    assert hpa["spec"]["scaleTargetRef"]["name"] == "dd-portal"
    assert hpa["spec"]["minReplicas"] == 1
    assert hpa["spec"]["maxReplicas"] == 1

    pdb = yaml.safe_load((ROOT / "k8s" / "pdb-portal.yaml").read_text(encoding="utf-8"))
    assert pdb["metadata"]["namespace"] == ns
    assert pdb["spec"]["maxUnavailable"] == 1
    assert "minAvailable" not in pdb["spec"]
    assert pdb["spec"]["selector"]["matchLabels"] == {"app": "dd-portal"}

    netpol = yaml.safe_load((ROOT / "k8s" / "networkpolicy-portal.yaml").read_text(encoding="utf-8"))
    assert netpol["metadata"]["namespace"] == ns
    assert netpol["spec"]["podSelector"]["matchLabels"] == {"app": "dd-portal"}
    assert netpol["spec"]["ingress"][0]["ports"][0]["port"] == 8000
    egress_rules = netpol["spec"]["egress"]
    egress_ports = {
        (p["protocol"], p["port"])
        for rule in egress_rules
        for p in rule["ports"]
    }
    assert {("TCP", 443), ("TCP", 8080), ("UDP", 53), ("TCP", 53)} <= egress_ports

    https_rule = next(r for r in egress_rules if any(p["port"] == 443 for p in r["ports"]))
    ip_except = https_rule["to"][0]["ipBlock"]["except"]
    assert {"169.254.169.254/32", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"} <= set(ip_except)

    dns_rule = next(r for r in egress_rules if any(p["port"] == 53 for p in r["ports"]))
    assert dns_rule["to"][0]["namespaceSelector"]["matchLabels"]["kubernetes.io/metadata.name"] == "kube-system"
    assert dns_rule["to"][0]["podSelector"]["matchLabels"]["k8s-app"] == "kube-dns"

    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "--workers 1" in dockerfile and "PORT" in dockerfile
    assert "USER 10001:10001" in dockerfile
    assert "requirements.txt" in dockerfile
    assert "requirements-dev.txt" not in dockerfile

    runtime_reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    for dev_pkg in ("pytest", "playwright", "axe-playwright-python"):
        assert dev_pkg not in runtime_reqs
    dev_reqs = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8").lower()
    assert "-r requirements.txt" in dev_reqs
    assert "pytest" in dev_reqs


def test_portal_config_yaml_and_configure_env_renderer(tmp_path: Path):
    """Verify ``portal.config.example.yaml`` and ``scripts/configure_env.py`` cover all config & K8s fields."""
    example_cfg = configure_env.load_config(ROOT / "portal.config.example.yaml")
    env_map = configure_env.build_env_map(example_cfg)
    config_vars = _extract_config_env_vars(ROOT / "src" / "config.py")
    assert set(env_map) - {"PORT"} == config_vars

    env_text = configure_env.render_env_file(example_cfg)
    assert "ALLOWED_ORIGINS=http://localhost:8000,http://127.0.0.1:8000,http://localhost:5173,http://127.0.0.1:5173" in env_text
    assert "ENABLE_MOCK_AUTH=true" in env_text

    custom_cfg = {
        "app": {
            "environment": "production",
            "port": 9000,
            "enable_mock_auth": False,
            "demo_data": False,
            "allowed_origins": ["https://portal.example.org"],
        },
        "auth": {
            "tenant_id": "tenant-abc",
            "client_id": "client-xyz",
            "client_secret": "super-secret-value",
            "api_audience": "api://portal-prod",
            "redirect_uri": "https://portal.example.org/api/v1/auth/callback",
            "admin_groups": ["00000000-0000-0000-0000-000000000001"],
            "editor_groups": ["00000000-0000-0000-0000-000000000002"],
        },
        "storage": {
            "duckdb_catalog_path": "/mnt/data/dict.duckdb",
            "user_data_path": "/mnt/data/portal.duckdb",
        },
        "datadictionary": {
            "app_url": "/dictionary",
            "api_url": "http://custom-dd-api:8088",
        },
        "powerbi": {"tenant_id": "", "client_id": "", "client_secret": "pbi-secret"},
        "assistant_llm": {"endpoint": "", "api_key": "llm-secret"},
        "kubernetes": {
            "namespace": "analytics-prod",
            "image_repository": "ghcr.io/myorg/dataportal",
            "image_tag": "v1.2.3",
            "image_pull_secret": "ghcr-pull-secret",
            "ingress_class_name": "internal-nginx",
            "ingress_host": "portal.example.org",
            "tls_secret_name": "portal-tls",
            "cert_manager_cluster_issuer": "corp-ca-issuer",
            "ingress_controller_namespace": "corp-ingress",
            "dd_service_name": "custom-dd-ui",
            "dd_service_port": 8502,
            "dd_api_service_name": "custom-dd-api",
            "dd_api_service_port": 8088,
            "dd_api_app_label": "custom-dd-api-lbl",
            "pvc_name": "analytics-pvc",
            "configmap_name": "analytics-config",
            "secret_name": "analytics-secrets",
        },
    }

    out_dir = tmp_path / "rendered"
    written = configure_env.render_k8s_manifests(
        custom_cfg,
        ROOT / "k8s",
        out_dir,
        emit_configmap=True,
    )
    assert len(written) == 7

    dep = yaml.safe_load((out_dir / "deployment-portal.yaml").read_text(encoding="utf-8"))
    assert dep["metadata"]["namespace"] == "analytics-prod"
    pod_spec = dep["spec"]["template"]["spec"]
    assert pod_spec["imagePullSecrets"] == [{"name": "ghcr-pull-secret"}]
    container = pod_spec["containers"][0]
    assert container["image"] == "ghcr.io/myorg/dataportal:v1.2.3"
    assert container["ports"][0]["containerPort"] == 9000
    assert container["livenessProbe"]["httpGet"]["port"] == 9000
    assert container["readinessProbe"]["httpGet"]["port"] == 9000
    assert container["startupProbe"]["httpGet"]["port"] == 9000
    dep_env = {item["name"]: item for item in container["env"]}
    assert dep_env["PORT"]["value"] == "9000"
    assert dep_env["ALLOWED_ORIGINS"]["value"] == "https://portal.example.org"
    assert dep_env["TENANT_ID"]["valueFrom"]["configMapKeyRef"]["name"] == "analytics-config"
    assert dep_env["CLIENT_SECRET"]["valueFrom"]["secretKeyRef"]["name"] == "analytics-secrets"
    assert pod_spec["volumes"][0]["persistentVolumeClaim"]["claimName"] == "analytics-pvc"

    svc = yaml.safe_load((out_dir / "service-portal.yaml").read_text(encoding="utf-8"))
    assert svc["metadata"]["namespace"] == "analytics-prod"
    assert svc["spec"]["ports"][0]["targetPort"] == 9000

    ings = list(yaml.safe_load_all((out_dir / "ingress-portal.yaml").read_text(encoding="utf-8")))
    for ing in ings:
        assert ing["metadata"]["namespace"] == "analytics-prod"
        assert ing["metadata"]["annotations"]["cert-manager.io/cluster-issuer"] == "corp-ca-issuer"
        assert ing["spec"]["ingressClassName"] == "internal-nginx"
        assert ing["spec"]["tls"][0]["hosts"] == ["portal.example.org"]
        assert ing["spec"]["tls"][0]["secretName"] == "portal-tls"
        assert ing["spec"]["rules"][0]["host"] == "portal.example.org"
    ing_by_name = {d["metadata"]["name"]: d for d in ings}
    mcp_backend = ing_by_name["dd-portal-ingress"]["spec"]["rules"][0]["http"]["paths"][0]["backend"]["service"]
    assert (mcp_backend["name"], mcp_backend["port"]["number"]) == ("custom-dd-api", 8088)
    dd_backend = ing_by_name["dd-dictionary-ingress"]["spec"]["rules"][0]["http"]["paths"][0]["backend"]["service"]
    assert (dd_backend["name"], dd_backend["port"]["number"]) == ("custom-dd-ui", 8502)

    netpol = yaml.safe_load((out_dir / "networkpolicy-portal.yaml").read_text(encoding="utf-8"))
    assert netpol["metadata"]["namespace"] == "analytics-prod"
    assert netpol["spec"]["ingress"][0]["from"][0]["namespaceSelector"]["matchLabels"]["kubernetes.io/metadata.name"] == "corp-ingress"
    assert netpol["spec"]["ingress"][0]["ports"][0]["port"] == 9000
    assert netpol["spec"]["egress"][1]["to"][0]["podSelector"]["matchLabels"]["app"] == "custom-dd-api-lbl"
    assert netpol["spec"]["egress"][1]["ports"][0]["port"] == 8088

    cm = yaml.safe_load((out_dir / "configmap-portal.yaml").read_text(encoding="utf-8"))
    assert cm["metadata"]["name"] == "analytics-config"
    assert cm["metadata"]["namespace"] == "analytics-prod"
    assert cm["data"]["TENANT_ID"] == "tenant-abc"
    assert cm["data"]["ADMIN_GROUPS"] == "00000000-0000-0000-0000-000000000001"
    assert "PBI_TENANT_ID" not in cm["data"]
    assert "ASSISTANT_LLM_ENDPOINT" not in cm["data"]
    for secret_key in ("CLIENT_SECRET", "PBI_CLIENT_SECRET", "ASSISTANT_LLM_API_KEY"):
        assert secret_key not in cm["data"]
    cm_raw = (out_dir / "configmap-portal.yaml").read_text(encoding="utf-8")
    assert "super-secret-value" not in cm_raw
    assert "pbi-secret" not in cm_raw
    assert "llm-secret" not in cm_raw

    warnings = configure_env.validate_config(
        {
            "app": {"environment": "production", "enable_mock_auth": True, "allowed_origins": ["*"]},
            "auth": {"tenant_id": "", "client_id": ""},
            "kubernetes": {"ingress_host": "portal.internal", "cert_manager_cluster_issuer": "letsencrypt-prod"},
        }
    )
    assert len(warnings) == 4
    assert any("enable_mock_auth" in w for w in warnings)
    assert any("tenant_id" in w for w in warnings)
    assert any("'*'" in w for w in warnings)
    assert any(".internal" in w for w in warnings)


def test_helm_chart_and_top_level_values_consistency():
    """Verify top-level ``values.yaml`` matches ``charts/data-portal/values.yaml`` and Helm templates."""
    root_values_raw = (ROOT / "values.yaml").read_text(encoding="utf-8")
    chart_dir = ROOT / "charts" / "data-portal"
    chart_values_raw = (chart_dir / "values.yaml").read_text(encoding="utf-8")
    assert root_values_raw == chart_values_raw

    chart_meta = yaml.safe_load((chart_dir / "Chart.yaml").read_text(encoding="utf-8"))
    assert chart_meta["apiVersion"] == "v2"
    assert chart_meta["name"] == "data-portal"
    assert chart_meta["type"] == "application"

    values = yaml.safe_load(root_values_raw)
    required_sections = {
        "image",
        "app",
        "configMap",
        "secrets",
        "persistence",
        "companion",
        "ingress",
        "networkPolicy",
        "autoscaling",
        "podDisruptionBudget",
        "resources",
        "securityContext",
        "podSecurityContext",
    }
    assert required_sections <= set(values)

    # Single-writer DuckDB & non-root hardening defaults
    assert values["replicaCount"] == 1
    assert values["strategy"]["type"] == "Recreate"
    assert values["autoscaling"]["maxReplicas"] == 1
    assert values["securityContext"]["readOnlyRootFilesystem"] is True
    assert values["securityContext"]["runAsUser"] == 10001
    assert values["app"]["environment"] == "production"
    assert values["app"]["enableMockAuth"] is False

    # Secrets must default to empty in version-controlled values.yaml
    assert values["secrets"]["create"] is False
    assert values["secrets"]["clientSecret"] == ""
    assert values["secrets"]["pbiClientSecret"] == ""
    assert values["secrets"]["assistantLlmApiKey"] == ""

    expected_templates = {
        "_helpers.tpl",
        "deployment.yaml",
        "service.yaml",
        "ingress.yaml",
        "networkpolicy.yaml",
        "hpa.yaml",
        "pdb.yaml",
        "configmap.yaml",
        "secret.yaml",
        "pvc.yaml",
    }
    templates_dir = chart_dir / "templates"
    actual_templates = {p.name for p in templates_dir.iterdir() if p.is_file()}
    assert expected_templates == actual_templates

    opener_re = re.compile(r"\{\{-?\s*(?:if|with|range|define)\b")
    closer_re = re.compile(r"\{\{-?\s*end\b")
    for tpl_path in sorted(templates_dir.iterdir()):
        text = tpl_path.read_text(encoding="utf-8")
        assert text.count("{{") == text.count("}}"), f"Unbalanced braces in {tpl_path.name}"
        assert len(opener_re.findall(text)) == len(closer_re.findall(text)), (
            f"Unbalanced Helm block statements in {tpl_path.name}"
        )
        assert "envFrom" not in text, f"envFrom must not be used in {tpl_path.name}"
