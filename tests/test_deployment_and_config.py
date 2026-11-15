"""Deployment manifest, environment configuration, and Kubernetes invariant tests."""
from __future__ import annotations

import ast
from pathlib import Path

import yaml

from src import config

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
    assert env_example["ADMIN_GROUPS"] == "admin_group"
    assert env_example["ALLOWED_ORIGINS"] != "*"
    assert "http://localhost:8000" in env_example["ALLOWED_ORIGINS"]


def test_config_parsers_and_fallbacks(monkeypatch):
    """Verify group parsing, admin defaults, API audience fallback, allowed origins, and trailing slash stripping."""
    assert config.parse_group_set(" a , , b ,c ") == frozenset({"a", "b", "c"})

    monkeypatch.delenv("ADMIN_GROUPS", raising=False)
    assert config.get_admin_groups() == frozenset({"admin_group"})
    assert "it_group" not in config.get_admin_groups()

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
    assert "--workers" in dockerfile and '"1"' in dockerfile
    assert "USER 10001:10001" in dockerfile
    assert "requirements.txt" in dockerfile
    assert "requirements-dev.txt" not in dockerfile

    runtime_reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    for dev_pkg in ("pytest", "playwright", "axe-playwright-python"):
        assert dev_pkg not in runtime_reqs
    dev_reqs = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8").lower()
    assert "-r requirements.txt" in dev_reqs
    assert "pytest" in dev_reqs
