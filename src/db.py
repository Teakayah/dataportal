"""Redis Write-Behind Overlay + Read-Only DuckDB Snapshot persistence layer."""
from __future__ import annotations

import json
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from fastapi import HTTPException, status
from platform_core.admin import AdminAuditStore, IdempotencyGuard
from platform_core.config import ConfigError
from platform_core.db import ReadOnlyDuckDBManager, build_snapshot_db
from platform_core.outbox import SnapshotOutOfDate, WriteBehindStore
from platform_core.preferences import THEME_PREFERENCES_TABLE
from platform_core.redis_client import InMemoryRedisClient, RedisClient, get_redis_client
from platform_core.sync_worker import (
    DatabricksSQLWarehouseSink,
    InMemoryWarehouseSink,
    PlatformSyncWorker,
    RedisDemoWarehouseSink,
    WarehouseSink,
)
from platform_ui.tokens import DEFAULT_DARK_TOKENS, DEFAULT_LIGHT_TOKENS

from src.config import (
    get_databricks_warehouse_config,
    get_environment,
    get_redis_url,
    get_user_data_path,
    is_demo_mode,
)

DEFAULT_COMPANY_NAME = "Data Platform"
DEFAULT_LOGO_URL = "/logo-mark.svg"
DEFAULT_LOGO_ALT_EN = "Company logo"
DEFAULT_LOGO_ALT_FR = "Logo de l'entreprise"
DEFAULT_THEME_MODE = "system"

# Every durable Portal table mapped to its primary key column.
PORTAL_DURABLE_TABLES: dict[str, str] = {
    "portal_workspaces": "workspace_id",
    "portal_dashboards": "dashboard_id",
    "portal_permissions": "perm_id",
    "portal_announcements": "announcement_id",
    "portal_preferences": "pref_id",
    "access_requests": "request_id",
    "brand_profiles": "version",
    "brand_logos": "asset_id",
    "user_settings": "user_oid",
    "portal_events": "event_id",
    "admin_audit_log": "event_id",
    "portal_utilization_snapshots": "sync_id",
    THEME_PREFERENCES_TABLE: "id",
}

DEMO_UC_TABLES: tuple[str, ...] = (
    "demo_uc_tables",
    "demo_uc_columns",
    "demo_uc_permissions",
)

ALL_SNAPSHOT_TABLES: tuple[str, ...] = tuple(PORTAL_DURABLE_TABLES.keys()) + DEMO_UC_TABLES
OUTBOX_STREAM = "portal:stream:pending_sync"

_RUNTIME_LOCK = threading.RLock()
_RUNTIME: Optional["PortalStorageRuntime"] = None


def _utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def _utc_iso(dt: Optional[datetime] = None) -> str:
    """Format a datetime (default: now UTC) as an ISO-8601 string with a trailing ``Z``."""
    val = dt or _utc_now()
    if val.tzinfo is None:
        val = val.replace(tzinfo=timezone.utc)
    return val.isoformat().replace("+00:00", "Z")


def _parse_json_list(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, str) and raw.strip():
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return parsed
    return []


