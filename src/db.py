"""DuckDB persistence layer, schema initialization, seed data, and push-down RBAC queries."""
from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import duckdb

from src.config import get_user_data_path, is_demo_mode

# DuckDB connections are not safe for concurrent multi-threaded execution without external
# synchronization; serialize all reads/writes with a re-entrant lock per process.
_DB_LOCK = threading.RLock()
_CONNECTIONS: dict[str, duckdb.DuckDBPyConnection] = {}
_INITIALIZED_PATHS: set[str] = set()


def _utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def _utc_iso(dt: Optional[datetime] = None) -> str:
    """Format a datetime (default: now UTC) as an ISO-8601 string with a trailing ``Z``."""
    val = dt or _utc_now()
    if val.tzinfo is None:
        val = val.replace(tzinfo=timezone.utc)
    return val.isoformat().replace("+00:00", "Z")


def get_connection(db_path: Optional[str] = None) -> duckdb.DuckDBPyConnection:
    """Return a thread-safe singleton DuckDB connection for ``db_path`` (or ``USER_DATA_PATH``).

    Lazily creates parent directories, opens the DuckDB file (and its WAL), and ensures
    the ``user_data`` schema and initial seed data exist on first access per path.
    """
    path = db_path or get_user_data_path()
    with _DB_LOCK:
        conn = _CONNECTIONS.get(path)
        if conn is None:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            conn = duckdb.connect(path)
            _CONNECTIONS[path] = conn
        if path not in _INITIALIZED_PATHS:
            _init_schema_and_seed(conn)
            _INITIALIZED_PATHS.add(path)
        return conn


def reset_connections() -> None:
    """Close and clear all cached DuckDB connections and initialization flags (for test isolation)."""
    with _DB_LOCK:
        for conn in _CONNECTIONS.values():
            try:
                conn.close()
            except Exception:
                pass
        _CONNECTIONS.clear()
        _INITIALIZED_PATHS.clear()


