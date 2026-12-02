#!/usr/bin/env python3
"""Render `.env` and `platform-app` Helm values from a single portal YAML config."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Optional

try:
    import yaml
except ImportError:  # pragma: no cover - handled cleanly when YAML I/O is invoked
    yaml = None  # type: ignore[assignment]

REPO_ROOT = Path(__file__).resolve().parent.parent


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
    redis = _as_dict(cfg, "redis")
    helm = _as_dict(cfg, "helm")

    env = _clean_str(app.get("environment", "development")).lower()
    mock_auth = _bool_str(app.get("enable_mock_auth", True)) == "true"
    tenant_id = _clean_str(auth.get("tenant_id", ""))
    client_id = _clean_str(auth.get("client_id", ""))

    if env in {"staging", "production"} and mock_auth:
        warnings.append(
            f"app.enable_mock_auth is true while app.environment is '{env}'; "
            "mock auth is ignored outside development and should be set to false."
        )
    if env in {"staging", "production"} and (not tenant_id or not client_id):
        warnings.append(
            f"app.environment is '{env}' but auth.tenant_id or auth.client_id is empty."
        )
    if env in {"staging", "production"} and not bool(redis.get("tls_enabled", True)):
        warnings.append(
            f"redis.tls_enabled must be true in '{env}'."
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

    ingress_host = _clean_str(helm.get("ingress_host", "datadictionary.internal")).lower()
    issuer = _clean_str(helm.get("cert_manager_cluster_issuer", "letsencrypt-prod")).lower()
    if ingress_host.endswith(".internal") and issuer.startswith("letsencrypt"):
        warnings.append(
            f"helm.ingress_host '{ingress_host}' ends with '.internal' while "
            f"cert_manager_cluster_issuer is '{issuer}'; Let's Encrypt cannot issue certificates for '.internal' domains."
        )

    return warnings


def build_env_map(cfg: dict[str, Any]) -> dict[str, str]:
    """Map structured portal YAML configuration into ``src/config.py`` environment variables."""
    app = _as_dict(cfg, "app")
    auth = _as_dict(cfg, "auth")
    redis = _as_dict(cfg, "redis")
    storage = _as_dict(cfg, "storage")
    dbx = _as_dict(cfg, "databricks")
    dd = _as_dict(cfg, "datadictionary")
    pbi = _as_dict(cfg, "powerbi")
    llm = _as_dict(cfg, "assistant_llm")

    port = int(app.get("port", 8000))
    snapshot_path = _clean_str(
        storage.get("snapshot_path") or storage.get("user_data_path") or "./data/portal_snapshot.duckdb"
    )
    origins = _csv_str(app.get("allowed_origins", []))
    return {
        "ENVIRONMENT": _clean_str(app.get("environment", "development")) or "development",
        "GIT_SHA": _clean_str(app.get("git_sha", "unknown")) or "unknown",
        "ENABLE_MOCK_AUTH": _bool_str(app.get("enable_mock_auth", True)),
        "DEMO_DATA": _bool_str(app.get("demo_data", True)),
        "AIRGAPPED_MODE": _bool_str(app.get("airgapped_mode", False)),
        "TENANT_ID": _clean_str(auth.get("tenant_id", "")),
        "CLIENT_ID": _clean_str(auth.get("client_id", "")),
        "CLIENT_SECRET": _clean_str(auth.get("client_secret", "")),
        "API_AUDIENCE": _clean_str(auth.get("api_audience", "")),
        "REDIRECT_URI": _clean_str(auth.get("redirect_uri", "http://localhost:8000/api/v1/auth/callback")),
        "PLATFORM_AUTH_ENABLED": _bool_str(auth.get("platform_auth_enabled", False)),
        "PLATFORM_AUTH_DICTIONARY_SCOPE": _clean_str(auth.get("platform_dictionary_scope", "")),
        "PLATFORM_AUTH_API_SCOPE": _clean_str(auth.get("platform_api_scope", "Portal.Access")) or "Portal.Access",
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
        "REDIS_URL": _clean_str(redis.get("url", "")),
        "DUCKDB_CATALOG_PATH": _clean_str(storage.get("duckdb_catalog_path", "./data/dict.duckdb")),
        "PORTAL_SNAPSHOT_PATH": snapshot_path,
        "USER_DATA_PATH": snapshot_path,
        "SYNC_WORKER_INTERVAL_SECONDS": _clean_str(storage.get("sync_interval_seconds", "5.0")) or "5.0",
        "DATABRICKS_SERVER_HOSTNAME": _clean_str(dbx.get("server_hostname", "")),
        "DATABRICKS_HTTP_PATH": _clean_str(dbx.get("http_path", "")),
        "DATABRICKS_CATALOG": _clean_str(dbx.get("catalog", "")),
        "DATABRICKS_SCHEMA": _clean_str(dbx.get("schema", "")),
        "DD_APP_URL": _clean_str(dd.get("app_url", "http://localhost:8501")),
        "DD_API_URL": _clean_str(dd.get("api_url", "")),
        "DD_API_REQUIRED": _bool_str(dd.get("api_required", False)),
        "DD_DEMO_PERSONAS_PATH": _clean_str(dd.get("demo_personas_path", "")),
        "PBI_TENANT_ID": _clean_str(pbi.get("tenant_id", "")),
        "PBI_CLIENT_ID": _clean_str(pbi.get("client_id", "")),
        "PBI_CLIENT_SECRET": _clean_str(pbi.get("client_secret", "")),
        "ASSISTANT_LLM_ENDPOINT": _clean_str(llm.get("endpoint", "")),
        "ASSISTANT_LLM_API_KEY": _clean_str(llm.get("api_key", "")),
        "CORS_ORIGINS": origins,
        "ALLOWED_ORIGINS": origins,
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


def build_helm_values(cfg: dict[str, Any]) -> dict[str, Any]:
    """Build a ``charts/data-portal`` Helm values override mapping compliant with ``platform-app``."""
    app = _as_dict(cfg, "app")
    auth = _as_dict(cfg, "auth")
    redis = _as_dict(cfg, "redis")
    helm = _as_dict(cfg, "helm")
    env_map = build_env_map(cfg)

    env = env_map["ENVIRONMENT"] if env_map["ENVIRONMENT"] in {"development", "staging", "production"} else "production"
    mock_auth = env == "development" and env_map["ENABLE_MOCK_AUTH"] == "true"
    host = _clean_str(helm.get("ingress_host", "datadictionary.internal")) or "datadictionary.internal"
    repo = _clean_str(helm.get("image_repository", "ghcr.io/org/data-portal")) or "ghcr.io/org/data-portal"
    tag = _clean_str(helm.get("image_tag", "latest")) or "latest"

    return {
        "platform-app": {
            "environment": env,
            "image": {
                "repository": repo,
                "tag": tag,
            },
            "replicas": int(helm.get("replicas", 2)),
            "auth": {
                "enableMockAuth": mock_auth,
                "tenantId": env_map["TENANT_ID"],
                "clientId": env_map["CLIENT_ID"],
                "apiAudience": env_map["API_AUDIENCE"],
            },
            "ingress": {
                "enabled": True,
                "className": _clean_str(helm.get("ingress_class_name", "nginx")) or "nginx",
                "host": host,
                "controllerNamespace": _clean_str(helm.get("ingress_controller_namespace", "ingress-nginx")) or "ingress-nginx",
                "tls": {
                    "enabled": True,
                    "secretName": _clean_str(helm.get("tls_secret_name", "dd-tls-cert")) or "dd-tls-cert",
                    "clusterIssuer": _clean_str(helm.get("cert_manager_cluster_issuer", "letsencrypt-prod")),
                },
                "stickySession": {
                    "enabled": True,
                    "cookieName": "PORTAL_AFFINITY",
                },
            },
            "redis": {
                "urlSecret": {
                    "name": _clean_str(redis.get("url_secret", "redis-auth")) or "redis-auth",
                    "key": "url",
                },
                "tls": {"enabled": True if env in {"staging", "production"} else bool(redis.get("tls_enabled", True))},
                "auth": {
                    "enabled": True,
                    "existingSecret": _clean_str(redis.get("password_secret", "redis-auth")) or "redis-auth",
                    "existingSecretKey": "password",
                },
                "persistence": {
                    "appendonly": True,
                },
            },
            "syncWorker": {
                "enabled": True,
                "replicas": 1,
            },
            "persistence": {
                "enabled": True,
                "size": _clean_str(helm.get("pvc_size", "5Gi")) or "5Gi",
                "mountPath": "/var/data/snapshots",
            },
            "config": {
                "DEMO_DATA": env_map["DEMO_DATA"],
                "AIRGAPPED_MODE": env_map["AIRGAPPED_MODE"],
                "PORTAL_SNAPSHOT_PATH": "/var/data/snapshots/portal_snapshot.duckdb",
                "DD_APP_URL": env_map["DD_APP_URL"],
                "DD_API_URL": env_map["DD_API_URL"],
                "REDIRECT_URI": env_map["REDIRECT_URI"],
                "ADMIN_GROUPS": env_map["ADMIN_GROUPS"],
                "EDITOR_GROUPS": env_map["EDITOR_GROUPS"],
            },
        }
    }


def render_helm_values(cfg: dict[str, Any]) -> str:
    """Serialize ``build_helm_values(cfg)`` as YAML."""
    y = _require_yaml()
    return y.safe_dump(build_helm_values(cfg), sort_keys=False)


def main(argv: Optional[list[str]] = None) -> int:
    """CLI entrypoint for rendering `.env` and `platform-app` Helm values from a YAML config."""
    parser = argparse.ArgumentParser(
        description="Render .env and platform-app Helm values from portal YAML config."
    )
    parser.add_argument("config", type=Path, help="Path to portal YAML config (e.g. portal.config.yaml)")
    parser.add_argument("--out-env", type=Path, help="Write rendered .env file to this path")
    parser.add_argument("--out-helm-values", type=Path, help="Write rendered Helm values YAML to this path")
    args = parser.parse_args(argv)

    if not args.out_env and not args.out_helm_values:
        parser.error("Specify at least one of --out-env or --out-helm-values.")

    cfg = load_config(args.config)
    for warning in validate_config(cfg):
        print(f"WARNING: {warning}", file=sys.stderr)

    if args.out_env:
        args.out_env.parent.mkdir(parents=True, exist_ok=True)
        args.out_env.write_text(render_env_file(cfg), encoding="utf-8")
        print(f"Wrote {args.out_env}")

    if args.out_helm_values:
        args.out_helm_values.parent.mkdir(parents=True, exist_ok=True)
        args.out_helm_values.write_text(render_helm_values(cfg), encoding="utf-8")
        print(f"Wrote {args.out_helm_values}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