def _build_seed_tables(*, include_demo: bool) -> dict[str, list[dict[str, Any]]]:
    """Construct initial seed data dictionaries (PK column strictly first in each row)."""
    now = _utc_now()
    now_iso = _utc_iso(now)
    synced_iso = _utc_iso(now - timedelta(hours=2))

    tables: dict[str, list[dict[str, Any]]] = {name: [] for name in ALL_SNAPSHOT_TABLES}
    tables["brand_profiles"] = [
        {
            "version": 1,
            "company_name": DEFAULT_COMPANY_NAME,
            "logo_url": DEFAULT_LOGO_URL,
            "logo_alt_en": DEFAULT_LOGO_ALT_EN,
            "logo_alt_fr": DEFAULT_LOGO_ALT_FR,
            "default_theme_mode": DEFAULT_THEME_MODE,
            "light_tokens_json": json.dumps(DEFAULT_LIGHT_TOKENS),
            "dark_tokens_json": json.dumps(DEFAULT_DARK_TOKENS),
            "is_active": True,
            "published_by": "system",
            "published_at": now_iso,
        }
    ]
    if not include_demo:
        return tables

    tables["portal_workspaces"] = [
        {
            "workspace_id": "ws-enterprise-kpis",
            "name": "Enterprise Pulse & Core KPIs",
            "description": "Organization-wide executive scorecards, OKR tracking, and operational benchmarks accessible to all employees.",
            "domain": "Enterprise",
            "steward_email": "data.steward@research-org.ca",
            "pbi_workspace_guid": "8c1f2e10-4b2a-491d-9c01-111111111101",
            "workspace_url": "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111101",
            "is_discoverable": True,
            "sync_source": "hybrid_pbi_api",
            "last_synced_at": synced_iso,
            "created_at": now_iso,
            "updated_at": now_iso,
        },
        {
            "workspace_id": "ws-finance-treasury",
            "name": "Finance & Grant Administration",
            "description": "Grant awards, fiscal budget periods, encumbrances, fund balances, and general ledger reporting.",
            "domain": "Finance",
            "steward_email": "finance.steward@research-org.ca",
            "pbi_workspace_guid": "8c1f2e10-4b2a-491d-9c01-111111111102",
            "workspace_url": "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111102",
            "is_discoverable": True,
            "sync_source": "hybrid_pbi_api",
            "last_synced_at": synced_iso,
            "created_at": now_iso,
            "updated_at": now_iso,
        },
        {
            "workspace_id": "ws-rnd-telemetry",
            "name": "Research & Experimentation",
            "description": "Research project portfolio, grant applications, experiment runs, and peer-reviewed publications.",
            "domain": "Research",
            "steward_email": "research.steward@research-org.ca",
            "pbi_workspace_guid": "8c1f2e10-4b2a-491d-9c01-111111111103",
            "workspace_url": "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111103",
            "is_discoverable": True,
            "sync_source": "hybrid_pbi_api",
            "last_synced_at": synced_iso,
            "created_at": now_iso,
            "updated_at": now_iso,
        },
        {
            "workspace_id": "ws-people-culture",
            "name": "People & Culture (Confidential HR)",
            "description": "Workforce headcount, approved positions, compensation band equity, and leave tracking.",
            "domain": "HR",
            "steward_email": "hr.steward@research-org.ca",
            "pbi_workspace_guid": "8c1f2e10-4b2a-491d-9c01-111111111104",
            "workspace_url": "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111104",
            "is_discoverable": True,
            "sync_source": "curated",
            "last_synced_at": synced_iso,
            "created_at": now_iso,
            "updated_at": now_iso,
        },
        {
            "workspace_id": "ws-platform-finops",
            "name": "Platform FinOps & Reliability",
            "description": "Cloud compute resource inventory, ETL pipeline health, systems inventory, and catalog sync logs.",
            "domain": "IT",
            "steward_email": "it.steward@research-org.ca",
            "pbi_workspace_guid": "8c1f2e10-4b2a-491d-9c01-111111111105",
            "workspace_url": "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111105",
            "is_discoverable": False,
            "sync_source": "hybrid_pbi_api",
            "last_synced_at": synced_iso,
            "created_at": now_iso,
            "updated_at": now_iso,
        },
    ]

    tables["portal_dashboards"] = [
        {
            "dashboard_id": "db-company-okr",
            "workspace_id": "ws-enterprise-kpis",
            "name": "Quarterly Organization OKR & Health Scorecard",
            "description": "Cross-functional organizational units, research disciplines, and core benchmarks.",
            "report_type": "Dashboard",
            "pbi_report_guid": "9f01a001-1111-4000-8000-000000000001",
            "embed_or_deep_url": "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111101/reports/9f01a001-1111-4000-8000-000000000001",
            "domain": "Enterprise",
            "steward_email": "data.steward@research-org.ca",
            "refresh_cadence": "Hourly · Top of hour",
            "last_refreshed_at": _utc_iso(now - timedelta(minutes=35)),
            "is_featured": True,
            "is_discoverable": True,
            "linked_tables": json.dumps(["research_org.hr.organizational_units", "research_org.research.research_areas"]),
            "tags": json.dumps(["OKR", "Executive", "Organization"]),
            "created_at": now_iso,
            "updated_at": now_iso,
        },
        {
            "dashboard_id": "db-data-catalog-adoption",
            "workspace_id": "ws-enterprise-kpis",
            "name": "Data Governance & Catalog Coverage",
            "description": "Tracks Unity Catalog table documentation completeness, governance policies, and IT service catalog coverage.",
            "report_type": "Report",
            "pbi_report_guid": "9f01a001-1111-4000-8000-000000000002",
            "embed_or_deep_url": "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111101/reports/9f01a001-1111-4000-8000-000000000002",
            "domain": "Enterprise",
            "steward_email": "data.steward@research-org.ca",
            "refresh_cadence": "Daily · 04:30 UTC",
            "last_refreshed_at": _utc_iso(now - timedelta(hours=3)),
            "is_featured": False,
            "is_discoverable": True,
            "linked_tables": json.dumps(["research_org.it.data_governance_policies", "research_org.it.service_catalog"]),
            "tags": json.dumps(["Governance", "Stewardship", "Quality"]),
            "created_at": now_iso,
            "updated_at": now_iso,
        },
        {
            "dashboard_id": "db-budget-variance",
            "workspace_id": "ws-finance-treasury",
            "name": "Grant Budget & Encumbrance Variance",
            "description": "Grant awards vs. fiscal budget period allocations and committed purchase order encumbrances.",
            "report_type": "Report",
            "pbi_report_guid": "9f01a001-1111-4000-8000-000000000003",
            "embed_or_deep_url": "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111102/reports/9f01a001-1111-4000-8000-000000000003",
            "domain": "Finance",
            "steward_email": "finance.steward@research-org.ca",
            "refresh_cadence": "Daily · 05:00 UTC",
            "last_refreshed_at": _utc_iso(now - timedelta(hours=4)),
            "is_featured": True,
            "is_discoverable": True,
            "linked_tables": json.dumps(["research_org.finance.grant_awards", "research_org.finance.budget_periods", "research_org.finance.encumbrances"]),
            "tags": json.dumps(["Grants", "Budget", "Encumbrances", "Finance"]),
            "created_at": now_iso,
            "updated_at": now_iso,
        },
        {
            "dashboard_id": "db-treasury-cashflow",
            "workspace_id": "ws-finance-treasury",
            "name": "Fund Balances & General Ledger Monitor",
            "description": "Running fund balances by cost center, manual journal entries, and chart of accounts mapping.",
            "report_type": "Report",
            "pbi_report_guid": "9f01a001-1111-4000-8000-000000000004",
            "embed_or_deep_url": "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111102/reports/9f01a001-1111-4000-8000-000000000004",
            "domain": "Finance",
            "steward_email": "finance.steward@research-org.ca",
            "refresh_cadence": "Daily · 06:00 UTC",
            "last_refreshed_at": _utc_iso(now - timedelta(hours=6)),
            "is_featured": False,
            "is_discoverable": True,
            "linked_tables": json.dumps(["research_org.finance.fund_balances", "research_org.finance.journal_entries", "research_org.finance.account_codes"]),
            "tags": json.dumps(["Treasury", "Funds", "Journal Entries"]),
            "created_at": now_iso,
            "updated_at": now_iso,
        },
        {
            "dashboard_id": "db-research-portfolio",
            "workspace_id": "ws-rnd-telemetry",
            "name": "Research Portfolio & Grant Applications",
            "description": "Active and completed research projects paired with funding agency grant applications.",
            "report_type": "Report",
            "pbi_report_guid": "9f01a001-1111-4000-8000-000000000005",
            "embed_or_deep_url": "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111103/reports/9f01a001-1111-4000-8000-000000000005",
            "domain": "Research",
            "steward_email": "research.steward@research-org.ca",
            "refresh_cadence": "Daily · 04:00 UTC",
            "last_refreshed_at": _utc_iso(now - timedelta(hours=2)),
            "is_featured": True,
            "is_discoverable": True,
            "linked_tables": json.dumps(["research_org.research.research_projects", "research_org.research.grant_applications"]),
            "tags": json.dumps(["Research", "Grants", "Portfolio"]),
            "created_at": now_iso,
            "updated_at": now_iso,
        },
        {
            "dashboard_id": "db-experiment-velocity",
            "workspace_id": "ws-rnd-telemetry",
            "name": "Experiment Runs & Publication Outputs",
            "description": "Experiment run throughput, scientific outputs, and peer-reviewed publication tracking.",
            "report_type": "Report",
            "pbi_report_guid": "9f01a001-1111-4000-8000-000000000006",
            "embed_or_deep_url": "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111103/reports/9f01a001-1111-4000-8000-000000000006",
            "domain": "Research",
            "steward_email": "research.steward@research-org.ca",
            "refresh_cadence": "Every 4 hours",
            "last_refreshed_at": _utc_iso(now - timedelta(hours=1)),
            "is_featured": False,
            "is_discoverable": True,
            "linked_tables": json.dumps(["research_org.research.experiment_runs", "research_org.research.publications"]),
            "tags": json.dumps(["Experiments", "Publications", "Research"]),
            "created_at": now_iso,
            "updated_at": now_iso,
        },
        {
            "dashboard_id": "db-workforce-headcount",
            "workspace_id": "ws-people-culture",
            "name": "Workforce Headcount & Positions",
            "description": "Active employee roster, approved positions, and FTE allocations across departments.",
            "report_type": "Report",
            "pbi_report_guid": "9f01a001-1111-4000-8000-000000000007",
            "embed_or_deep_url": "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111104/reports/9f01a001-1111-4000-8000-000000000007",
            "domain": "HR",
            "steward_email": "hr.steward@research-org.ca",
            "refresh_cadence": "Daily · 05:30 UTC",
            "last_refreshed_at": _utc_iso(now - timedelta(hours=5)),
            "is_featured": True,
            "is_discoverable": True,
            "linked_tables": json.dumps(["research_org.hr.employees", "research_org.hr.positions"]),
            "tags": json.dumps(["Headcount", "FTE", "Employees", "HR"]),
            "created_at": now_iso,
            "updated_at": now_iso,
        },
        {
            "dashboard_id": "db-compensation-equity",
            "workspace_id": "ws-people-culture",
            "name": "Compensation Bands & Leave Tracking",
            "description": "Salary band distribution, classification midpoints, and annual or special leave requests.",
            "report_type": "Report",
            "pbi_report_guid": "9f01a001-1111-4000-8000-000000000008",
            "embed_or_deep_url": "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111104/reports/9f01a001-1111-4000-8000-000000000008",
            "domain": "HR",
            "steward_email": "hr.steward@research-org.ca",
            "refresh_cadence": "Weekly · Mon 06:00 UTC",
            "last_refreshed_at": _utc_iso(now - timedelta(days=2)),
            "is_featured": False,
            "is_discoverable": True,
            "linked_tables": json.dumps(["research_org.hr.compensation_bands", "research_org.hr.leave_requests"]),
            "tags": json.dumps(["Compensation", "Bands", "Leave", "Confidential"]),
            "created_at": now_iso,
            "updated_at": now_iso,
        },
        {
            "dashboard_id": "db-databricks-finops",
            "workspace_id": "ws-platform-finops",
            "name": "Cloud Resources & ETL Pipeline FinOps",
            "description": "Cloud compute inventory, cost attribution, and ETL integration pipeline SLAs.",
            "report_type": "Report",
            "pbi_report_guid": "9f01a001-1111-4000-8000-000000000009",
            "embed_or_deep_url": "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111105/reports/9f01a001-1111-4000-8000-000000000009",
            "domain": "IT",
            "steward_email": "it.steward@research-org.ca",
            "refresh_cadence": "Daily · 03:30 UTC",
            "last_refreshed_at": _utc_iso(now - timedelta(hours=7)),
            "is_featured": False,
            "is_discoverable": False,
            "linked_tables": json.dumps(["research_org.it.cloud_resources", "research_org.it.etl_pipelines"]),
            "tags": json.dumps(["FinOps", "Cloud", "ETL", "Kubernetes"]),
            "created_at": now_iso,
            "updated_at": now_iso,
        },
        {
            "dashboard_id": "db-platform-operations",
            "workspace_id": "ws-platform-finops",
            "name": "Systems Inventory & Catalog Sync Health",
            "description": "IT systems inventory, infrastructure readiness, and Data Catalog synchronization logs.",
            "report_type": "Report",
            "pbi_report_guid": "9f01a001-1111-4000-8000-000000000010",
            "embed_or_deep_url": "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111105/reports/9f01a001-1111-4000-8000-000000000010",
            "domain": "IT",
            "steward_email": "it.steward@research-org.ca",
            "refresh_cadence": "Daily · 04:00 UTC",
            "last_refreshed_at": _utc_iso(now - timedelta(hours=4)),
            "is_featured": False,
            "is_discoverable": False,
            "linked_tables": json.dumps(["research_org.it.systems_inventory", "research_org.it.data_catalog_sync_log"]),
            "tags": json.dumps(["Systems", "Operations", "Sync"]),
            "created_at": now_iso,
            "updated_at": now_iso,
        },
    ]

    raw_perms = [
        ("workspace", "ws-enterprise-kpis", "SELECT_ALL_USERS", "VIEW"),
        ("workspace", "ws-finance-treasury", "finance_group", "VIEW"),
        ("workspace", "ws-finance-treasury", "admin_group", "ADMIN"),
        ("workspace", "ws-rnd-telemetry", "research_group", "VIEW"),
        ("workspace", "ws-rnd-telemetry", "admin_group", "ADMIN"),
        ("workspace", "ws-people-culture", "hr_group", "VIEW"),
        ("workspace", "ws-people-culture", "admin_group", "ADMIN"),
        ("workspace", "ws-platform-finops", "it_group", "VIEW"),
        ("workspace", "ws-platform-finops", "admin_group", "ADMIN"),
        ("dashboard", "db-company-okr", "SELECT_ALL_USERS", "VIEW"),
        ("dashboard", "db-data-catalog-adoption", "SELECT_ALL_USERS", "VIEW"),
        ("dashboard", "db-budget-variance", "finance_group", "VIEW"),
        ("dashboard", "db-budget-variance", "admin_group", "ADMIN"),
        ("dashboard", "db-treasury-cashflow", "finance_group", "VIEW"),
        ("dashboard", "db-treasury-cashflow", "admin_group", "ADMIN"),
        ("dashboard", "db-research-portfolio", "research_group", "VIEW"),
        ("dashboard", "db-research-portfolio", "admin_group", "ADMIN"),
        ("dashboard", "db-experiment-velocity", "research_group", "VIEW"),
        ("dashboard", "db-experiment-velocity", "admin_group", "ADMIN"),
        ("dashboard", "db-workforce-headcount", "hr_group", "VIEW"),
        ("dashboard", "db-workforce-headcount", "admin_group", "ADMIN"),
        ("dashboard", "db-compensation-equity", "hr_group", "VIEW"),
        ("dashboard", "db-compensation-equity", "admin_group", "ADMIN"),
        ("dashboard", "db-databricks-finops", "it_group", "VIEW"),
        ("dashboard", "db-databricks-finops", "admin_group", "ADMIN"),
        ("dashboard", "db-platform-operations", "it_group", "VIEW"),
        ("dashboard", "db-platform-operations", "admin_group", "ADMIN"),
    ]
    tables["portal_permissions"] = [
        {
            "perm_id": f"{at}:{aid}:{pr}",
            "asset_type": at,
            "asset_id": aid,
            "principal": pr,
            "privilege": priv,
        }
        for at, aid, pr, priv in raw_perms
    ]

    tables["portal_announcements"] = [
        {
            "announcement_id": "ann-uc-sync",
            "title": "Weekly business definitions verified",
            "body": "All grant, research, workforce, and operational metric definitions in the Data Dictionary are up to date for this week's reporting cycle.",
            "category": "notice",
            "target_groups": json.dumps(["SELECT_ALL_USERS"]),
            "is_active": True,
            "created_by": "admin@research-org.ca",
            "created_at": _utc_iso(now - timedelta(hours=5)),
        },
        {
            "announcement_id": "ann-grants-v2",
            "title": "Updated Research Portfolio & Grant Awards lineage",
            "body": "Research and Finance teams can now explore grant award, encumbrance, and application definitions directly from the dashboard cards.",
            "category": "release",
            "target_groups": json.dumps(["research_group", "finance_group", "admin_group"]),
            "is_active": True,
            "created_by": "research.steward@research-org.ca",
            "created_at": _utc_iso(now - timedelta(days=1)),
        },
        {
            "announcement_id": "ann-q4-close",
            "title": "Fiscal close & grant reporting schedule",
            "body": "Grant Budget & Encumbrance Variance reports refresh every two hours throughout the five-day fiscal close window.",
            "category": "maintenance",
            "target_groups": json.dumps(["finance_group", "admin_group"]),
            "is_active": True,
            "created_by": "finance.steward@research-org.ca",
            "created_at": _utc_iso(now - timedelta(days=2)),
        },
    ]

    raw_prefs = [
        ("mock-oid-finance", "dashboard", "db-budget-variance", "pin", now_iso),
        ("mock-oid-finance", "dashboard", "db-treasury-cashflow", "pin", now_iso),
        ("mock-oid-finance", "table", "research_org.finance.encumbrances", "pin", now_iso),
        ("mock-oid-admin", "dashboard", "db-company-okr", "pin", now_iso),
        ("mock-oid-admin", "dashboard", "db-budget-variance", "pin", now_iso),
        ("mock-oid-admin", "table", "research_org.finance.grant_awards", "pin", now_iso),
    ]
    tables["portal_preferences"] = [
        {
            "pref_id": f"{uo}:{at}:{aid}:{pt}",
            "user_oid": uo,
            "asset_type": at,
            "asset_id": aid,
            "pref_type": pt,
            "updated_at": ts,
        }
        for uo, at, aid, pt, ts in raw_prefs
    ]

    tables["access_requests"] = [
        {
            "request_id": "req-seed-01",
            "user_oid": "mock-oid-research",
            "user_email": "research.user@research-org.ca",
            "user_name": "Research Scientist",
            "asset_type": "workspace",
            "asset_id": "ws-finance-treasury",
            "asset_name": "Finance & Grant Administration",
            "steward_email": "finance.steward@research-org.ca",
            "justification": "Need read access to Grant Budget & Encumbrance Variance report for quarterly grant reconciliation.",
            "status": "pending",
            "created_at": _utc_iso(now - timedelta(hours=8)),
            "resolved_at": None,
            "resolved_by": None,
        }
    ]

    # Seed realistic historical utilization events over 14 days
    sample_events: list[dict[str, Any]] = []
    actors = [
        ("mock-oid-finance", "finance.user@research-org.ca", "Finance", ["finance_group", "all_employees", "SELECT_ALL_USERS"]),
        ("mock-oid-research", "research.user@research-org.ca", "Research", ["research_group", "all_employees", "SELECT_ALL_USERS"]),
        ("mock-oid-hr", "hr.user@research-org.ca", "HR", ["hr_group", "all_employees", "SELECT_ALL_USERS"]),
        ("mock-oid-it", "it.user@research-org.ca", "IT", ["it_group", "all_employees", "SELECT_ALL_USERS"]),
    ]
    popular_assets = [
        ("dashboard", "db-company-okr", "dashboard_open"),
        ("dashboard", "db-budget-variance", "dashboard_open"),
        ("dashboard", "db-treasury-cashflow", "dashboard_open"),
        ("dashboard", "db-research-portfolio", "dashboard_open"),
        ("dashboard", "db-workforce-headcount", "dashboard_open"),
        ("dashboard", "db-experiment-velocity", "dashboard_open"),
        ("table", "research_org.finance.grant_awards", "dictionary_handoff"),
        ("table", "research_org.finance.encumbrances", "dictionary_handoff"),
    ]
    for day_offset in range(14):
        ts_base = now - timedelta(days=day_offset)
        for idx, actor in enumerate(actors):
            if (day_offset + idx) % 2 == 0:
                asset = popular_assets[(day_offset + idx) % len(popular_assets)]
                sample_events.append(
                    {
                        "event_id": str(uuid.uuid4()),
                        "user_oid": actor[0],
                        "user_email": actor[1],
                        "department": actor[2],
                        "user_groups": json.dumps(actor[3]),
                        "event_type": asset[2],
                        "asset_type": asset[0],
                        "asset_id": asset[1],
                        "query_text": None,
                        "results_count": None,
                        "timestamp": _utc_iso(ts_base - timedelta(hours=idx)),
                    }
                )
        if day_offset % 3 == 0:
            sample_events.append(
                {
                    "event_id": str(uuid.uuid4()),
                    "user_oid": "mock-oid-research",
                    "user_email": "research.user@research-org.ca",
                    "department": "Research",
                    "user_groups": json.dumps(["research_group", "all_employees", "SELECT_ALL_USERS"]),
                    "event_type": "search",
                    "asset_type": None,
                    "asset_id": None,
                    "query_text": "animal_ethics_waiver",
                    "results_count": 0,
                    "timestamp": _utc_iso(ts_base - timedelta(hours=2)),
                }
            )
        if day_offset % 4 == 0:
            sample_events.append(
                {
                    "event_id": str(uuid.uuid4()),
                    "user_oid": "mock-oid-finance",
                    "user_email": "finance.user@research-org.ca",
                    "department": "Finance",
                    "user_groups": json.dumps(["finance_group", "all_employees", "SELECT_ALL_USERS"]),
                    "event_type": "search",
                    "asset_type": None,
                    "asset_id": None,
                    "query_text": "carbon_footprint_2026",
                    "results_count": 0,
                    "timestamp": _utc_iso(ts_base - timedelta(hours=3)),
                }
            )
        sample_events.append(
            {
                "event_id": str(uuid.uuid4()),
                "user_oid": "mock-oid-finance",
                "user_email": "finance.user@research-org.ca",
                "department": "Finance",
                "user_groups": json.dumps(["finance_group", "all_employees", "SELECT_ALL_USERS"]),
                "event_type": "search",
                "asset_type": None,
                "asset_id": None,
                "query_text": "grant_awards",
                "results_count": 3,
                "timestamp": _utc_iso(ts_base - timedelta(hours=1)),
            }
        )
    tables["portal_events"] = sample_events

    uc_tables_raw = [
        ("research_org.hr.organizational_units", "research_org", "hr", "organizational_units", "Department and unit hierarchy across the research organization.", "TABLE", "75", "PASS", "hr.steward@research-org.ca", "HR", synced_iso),
        ("research_org.research.research_areas", "research_org", "research", "research_areas", "Research area and discipline classifications.", "TABLE", "42", "PASS", "research.steward@research-org.ca", "Research", synced_iso),
        ("research_org.it.data_governance_policies", "research_org", "it", "data_governance_policies", "Data governance policy documents and versions.", "TABLE", "49", "PASS", "it.steward@research-org.ca", "IT", synced_iso),
        ("research_org.it.service_catalog", "research_org", "it", "service_catalog", "IT service catalog with request procedures.", "TABLE", "58", "PASS", "it.steward@research-org.ca", "IT", synced_iso),
        ("research_org.finance.grant_awards", "research_org", "finance", "grant_awards", "Awarded grants with funding amounts and sponsor details.", "TABLE", "70", "WARN", "finance.steward@research-org.ca", "Finance", synced_iso),
        ("research_org.finance.budget_periods", "research_org", "finance", "budget_periods", "Fiscal budget periods and allocation windows.", "TABLE", "66", "PASS", "finance.steward@research-org.ca", "Finance", synced_iso),
        ("research_org.finance.encumbrances", "research_org", "finance", "encumbrances", "Committed but unspent funds (purchase orders).", "TABLE", "47", "PASS", "finance.steward@research-org.ca", "Finance", synced_iso),
        ("research_org.finance.fund_balances", "research_org", "finance", "fund_balances", "Running fund balances by account and cost center.", "TABLE", "62", "WARN", "finance.steward@research-org.ca", "Finance", synced_iso),
        ("research_org.finance.journal_entries", "research_org", "finance", "journal_entries", "Manual journal entries and corrections.", "TABLE", "79", "PASS", "finance.steward@research-org.ca", "Finance", synced_iso),
        ("research_org.finance.account_codes", "research_org", "finance", "account_codes", "Chart of accounts used for grant expenditures.", "TABLE", "64", "WARN", "finance.steward@research-org.ca", "Finance", synced_iso),
        ("research_org.research.research_projects", "research_org", "research", "research_projects", "Active and completed research projects.", "TABLE", "57", "PASS", "research.steward@research-org.ca", "Research", synced_iso),
        ("research_org.research.grant_applications", "research_org", "research", "grant_applications", "Grant applications submitted to funding agencies.", "TABLE", "66", "WARN", "research.steward@research-org.ca", "Research", synced_iso),
        ("research_org.research.experiment_runs", "research_org", "research", "experiment_runs", "Individual experiment run metadata.", "TABLE", "61", "WARN", "research.steward@research-org.ca", "Research", synced_iso),
        ("research_org.research.publications", "research_org", "research", "publications", "Peer-reviewed publications and preprints.", "TABLE", "49", "PASS", "research.steward@research-org.ca", "Research", synced_iso),
        ("research_org.hr.employees", "research_org", "hr", "employees", "All current and former employees.", "TABLE", "54", "PASS", "hr.steward@research-org.ca", "HR", synced_iso),
        ("research_org.hr.positions", "research_org", "hr", "positions", "Approved positions and FTE allocations.", "TABLE", "67", "PASS", "hr.steward@research-org.ca", "HR", synced_iso),
        ("research_org.hr.compensation_bands", "research_org", "hr", "compensation_bands", "Confidential salary bands by level and classification.", "TABLE", "34", "WARN", "hr.steward@research-org.ca", "HR", synced_iso),
        ("research_org.hr.leave_requests", "research_org", "hr", "leave_requests", "Annual, sick, and special leave requests.", "TABLE", "72", "PASS", "hr.steward@research-org.ca", "HR", synced_iso),
        ("research_org.it.cloud_resources", "research_org", "it", "cloud_resources", "Cloud (AWS/Azure) resource inventory and costs.", "TABLE", "65", "PASS", "it.steward@research-org.ca", "IT", synced_iso),
        ("research_org.it.etl_pipelines", "research_org", "it", "etl_pipelines", "ETL and data integration pipeline definitions.", "TABLE", "79", "PASS", "it.steward@research-org.ca", "IT", synced_iso),
        ("research_org.it.systems_inventory", "research_org", "it", "systems_inventory", "All IT systems, servers, and appliances.", "TABLE", "98", "PASS", "it.steward@research-org.ca", "IT", synced_iso),
        ("research_org.it.data_catalog_sync_log", "research_org", "it", "data_catalog_sync_log", "Data catalog synchronisation job history.", "TABLE", "97", "PASS", "it.steward@research-org.ca", "IT", synced_iso),
    ]
    tables["demo_uc_tables"] = [
        {
            "full_name": r[0],
            "catalog_name": r[1],
            "schema_name": r[2],
            "table_name": r[3],
            "table_description": r[4],
            "table_type": r[5],
            "dq_score": r[6],
            "dq_status": r[7],
            "steward_email": r[8],
            "domain": r[9],
            "updated_at": r[10],
        }
        for r in uc_tables_raw
    ]

    uc_cols_raw = [
        ("research_org.hr.organizational_units", "organizational_units_id", "BIGINT", "Primary key for organizational_units."),
        ("research_org.hr.organizational_units", "department_code", "VARCHAR", "Canonical department identifier."),
        ("research_org.research.research_areas", "research_areas_id", "BIGINT", "Primary key for research_areas."),
        ("research_org.research.research_areas", "discipline_name", "VARCHAR", "Research discipline classification."),
        ("research_org.it.data_governance_policies", "data_governance_policies_id", "BIGINT", "Primary key for governance policies."),
        ("research_org.it.data_governance_policies", "policy_version", "VARCHAR", "Active policy version tag."),
        ("research_org.it.service_catalog", "service_catalog_id", "BIGINT", "Primary key for service_catalog."),
        ("research_org.it.service_catalog", "service_name", "VARCHAR", "IT service offering name."),
        ("research_org.finance.grant_awards", "grant_awards_id", "BIGINT", "Primary key for grant_awards."),
        ("research_org.finance.grant_awards", "grant_id", "VARCHAR", "Unique sponsor grant award identifier."),
        ("research_org.finance.grant_awards", "award_amount_cad", "DECIMAL(18,2)", "Total awarded grant funding in CAD."),
        ("research_org.finance.grant_awards", "audit_status", "VARCHAR", "Audit review status (pending, cleared, flagged)."),
        ("research_org.finance.budget_periods", "budget_periods_id", "BIGINT", "Primary key for budget_periods."),
        ("research_org.finance.budget_periods", "fiscal_period", "STRING", "Fiscal period window."),
        ("research_org.finance.budget_periods", "amount_cad", "DECIMAL(18,2)", "Approved budget allocation in Canadian dollars."),
        ("research_org.finance.encumbrances", "encumbrances_id", "BIGINT", "Primary key for encumbrances."),
        ("research_org.finance.encumbrances", "account_code", "VARCHAR", "GL account code for purchase order commitment."),
        ("research_org.finance.encumbrances", "committed_amount_cad", "DECIMAL(18,2)", "Committed but unspent funds in CAD."),
        ("research_org.finance.fund_balances", "fund_balances_id", "BIGINT", "Primary key for fund_balances."),
        ("research_org.finance.fund_balances", "fund_code", "VARCHAR", "Fund identifier by account and cost center."),
        ("research_org.finance.fund_balances", "available_balance_cad", "DECIMAL(18,2)", "Remaining available balance in CAD."),
        ("research_org.finance.journal_entries", "journal_entries_id", "BIGINT", "Primary key for journal_entries."),
        ("research_org.finance.journal_entries", "grant_id", "VARCHAR", "FK to grant_awards.grant_id."),
        ("research_org.finance.account_codes", "account_codes_id", "BIGINT", "Primary key for account_codes."),
        ("research_org.finance.account_codes", "account_name", "VARCHAR", "Chart of accounts description."),
        ("research_org.research.research_projects", "research_projects_id", "BIGINT", "Primary key for research_projects."),
        ("research_org.research.research_projects", "grant_type", "VARCHAR", "Grant type (operating, equipment, training)."),
        ("research_org.research.grant_applications", "grant_applications_id", "BIGINT", "Primary key for grant_applications."),
        ("research_org.research.grant_applications", "sponsor_name", "VARCHAR", "Funding agency name."),
        ("research_org.research.experiment_runs", "experiment_runs_id", "BIGINT", "Primary key for experiment_runs."),
        ("research_org.research.experiment_runs", "tri_council_program", "VARCHAR", "CIHR/NSERC/SSHRC program name if applicable."),
        ("research_org.research.publications", "publications_id", "BIGINT", "Primary key for publications."),
        ("research_org.research.publications", "doi", "VARCHAR", "Digital Object Identifier."),
        ("research_org.hr.employees", "employees_id", "BIGINT", "Primary key for employees."),
        ("research_org.hr.employees", "pension_plan", "VARCHAR", "Pension plan (HOOPP, CAAT, RRSP)."),
        ("research_org.hr.positions", "positions_id", "BIGINT", "Primary key for positions."),
        ("research_org.hr.positions", "fte_allocation", "DOUBLE", "Approved full-time equivalent allocation."),
        ("research_org.hr.compensation_bands", "compensation_bands_id", "BIGINT", "Primary key for compensation_bands."),
        ("research_org.hr.compensation_bands", "job_level", "VARCHAR", "Standardized compensation grade."),
        ("research_org.hr.compensation_bands", "midpoint_cad", "DECIMAL(12,2)", "Target salary band midpoint in CAD."),
        ("research_org.hr.leave_requests", "leave_requests_id", "BIGINT", "Primary key for leave_requests."),
        ("research_org.hr.leave_requests", "leave_type", "VARCHAR", "Annual, sick, or special leave category."),
        ("research_org.it.cloud_resources", "cloud_resources_id", "BIGINT", "Primary key for cloud_resources."),
        ("research_org.it.cloud_resources", "classification", "VARCHAR", "Data sensitivity classification."),
        ("research_org.it.etl_pipelines", "etl_pipelines_id", "BIGINT", "Primary key for etl_pipelines."),
        ("research_org.it.etl_pipelines", "pipeline_name", "VARCHAR", "Data integration pipeline identifier."),
        ("research_org.it.systems_inventory", "systems_inventory_id", "BIGINT", "Primary key for systems_inventory."),
        ("research_org.it.systems_inventory", "os_version", "VARCHAR", "Operating system and version."),
        ("research_org.it.data_catalog_sync_log", "data_catalog_sync_log_id", "BIGINT", "Primary key for sync logs."),
        ("research_org.it.data_catalog_sync_log", "backup_frequency", "VARCHAR", "Synchronisation and backup schedule."),
    ]
    tables["demo_uc_columns"] = [
        {
            "col_id": f"{tfn}:{cn}",
            "table_full_name": tfn,
            "column_name": cn,
            "data_type": dt,
            "description": desc,
        }
        for tfn, cn, dt, desc in uc_cols_raw
    ]

    uc_perms_raw = [
        ("research_org.hr.organizational_units", "SELECT_ALL_USERS"),
        ("research_org.hr.organizational_units", "hr_group"),
        ("research_org.research.research_areas", "SELECT_ALL_USERS"),
        ("research_org.research.research_areas", "research_group"),
        ("research_org.it.data_governance_policies", "SELECT_ALL_USERS"),
        ("research_org.it.data_governance_policies", "it_group"),
        ("research_org.it.service_catalog", "SELECT_ALL_USERS"),
        ("research_org.it.service_catalog", "it_group"),
        ("research_org.finance.grant_awards", "finance_group"),
        ("research_org.finance.grant_awards", "admin_group"),
        ("research_org.finance.budget_periods", "finance_group"),
        ("research_org.finance.budget_periods", "admin_group"),
        ("research_org.finance.encumbrances", "finance_group"),
        ("research_org.finance.encumbrances", "admin_group"),
        ("research_org.finance.fund_balances", "finance_group"),
        ("research_org.finance.fund_balances", "admin_group"),
        ("research_org.finance.journal_entries", "finance_group"),
        ("research_org.finance.journal_entries", "admin_group"),
        ("research_org.finance.account_codes", "finance_group"),
        ("research_org.finance.account_codes", "admin_group"),
        ("research_org.research.research_projects", "research_group"),
        ("research_org.research.research_projects", "admin_group"),
        ("research_org.research.grant_applications", "research_group"),
        ("research_org.research.grant_applications", "admin_group"),
        ("research_org.research.experiment_runs", "research_group"),
        ("research_org.research.experiment_runs", "it_group"),
        ("research_org.research.experiment_runs", "admin_group"),
        ("research_org.research.publications", "research_group"),
        ("research_org.research.publications", "admin_group"),
        ("research_org.hr.employees", "SELECT_ALL_USERS"),
        ("research_org.hr.employees", "hr_group"),
        ("research_org.hr.positions", "SELECT_ALL_USERS"),
        ("research_org.hr.positions", "hr_group"),
        ("research_org.hr.compensation_bands", "hr_group"),
        ("research_org.hr.compensation_bands", "admin_group"),
        ("research_org.hr.leave_requests", "hr_group"),
        ("research_org.hr.leave_requests", "admin_group"),
        ("research_org.it.cloud_resources", "it_group"),
        ("research_org.it.cloud_resources", "admin_group"),
        ("research_org.it.etl_pipelines", "it_group"),
        ("research_org.it.etl_pipelines", "admin_group"),
        ("research_org.it.systems_inventory", "it_group"),
        ("research_org.it.systems_inventory", "admin_group"),
        ("research_org.it.data_catalog_sync_log", "it_group"),
        ("research_org.it.data_catalog_sync_log", "admin_group"),
    ]
    tables["demo_uc_permissions"] = [
        {
            "uc_perm_id": f"{tfn}:{pr}",
            "table_full_name": tfn,
            "principal": pr,
        }
        for tfn, pr in uc_perms_raw
    ]
    return tables