def _init_schema_and_seed(conn: duckdb.DuckDBPyConnection) -> None:
    """Create ``user_data`` schema tables if absent and seed initial catalog data when empty."""
    conn.execute("CREATE SCHEMA IF NOT EXISTS user_data")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_data.portal_workspaces (
            workspace_id       VARCHAR PRIMARY KEY,
            name               VARCHAR NOT NULL,
            description        VARCHAR NOT NULL,
            domain             VARCHAR NOT NULL,
            steward_email      VARCHAR NOT NULL,
            pbi_workspace_guid VARCHAR NOT NULL,
            workspace_url      VARCHAR NOT NULL,
            is_discoverable    BOOLEAN DEFAULT TRUE,
            sync_source        VARCHAR DEFAULT 'curated',
            last_synced_at     VARCHAR,
            created_at         VARCHAR NOT NULL,
            updated_at         VARCHAR NOT NULL
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_data.portal_dashboards (
            dashboard_id       VARCHAR PRIMARY KEY,
            workspace_id       VARCHAR NOT NULL,
            name               VARCHAR NOT NULL,
            description        VARCHAR NOT NULL,
            report_type        VARCHAR NOT NULL,
            pbi_report_guid    VARCHAR NOT NULL,
            embed_or_deep_url  VARCHAR NOT NULL,
            domain             VARCHAR NOT NULL,
            steward_email      VARCHAR NOT NULL,
            refresh_cadence    VARCHAR NOT NULL,
            last_refreshed_at  VARCHAR,
            is_featured        BOOLEAN DEFAULT FALSE,
            is_discoverable    BOOLEAN DEFAULT TRUE,
            linked_tables      VARCHAR NOT NULL,
            tags               VARCHAR NOT NULL,
            created_at         VARCHAR NOT NULL,
            updated_at         VARCHAR NOT NULL
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_data.portal_permissions (
            asset_type         VARCHAR NOT NULL,
            asset_id           VARCHAR NOT NULL,
            principal          VARCHAR NOT NULL,
            privilege          VARCHAR NOT NULL DEFAULT 'VIEW',
            PRIMARY KEY (asset_type, asset_id, principal)
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_data.portal_announcements (
            announcement_id    VARCHAR PRIMARY KEY,
            title              VARCHAR NOT NULL,
            body               VARCHAR NOT NULL,
            category           VARCHAR NOT NULL,
            target_groups      VARCHAR NOT NULL,
            is_active          BOOLEAN DEFAULT TRUE,
            created_by         VARCHAR NOT NULL,
            created_at         VARCHAR NOT NULL
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_data.portal_preferences (
            user_oid           VARCHAR NOT NULL,
            asset_type         VARCHAR NOT NULL,
            asset_id           VARCHAR NOT NULL,
            pref_type          VARCHAR NOT NULL,
            updated_at         VARCHAR NOT NULL,
            PRIMARY KEY (user_oid, asset_type, asset_id, pref_type)
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_data.access_requests (
            request_id         VARCHAR PRIMARY KEY,
            user_oid           VARCHAR NOT NULL,
            user_email         VARCHAR NOT NULL,
            user_name          VARCHAR NOT NULL,
            asset_type         VARCHAR NOT NULL,
            asset_id           VARCHAR NOT NULL,
            asset_name         VARCHAR NOT NULL,
            steward_email      VARCHAR NOT NULL,
            justification      VARCHAR NOT NULL,
            status             VARCHAR NOT NULL,
            created_at         VARCHAR NOT NULL,
            resolved_at        VARCHAR,
            resolved_by        VARCHAR
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_data.portal_events (
            event_id           VARCHAR PRIMARY KEY,
            user_oid           VARCHAR NOT NULL,
            user_email         VARCHAR NOT NULL,
            department         VARCHAR NOT NULL,
            user_groups        VARCHAR NOT NULL,
            event_type         VARCHAR NOT NULL,
            asset_type         VARCHAR,
            asset_id           VARCHAR,
            query_text         VARCHAR,
            results_count      INTEGER,
            timestamp          TIMESTAMP NOT NULL
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_data.pending_sync (
            sync_id            VARCHAR PRIMARY KEY,
            entity_type        VARCHAR NOT NULL,
            entity_id          VARCHAR NOT NULL,
            payload_json       VARCHAR NOT NULL,
            status             VARCHAR NOT NULL DEFAULT 'pending',
            created_at         VARCHAR NOT NULL,
            created_by         VARCHAR NOT NULL
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_data.demo_uc_tables (
            full_name          VARCHAR PRIMARY KEY,
            catalog_name       VARCHAR NOT NULL,
            schema_name        VARCHAR NOT NULL,
            table_name         VARCHAR NOT NULL,
            table_description  VARCHAR NOT NULL,
            table_type         VARCHAR NOT NULL,
            dq_score           VARCHAR NOT NULL,
            dq_status          VARCHAR NOT NULL,
            steward_email      VARCHAR NOT NULL,
            domain             VARCHAR NOT NULL,
            updated_at         VARCHAR NOT NULL
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_data.demo_uc_columns (
            table_full_name    VARCHAR NOT NULL,
            column_name        VARCHAR NOT NULL,
            data_type          VARCHAR NOT NULL,
            description        VARCHAR NOT NULL,
            PRIMARY KEY (table_full_name, column_name)
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_data.demo_uc_permissions (
            table_full_name    VARCHAR NOT NULL,
            principal          VARCHAR NOT NULL,
            PRIMARY KEY (table_full_name, principal)
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_data.brand_profiles (
            version            INTEGER PRIMARY KEY,
            company_name       VARCHAR NOT NULL,
            logo_url           VARCHAR NOT NULL,
            logo_alt_en        VARCHAR NOT NULL,
            logo_alt_fr        VARCHAR NOT NULL,
            default_theme_mode VARCHAR NOT NULL DEFAULT 'system',
            light_tokens_json  VARCHAR NOT NULL,
            dark_tokens_json   VARCHAR NOT NULL,
            is_active          BOOLEAN NOT NULL DEFAULT FALSE,
            published_by       VARCHAR NOT NULL,
            published_at       VARCHAR NOT NULL
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_data.brand_logos (
            asset_id           VARCHAR PRIMARY KEY,
            content_type       VARCHAR NOT NULL,
            data               BLOB NOT NULL,
            alt_en             VARCHAR NOT NULL,
            alt_fr             VARCHAR NOT NULL,
            uploaded_by        VARCHAR NOT NULL,
            created_at         VARCHAR NOT NULL
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_data.user_settings (
            user_oid           VARCHAR PRIMARY KEY,
            theme_mode         VARCHAR NOT NULL DEFAULT 'system',
            updated_at         VARCHAR NOT NULL
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_data.admin_audit_log (
            event_id           VARCHAR PRIMARY KEY,
            correlation_id     VARCHAR NOT NULL,
            service            VARCHAR NOT NULL,
            environment        VARCHAR NOT NULL,
            actor_email        VARCHAR NOT NULL,
            actor_role         VARCHAR NOT NULL,
            action             VARCHAR NOT NULL,
            resource           VARCHAR NOT NULL,
            outcome            VARCHAR NOT NULL,
            created_at         VARCHAR NOT NULL,
            details_json       VARCHAR NOT NULL
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_data.admin_idempotency (
            idempotency_key    VARCHAR NOT NULL,
            actor_oid          VARCHAR NOT NULL,
            action             VARCHAR NOT NULL,
            request_hash       VARCHAR NOT NULL,
            status_code        INTEGER NOT NULL,
            response_json      VARCHAR NOT NULL,
            created_at         VARCHAR NOT NULL,
            PRIMARY KEY (idempotency_key, actor_oid, action)
        )
        """
    )

    brand_count = conn.execute("SELECT COUNT(*) FROM user_data.brand_profiles").fetchone()[0]
    if brand_count == 0:
        from src.services.branding import (
            DEFAULT_COMPANY_NAME,
            DEFAULT_DARK_TOKENS,
            DEFAULT_LIGHT_TOKENS,
            DEFAULT_LOGO_ALT_EN,
            DEFAULT_LOGO_ALT_FR,
            DEFAULT_LOGO_URL,
            DEFAULT_THEME_MODE,
        )

        conn.execute(
            """
            INSERT INTO user_data.brand_profiles
            VALUES (1, ?, ?, ?, ?, ?, ?, ?, TRUE, 'system', ?)
            """,
            [
                DEFAULT_COMPANY_NAME,
                DEFAULT_LOGO_URL,
                DEFAULT_LOGO_ALT_EN,
                DEFAULT_LOGO_ALT_FR,
                DEFAULT_THEME_MODE,
                json.dumps(DEFAULT_LIGHT_TOKENS),
                json.dumps(DEFAULT_DARK_TOKENS),
                _utc_iso(),
            ],
        )

    if is_demo_mode():
        count_ws = conn.execute("SELECT COUNT(*) FROM user_data.portal_workspaces").fetchone()[0]
        if count_ws == 0:
            _seed_initial_data(conn)
        else:
            _refresh_user_facing_notices(conn)


def _refresh_user_facing_notices(conn: duckdb.DuckDBPyConnection) -> None:
    """Keep seeded notices aligned with non-technical user-facing copy on existing DBs."""
    conn.execute(
        """
        UPDATE user_data.portal_announcements
        SET title = ?, body = ?
        WHERE announcement_id = ?
        """,
        [
            "Weekly business definitions verified",
            "All grant, research, workforce, and operational metric definitions in the Data Dictionary are up to date for this week's reporting cycle.",
            "ann-uc-sync",
        ],
    )
    conn.execute(
        """
        UPDATE user_data.portal_announcements
        SET title = ?, body = ?
        WHERE announcement_id = ?
        """,
        [
            "Updated Research Portfolio & Grant Awards lineage",
            "Research and Finance teams can now explore grant award, encumbrance, and application definitions directly from the dashboard cards.",
            "ann-grants-v2",
        ],
    )
    conn.execute(
        """
        UPDATE user_data.portal_announcements
        SET title = ?, body = ?
        WHERE announcement_id = ?
        """,
        [
            "Fiscal close & grant reporting schedule",
            "Grant Budget & Encumbrance Variance reports refresh every two hours throughout the five-day fiscal close window.",
            "ann-q4-close",
        ],
    )


def _seed_initial_data(conn: duckdb.DuckDBPyConnection) -> None:
    """Populate initial demo workspaces, dashboards, RBAC permissions, UC tables, and 14 days of events."""
    now = _utc_now()
    now_iso = _utc_iso(now)
    synced_iso = _utc_iso(now - timedelta(hours=2))

    workspaces = [
        (
            "ws-enterprise-kpis",
            "Enterprise Pulse & Core KPIs",
            "Organization-wide executive scorecards, OKR tracking, and operational benchmarks accessible to all employees.",
            "Enterprise",
            "data.steward@research-org.ca",
            "8c1f2e10-4b2a-491d-9c01-111111111101",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111101",
            True,
            "hybrid_pbi_api",
            synced_iso,
            now_iso,
            now_iso,
        ),
        (
            "ws-finance-treasury",
            "Finance & Grant Administration",
            "Grant awards, fiscal budget periods, encumbrances, fund balances, and general ledger reporting.",
            "Finance",
            "finance.steward@research-org.ca",
            "8c1f2e10-4b2a-491d-9c01-111111111102",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111102",
            True,
            "hybrid_pbi_api",
            synced_iso,
            now_iso,
            now_iso,
        ),
        (
            "ws-rnd-telemetry",
            "Research & Experimentation",
            "Research project portfolio, grant applications, experiment runs, and peer-reviewed publications.",
            "Research",
            "research.steward@research-org.ca",
            "8c1f2e10-4b2a-491d-9c01-111111111103",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111103",
            True,
            "hybrid_pbi_api",
            synced_iso,
            now_iso,
            now_iso,
        ),
        (
            "ws-people-culture",
            "People & Culture (Confidential HR)",
            "Workforce headcount, approved positions, compensation band equity, and leave tracking.",
            "HR",
            "hr.steward@research-org.ca",
            "8c1f2e10-4b2a-491d-9c01-111111111104",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111104",
            True,
            "curated",
            synced_iso,
            now_iso,
            now_iso,
        ),
        (
            "ws-platform-finops",
            "Platform FinOps & Reliability",
            "Cloud compute resource inventory, ETL pipeline health, systems inventory, and catalog sync logs.",
            "IT",
            "it.steward@research-org.ca",
            "8c1f2e10-4b2a-491d-9c01-111111111105",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111105",
            False,
            "hybrid_pbi_api",
            synced_iso,
            now_iso,
            now_iso,
        ),
    ]
    conn.executemany(
        """
        INSERT INTO user_data.portal_workspaces VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        workspaces,
    )

    ws_perms = [
        ("workspace", "ws-enterprise-kpis", "SELECT_ALL_USERS", "VIEW"),
        ("workspace", "ws-finance-treasury", "finance_group", "VIEW"),
        ("workspace", "ws-finance-treasury", "admin_group", "ADMIN"),
        ("workspace", "ws-rnd-telemetry", "research_group", "VIEW"),
        ("workspace", "ws-rnd-telemetry", "admin_group", "ADMIN"),
        ("workspace", "ws-people-culture", "hr_group", "VIEW"),
        ("workspace", "ws-people-culture", "admin_group", "ADMIN"),
        ("workspace", "ws-platform-finops", "it_group", "VIEW"),
        ("workspace", "ws-platform-finops", "admin_group", "ADMIN"),
    ]

    dashboards = [
        (
            "db-company-okr",
            "ws-enterprise-kpis",
            "Quarterly Organization OKR & Health Scorecard",
            "Cross-functional organizational units, research disciplines, and core benchmarks.",
            "Dashboard",
            "9f01a001-1111-4000-8000-000000000001",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111101/reports/9f01a001-1111-4000-8000-000000000001",
            "Enterprise",
            "data.steward@research-org.ca",
            "Hourly · Top of hour",
            _utc_iso(now - timedelta(minutes=35)),
            True,
            True,
            json.dumps(["research_org.hr.organizational_units", "research_org.research.research_areas"]),
            json.dumps(["OKR", "Executive", "Organization"]),
            now_iso,
            now_iso,
        ),
        (
            "db-data-catalog-adoption",
            "ws-enterprise-kpis",
            "Data Governance & Catalog Coverage",
            "Tracks Unity Catalog table documentation completeness, governance policies, and IT service catalog coverage.",
            "Report",
            "9f01a001-1111-4000-8000-000000000002",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111101/reports/9f01a001-1111-4000-8000-000000000002",
            "Enterprise",
            "data.steward@research-org.ca",
            "Daily · 04:30 UTC",
            _utc_iso(now - timedelta(hours=3)),
            False,
            True,
            json.dumps(["research_org.it.data_governance_policies", "research_org.it.service_catalog"]),
            json.dumps(["Governance", "Stewardship", "Quality"]),
            now_iso,
            now_iso,
        ),
        (
            "db-budget-variance",
            "ws-finance-treasury",
            "Grant Budget & Encumbrance Variance",
            "Grant awards vs. fiscal budget period allocations and committed purchase order encumbrances.",
            "Report",
            "9f01a001-1111-4000-8000-000000000003",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111102/reports/9f01a001-1111-4000-8000-000000000003",
            "Finance",
            "finance.steward@research-org.ca",
            "Daily · 05:00 UTC",
            _utc_iso(now - timedelta(hours=4)),
            True,
            True,
            json.dumps([
                "research_org.finance.grant_awards",
                "research_org.finance.budget_periods",
                "research_org.finance.encumbrances",
            ]),
            json.dumps(["Grants", "Budget", "Encumbrances", "Finance"]),
            now_iso,
            now_iso,
        ),
        (
            "db-treasury-cashflow",
            "ws-finance-treasury",
            "Fund Balances & General Ledger Monitor",
            "Running fund balances by cost center, manual journal entries, and chart of accounts mapping.",
            "Report",
            "9f01a001-1111-4000-8000-000000000004",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111102/reports/9f01a001-1111-4000-8000-000000000004",
            "Finance",
            "finance.steward@research-org.ca",
            "Daily · 06:00 UTC",
            _utc_iso(now - timedelta(hours=6)),
            False,
            True,
            json.dumps([
                "research_org.finance.fund_balances",
                "research_org.finance.journal_entries",
                "research_org.finance.account_codes",
            ]),
            json.dumps(["Treasury", "Funds", "Journal Entries"]),
            now_iso,
            now_iso,
        ),
        (
            "db-research-portfolio",
            "ws-rnd-telemetry",
            "Research Portfolio & Grant Applications",
            "Active and completed research projects paired with funding agency grant applications.",
            "Report",
            "9f01a001-1111-4000-8000-000000000005",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111103/reports/9f01a001-1111-4000-8000-000000000005",
            "Research",
            "research.steward@research-org.ca",
            "Daily · 04:00 UTC",
            _utc_iso(now - timedelta(hours=2)),
            True,
            True,
            json.dumps([
                "research_org.research.research_projects",
                "research_org.research.grant_applications",
            ]),
            json.dumps(["Research", "Grants", "Portfolio"]),
            now_iso,
            now_iso,
        ),
        (
            "db-experiment-velocity",
            "ws-rnd-telemetry",
            "Experiment Runs & Publication Outputs",
            "Experiment run throughput, scientific outputs, and peer-reviewed publication tracking.",
            "Report",
            "9f01a001-1111-4000-8000-000000000006",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111103/reports/9f01a001-1111-4000-8000-000000000006",
            "Research",
            "research.steward@research-org.ca",
            "Every 4 hours",
            _utc_iso(now - timedelta(hours=1)),
            False,
            True,
            json.dumps([
                "research_org.research.experiment_runs",
                "research_org.research.publications",
            ]),
            json.dumps(["Experiments", "Publications", "Research"]),
            now_iso,
            now_iso,
        ),
        (
            "db-workforce-headcount",
            "ws-people-culture",
            "Workforce Headcount & Positions",
            "Active employee roster, approved positions, and FTE allocations across departments.",
            "Report",
            "9f01a001-1111-4000-8000-000000000007",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111104/reports/9f01a001-1111-4000-8000-000000000007",
            "HR",
            "hr.steward@research-org.ca",
            "Daily · 05:30 UTC",
            _utc_iso(now - timedelta(hours=5)),
            True,
            True,
            json.dumps(["research_org.hr.employees", "research_org.hr.positions"]),
            json.dumps(["Headcount", "FTE", "Employees", "HR"]),
            now_iso,
            now_iso,
        ),
        (
            "db-compensation-equity",
            "ws-people-culture",
            "Compensation Bands & Leave Tracking",
            "Salary band distribution, classification midpoints, and annual or special leave requests.",
            "Report",
            "9f01a001-1111-4000-8000-000000000008",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111104/reports/9f01a001-1111-4000-8000-000000000008",
            "HR",
            "hr.steward@research-org.ca",
            "Weekly · Mon 06:00 UTC",
            _utc_iso(now - timedelta(days=2)),
            False,
            True,
            json.dumps(["research_org.hr.compensation_bands", "research_org.hr.leave_requests"]),
            json.dumps(["Compensation", "Bands", "Leave", "Confidential"]),
            now_iso,
            now_iso,
        ),
        (
            "db-databricks-finops",
            "ws-platform-finops",
            "Cloud Resources & ETL Pipeline FinOps",
            "Cloud compute inventory, cost attribution, and ETL integration pipeline SLAs.",
            "Report",
            "9f01a001-1111-4000-8000-000000000009",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111105/reports/9f01a001-1111-4000-8000-000000000009",
            "IT",
            "it.steward@research-org.ca",
            "Daily · 03:30 UTC",
            _utc_iso(now - timedelta(hours=7)),
            False,
            False,
            json.dumps(["research_org.it.cloud_resources", "research_org.it.etl_pipelines"]),
            json.dumps(["FinOps", "Cloud", "ETL", "Kubernetes"]),
            now_iso,
            now_iso,
        ),
        (
            "db-platform-operations",
            "ws-platform-finops",
            "Systems Inventory & Catalog Sync Health",
            "IT systems inventory, infrastructure readiness, and Data Catalog synchronization logs.",
            "Report",
            "9f01a001-1111-4000-8000-000000000010",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111105/reports/9f01a001-1111-4000-8000-000000000010",
            "IT",
            "it.steward@research-org.ca",
            "Daily · 04:00 UTC",
            _utc_iso(now - timedelta(hours=4)),
            False,
            False,
            json.dumps(["research_org.it.systems_inventory", "research_org.it.data_catalog_sync_log"]),
            json.dumps(["Systems", "Operations", "Sync"]),
            now_iso,
            now_iso,
        ),
    ]
    conn.executemany(
        """
        INSERT INTO user_data.portal_dashboards VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        dashboards,
    )

    db_perms = [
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
    conn.executemany(
        "INSERT INTO user_data.portal_permissions VALUES (?, ?, ?, ?)",
        ws_perms + db_perms,
    )

    uc_tables = [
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
    conn.executemany(
        "INSERT INTO user_data.demo_uc_tables VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        uc_tables,
    )

    uc_cols = [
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
    conn.executemany("INSERT INTO user_data.demo_uc_columns VALUES (?, ?, ?, ?)", uc_cols)

    uc_perms = [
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
    conn.executemany("INSERT INTO user_data.demo_uc_permissions VALUES (?, ?)", uc_perms)

    announcements = [
        (
            "ann-uc-sync",
            "Weekly business definitions verified",
            "All grant, research, workforce, and operational metric definitions in the Data Dictionary are up to date for this week's reporting cycle.",
            "notice",
            json.dumps(["SELECT_ALL_USERS"]),
            True,
            "admin@research-org.ca",
            _utc_iso(now - timedelta(hours=5)),
        ),
        (
            "ann-grants-v2",
            "Updated Research Portfolio & Grant Awards lineage",
            "Research and Finance teams can now explore grant award, encumbrance, and application definitions directly from the dashboard cards.",
            "release",
            json.dumps(["research_group", "finance_group", "admin_group"]),
            True,
            "research.steward@research-org.ca",
            _utc_iso(now - timedelta(days=1)),
        ),
        (
            "ann-q4-close",
            "Fiscal close & grant reporting schedule",
            "Grant Budget & Encumbrance Variance reports refresh every two hours throughout the five-day fiscal close window.",
            "maintenance",
            json.dumps(["finance_group", "admin_group"]),
            True,
            "finance.steward@research-org.ca",
            _utc_iso(now - timedelta(days=2)),
        ),
    ]
    conn.executemany(
        "INSERT INTO user_data.portal_announcements VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        announcements,
    )

    # Default pins for finance and admin personas so initial shelf looks alive
    prefs = [
        ("mock-oid-finance", "dashboard", "db-budget-variance", "pin", now_iso),
        ("mock-oid-finance", "dashboard", "db-treasury-cashflow", "pin", now_iso),
        ("mock-oid-finance", "table", "research_org.finance.encumbrances", "pin", now_iso),
        ("mock-oid-admin", "dashboard", "db-company-okr", "pin", now_iso),
        ("mock-oid-admin", "dashboard", "db-budget-variance", "pin", now_iso),
        ("mock-oid-admin", "table", "research_org.finance.grant_awards", "pin", now_iso),
    ]
    conn.executemany("INSERT INTO user_data.portal_preferences VALUES (?, ?, ?, ?, ?)", prefs)

    access_reqs = [
        (
            "req-seed-01",
            "mock-oid-research",
            "research.user@research-org.ca",
            "Research Scientist",
            "workspace",
            "ws-finance-treasury",
            "Finance & Grant Administration",
            "finance.steward@research-org.ca",
            "Need read access to Grant Budget & Encumbrance Variance report for quarterly grant reconciliation.",
            "pending",
            _utc_iso(now - timedelta(hours=8)),
            None,
            None,
        ),
    ]
    conn.executemany(
        "INSERT INTO user_data.access_requests VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        access_reqs,
    )

    # Seed realistic historical utilization events over 14 days
    sample_events = []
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
                sample_events.append((
                    str(uuid.uuid4()),
                    actor[0],
                    actor[1],
                    actor[2],
                    json.dumps(actor[3]),
                    asset[2],
                    asset[0],
                    asset[1],
                    None,
                    None,
                    (ts_base - timedelta(hours=idx)).replace(tzinfo=None),
                ))
        # Search events including recurring zero-result gaps
        if day_offset % 3 == 0:
            sample_events.append((
                str(uuid.uuid4()),
                "mock-oid-research",
                "research.user@research-org.ca",
                "Research",
                json.dumps(["research_group", "all_employees", "SELECT_ALL_USERS"]),
                "search",
                None,
                None,
                "animal_ethics_waiver",
                0,
                (ts_base - timedelta(hours=2)).replace(tzinfo=None),
            ))
        if day_offset % 4 == 0:
            sample_events.append((
                str(uuid.uuid4()),
                "mock-oid-finance",
                "finance.user@research-org.ca",
                "Finance",
                json.dumps(["finance_group", "all_employees", "SELECT_ALL_USERS"]),
                "search",
                None,
                None,
                "carbon_footprint_2026",
                0,
                (ts_base - timedelta(hours=3)).replace(tzinfo=None),
            ))
        sample_events.append((
            str(uuid.uuid4()),
            "mock-oid-finance",
            "finance.user@research-org.ca",
            "Finance",
            json.dumps(["finance_group", "all_employees", "SELECT_ALL_USERS"]),
            "search",
            None,
            None,
            "grant_awards",
            3,
            (ts_base - timedelta(hours=1)).replace(tzinfo=None),
        ))

    conn.executemany(
        "INSERT INTO user_data.portal_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        sample_events,
    )


def _group_placeholders(groups: list[str]) -> tuple[str, list[Any]]:
    """Build parameterized SQL ``IN (?, ...)`` placeholders for a caller's group list.

    When ``groups`` is empty, injects a non-matching sentinel (``__no_group_match__``)
    so the SQL ``IN (...)`` clause remains syntactically valid while matching only
    ``SELECT_ALL_USERS`` grants.
    """
    clean = [g for g in groups if g]
    if not clean:
        clean = ["__no_group_match__"]
    ph = ", ".join(["?"] * len(clean))
    return ph, clean


def list_authorized_workspaces(
    effective_groups: list[str],
    include_discoverable: bool = False,
    pinned_ids: Optional[set[str]] = None,
) -> list[dict[str, Any]]:
    """Return Power BI workspaces authorized via SQL push-down RBAC.

    RBAC invariant: authorization is evaluated inside DuckDB using the ``user_grants``
    CTE against ``effective_groups`` or ``SELECT_ALL_USERS``. Locked workspaces are
    only returned when ``include_discoverable=True`` AND ``w.is_discoverable=True``.
    """
    conn = get_connection()
    ph, params = _group_placeholders(effective_groups)
    pinned = pinned_ids or set()
    with _DB_LOCK:
        rows = conn.execute(
            f"""
            WITH all_perms AS (
                SELECT asset_id, LIST(DISTINCT principal) AS req_groups
                FROM user_data.portal_permissions
                WHERE asset_type = 'workspace'
                GROUP BY asset_id
            ),
            user_grants AS (
                SELECT asset_id, LIST(DISTINCT principal) AS matched_groups
                FROM user_data.portal_permissions
                WHERE asset_type = 'workspace'
                  AND (principal IN ({ph}) OR principal = 'SELECT_ALL_USERS')
                GROUP BY asset_id
            ),
            db_counts AS (
                SELECT workspace_id, COUNT(*) AS cnt
                FROM user_data.portal_dashboards
                GROUP BY workspace_id
            )
            SELECT
                w.workspace_id,
                w.name,
                w.description,
                w.domain,
                w.steward_email,
                w.pbi_workspace_guid,
                w.workspace_url,
                w.is_discoverable,
                w.sync_source,
                w.last_synced_at,
                (ug.asset_id IS NOT NULL) AS has_access,
                COALESCE(ug.matched_groups, []) AS granted_via,
                COALESCE(ap.req_groups, []) AS required_groups,
                COALESCE(dc.cnt, 0) AS dashboard_count
            FROM user_data.portal_workspaces w
            LEFT JOIN user_grants ug ON w.workspace_id = ug.asset_id
            LEFT JOIN all_perms ap ON w.workspace_id = ap.asset_id
            LEFT JOIN db_counts dc ON w.workspace_id = dc.workspace_id
            WHERE (ug.asset_id IS NOT NULL)
               OR (? = TRUE AND w.is_discoverable = TRUE)
            ORDER BY has_access DESC, w.domain, w.name
            """,
            params + [include_discoverable],
        ).fetchall()

    results = []
    for r in rows:
        has_access = bool(r[10])
        results.append(
            {
                "workspace_id": r[0],
                "name": r[1],
                "description": r[2],
                "domain": r[3],
                "steward_email": r[4],
                "pbi_workspace_guid": r[5] if has_access else "",
                "workspace_url": r[6] if has_access else "",
                "is_discoverable": bool(r[7]),
                "sync_source": r[8],
                "last_synced_at": r[9],
                "has_access": has_access,
                "access_status": "granted" if has_access else "discoverable",
                "granted_via": list(r[11] or []),
                "required_groups": list(r[12] or []) if has_access else [],
                "dashboard_count": int(r[13] or 0),
                "is_pinned": r[0] in pinned,
            }
        )
    return results


def list_authorized_dashboards(
    effective_groups: list[str],
    include_discoverable: bool = False,
    workspace_id: Optional[str] = None,
    pinned_ids: Optional[set[str]] = None,
) -> list[dict[str, Any]]:
    """Return Power BI dashboards/reports authorized via SQL push-down RBAC.

    Args:
        effective_groups: Caller's real or admin-simulated Entra security groups.
        include_discoverable: When True, include locked dashboards marked ``is_discoverable``.
        workspace_id: Optional workspace filter.
        pinned_ids: Set of dashboard IDs pinned by the current user.
    """
    conn = get_connection()
    ph, params = _group_placeholders(effective_groups)
    pinned = pinned_ids or set()
    ws_filter = ""
    extra_params: list[Any] = [include_discoverable]
    if workspace_id:
        ws_filter = "AND d.workspace_id = ?"
        extra_params.append(workspace_id)

    with _DB_LOCK:
        rows = conn.execute(
            f"""
            WITH all_perms AS (
                SELECT asset_id, LIST(DISTINCT principal) AS req_groups
                FROM user_data.portal_permissions
                WHERE asset_type = 'dashboard'
                GROUP BY asset_id
            ),
            user_grants AS (
                SELECT asset_id, LIST(DISTINCT principal) AS matched_groups
                FROM user_data.portal_permissions
                WHERE asset_type = 'dashboard'
                  AND (principal IN ({ph}) OR principal = 'SELECT_ALL_USERS')
                GROUP BY asset_id
            )
            SELECT
                d.dashboard_id,
                d.workspace_id,
                w.name AS workspace_name,
                d.name,
                d.description,
                d.report_type,
                d.pbi_report_guid,
                d.embed_or_deep_url,
                d.domain,
                d.steward_email,
                d.refresh_cadence,
                d.last_refreshed_at,
                d.is_featured,
                d.is_discoverable,
                d.linked_tables,
                d.tags,
                (ug.asset_id IS NOT NULL) AS has_access,
                COALESCE(ug.matched_groups, []) AS granted_via,
                COALESCE(ap.req_groups, []) AS required_groups
            FROM user_data.portal_dashboards d
            LEFT JOIN user_data.portal_workspaces w ON d.workspace_id = w.workspace_id
            LEFT JOIN user_grants ug ON d.dashboard_id = ug.asset_id
            LEFT JOIN all_perms ap ON d.dashboard_id = ap.asset_id
            WHERE ((ug.asset_id IS NOT NULL) OR (? = TRUE AND d.is_discoverable = TRUE))
              {ws_filter}
            ORDER BY has_access DESC, d.is_featured DESC, d.name
            """,
            params + extra_params,
        ).fetchall()

    results = []
    for r in rows:
        has_access = bool(r[16])
        results.append(
            {
                "dashboard_id": r[0],
                "workspace_id": r[1],
                "workspace_name": r[2],
                "name": r[3],
                "description": r[4],
                "report_type": r[5],
                "pbi_report_guid": r[6] if has_access else "",
                "embed_or_deep_url": r[7] if has_access else "",
                "domain": r[8],
                "steward_email": r[9],
                "refresh_cadence": r[10],
                "last_refreshed_at": r[11],
                "is_featured": bool(r[12]),
                "is_discoverable": bool(r[13]),
                "linked_tables": json.loads(r[14] or "[]") if has_access else [],
                "tags": json.loads(r[15] or "[]"),
                "has_access": has_access,
                "access_status": "granted" if has_access else "discoverable",
                "granted_via": list(r[17] or []),
                "required_groups": list(r[18] or []) if has_access else [],
                "is_pinned": r[0] in pinned,
            }
        )
    return results


def list_announcements_for_groups(effective_groups: list[str]) -> list[dict[str, Any]]:
    """Return active portal announcements whose ``target_groups`` intersect ``effective_groups``."""
    conn = get_connection()
    with _DB_LOCK:
        rows = conn.execute(
            """
            SELECT announcement_id, title, body, category, target_groups, is_active, created_by, created_at
            FROM user_data.portal_announcements
            WHERE is_active = TRUE
            ORDER BY created_at DESC
            """
        ).fetchall()
    group_set = set(effective_groups) | {"SELECT_ALL_USERS"}
    out = []
    for r in rows:
        targets = json.loads(r[4] or '["SELECT_ALL_USERS"]')
        if not group_set.isdisjoint(targets):
            out.append(
                {
                    "announcement_id": r[0],
                    "title": r[1],
                    "body": r[2],
                    "category": r[3],
                    "target_groups": targets,
                    "is_active": bool(r[5]),
                    "created_by": r[6],
                    "created_at": r[7],
                }
            )
    return out


def get_user_preferences(user_oid: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return ``(pinned_items, recent_items)`` for ``user_oid``, capping recents at 15."""
    conn = get_connection()
    with _DB_LOCK:
        rows = conn.execute(
            """
            SELECT asset_type, asset_id, pref_type, updated_at
            FROM user_data.portal_preferences
            WHERE user_oid = ?
            ORDER BY updated_at DESC
            """,
            [user_oid],
        ).fetchall()
    pins, recents = [], []
    for r in rows:
        item = {"asset_type": r[0], "asset_id": r[1], "pref_type": r[2], "updated_at": r[3]}
        if r[2] == "pin":
            pins.append(item)
        elif r[2] == "recent":
            recents.append(item)
    return pins, recents[:15]


def upsert_preference(user_oid: str, asset_type: str, asset_id: str, pref_type: str) -> None:
    """Insert or refresh the ``updated_at`` timestamp of a user's pin or recent-item preference."""
    conn = get_connection()
    now_iso = _utc_iso()
    with _DB_LOCK:
        conn.execute(
            """
            INSERT INTO user_data.portal_preferences (user_oid, asset_type, asset_id, pref_type, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (user_oid, asset_type, asset_id, pref_type)
            DO UPDATE SET updated_at = excluded.updated_at
            """,
            [user_oid, asset_type, asset_id, pref_type, now_iso],
        )


def delete_preference(user_oid: str, asset_type: str, asset_id: str, pref_type: str) -> None:
    """Remove a specific pin or recent-item entry for ``user_oid``."""
    conn = get_connection()
    with _DB_LOCK:
        conn.execute(
            """
            DELETE FROM user_data.portal_preferences
            WHERE user_oid = ? AND asset_type = ? AND asset_id = ? AND pref_type = ?
            """,
            [user_oid, asset_type, asset_id, pref_type],
        )


def _user_has_asset_grant(
    conn: duckdb.DuckDBPyConnection,
    asset_type: str,
    asset_id: str,
    effective_groups: Optional[list[str]],
) -> bool:
    """Return True if ``effective_groups`` or ``SELECT_ALL_USERS`` grants access to an asset."""
    ph, params = _group_placeholders(effective_groups or [])
    row = conn.execute(
        f"""
        SELECT 1 FROM user_data.portal_permissions
        WHERE asset_type = ? AND asset_id = ?
          AND (principal IN ({ph}) OR principal = 'SELECT_ALL_USERS')
        LIMIT 1
        """,
        [asset_type, asset_id] + params,
    ).fetchone()
    return row is not None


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
    conn = get_connection()
    with _DB_LOCK:
        if asset_type == "workspace":
            row = conn.execute(
                "SELECT is_discoverable FROM user_data.portal_workspaces WHERE workspace_id = ?",
                [asset_id],
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT is_discoverable FROM user_data.portal_dashboards WHERE dashboard_id = ?",
                [asset_id],
            ).fetchone()
        if not row:
            return False
        if allow_discoverable and bool(row[0]):
            return True
        return _user_has_asset_grant(conn, asset_type, asset_id, effective_groups)


def create_access_request(
    user_oid: str,
    user_email: str,
    user_name: str,
    asset_type: str,
    asset_id: str,
    justification: str,
    effective_groups: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Create a pending access request for a discoverable (or already-authorized) asset.

    Raises:
        ValueError: If the target asset does not exist or is neither discoverable nor
            already granted to ``effective_groups``.
    """
    conn = get_connection()
    with _DB_LOCK:
        if asset_type == "workspace":
            row = conn.execute(
                "SELECT name, steward_email, is_discoverable FROM user_data.portal_workspaces WHERE workspace_id = ?",
                [asset_id],
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT name, steward_email, is_discoverable FROM user_data.portal_dashboards WHERE dashboard_id = ?",
                [asset_id],
            ).fetchone()
        if not row or (not bool(row[2]) and not _user_has_asset_grant(conn, asset_type, asset_id, effective_groups)):
            raise ValueError(f"Asset '{asset_type}:{asset_id}' not found.")

        req_id = f"req-{uuid.uuid4().hex[:8]}"
        now_iso = _utc_iso()
        conn.execute(
            """
            INSERT INTO user_data.access_requests
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, NULL, NULL)
            """,
            [req_id, user_oid, user_email, user_name, asset_type, asset_id, row[0], row[1], justification, now_iso],
        )
    return {
        "request_id": req_id,
        "user_oid": user_oid,
        "user_email": user_email,
        "user_name": user_name,
        "asset_type": asset_type,
        "asset_id": asset_id,
        "asset_name": row[0],
        "steward_email": row[1],
        "justification": justification,
        "status": "pending",
        "created_at": now_iso,
        "resolved_at": None,
        "resolved_by": None,
    }


def list_access_requests(user_oid: Optional[str] = None) -> list[dict[str, Any]]:
    """Return access requests ordered newest first, optionally filtered to a single ``user_oid``."""
    conn = get_connection()
    with _DB_LOCK:
        if user_oid:
            rows = conn.execute(
                "SELECT * FROM user_data.access_requests WHERE user_oid = ? ORDER BY created_at DESC",
                [user_oid],
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM user_data.access_requests ORDER BY created_at DESC"
            ).fetchall()
    return [
        {
            "request_id": r[0],
            "user_oid": r[1],
            "user_email": r[2],
            "user_name": r[3],
            "asset_type": r[4],
            "asset_id": r[5],
            "asset_name": r[6],
            "steward_email": r[7],
            "justification": r[8],
            "status": r[9],
            "created_at": r[10],
            "resolved_at": r[11],
            "resolved_by": r[12],
        }
        for r in rows
    ]


def resolve_access_request(
    request_id: str, status_val: str, actor_email: str, grant_group: Optional[str] = None
) -> Optional[dict[str, Any]]:
    """Approve or reject an access request and optionally grant a security group ``VIEW`` access.

    When ``status_val == 'approved'`` and ``grant_group`` is provided, inserts a ``VIEW``
    grant into ``user_data.portal_permissions`` for the requested asset. Returns ``None``
    if ``request_id`` is not found.
    """
    conn = get_connection()
    now_iso = _utc_iso()
    with _DB_LOCK:
        row = conn.execute(
            "SELECT asset_type, asset_id FROM user_data.access_requests WHERE request_id = ?",
            [request_id],
        ).fetchone()
        if not row:
            return None
        conn.execute(
            """
            UPDATE user_data.access_requests
            SET status = ?, resolved_at = ?, resolved_by = ?
            WHERE request_id = ?
            """,
            [status_val, now_iso, actor_email, request_id],
        )
        if status_val == "approved" and grant_group:
            conn.execute(
                """
                INSERT INTO user_data.portal_permissions (asset_type, asset_id, principal, privilege)
                VALUES (?, ?, ?, 'VIEW')
                ON CONFLICT (asset_type, asset_id, principal) DO NOTHING
                """,
                [row[0], row[1], grant_group.strip()],
            )
    reqs = [r for r in list_access_requests() if r["request_id"] == request_id]
    return reqs[0] if reqs else None


def upsert_workspace(payload: dict[str, Any]) -> dict[str, Any]:
    """Create or update a curated Power BI workspace and replace its permission principals."""
    conn = get_connection()
    now_iso = _utc_iso()
    ws_id = payload.get("workspace_id") or f"ws-{uuid.uuid4().hex[:8]}"
    guid = payload.get("pbi_workspace_guid") or str(uuid.uuid4())
    groups = payload.get("groups") or ["SELECT_ALL_USERS"]

    with _DB_LOCK:
        existing = conn.execute(
            "SELECT created_at FROM user_data.portal_workspaces WHERE workspace_id = ?",
            [ws_id],
        ).fetchone()
        created_at = existing[0] if existing else now_iso

        conn.execute(
            """
            INSERT INTO user_data.portal_workspaces
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'curated', ?, ?, ?)
            ON CONFLICT (workspace_id) DO UPDATE SET
                name = excluded.name,
                description = excluded.description,
                domain = excluded.domain,
                steward_email = excluded.steward_email,
                pbi_workspace_guid = excluded.pbi_workspace_guid,
                workspace_url = excluded.workspace_url,
                is_discoverable = excluded.is_discoverable,
                updated_at = excluded.updated_at
            """,
            [
                ws_id,
                payload["name"],
                payload["description"],
                payload["domain"],
                payload["steward_email"],
                guid,
                payload["workspace_url"],
                bool(payload.get("is_discoverable", True)),
                now_iso,
                created_at,
                now_iso,
            ],
        )
        # Replace workspace ACLs atomically under _DB_LOCK.
        conn.execute(
            "DELETE FROM user_data.portal_permissions WHERE asset_type = 'workspace' AND asset_id = ?",
            [ws_id],
        )
        for grp in dict.fromkeys(g.strip() for g in groups if g.strip()):
            conn.execute(
                "INSERT INTO user_data.portal_permissions VALUES ('workspace', ?, ?, 'VIEW')",
                [ws_id, grp],
            )
    all_ws = list_authorized_workspaces(groups or ["SELECT_ALL_USERS"], include_discoverable=True)
    for w in all_ws:
        if w["workspace_id"] == ws_id:
            return w
    return {"workspace_id": ws_id, **payload}


def delete_workspace(workspace_id: str) -> bool:
    """Delete a workspace and cascade-delete its child dashboards and ACL permissions.

    Returns:
        True if the workspace existed and was deleted, False otherwise.
    """
    conn = get_connection()
    with _DB_LOCK:
        existing = conn.execute(
            "SELECT 1 FROM user_data.portal_workspaces WHERE workspace_id = ?", [workspace_id]
        ).fetchone()
        if not existing:
            return False
        dash_ids = [
            r[0]
            for r in conn.execute(
                "SELECT dashboard_id FROM user_data.portal_dashboards WHERE workspace_id = ?",
                [workspace_id],
            ).fetchall()
        ]
        for did in dash_ids:
            conn.execute(
                "DELETE FROM user_data.portal_permissions WHERE asset_type = 'dashboard' AND asset_id = ?",
                [did],
            )
        conn.execute("DELETE FROM user_data.portal_dashboards WHERE workspace_id = ?", [workspace_id])
        conn.execute(
            "DELETE FROM user_data.portal_permissions WHERE asset_type = 'workspace' AND asset_id = ?",
            [workspace_id],
        )
        conn.execute("DELETE FROM user_data.portal_workspaces WHERE workspace_id = ?", [workspace_id])
    return True


def upsert_dashboard(payload: dict[str, Any]) -> dict[str, Any]:
    """Create or update a curated Power BI dashboard/report and its ACL permissions.

    When ``groups`` is empty or omitted, inherits the parent workspace's principals
    (falling back to ``['SELECT_ALL_USERS']``).

    Raises:
        ValueError: If the referenced ``workspace_id`` does not exist.
    """
    conn = get_connection()
    now_iso = _utc_iso()
    db_id = payload.get("dashboard_id") or f"db-{uuid.uuid4().hex[:8]}"
    guid = payload.get("pbi_report_guid") or str(uuid.uuid4())
    ws_id = payload["workspace_id"]

    with _DB_LOCK:
        ws_exists = conn.execute(
            "SELECT 1 FROM user_data.portal_workspaces WHERE workspace_id = ?", [ws_id]
        ).fetchone()
        if not ws_exists:
            raise ValueError(f"Workspace '{ws_id}' does not exist.")

        groups = payload.get("groups") or []
        if not groups:
            # Inherit ACLs from the parent workspace when no explicit dashboard groups are given.
            groups = [
                r[0]
                for r in conn.execute(
                    "SELECT principal FROM user_data.portal_permissions WHERE asset_type = 'workspace' AND asset_id = ?",
                    [ws_id],
                ).fetchall()
            ] or ["SELECT_ALL_USERS"]

        existing = conn.execute(
            "SELECT created_at FROM user_data.portal_dashboards WHERE dashboard_id = ?",
            [db_id],
        ).fetchone()
        created_at = existing[0] if existing else now_iso

        conn.execute(
            """
            INSERT INTO user_data.portal_dashboards
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (dashboard_id) DO UPDATE SET
                workspace_id = excluded.workspace_id,
                name = excluded.name,
                description = excluded.description,
                report_type = excluded.report_type,
                pbi_report_guid = excluded.pbi_report_guid,
                embed_or_deep_url = excluded.embed_or_deep_url,
                domain = excluded.domain,
                steward_email = excluded.steward_email,
                refresh_cadence = excluded.refresh_cadence,
                is_featured = excluded.is_featured,
                is_discoverable = excluded.is_discoverable,
                linked_tables = excluded.linked_tables,
                tags = excluded.tags,
                updated_at = excluded.updated_at
            """,
            [
                db_id,
                ws_id,
                payload["name"],
                payload["description"],
                payload.get("report_type", "Report"),
                guid,
                payload["embed_or_deep_url"],
                payload["domain"],
                payload["steward_email"],
                payload.get("refresh_cadence", "Daily · 05:00 UTC"),
                now_iso,
                bool(payload.get("is_featured", False)),
                bool(payload.get("is_discoverable", True)),
                json.dumps(payload.get("linked_tables") or []),
                json.dumps(payload.get("tags") or []),
                created_at,
                now_iso,
            ],
        )
        conn.execute(
            "DELETE FROM user_data.portal_permissions WHERE asset_type = 'dashboard' AND asset_id = ?",
            [db_id],
        )
        for grp in dict.fromkeys(g.strip() for g in groups if g.strip()):
            conn.execute(
                "INSERT INTO user_data.portal_permissions VALUES ('dashboard', ?, ?, 'VIEW')",
                [db_id, grp],
            )
    all_db = list_authorized_dashboards(groups or ["SELECT_ALL_USERS"], include_discoverable=True)
    for d in all_db:
        if d["dashboard_id"] == db_id:
            return d
    return {"dashboard_id": db_id, **payload}


def delete_dashboard(dashboard_id: str) -> bool:
    """Delete a dashboard and its associated ACL entries. Returns False if not found."""
    conn = get_connection()
    with _DB_LOCK:
        existing = conn.execute(
            "SELECT 1 FROM user_data.portal_dashboards WHERE dashboard_id = ?", [dashboard_id]
        ).fetchone()
        if not existing:
            return False
        conn.execute(
            "DELETE FROM user_data.portal_permissions WHERE asset_type = 'dashboard' AND asset_id = ?",
            [dashboard_id],
        )
        conn.execute("DELETE FROM user_data.portal_dashboards WHERE dashboard_id = ?", [dashboard_id])
    return True


def create_announcement(title: str, body: str, category: str, target_groups: list[str], actor_email: str) -> dict[str, Any]:
    """Persist and return a newly published active portal announcement."""
    conn = get_connection()
    ann_id = f"ann-{uuid.uuid4().hex[:8]}"
    now_iso = _utc_iso()
    targets = target_groups or ["SELECT_ALL_USERS"]
    with _DB_LOCK:
        conn.execute(
            "INSERT INTO user_data.portal_announcements VALUES (?, ?, ?, ?, ?, TRUE, ?, ?)",
            [ann_id, title, body, category, json.dumps(targets), actor_email, now_iso],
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
    conn = get_connection()
    with _DB_LOCK:
        existing = conn.execute(
            "SELECT 1 FROM user_data.portal_announcements WHERE announcement_id = ?",
            [announcement_id],
        ).fetchone()
        if not existing:
            return False
        conn.execute("DELETE FROM user_data.portal_announcements WHERE announcement_id = ?", [announcement_id])
    return True


def list_all_known_groups() -> list[str]:
    """Return sorted distinct security group names from defaults and ``portal_permissions``."""
    conn = get_connection()
    with _DB_LOCK:
        rows = conn.execute(
            "SELECT DISTINCT principal FROM user_data.portal_permissions ORDER BY principal"
        ).fetchall()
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
    for r in rows:
        base.add(r[0])
    return sorted(base)


def get_user_theme_mode(user_oid: str) -> Optional[str]:
    """Return the persisted ``theme_mode`` (``'system' | 'light' | 'dark'``) for ``user_oid``, or ``None``."""
    conn = get_connection()
    with _DB_LOCK:
        row = conn.execute(
            "SELECT theme_mode FROM user_data.user_settings WHERE user_oid = ?",
            [user_oid],
        ).fetchone()
    return str(row[0]) if row else None


def set_user_theme_mode(user_oid: str, theme_mode: str) -> str:
    """Persist ``theme_mode`` for ``user_oid`` and return the normalized mode."""
    normalized = theme_mode.strip().lower()
    if normalized not in {"system", "light", "dark"}:
        raise ValueError("theme_mode must be 'system', 'light', or 'dark'.")
    conn = get_connection()
    now_iso = _utc_iso()
    with _DB_LOCK:
        conn.execute(
            """
            INSERT INTO user_data.user_settings (user_oid, theme_mode, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT (user_oid) DO UPDATE SET
                theme_mode = excluded.theme_mode,
                updated_at = excluded.updated_at
            """,
            [user_oid, normalized, now_iso],
        )
    return normalized


def get_portal_status_metrics() -> dict[str, Any]:
    """Return operational metrics and latest sync timestamp for ``GET /api/v1/admin/status``."""
    conn = get_connection()
    with _DB_LOCK:
        conn.execute("SELECT 1").fetchone()
        ws_count = conn.execute("SELECT COUNT(*) FROM user_data.portal_workspaces").fetchone()[0]
        db_count = conn.execute("SELECT COUNT(*) FROM user_data.portal_dashboards").fetchone()[0]
        pending_reqs = conn.execute(
            "SELECT COUNT(*) FROM user_data.access_requests WHERE status = 'pending'"
        ).fetchone()[0]
        pending_sync = conn.execute(
            "SELECT COUNT(*) FROM user_data.pending_sync WHERE status IN ('pending', 'queued')"
        ).fetchone()[0]
        last_sync_row = conn.execute(
            "SELECT MAX(last_synced_at) FROM user_data.portal_workspaces WHERE last_synced_at IS NOT NULL"
        ).fetchone()
        brand_row = conn.execute(
            "SELECT version FROM user_data.brand_profiles WHERE is_active = TRUE ORDER BY version DESC LIMIT 1"
        ).fetchone()
    return {
        "last_successful_sync_at": last_sync_row[0] if last_sync_row else None,
        "metrics": {
            "workspaces_count": int(ws_count or 0),
            "dashboards_count": int(db_count or 0),
            "pending_access_requests": int(pending_reqs or 0),
            "pending_sync_queue": int(pending_sync or 0),
            "active_brand_version": int(brand_row[0]) if brand_row else 1,
        },
    }
