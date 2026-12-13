"""Seed fixtures for Data Portal DuckDB snapshots and development demo tables."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from platform_core.preferences import THEME_PREFERENCES_TABLE
from platform_ui.tokens import DEFAULT_DARK_TOKENS, DEFAULT_LIGHT_TOKENS

DEFAULT_COMPANY_NAME = "Data Platform"
DEFAULT_LOGO_URL = "/logo-mark.svg"
DEFAULT_LOGO_ALT_EN = "Company logo"
DEFAULT_LOGO_ALT_FR = "Logo de l'entreprise"
DEFAULT_THEME_MODE = "system"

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


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: datetime | None = None) -> str:
    val = dt or _utc_now()
    if val.tzinfo is None:
        val = val.replace(tzinfo=timezone.utc)
    return val.isoformat().replace("+00:00", "Z")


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