@dataclass
class PortalStorageRuntime:
    """Bundled runtime handles for Redis write-behind, RO DuckDB, idempotency, audit, and sync."""

    snapshot_path: Path
    redis: RedisClient
    outbox: WriteBehindStore
    ro_db: ReadOnlyDuckDBManager
    sink: WarehouseSink | None
    sync_worker: PlatformSyncWorker | None
    idempotency: IdempotencyGuard
    audit_store: AdminAuditStore


def _build_warehouse_sink(rt: PortalStorageRuntime) -> WarehouseSink:
    dbx = get_databricks_warehouse_config()
    if dbx["server_hostname"] and dbx["http_path"] and dbx["access_token"]:
        return DatabricksSQLWarehouseSink(
            server_hostname=dbx["server_hostname"],
            http_path=dbx["http_path"],
            access_token=dbx["access_token"],
            catalog=dbx["catalog"],
            schema=dbx["schema"],
        )
    if get_environment() != "development":
        raise ConfigError("Portal sync requires a configured Databricks warehouse and credential.")
    sink = RedisDemoWarehouseSink(rt.redis, key_prefix="portal:demo-warehouse", tables=ALL_SNAPSHOT_TABLES)
    seed_key = "portal:demo-warehouse:initialized"
    if not rt.redis.get(seed_key):
        # The singleton worker seeds the demo warehouse before consuming its first event.
        with rt.redis.pipeline() as pipe:
            for table, rows in _build_seed_tables(include_demo=is_demo_mode()).items():
                if rows:
                    pipe.hset(f"portal:demo-warehouse:{table}", mapping={str(next(iter(row.values()))): json.dumps(row) for row in rows})
            pipe.set(seed_key, "1")
            pipe.execute()
    return sink


