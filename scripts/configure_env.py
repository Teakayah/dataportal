#!/usr/bin/env python3
"""Render `.env` and environment-specific Kubernetes manifests from a single portal YAML config."""
from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path
from typing import Any, Optional

try:
    import yaml
except ImportError:  # pragma: no cover - handled cleanly when YAML I/O is invoked
    yaml = None  # type: ignore[assignment]

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_K8S_DIR = REPO_ROOT / "k8s"

_CONFIGMAP_REQUIRED_KEYS = (
    "TENANT_ID",
    "CLIENT_ID",
    "REDIRECT_URI",
    "ADMIN_GROUPS",
    "EDITOR_GROUPS",
)
_CONFIGMAP_OPTIONAL_KEYS = (
    "API_AUDIENCE",
    "PBI_TENANT_ID",
    "PBI_CLIENT_ID",
    "ASSISTANT_LLM_ENDPOINT",
)
_SECRET_KEYS = frozenset({"CLIENT_SECRET", "PBI_CLIENT_SECRET", "ASSISTANT_LLM_API_KEY"})


def _require_yaml() -> Any:
    """Return imported PyYAML module or raise a clear installation error."""
    if yaml is None:
        raise RuntimeError("PyYAML is required for YAML operations. Install with: pip install PyYAML")
    return yaml


def _clean_str(value: Any) -> str:
    """Normalize scalar configuration values and strip newlines/NUL bytes."""
    if value is None:
        return ""
    return str(value).replace("\r", "").replace("\n", "").replace("\x00", "").strip()