def get_runtime(snapshot_path_override: Optional[str] = None) -> PortalStorageRuntime:
    """Return the active storage runtime, lazily initializing RO DuckDB + Redis write-behind."""
    global _RUNTIME
    target_path = Path(snapshot_path_override or get_user_data_path()).resolve()
    with _RUNTIME_LOCK:
        if _RUNTIME is not None and _RUNTIME.snapshot_path == target_path:
            return _RUNTIME

        if _RUNTIME is not None:
            _RUNTIME.ro_db.close()
            _RUNTIME = None

        redis_url = get_redis_url()
        allow_mem = True if get_environment() == "development" and not redis_url else None
        redis_client = get_redis_client(redis_url, allow_in_memory_fallback=allow_mem)

        local_fixture = isinstance(redis_client, InMemoryRedisClient) and get_environment() == "development"
        seed_tables = _build_seed_tables(include_demo=is_demo_mode()) if local_fixture else {}
        if local_fixture and not target_path.exists():
            build_snapshot_db(target_path, seed_tables, _utc_iso(), generation=0)

        ro_db = ReadOnlyDuckDBManager(target_path if target_path.is_file() else None)
        outbox = WriteBehindStore(redis_client, stream_name=OUTBOX_STREAM, overlay_prefix="portal:overlay", epoch_key="portal:cache_epoch")
        sink = InMemoryWarehouseSink(initial_tables=seed_tables) if local_fixture else None
        sync_worker = _sync_worker(redis_client, outbox, sink) if sink is not None else None
        idempotency = IdempotencyGuard(redis_client, key_prefix="portal:idemp")
        audit_store = AdminAuditStore(outbox, db_manager=ro_db, table_name="admin_audit_log")
        _RUNTIME = PortalStorageRuntime(
            snapshot_path=target_path,
            redis=redis_client,
            outbox=outbox,
            ro_db=ro_db,
            sink=sink,
            sync_worker=sync_worker,
            idempotency=idempotency,
            audit_store=audit_store,
        )
        return _RUNTIME


def _sync_worker(redis: RedisClient, outbox: WriteBehindStore, sink: WarehouseSink) -> PlatformSyncWorker:
    return PlatformSyncWorker(
        redis_client=redis, outbox=outbox, sink=sink, stream_name=outbox.stream_name,
        dlq_stream=f"{outbox.stream_name}:dlq", group_name="portal-sync-workers", consumer_name="portal-sync-worker-1",
    )


def reset_connections() -> None:
    """Close RO DuckDB connections and clear the storage runtime (for test isolation)."""
    global _RUNTIME
    with _RUNTIME_LOCK:
        if _RUNTIME is not None:
            _RUNTIME.ro_db.close()
            _RUNTIME = None


def check_readiness() -> bool:
    """Verify Redis ping and RO DuckDB snapshot health."""
    rt = get_runtime()
    if not rt.redis.ping():
        raise RuntimeError("Redis ping failed")
    if rt.ro_db.snapshot_path is None and rt.snapshot_path.is_file():
        rt.ro_db.swap_snapshot(rt.snapshot_path)
    rows = rt.ro_db.query("SELECT 1")
    if not rows or rows[0][0] != 1:
        raise RuntimeError("Read-only DuckDB readiness probe failed")
    return True


def read_table_merged(table: str) -> list[dict[str, Any]]:
    """Read a durable table by merging RO DuckDB baseline with Redis overlay."""
    pk_field = PORTAL_DURABLE_TABLES[table]
    rt = get_runtime()
    for _ in range(2):
        base_rows, generation = rt.ro_db.read_table_with_generation(table)
        try:
            return rt.outbox.read_merged(
                table,
                base_rows,
                pk_field,
                snapshot_generation=generation,
            )
        except SnapshotOutOfDate:
            if rt.snapshot_path.exists():
                rt.ro_db.swap_snapshot(rt.snapshot_path)
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Snapshot reload required; please retry.",
    )