def _bool_str(value: Any) -> str:
    """Serialize a boolean-like config value as lowercase ``'true'`` or ``'false'``."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return "true" if _clean_str(value).lower() == "true" else "false"


def _csv_str(value: Any) -> str:
    """Format a list of strings (or raw CSV string) as a comma-separated string."""
    if value is None:
        return ""
    if isinstance(value, (list, tuple, set)):
        items = [_clean_str(item) for item in value]
        return ",".join(item for item in items if item)
    items = [_clean_str(part) for part in str(value).split(",")]
    return ",".join(item for item in items if item)


def _as_dict(cfg: dict[str, Any], key: str) -> dict[str, Any]:
    """Return a nested section dictionary, defaulting to an empty dict."""
    val = cfg.get(key)
    return val if isinstance(val, dict) else {}


def load_config(path: Path) -> dict[str, Any]:
    """Load and validate the top-level structure of a portal YAML configuration file."""
    y = _require_yaml()
    loaded = y.safe_load(Path(path).read_text(encoding="utf-8"))
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise ValueError(f"Expected a top-level YAML mapping in {path}.")
    return loaded


def validate_config(cfg: dict[str, Any]) -> list[str]:
    """Return human-readable warnings for common misconfigurations or production pitfalls."""
    warnings: list[str] = []
    app = _as_dict(cfg, "app")
    auth = _as_dict(cfg, "auth")
    k8s = _as_dict(cfg, "kubernetes")

    env = _clean_str(app.get("environment", "development")).lower()
    mock_auth = _bool_str(app.get("enable_mock_auth", True)) == "true"
    tenant_id = _clean_str(auth.get("tenant_id", ""))
    client_id = _clean_str(auth.get("client_id", ""))

    if env == "production" and mock_auth:
        warnings.append(
            "app.enable_mock_auth is true while app.environment is 'production'; "
            "mock auth is ignored in production and should be set to false."
        )
    if env == "production" and (not tenant_id or not client_id):
        warnings.append(
            "app.environment is 'production' but auth.tenant_id or auth.client_id is empty."
        )

    raw_origins = app.get("allowed_origins", [])
    origins_list = (
        [_clean_str(o) for o in raw_origins]
        if isinstance(raw_origins, (list, tuple, set))
        else [_clean_str(o) for o in str(raw_origins).split(",")]
    )
    if "*" in origins_list:
        warnings.append(
            "app.allowed_origins contains '*'; wildcard origins are stripped and must not be paired with credentials."
        )

    ingress_host = _clean_str(k8s.get("ingress_host", "datadictionary.internal")).lower()
    issuer = _clean_str(k8s.get("cert_manager_cluster_issuer", "letsencrypt-prod")).lower()
    if ingress_host.endswith(".internal") and issuer.startswith("letsencrypt"):
        warnings.append(
            f"kubernetes.ingress_host '{ingress_host}' ends with '.internal' while "
            f"cert_manager_cluster_issuer is '{issuer}'; Let's Encrypt cannot issue certificates for '.internal' domains."
        )

    return warnings


def build_env_map(cfg: dict[str, Any]) -> dict[str, str]:
    """Map structured portal YAML configuration into ``src/config.py`` environment variables + ``PORT``."""
    app = _as_dict(cfg, "app")
    auth = _as_dict(cfg, "auth")
    storage = _as_dict(cfg, "storage")
    dd = _as_dict(cfg, "datadictionary")
    pbi = _as_dict(cfg, "powerbi")
    llm = _as_dict(cfg, "assistant_llm")

    port = int(app.get("port", 8000))
    return {
        "ENVIRONMENT": _clean_str(app.get("environment", "development")) or "development",
        "GIT_SHA": _clean_str(app.get("git_sha", "unknown")) or "unknown",
        "ENABLE_MOCK_AUTH": _bool_str(app.get("enable_mock_auth", True)),
        "DEMO_DATA": _bool_str(app.get("demo_data", True)),
        "TENANT_ID": _clean_str(auth.get("tenant_id", "")),
        "CLIENT_ID": _clean_str(auth.get("client_id", "")),
        "CLIENT_SECRET": _clean_str(auth.get("client_secret", "")),
        "API_AUDIENCE": _clean_str(auth.get("api_audience", "")),
        "PLATFORM_AUTH_ENABLED": _bool_str(auth.get("platform_auth_enabled", False)),
        "PLATFORM_AUTH_DICTIONARY_SCOPE": _clean_str(auth.get("platform_dictionary_scope", "")),
        "PLATFORM_AUTH_API_SCOPE": _clean_str(auth.get("platform_api_scope", "Portal.Access")),
        "REDIRECT_URI": _clean_str(auth.get("redirect_uri", "http://localhost:8000/api/v1/auth/callback")),
        "ADMIN_GROUPS": _csv_str(auth.get("admin_groups", ["admin_group", "mock_admin_group"])),
        "EDITOR_GROUPS": _csv_str(
            auth.get(
                "editor_groups",
                [
                    "editor_group",
                    "finance_group",
                    "research_group",
                    "hr_group",
                    "it_group",
                    "admin_group",
                    "mock_admin_group",
                ],
            )
        ),
        "DUCKDB_CATALOG_PATH": _clean_str(storage.get("duckdb_catalog_path", "./data/dict.duckdb")),
        "USER_DATA_PATH": _clean_str(storage.get("user_data_path", "./data/portal_user_data.duckdb")),
        "DD_APP_URL": _clean_str(dd.get("app_url", "http://localhost:8501")),
        "DD_API_URL": _clean_str(dd.get("api_url", "")),
        "DD_API_REQUIRED": _bool_str(dd.get("api_required", False)),
        "DD_DEMO_PERSONAS_PATH": _clean_str(dd.get("demo_personas_path", "")),
        "PBI_TENANT_ID": _clean_str(pbi.get("tenant_id", "")),
        "PBI_CLIENT_ID": _clean_str(pbi.get("client_id", "")),
        "PBI_CLIENT_SECRET": _clean_str(pbi.get("client_secret", "")),
        "ASSISTANT_LLM_ENDPOINT": _clean_str(llm.get("endpoint", "")),
        "ASSISTANT_LLM_API_KEY": _clean_str(llm.get("api_key", "")),
        "ALLOWED_ORIGINS": _csv_str(app.get("allowed_origins", [])),
        "PORT": str(port),
    }


def render_env_file(cfg: dict[str, Any]) -> str:
    """Render a ``.env`` file string from ``cfg`` without multiline value injection."""
    env_map = build_env_map(cfg)
    lines = [
        "# Generated by scripts/configure_env.py from portal YAML configuration.",
        "# Keep this file out of version control if it contains secrets.",
    ]
    for key, val in env_map.items():
        lines.append(f"{key}={_clean_str(val)}")
    return "\n".join(lines) + "\n"


def _set_env_var(env_list: list[dict[str, Any]], name: str, value: str) -> None:
    """Update an inline env entry by name, or append it if missing."""
    for item in env_list:
        if item.get("name") == name:
            item.pop("valueFrom", None)
            item["value"] = value
            return
    env_list.append({"name": name, "value": value})


def render_k8s_manifests(
    cfg: dict[str, Any],
    k8s_dir: Path,
    out_dir: Path,
    *,
    emit_configmap: bool = False,
) -> list[Path]:
    """Render environment-specific Kubernetes manifests from ``k8s_dir`` into ``out_dir``."""
    y = _require_yaml()
    app = _as_dict(cfg, "app")
    k8s = _as_dict(cfg, "kubernetes")
    env_map = build_env_map(cfg)

    namespace = _clean_str(k8s.get("namespace", "data-dictionary")) or "data-dictionary"
    repo = _clean_str(k8s.get("image_repository", "ghcr.io/org/data-portal")) or "ghcr.io/org/data-portal"
    image_tag = _clean_str(k8s.get("image_tag", "latest")) or "latest"
    image_ref = f"{repo}@{image_tag}" if image_tag.startswith("sha256:") else f"{repo}:{image_tag}"
    pull_secret = _clean_str(k8s.get("image_pull_secret", ""))
    ingress_class = _clean_str(k8s.get("ingress_class_name", "nginx")) or "nginx"
    ingress_host = _clean_str(k8s.get("ingress_host", "datadictionary.internal")) or "datadictionary.internal"
    tls_secret = _clean_str(k8s.get("tls_secret_name", "dd-tls-cert")) or "dd-tls-cert"
    cert_issuer = _clean_str(k8s.get("cert_manager_cluster_issuer", "letsencrypt-prod"))
    ingress_ns = _clean_str(k8s.get("ingress_controller_namespace", "ingress-nginx")) or "ingress-nginx"
    dd_svc = _clean_str(k8s.get("dd_service_name", "dd-service")) or "dd-service"
    dd_port = int(k8s.get("dd_service_port", 8501))
    dd_api_svc = _clean_str(k8s.get("dd_api_service_name", "dd-api-service")) or "dd-api-service"
    dd_api_port = int(k8s.get("dd_api_service_port", 8080))
    dd_api_label = _clean_str(k8s.get("dd_api_app_label", "dd-api")) or "dd-api"
    pvc_name = _clean_str(k8s.get("pvc_name", "dd-data")) or "dd-data"
    configmap_name = _clean_str(k8s.get("configmap_name", "dd-config")) or "dd-config"
    secret_name = _clean_str(k8s.get("secret_name", "dd-secrets")) or "dd-secrets"
    app_port = int(app.get("port", 8000))
    allowed_origins = env_map["ALLOWED_ORIGINS"] or f"https://{ingress_host}"

    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    for src_path in sorted(Path(k8s_dir).glob("*.yaml")):
        raw_docs = list(y.safe_load_all(src_path.read_text(encoding="utf-8")))
        rendered_docs: list[dict[str, Any]] = []

        for raw_doc in raw_docs:
            if not isinstance(raw_doc, dict):
                continue
            doc = copy.deepcopy(raw_doc)
            meta = doc.setdefault("metadata", {})
            meta["namespace"] = namespace
            kind = doc.get("kind")

            if kind == "Deployment":
                meta.setdefault("labels", {})["app.kubernetes.io/version"] = image_tag
                tmpl = doc["spec"]["template"]
                tmpl.setdefault("metadata", {}).setdefault("labels", {})["app.kubernetes.io/version"] = image_tag
                pod_spec = tmpl["spec"]
                if pull_secret:
                    pod_spec["imagePullSecrets"] = [{"name": pull_secret}]
                else:
                    pod_spec.pop("imagePullSecrets", None)

                container = pod_spec["containers"][0]
                container["image"] = image_ref
                if container.get("ports"):
                    container["ports"][0]["containerPort"] = app_port
                for probe_key in ("startupProbe", "livenessProbe", "readinessProbe"):
                    probe = container.get(probe_key)
                    if isinstance(probe, dict) and isinstance(probe.get("httpGet"), dict):
                        probe["httpGet"]["port"] = app_port

                env_list = container.setdefault("env", [])
                for k, v in (
                    ("ENVIRONMENT", env_map["ENVIRONMENT"]),
                    ("ENABLE_MOCK_AUTH", env_map["ENABLE_MOCK_AUTH"]),
                    ("PLATFORM_AUTH_ENABLED", env_map["PLATFORM_AUTH_ENABLED"]),
                    ("PLATFORM_AUTH_DICTIONARY_SCOPE", env_map["PLATFORM_AUTH_DICTIONARY_SCOPE"]),
                    ("PLATFORM_AUTH_API_SCOPE", env_map["PLATFORM_AUTH_API_SCOPE"]),
                    ("DEMO_DATA", env_map["DEMO_DATA"]),
                    ("DUCKDB_CATALOG_PATH", env_map["DUCKDB_CATALOG_PATH"]),
                    ("USER_DATA_PATH", env_map["USER_DATA_PATH"]),
                    ("DD_APP_URL", env_map["DD_APP_URL"]),
                    ("DD_API_URL", env_map["DD_API_URL"]),
                    ("DD_API_REQUIRED", env_map["DD_API_REQUIRED"]),
                    ("ALLOWED_ORIGINS", allowed_origins),
                ):
                    _set_env_var(env_list, k, v)
                if app_port != 8000:
                    _set_env_var(env_list, "PORT", str(app_port))

                for item in env_list:
                    vf = item.get("valueFrom")
                    if not isinstance(vf, dict):
                        continue
                    if isinstance(vf.get("configMapKeyRef"), dict):
                        vf["configMapKeyRef"]["name"] = configmap_name
                    if isinstance(vf.get("secretKeyRef"), dict):
                        vf["secretKeyRef"]["name"] = secret_name

                for vol in pod_spec.get("volumes", []):
                    if isinstance(vol, dict) and isinstance(vol.get("persistentVolumeClaim"), dict):
                        vol["persistentVolumeClaim"]["claimName"] = pvc_name

            elif kind == "Service":
                ports = doc.get("spec", {}).get("ports", [])
                if ports:
                    ports[0]["targetPort"] = app_port

            elif kind == "Ingress":
                annotations = meta.setdefault("annotations", {})
                if cert_issuer:
                    annotations["cert-manager.io/cluster-issuer"] = cert_issuer
                else:
                    annotations.pop("cert-manager.io/cluster-issuer", None)
                spec = doc.setdefault("spec", {})
                spec["ingressClassName"] = ingress_class
                for tls_entry in spec.get("tls", []):
                    tls_entry["hosts"] = [ingress_host]
                    tls_entry["secretName"] = tls_secret
                for rule in spec.get("rules", []):
                    rule["host"] = ingress_host
                    for p in rule.get("http", {}).get("paths", []):
                        path_str = p.get("path")
                        svc = p.get("backend", {}).get("service", {})
                        if path_str == "/mcp":
                            svc["name"] = dd_api_svc
                            svc.setdefault("port", {})["number"] = dd_api_port
                        elif path_str == "/dictionary":
                            svc["name"] = dd_svc
                            svc.setdefault("port", {})["number"] = dd_port

            elif kind == "NetworkPolicy":
                spec = doc.get("spec", {})
                for rule in spec.get("ingress", []):
                    for src in rule.get("from", []):
                        if isinstance(src, dict) and isinstance(src.get("namespaceSelector"), dict):
                            src["namespaceSelector"].setdefault("matchLabels", {})[
                                "kubernetes.io/metadata.name"
                            ] = ingress_ns
                    for p in rule.get("ports", []):
                        p["port"] = app_port
                for rule in spec.get("egress", []):
                    targets = rule.get("to", [])
                    has_pod_only = any(
                        isinstance(dst, dict) and "podSelector" in dst and "namespaceSelector" not in dst
                        for dst in targets
                    )
                    if has_pod_only:
                        for dst in targets:
                            if isinstance(dst, dict) and isinstance(dst.get("podSelector"), dict):
                                dst["podSelector"].setdefault("matchLabels", {})["app"] = dd_api_label
                        for p in rule.get("ports", []):
                            p["port"] = dd_api_port

            rendered_docs.append(doc)

        dest_path = out_dir / src_path.name
        dest_path.write_text(
            y.safe_dump_all(rendered_docs, sort_keys=False),
            encoding="utf-8",
        )
        written.append(dest_path)

    if emit_configmap:
        cm_data: dict[str, str] = {}
        for key in _CONFIGMAP_REQUIRED_KEYS:
            if key not in _SECRET_KEYS:
                cm_data[key] = env_map.get(key, "")
        for key in _CONFIGMAP_OPTIONAL_KEYS:
            val = env_map.get(key, "")
            if val and key not in _SECRET_KEYS:
                cm_data[key] = val

        cm_doc = {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {
                "name": configmap_name,
                "namespace": namespace,
                "labels": {
                    "app.kubernetes.io/name": "data-portal",
                    "app.kubernetes.io/component": "config",
                    "app.kubernetes.io/part-of": "data-dictionary",
                },
            },
            "data": cm_data,
        }
        cm_path = out_dir / "configmap-portal.yaml"
        cm_path.write_text(y.safe_dump(cm_doc, sort_keys=False), encoding="utf-8")
        written.append(cm_path)

    return written


def main(argv: Optional[list[str]] = None) -> int:
    """CLI entrypoint for rendering `.env` and Kubernetes manifests from a YAML config."""
    parser = argparse.ArgumentParser(
        description="Render .env and environment-specific Kubernetes manifests from portal YAML config."
    )
    parser.add_argument("config", type=Path, help="Path to portal YAML config (e.g. portal.config.yaml)")
    parser.add_argument("--out-env", type=Path, help="Write rendered .env file to this path")
    parser.add_argument("--out-k8s", type=Path, help="Write rendered k8s/*.yaml manifests to this directory")
    parser.add_argument(
        "--emit-configmap",
        action="store_true",
        help="Also generate configmap-portal.yaml (non-secret values only) in --out-k8s",
    )
    parser.add_argument(
        "--k8s-dir",
        type=Path,
        default=DEFAULT_K8S_DIR,
        help="Source Kubernetes template directory (default: repo k8s/)",
    )
    args = parser.parse_args(argv)

    if not args.out_env and not args.out_k8s:
        parser.error("Specify at least one of --out-env or --out-k8s.")

    cfg = load_config(args.config)
    for warning in validate_config(cfg):
        print(f"WARNING: {warning}", file=sys.stderr)

    if args.out_env:
        args.out_env.parent.mkdir(parents=True, exist_ok=True)
        args.out_env.write_text(render_env_file(cfg), encoding="utf-8")
        print(f"Wrote {args.out_env}")

    if args.out_k8s:
        paths = render_k8s_manifests(
            cfg,
            args.k8s_dir,
            args.out_k8s,
            emit_configmap=args.emit_configmap,
        )
        for p in paths:
            print(f"Wrote {p}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