def read_ro_table(table: str) -> list[dict[str, Any]]:
    """Read a static/reference table directly from the RO DuckDB snapshot."""
    rt = get_runtime()
    return rt.ro_db.read_table(table)


def write_upsert(
    table: str,
    row: Mapping[str, Any],
    *,
    actor: str = "",
    correlation_id: str = "",
) -> dict[str, Any]:
    """Write an upsert into Redis overlay + ``stream:pending_sync`` + ``cache_epoch``."""
    pk_field = PORTAL_DURABLE_TABLES[table]
    ordered = {pk_field: row[pk_field], **{k: v for k, v in row.items() if k != pk_field}}
    return get_runtime().outbox.write_upsert(
        table,
        pk_field,
        ordered,
        actor=actor,
        correlation_id=correlation_id,
    )


def write_delete(
    table: str,
    pk_value: Any,
    *,
    actor: str = "",
    correlation_id: str = "",
) -> dict[str, Any]:
    """Write a tombstone delete into Redis overlay + ``stream:pending_sync`` + ``cache_epoch``."""
    pk_field = PORTAL_DURABLE_TABLES[table]
    return get_runtime().outbox.write_delete(
        table,
        pk_field,
        pk_value,
        actor=actor,
        correlation_id=correlation_id,
    )


def drain_and_rebuild_snapshot(
    snapshot_path: Optional[str | Path] = None,
    tables: Optional[Sequence[str]] = None,
    *,
    force_snapshot: bool = True,
) -> dict[str, Any]:
    """Drain ``stream:pending_sync`` to warehouse and rebuild/swap the RO DuckDB snapshot."""
    rt = get_runtime()
    if rt.sync_worker is None:
        rt.sink = _build_warehouse_sink(rt)
        rt.sync_worker = _sync_worker(rt.redis, rt.outbox, rt.sink)
    drain_res = rt.sync_worker.drain_once(count=500)
    target = Path(snapshot_path or rt.snapshot_path)
    result = {"acked": drain_res.acked, "retried": drain_res.retried, "dlq": drain_res.dlq}
    if not force_snapshot and not drain_res.acked and target.is_file():
        return {**result, "generation": None}
    target_tables = list(tables or (ALL_SNAPSHOT_TABLES if get_environment() == "development" else tuple(PORTAL_DURABLE_TABLES)))
    rebuild_res = rt.sync_worker.rebuild_ro_snapshot(
        target,
        target_tables,
        duckdb_manager=rt.ro_db if target.resolve() == rt.snapshot_path else None,
    )
    return {
        **result,
        "snapshot_path": rebuild_res.snapshot_path,
        "generation": rebuild_res.generation,
        "watermark_iso": rebuild_res.watermark_iso,
        "table_counts": rebuild_res.table_counts,
        "pruned_counts": rebuild_res.pruned_counts,
    }


def _group_set(groups: Sequence[str] | None) -> set[str]:
    return {g for g in (groups or []) if g} | {"SELECT_ALL_USERS"}


def _group_placeholders(groups: list[str]) -> tuple[str, list[Any]]:
    """Build parameterized SQL ``IN (?, ...)`` placeholders for a caller's group list."""
    clean = [g for g in groups if g]
    if not clean:
        clean = ["__no_group_match__"]
    ph = ", ".join(["?"] * len(clean))
    return ph, clean


def _index_permissions() -> tuple[dict[tuple[str, str], list[str]], dict[str, int]]:
    perms = read_table_merged("portal_permissions")
    by_asset: dict[tuple[str, str], list[str]] = {}
    for p in perms:
        key = (str(p.get("asset_type") or ""), str(p.get("asset_id") or ""))
        principal = str(p.get("principal") or "")
        if principal:
            bucket = by_asset.setdefault(key, [])
            if principal not in bucket:
                bucket.append(principal)
    return by_asset, {}


def list_authorized_workspaces(
    effective_groups: list[str],
    include_discoverable: bool = False,
    pinned_ids: Optional[set[str]] = None,
) -> list[dict[str, Any]]:
    """Return Power BI workspaces authorized for ``effective_groups`` (or discoverable)."""
    pinned = pinned_ids or set()
    caller = _group_set(effective_groups)
    workspaces = read_table_merged("portal_workspaces")
    dashboards = read_table_merged("portal_dashboards")
    by_asset, _ = _index_permissions()

    db_counts: dict[str, int] = {}
    for d in dashboards:
        wid = str(d.get("workspace_id") or "")
        db_counts[wid] = db_counts.get(wid, 0) + 1

    results: list[dict[str, Any]] = []
    for w in workspaces:
        ws_id = str(w["workspace_id"])
        req_groups = by_asset.get(("workspace", ws_id), [])
        matched = [g for g in req_groups if g in caller]
        has_access = bool(matched)
        is_disc = bool(w.get("is_discoverable", True))
        if not has_access and not (include_discoverable and is_disc):
            continue
        results.append(
            {
                "workspace_id": ws_id,
                "name": str(w.get("name") or ""),
                "description": str(w.get("description") or ""),
                "domain": str(w.get("domain") or ""),
                "steward_email": str(w.get("steward_email") or ""),
                "pbi_workspace_guid": str(w.get("pbi_workspace_guid") or "") if has_access else "",
                "workspace_url": str(w.get("workspace_url") or "") if has_access else "",
                "is_discoverable": is_disc,
                "sync_source": str(w.get("sync_source") or "curated"),
                "last_synced_at": w.get("last_synced_at"),
                "has_access": has_access,
                "access_status": "granted" if has_access else "discoverable",
                "granted_via": matched,
                "required_groups": req_groups if has_access else [],
                "dashboard_count": db_counts.get(ws_id, 0),
                "is_pinned": ws_id in pinned,
            }
        )

    results.sort(key=lambda item: (not item["has_access"], item["domain"], item["name"]))
    return results


def list_authorized_dashboards(
    effective_groups: list[str],
    include_discoverable: bool = False,
    workspace_id: Optional[str] = None,
    pinned_ids: Optional[set[str]] = None,
) -> list[dict[str, Any]]:
    """Return Power BI dashboards authorized for ``effective_groups`` (or discoverable)."""
    pinned = pinned_ids or set()
    caller = _group_set(effective_groups)
    workspaces = {str(w["workspace_id"]): w for w in read_table_merged("portal_workspaces")}
    dashboards = read_table_merged("portal_dashboards")
    by_asset, _ = _index_permissions()

    results: list[dict[str, Any]] = []
    for d in dashboards:
        db_id = str(d["dashboard_id"])
        ws_id = str(d.get("workspace_id") or "")
        if workspace_id and ws_id != workspace_id:
            continue
        req_groups = by_asset.get(("dashboard", db_id), [])
        matched = [g for g in req_groups if g in caller]
        has_access = bool(matched)
        is_disc = bool(d.get("is_discoverable", True))
        if not has_access and not (include_discoverable and is_disc):
            continue
        ws = workspaces.get(ws_id)
        results.append(
            {
                "dashboard_id": db_id,
                "workspace_id": ws_id,
                "workspace_name": str(ws["name"]) if ws else None,
                "name": str(d.get("name") or ""),
                "description": str(d.get("description") or ""),
                "report_type": str(d.get("report_type") or "Report"),
                "pbi_report_guid": str(d.get("pbi_report_guid") or "") if has_access else "",
                "embed_or_deep_url": str(d.get("embed_or_deep_url") or "") if has_access else "",
                "domain": str(d.get("domain") or ""),
                "steward_email": str(d.get("steward_email") or ""),
                "refresh_cadence": str(d.get("refresh_cadence") or ""),
                "last_refreshed_at": d.get("last_refreshed_at"),
                "is_featured": bool(d.get("is_featured", False)),
                "is_discoverable": is_disc,
                "linked_tables": _parse_json_list(d.get("linked_tables")) if has_access else [],
                "tags": _parse_json_list(d.get("tags")),
                "has_access": has_access,
                "access_status": "granted" if has_access else "discoverable",
                "granted_via": matched,
                "required_groups": req_groups if has_access else [],
                "is_pinned": db_id in pinned,
            }
        )

    results.sort(key=lambda item: (not item["has_access"], not item["is_featured"], item["name"]))
    return results


def list_announcements_for_groups(effective_groups: list[str]) -> list[dict[str, Any]]:
    """Return active portal announcements whose ``target_groups`` intersect ``effective_groups``."""
    group_set = _group_set(effective_groups)
    rows = read_table_merged("portal_announcements")
    out: list[dict[str, Any]] = []
    for r in rows:
        if not bool(r.get("is_active", True)):
            continue
        targets = _parse_json_list(r.get("target_groups")) or ["SELECT_ALL_USERS"]
        if not group_set.isdisjoint(targets):
            out.append(
                {
                    "announcement_id": str(r["announcement_id"]),
                    "title": str(r.get("title") or ""),
                    "body": str(r.get("body") or ""),
                    "category": str(r.get("category") or "notice"),
                    "target_groups": targets,
                    "is_active": bool(r.get("is_active", True)),
                    "created_by": str(r.get("created_by") or ""),
                    "created_at": str(r.get("created_at") or ""),
                }
            )
    out.sort(key=lambda a: a["created_at"], reverse=True)
    return out


def get_user_preferences(user_oid: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return ``(pinned_items, recent_items)`` for ``user_oid``, capping recents at 15."""
    rows = [r for r in read_table_merged("portal_preferences") if r.get("user_oid") == user_oid]
    rows.sort(key=lambda r: str(r.get("updated_at") or ""), reverse=True)
    pins, recents = [], []
    for r in rows:
        item = {
            "asset_type": str(r["asset_type"]),
            "asset_id": str(r["asset_id"]),
            "pref_type": str(r["pref_type"]),
            "updated_at": r.get("updated_at"),
        }
        if item["pref_type"] == "pin":
            pins.append(item)
        elif item["pref_type"] == "recent":
            recents.append(item)
    return pins, recents[:15]


def upsert_preference(user_oid: str, asset_type: str, asset_id: str, pref_type: str) -> None:
    """Insert or refresh a user's pin or recent-item preference via Redis write-behind."""
    now_iso = _utc_iso()
    pref_id = f"{user_oid}:{asset_type}:{asset_id}:{pref_type}"
    write_upsert(
        "portal_preferences",
        {
            "pref_id": pref_id,
            "user_oid": user_oid,
            "asset_type": asset_type,
            "asset_id": asset_id,
            "pref_type": pref_type,
            "updated_at": now_iso,
        },
        actor=user_oid,
    )


def delete_preference(user_oid: str, asset_type: str, asset_id: str, pref_type: str) -> None:
    """Remove a specific pin or recent-item entry for ``user_oid``."""
    pref_id = f"{user_oid}:{asset_type}:{asset_id}:{pref_type}"
    write_delete("portal_preferences", pref_id, actor=user_oid)


def _user_has_asset_grant(
    asset_type: str,
    asset_id: str,
    effective_groups: Optional[list[str]],
) -> bool:
    caller = _group_set(effective_groups)
    for p in read_table_merged("portal_permissions"):
        if p.get("asset_type") == asset_type and p.get("asset_id") == asset_id:
            if str(p.get("principal") or "") in caller:
                return True
    return False


def is_portal_asset_visible(
    asset_type: str,
    asset_id: str,
    effective_groups: list[str],
    *,
    allow_discoverable: bool = True,
) -> bool:
    """Return True if a workspace or dashboard exists and is granted (or discoverable) for the caller."""
    if asset_type not in {"workspace", "dashboard"}:
        return False
    if asset_type == "workspace":
        row = next((w for w in read_table_merged("portal_workspaces") if w.get("workspace_id") == asset_id), None)
    else:
        row = next((d for d in read_table_merged("portal_dashboards") if d.get("dashboard_id") == asset_id), None)
    if not row:
        return False
    if allow_discoverable and bool(row.get("is_discoverable")):
        return True
    return _user_has_asset_grant(asset_type, asset_id, effective_groups)


def create_access_request(
    user_oid: str,
    user_email: str,
    user_name: str,
    asset_type: str,
    asset_id: str,
    justification: str,
    effective_groups: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Create a pending access request for a discoverable (or already-authorized) asset."""
    if asset_type == "workspace":
        row = next((w for w in read_table_merged("portal_workspaces") if w.get("workspace_id") == asset_id), None)
    else:
        row = next((d for d in read_table_merged("portal_dashboards") if d.get("dashboard_id") == asset_id), None)
    if not row or (not bool(row.get("is_discoverable")) and not _user_has_asset_grant(asset_type, asset_id, effective_groups)):
        raise ValueError(f"Asset '{asset_type}:{asset_id}' not found.")

    req_id = f"req-{uuid.uuid4().hex[:8]}"
    now_iso = _utc_iso()
    record = {
        "request_id": req_id,
        "user_oid": user_oid,
        "user_email": user_email,
        "user_name": user_name,
        "asset_type": asset_type,
        "asset_id": asset_id,
        "asset_name": str(row.get("name") or ""),
        "steward_email": str(row.get("steward_email") or ""),
        "justification": justification,
        "status": "pending",
        "created_at": now_iso,
        "resolved_at": None,
        "resolved_by": None,
    }
    write_upsert("access_requests", record, actor=user_email)
    return dict(record)


def list_access_requests(user_oid: Optional[str] = None) -> list[dict[str, Any]]:
    """Return access requests ordered newest first, optionally filtered to a single ``user_oid``."""
    rows = read_table_merged("access_requests")
    if user_oid:
        rows = [r for r in rows if r.get("user_oid") == user_oid]
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return [dict(r) for r in rows]


def resolve_access_request(
    request_id: str, status_val: str, actor_email: str, grant_group: Optional[str] = None
) -> Optional[dict[str, Any]]:
    """Approve or reject an access request and optionally grant a security group ``VIEW`` access."""
    existing = next((r for r in read_table_merged("access_requests") if r.get("request_id") == request_id), None)
    if not existing:
        return None
    now_iso = _utc_iso()
    updated = {
        **existing,
        "status": status_val,
        "resolved_at": now_iso,
        "resolved_by": actor_email,
    }
    write_upsert("access_requests", updated, actor=actor_email)
    if status_val == "approved" and grant_group and grant_group.strip():
        grp = grant_group.strip()
        asset_type = str(existing["asset_type"])
        asset_id = str(existing["asset_id"])
        perm_id = f"{asset_type}:{asset_id}:{grp}"
        write_upsert(
            "portal_permissions",
            {
                "perm_id": perm_id,
                "asset_type": asset_type,
                "asset_id": asset_id,
                "principal": grp,
                "privilege": "VIEW",
            },
            actor=actor_email,
        )
    return updated


def upsert_workspace(payload: dict[str, Any]) -> dict[str, Any]:
    """Create or update a curated Power BI workspace and replace its permission principals."""
    now_iso = _utc_iso()
    ws_id = payload.get("workspace_id") or f"ws-{uuid.uuid4().hex[:8]}"
    guid = payload.get("pbi_workspace_guid") or str(uuid.uuid4())
    groups = payload.get("groups") or ["SELECT_ALL_USERS"]

    existing = next((w for w in read_table_merged("portal_workspaces") if w.get("workspace_id") == ws_id), None)
    created_at = str(existing["created_at"]) if existing and existing.get("created_at") else now_iso

    write_upsert(
        "portal_workspaces",
        {
            "workspace_id": ws_id,
            "name": payload["name"],
            "description": payload["description"],
            "domain": payload["domain"],
            "steward_email": payload["steward_email"],
            "pbi_workspace_guid": guid,
            "workspace_url": payload["workspace_url"],
            "is_discoverable": bool(payload.get("is_discoverable", True)),
            "sync_source": "curated",
            "last_synced_at": now_iso,
            "created_at": created_at,
            "updated_at": now_iso,
        },
    )

    for p in read_table_merged("portal_permissions"):
        if p.get("asset_type") == "workspace" and p.get("asset_id") == ws_id:
            write_delete("portal_permissions", p["perm_id"])
    for grp in dict.fromkeys(g.strip() for g in groups if g.strip()):
        write_upsert(
            "portal_permissions",
            {
                "perm_id": f"workspace:{ws_id}:{grp}",
                "asset_type": "workspace",
                "asset_id": ws_id,
                "principal": grp,
                "privilege": "VIEW",
            },
        )

    for w in list_authorized_workspaces(groups or ["SELECT_ALL_USERS"], include_discoverable=True):
        if w["workspace_id"] == ws_id:
            return w
    return {"workspace_id": ws_id, **payload}


def delete_workspace(workspace_id: str) -> bool:
    """Delete a workspace and cascade-delete its child dashboards and ACL permissions."""
    existing = next((w for w in read_table_merged("portal_workspaces") if w.get("workspace_id") == workspace_id), None)
    if not existing:
        return False

    dash_ids = [
        str(d["dashboard_id"])
        for d in read_table_merged("portal_dashboards")
        if d.get("workspace_id") == workspace_id
    ]
    for p in read_table_merged("portal_permissions"):
        if (p.get("asset_type") == "workspace" and p.get("asset_id") == workspace_id) or (
            p.get("asset_type") == "dashboard" and p.get("asset_id") in dash_ids
        ):
            write_delete("portal_permissions", p["perm_id"])
    for did in dash_ids:
        write_delete("portal_dashboards", did)
    write_delete("portal_workspaces", workspace_id)
    return True


def upsert_dashboard(payload: dict[str, Any]) -> dict[str, Any]:
    """Create or update a curated Power BI dashboard/report and its ACL permissions."""
    now_iso = _utc_iso()
    db_id = payload.get("dashboard_id") or f"db-{uuid.uuid4().hex[:8]}"
    guid = payload.get("pbi_report_guid") or str(uuid.uuid4())
    ws_id = payload["workspace_id"]

    ws_exists = any(w.get("workspace_id") == ws_id for w in read_table_merged("portal_workspaces"))
    if not ws_exists:
        raise ValueError(f"Workspace '{ws_id}' does not exist.")

    groups = list(payload.get("groups") or [])
    if not groups:
        groups = [
            str(p["principal"])
            for p in read_table_merged("portal_permissions")
            if p.get("asset_type") == "workspace" and p.get("asset_id") == ws_id
        ] or ["SELECT_ALL_USERS"]

    existing = next((d for d in read_table_merged("portal_dashboards") if d.get("dashboard_id") == db_id), None)
    created_at = str(existing["created_at"]) if existing and existing.get("created_at") else now_iso

    write_upsert(
        "portal_dashboards",
        {
            "dashboard_id": db_id,
            "workspace_id": ws_id,
            "name": payload["name"],
            "description": payload["description"],
            "report_type": payload.get("report_type", "Report"),
            "pbi_report_guid": guid,
            "embed_or_deep_url": payload["embed_or_deep_url"],
            "domain": payload["domain"],
            "steward_email": payload["steward_email"],
            "refresh_cadence": payload.get("refresh_cadence", "Daily · 05:00 UTC"),
            "last_refreshed_at": now_iso,
            "is_featured": bool(payload.get("is_featured", False)),
            "is_discoverable": bool(payload.get("is_discoverable", True)),
            "linked_tables": json.dumps(payload.get("linked_tables") or []),
            "tags": json.dumps(payload.get("tags") or []),
            "created_at": created_at,
            "updated_at": now_iso,
        },
    )

    for p in read_table_merged("portal_permissions"):
        if p.get("asset_type") == "dashboard" and p.get("asset_id") == db_id:
            write_delete("portal_permissions", p["perm_id"])
    for grp in dict.fromkeys(g.strip() for g in groups if g.strip()):
        write_upsert(
            "portal_permissions",
            {
                "perm_id": f"dashboard:{db_id}:{grp}",
                "asset_type": "dashboard",
                "asset_id": db_id,
                "principal": grp,
                "privilege": "VIEW",
            },
        )

    for d in list_authorized_dashboards(groups or ["SELECT_ALL_USERS"], include_discoverable=True):
        if d["dashboard_id"] == db_id:
            return d
    return {"dashboard_id": db_id, **payload}


def delete_dashboard(dashboard_id: str) -> bool:
    """Delete a dashboard and its associated ACL entries. Returns False if not found."""
    existing = next((d for d in read_table_merged("portal_dashboards") if d.get("dashboard_id") == dashboard_id), None)
    if not existing:
        return False
    for p in read_table_merged("portal_permissions"):
        if p.get("asset_type") == "dashboard" and p.get("asset_id") == dashboard_id:
            write_delete("portal_permissions", p["perm_id"])
    write_delete("portal_dashboards", dashboard_id)
    return True


def create_announcement(
    title: str, body: str, category: str, target_groups: list[str], actor_email: str
) -> dict[str, Any]:
    """Persist and return a newly published active portal announcement."""
    ann_id = f"ann-{uuid.uuid4().hex[:8]}"
    now_iso = _utc_iso()
    targets = target_groups or ["SELECT_ALL_USERS"]
    write_upsert(
        "portal_announcements",
        {
            "announcement_id": ann_id,
            "title": title,
            "body": body,
            "category": category,
            "target_groups": json.dumps(targets),
            "is_active": True,
            "created_by": actor_email,
            "created_at": now_iso,
        },
        actor=actor_email,
    )
    return {
        "announcement_id": ann_id,
        "title": title,
        "body": body,
        "category": category,
        "target_groups": targets,
        "is_active": True,
        "created_by": actor_email,
        "created_at": now_iso,
    }


def delete_announcement(announcement_id: str) -> bool:
    """Delete an announcement by ID. Returns True if deleted, False if not found."""
    existing = next(
        (a for a in read_table_merged("portal_announcements") if a.get("announcement_id") == announcement_id),
        None,
    )
    if not existing:
        return False
    write_delete("portal_announcements", announcement_id)
    return True


def list_all_known_groups() -> list[str]:
    """Return sorted distinct security group names from defaults and ``portal_permissions``."""
    base = {
        "finance_group",
        "research_group",
        "hr_group",
        "it_group",
        "admin_group",
        "mock_admin_group",
        "all_employees",
        "SELECT_ALL_USERS",
    }
    for p in read_table_merged("portal_permissions"):
        if p.get("principal"):
            base.add(str(p["principal"]))
    return sorted(base)


def get_user_theme_mode(user_oid: str) -> Optional[str]:
    """Return the persisted ``theme_mode`` for ``user_oid``, or ``None``."""
    row = next((r for r in read_table_merged("user_settings") if r.get("user_oid") == user_oid), None)
    return str(row["theme_mode"]) if row and row.get("theme_mode") else None


def set_user_theme_mode(user_oid: str, theme_mode: str) -> str:
    """Persist ``theme_mode`` for ``user_oid`` via Redis write-behind and return normalized mode."""
    normalized = theme_mode.strip().lower()
    if normalized not in {"system", "light", "dark"}:
        raise ValueError("theme_mode must be 'system', 'light', or 'dark'.")
    now_iso = _utc_iso()
    write_upsert(
        "user_settings",
        {
            "user_oid": user_oid,
            "theme_mode": normalized,
            "updated_at": now_iso,
        },
        actor=user_oid,
    )
    return normalized


def get_pending_sync_depth() -> int:
    """Return pending write-behind stream depth in ``stream:pending_sync``."""
    rt = get_runtime()
    return int(rt.redis.xlen(rt.outbox.stream_name))


def get_portal_status_metrics() -> dict[str, Any]:
    """Return operational metrics and latest sync timestamp for ``GET /api/v1/admin/status``."""
    rt = get_runtime()
    check_readiness()
    workspaces = read_table_merged("portal_workspaces")
    dashboards = read_table_merged("portal_dashboards")
    access_reqs = read_table_merged("access_requests")
    brands = read_table_merged("brand_profiles")

    pending_reqs = sum(1 for r in access_reqs if r.get("status") == "pending")
    sync_times = [str(w["last_synced_at"]) for w in workspaces if w.get("last_synced_at")]
    active_brands = [b for b in brands if b.get("is_active")]
    active_brands.sort(key=lambda b: int(b["version"]), reverse=True)

    return {
        "last_successful_sync_at": max(sync_times) if sync_times else None,
        "metrics": {
            "workspaces_count": len(workspaces),
            "dashboards_count": len(dashboards),
            "pending_access_requests": pending_reqs,
            "pending_sync_queue": get_pending_sync_depth(),
            "cache_epoch": rt.outbox.get_cache_epoch(),
            "active_brand_version": int(active_brands[0]["version"]) if active_brands else 1,
        },
    }


__all__ = [
    "ALL_SNAPSHOT_TABLES",
    "DEFAULT_COMPANY_NAME",
    "DEFAULT_LOGO_ALT_EN",
    "DEFAULT_LOGO_ALT_FR",
    "DEFAULT_LOGO_URL",
    "DEFAULT_THEME_MODE",
    "DEMO_UC_TABLES",
    "PORTAL_DURABLE_TABLES",
    "PortalStorageRuntime",
    "_group_placeholders",
    "_utc_iso",
    "_utc_now",
    "check_readiness",
    "create_access_request",
    "create_announcement",
    "delete_announcement",
    "delete_dashboard",
    "delete_preference",
    "delete_workspace",
    "drain_and_rebuild_snapshot",
    "get_pending_sync_depth",
    "get_portal_status_metrics",
    "get_runtime",
    "get_user_preferences",
    "get_user_theme_mode",
    "is_portal_asset_visible",
    "list_access_requests",
    "list_all_known_groups",
    "list_announcements_for_groups",
    "list_authorized_dashboards",
    "list_authorized_workspaces",
    "read_ro_table",
    "read_table_merged",
    "reset_connections",
    "resolve_access_request",
    "set_user_theme_mode",
    "upsert_dashboard",
    "upsert_preference",
    "upsert_workspace",
    "write_delete",
    "write_upsert",
]
