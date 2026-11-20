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
            "All financial, commercial, and operational metric definitions in the Data Dictionary are up to date for this week's reporting cycle.",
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
            "Updated Customer Lifetime Value & Retention scorecard",
            "Commercial and Finance teams can now explore customer cohort definitions directly from the Customer LTV dashboard card.",
            "ann-ltv-v2",
        ],
    )
    conn.execute(
        """
        UPDATE user_data.portal_announcements
        SET title = ?, body = ?
        WHERE announcement_id = ?
        """,
        [
            "Q4 fiscal close reporting schedule",
            "Operating Margin & Budget Variance reports refresh every two hours throughout the five-day close window.",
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
            "data.steward@acme.com",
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
            "Finance & Treasury Analytics",
            "General ledger close, cashflow forecasting, operating margin variance, and statutory reporting.",
            "Finance",
            "chloe.ouellet@acme.com",
            "8c1f2e10-4b2a-491d-9c01-111111111102",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111102",
            True,
            "hybrid_pbi_api",
            synced_iso,
            now_iso,
            now_iso,
        ),
        (
            "ws-commercial-sales",
            "Commercial & Revenue Operations",
            "Pipeline velocity, net retention, customer lifetime value, and regional territory attainment.",
            "Sales",
            "lucas.moreau@acme.com",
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
            "Workforce headcount, attrition trends, compensation band equity, and hiring funnel velocity.",
            "HR",
            "sophie.tremblay@acme.com",
            "8c1f2e10-4b2a-491d-9c01-111111111104",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111104",
            True,
            "curated",
            synced_iso,
            now_iso,
            now_iso,
        ),
        (
            "ws-rnd-telemetry",
            "R&D & Product Experimentation",
            "Feature adoption cohorts, A/B experiment readouts, and model latency diagnostics.",
            "Research",
            "ma.gagnon@acme.com",
            "8c1f2e10-4b2a-491d-9c01-111111111105",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111105",
            True,
            "hybrid_pbi_api",
            synced_iso,
            now_iso,
            now_iso,
        ),
        (
            "ws-platform-finops",
            "Platform FinOps & Reliability",
            "Databricks compute cluster spend, Unity Catalog storage growth, and pipeline SLA compliance.",
            "IT",
            "karim.benali@acme.com",
            "8c1f2e10-4b2a-491d-9c01-111111111106",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111106",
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
        ("workspace", "ws-finance-treasury", "executive_group", "VIEW"),
        ("workspace", "ws-finance-treasury", "admin_group", "ADMIN"),
        ("workspace", "ws-commercial-sales", "sales_group", "VIEW"),
        ("workspace", "ws-commercial-sales", "executive_group", "VIEW"),
        ("workspace", "ws-commercial-sales", "admin_group", "ADMIN"),
        ("workspace", "ws-people-culture", "hr_group", "VIEW"),
        ("workspace", "ws-people-culture", "admin_group", "ADMIN"),
        ("workspace", "ws-rnd-telemetry", "research_group", "VIEW"),
        ("workspace", "ws-rnd-telemetry", "admin_group", "ADMIN"),
        ("workspace", "ws-platform-finops", "it_group", "VIEW"),
        ("workspace", "ws-platform-finops", "admin_group", "ADMIN"),
    ]

    dashboards = [
        (
            "db-company-okr",
            "ws-enterprise-kpis",
            "Quarterly Company OKR & Health Scorecard",
            "Cross-functional executive metrics, active customer count, and service availability.",
            "Dashboard",
            "9f01a001-1111-4000-8000-000000000001",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111101/reports/9f01a001-1111-4000-8000-000000000001",
            "Enterprise",
            "data.steward@acme.com",
            "Hourly · Top of hour",
            _utc_iso(now - timedelta(minutes=35)),
            True,
            True,
            json.dumps(["main.enterprise.kpi_daily_summary", "main.sales.fct_orders"]),
            json.dumps(["OKR", "Executive", "Company-Wide"]),
            now_iso,
            now_iso,
        ),
        (
            "db-data-catalog-adoption",
            "ws-enterprise-kpis",
            "Data Governance & Catalog Coverage",
            "Tracks Unity Catalog table documentation completeness, stewardship coverage, and portal utilization.",
            "Report",
            "9f01a001-1111-4000-8000-000000000002",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111101/reports/9f01a001-1111-4000-8000-000000000002",
            "Enterprise",
            "data.steward@acme.com",
            "Daily · 04:30 UTC",
            _utc_iso(now - timedelta(hours=3)),
            False,
            True,
            json.dumps(["main.enterprise.kpi_daily_summary"]),
            json.dumps(["Governance", "Stewardship", "Quality"]),
            now_iso,
            now_iso,
        ),
        (
            "db-budget-variance",
            "ws-finance-treasury",
            "Operating Margin & Budget Variance",
            "Monthly P&L actuals vs. forecast by cost center, department, and currency.",
            "Report",
            "9f01a001-1111-4000-8000-000000000003",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111102/reports/9f01a001-1111-4000-8000-000000000003",
            "Finance",
            "chloe.ouellet@acme.com",
            "Daily · 05:00 UTC",
            _utc_iso(now - timedelta(hours=4)),
            True,
            True,
            json.dumps(["main.finance.budget_variance", "main.finance.gl_journal_entries"]),
            json.dumps(["P&L", "Budget", "Close", "EBITDA"]),
            now_iso,
            now_iso,
        ),
        (
            "db-treasury-cashflow",
            "ws-finance-treasury",
            "Cashflow & Working Capital Monitor",
            "13-week rolling cash position, AR/AP aging buckets, and liquidity covenants.",
            "Report",
            "9f01a001-1111-4000-8000-000000000004",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111102/reports/9f01a001-1111-4000-8000-000000000004",
            "Finance",
            "chloe.ouellet@acme.com",
            "Daily · 06:00 UTC",
            _utc_iso(now - timedelta(hours=6)),
            False,
            True,
            json.dumps(["main.finance.gl_journal_entries", "main.finance.dim_accounts"]),
            json.dumps(["Treasury", "Cashflow", "AR/AP"]),
            now_iso,
            now_iso,
        ),
        (
            "db-customer-ltv",
            "ws-commercial-sales",
            "Customer LTV & Cohort Retention",
            "Monthly recurring revenue, net dollar retention, and predictive lifetime value by segment.",
            "Report",
            "9f01a001-1111-4000-8000-000000000005",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111103/reports/9f01a001-1111-4000-8000-000000000005",
            "Sales",
            "lucas.moreau@acme.com",
            "Daily · 04:00 UTC",
            _utc_iso(now - timedelta(hours=2)),
            True,
            True,
            json.dumps(["main.sales.customer_ltv", "main.sales.dim_customers"]),
            json.dumps(["LTV", "MRR", "Retention", "Cohort"]),
            now_iso,
            now_iso,
        ),
        (
            "db-order-funnel",
            "ws-commercial-sales",
            "Order Book & Territory Attainment",
            "Daily order intake, average contract value, and regional quota attainment.",
            "Report",
            "9f01a001-1111-4000-8000-000000000006",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111103/reports/9f01a001-1111-4000-8000-000000000006",
            "Sales",
            "lucas.moreau@acme.com",
            "Every 2 hours",
            _utc_iso(now - timedelta(hours=1)),
            False,
            True,
            json.dumps(["main.sales.fct_orders", "main.sales.dim_customers"]),
            json.dumps(["Orders", "Quota", "Revenue"]),
            now_iso,
            now_iso,
        ),
        (
            "db-workforce-headcount",
            "ws-people-culture",
            "Workforce Headcount & Attrition",
            "Active FTE count, voluntary turnover, and open requisition fill velocity.",
            "Report",
            "9f01a001-1111-4000-8000-000000000007",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111104/reports/9f01a001-1111-4000-8000-000000000007",
            "HR",
            "sophie.tremblay@acme.com",
            "Daily · 05:30 UTC",
            _utc_iso(now - timedelta(hours=5)),
            True,
            True,
            json.dumps(["main.hr.headcount_roster"]),
            json.dumps(["Headcount", "FTE", "Attrition", "PII"]),
            now_iso,
            now_iso,
        ),
        (
            "db-compensation-equity",
            "ws-people-culture",
            "Compensation Bands & Pay Equity Review",
            "Salary band distribution, compa-ratio analysis, and annual merit cycle readiness.",
            "Report",
            "9f01a001-1111-4000-8000-000000000008",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111104/reports/9f01a001-1111-4000-8000-000000000008",
            "HR",
            "sophie.tremblay@acme.com",
            "Weekly · Mon 06:00 UTC",
            _utc_iso(now - timedelta(days=2)),
            False,
            True,
            json.dumps(["main.hr.compensation_bands", "main.hr.headcount_roster"]),
            json.dumps(["Compensation", "Bands", "Confidential"]),
            now_iso,
            now_iso,
        ),
        (
            "db-experiment-velocity",
            "ws-rnd-telemetry",
            "Product Experimentation & Feature Telemetry",
            "Statistical readout of active A/B tests, conversion lift, and guardrail metrics.",
            "Report",
            "9f01a001-1111-4000-8000-000000000009",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111105/reports/9f01a001-1111-4000-8000-000000000009",
            "Research",
            "ma.gagnon@acme.com",
            "Every 4 hours",
            _utc_iso(now - timedelta(hours=2)),
            True,
            True,
            json.dumps(["main.research.experiment_telemetry"]),
            json.dumps(["Experiments", "A/B", "Telemetry"]),
            now_iso,
            now_iso,
        ),
        (
            "db-databricks-finops",
            "ws-platform-finops",
            "Databricks Compute & DBU Cost Attribution",
            "SQL Warehouse & job cluster DBU consumption attributed by Unity Catalog domain and team.",
            "Report",
            "9f01a001-1111-4000-8000-000000000010",
            "https://app.powerbi.com/groups/8c1f2e10-4b2a-491d-9c01-111111111106/reports/9f01a001-1111-4000-8000-000000000010",
            "IT",
            "karim.benali@acme.com",
            "Daily · 03:30 UTC",
            _utc_iso(now - timedelta(hours=7)),
            False,
            False,
            json.dumps(["main.it.cluster_cost_attribution"]),
            json.dumps(["FinOps", "DBU", "Clusters", "Kubernetes"]),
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
        ("dashboard", "db-budget-variance", "executive_group", "VIEW"),
        ("dashboard", "db-budget-variance", "admin_group", "ADMIN"),
        ("dashboard", "db-treasury-cashflow", "finance_group", "VIEW"),
        ("dashboard", "db-treasury-cashflow", "admin_group", "ADMIN"),
        ("dashboard", "db-customer-ltv", "sales_group", "VIEW"),
        ("dashboard", "db-customer-ltv", "executive_group", "VIEW"),
        ("dashboard", "db-customer-ltv", "finance_group", "VIEW"),
        ("dashboard", "db-customer-ltv", "admin_group", "ADMIN"),
        ("dashboard", "db-order-funnel", "sales_group", "VIEW"),
        ("dashboard", "db-order-funnel", "executive_group", "VIEW"),
        ("dashboard", "db-order-funnel", "admin_group", "ADMIN"),
        ("dashboard", "db-workforce-headcount", "hr_group", "VIEW"),
        ("dashboard", "db-workforce-headcount", "admin_group", "ADMIN"),
        ("dashboard", "db-compensation-equity", "hr_group", "VIEW"),
        ("dashboard", "db-compensation-equity", "admin_group", "ADMIN"),
        ("dashboard", "db-experiment-velocity", "research_group", "VIEW"),
        ("dashboard", "db-experiment-velocity", "admin_group", "ADMIN"),
        ("dashboard", "db-databricks-finops", "it_group", "VIEW"),
        ("dashboard", "db-databricks-finops", "admin_group", "ADMIN"),
    ]
    conn.executemany(
        "INSERT INTO user_data.portal_permissions VALUES (?, ?, ?, ?)",
        ws_perms + db_perms,
    )

    uc_tables = [
        ("main.enterprise.kpi_daily_summary", "main", "enterprise", "kpi_daily_summary", "Daily rolled-up enterprise KPIs powering executive OKR dashboards.", "TABLE", "98%", "PASS", "data.steward@acme.com", "Enterprise", synced_iso),
        ("main.finance.budget_variance", "main", "finance", "budget_variance", "Actual vs. budget variance across departments and fiscal periods.", "TABLE", "99%", "PASS", "chloe.ouellet@acme.com", "Finance", synced_iso),
        ("main.finance.gl_journal_entries", "main", "finance", "gl_journal_entries", "Posted general ledger journal lines reconciled nightly from ERP.", "TABLE", "97%", "PASS", "chloe.ouellet@acme.com", "Finance", synced_iso),
        ("main.finance.dim_accounts", "main", "finance", "dim_accounts", "Chart of accounts hierarchy and statutory mapping.", "TABLE", "100%", "PASS", "chloe.ouellet@acme.com", "Finance", synced_iso),
        ("main.sales.customer_ltv", "main", "sales", "customer_ltv", "Lifetime value model output, refreshed weekly with cohort retention.", "TABLE", "94%", "PASS", "lucas.moreau@acme.com", "Sales", synced_iso),
        ("main.sales.dim_customers", "main", "sales", "dim_customers", "Consolidated customer master profile with segment and region.", "TABLE", "96%", "PASS", "lucas.moreau@acme.com", "Sales", synced_iso),
        ("main.sales.fct_orders", "main", "sales", "fct_orders", "Granular order transaction records at order-header grain.", "TABLE", "99%", "PASS", "lucas.moreau@acme.com", "Sales", synced_iso),
        ("main.hr.headcount_roster", "main", "hr", "headcount_roster", "Active employee roster and department assignments (PII-protected).", "TABLE", "98%", "PASS", "sophie.tremblay@acme.com", "HR", synced_iso),
        ("main.hr.compensation_bands", "main", "hr", "compensation_bands", "Confidential job level compensation bands and midpoints.", "TABLE", "100%", "PASS", "sophie.tremblay@acme.com", "HR", synced_iso),
        ("main.research.experiment_telemetry", "main", "research", "experiment_telemetry", "A/B experiment exposure and conversion events.", "TABLE", "93%", "WARN", "ma.gagnon@acme.com", "Research", synced_iso),
        ("main.it.cluster_cost_attribution", "main", "it", "cluster_cost_attribution", "Daily Databricks DBU and cloud compute cost per workspace tag.", "TABLE", "97%", "PASS", "karim.benali@acme.com", "IT", synced_iso),
    ]
    conn.executemany(
        "INSERT INTO user_data.demo_uc_tables VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        uc_tables,
    )

    uc_cols = [
        ("main.enterprise.kpi_daily_summary", "metric_date", "DATE", "Reporting calendar date (UTC)."),
        ("main.enterprise.kpi_daily_summary", "metric_key", "STRING", "Canonical KPI identifier."),
        ("main.enterprise.kpi_daily_summary", "metric_value", "DOUBLE", "Observed value for the period."),
        ("main.finance.budget_variance", "fiscal_period", "STRING", "Fiscal month in YYYY-MM format."),
        ("main.finance.budget_variance", "cost_center", "STRING", "Departmental cost center code."),
        ("main.finance.budget_variance", "actual_amount_usd", "DECIMAL(18,2)", "Actual recognized spend or revenue in USD."),
        ("main.finance.budget_variance", "budget_amount_usd", "DECIMAL(18,2)", "Approved fiscal budget in USD."),
        ("main.finance.gl_journal_entries", "journal_id", "STRING", "Unique ERP journal posting key."),
        ("main.finance.gl_journal_entries", "account_code", "STRING", "GL account code joining dim_accounts."),
        ("main.finance.gl_journal_entries", "posting_date", "DATE", "Accounting effective date."),
        ("main.finance.dim_accounts", "account_code", "STRING", "Primary GL account number."),
        ("main.finance.dim_accounts", "account_name", "STRING", "Human-readable account description."),
        ("main.sales.customer_ltv", "customer_id", "STRING", "Unique customer identifier."),
        ("main.sales.customer_ltv", "predicted_ltv_usd", "DECIMAL(14,2)", "12-month predicted lifetime value in USD."),
        ("main.sales.customer_ltv", "retention_probability", "DOUBLE", "Model probability of renewal."),
        ("main.sales.dim_customers", "customer_id", "STRING", "Primary customer key."),
        ("main.sales.dim_customers", "segment", "STRING", "Enterprise, Mid-Market, or SMB."),
        ("main.sales.dim_customers", "region", "STRING", "Commercial territory."),
        ("main.sales.fct_orders", "order_id", "STRING", "Unique sales order ID."),
        ("main.sales.fct_orders", "order_date", "DATE", "Booking date."),
        ("main.sales.fct_orders", "net_amount_usd", "DECIMAL(14,2)", "Order value net of discounts."),
        ("main.hr.headcount_roster", "employee_hash", "STRING", "Tokenized employee key."),
        ("main.hr.headcount_roster", "department", "STRING", "Assigned organizational unit."),
        ("main.hr.headcount_roster", "employment_status", "STRING", "Active, Leave, or Terminated."),
        ("main.hr.compensation_bands", "job_level", "STRING", "Standardized compensation grade."),
        ("main.hr.compensation_bands", "midpoint_usd", "DECIMAL(12,2)", "Target salary band midpoint."),
        ("main.research.experiment_telemetry", "experiment_id", "STRING", "Experiment flag identifier."),
        ("main.research.experiment_telemetry", "variant", "STRING", "Control or treatment arm."),
        ("main.research.experiment_telemetry", "conversion_rate", "DOUBLE", "Primary outcome rate."),
        ("main.it.cluster_cost_attribution", "usage_date", "DATE", "Billing date UTC."),
        ("main.it.cluster_cost_attribution", "domain", "STRING", "Attributed business domain tag."),
        ("main.it.cluster_cost_attribution", "dbu_cost_usd", "DECIMAL(12,2)", "Estimated Databricks cost in USD."),
    ]
    conn.executemany("INSERT INTO user_data.demo_uc_columns VALUES (?, ?, ?, ?)", uc_cols)

    uc_perms = [
        ("main.enterprise.kpi_daily_summary", "SELECT_ALL_USERS"),
        ("main.finance.budget_variance", "finance_group"),
        ("main.finance.budget_variance", "executive_group"),
        ("main.finance.budget_variance", "admin_group"),
        ("main.finance.gl_journal_entries", "finance_group"),
        ("main.finance.gl_journal_entries", "admin_group"),
        ("main.finance.dim_accounts", "finance_group"),
        ("main.finance.dim_accounts", "admin_group"),
        ("main.sales.customer_ltv", "sales_group"),
        ("main.sales.customer_ltv", "finance_group"),
        ("main.sales.customer_ltv", "executive_group"),
        ("main.sales.customer_ltv", "admin_group"),
        ("main.sales.dim_customers", "sales_group"),
        ("main.sales.dim_customers", "executive_group"),
        ("main.sales.dim_customers", "admin_group"),
        ("main.sales.fct_orders", "sales_group"),
        ("main.sales.fct_orders", "executive_group"),
        ("main.sales.fct_orders", "admin_group"),
        ("main.hr.headcount_roster", "hr_group"),
        ("main.hr.headcount_roster", "admin_group"),
        ("main.hr.compensation_bands", "hr_group"),
        ("main.hr.compensation_bands", "admin_group"),
        ("main.research.experiment_telemetry", "research_group"),
        ("main.research.experiment_telemetry", "admin_group"),
        ("main.it.cluster_cost_attribution", "it_group"),
        ("main.it.cluster_cost_attribution", "admin_group"),
    ]
    conn.executemany("INSERT INTO user_data.demo_uc_permissions VALUES (?, ?)", uc_perms)

    announcements = [
        (
            "ann-uc-sync",
            "Weekly business definitions verified",
            "All financial, commercial, and operational metric definitions in the Data Dictionary are up to date for this week's reporting cycle.",
            "notice",
            json.dumps(["SELECT_ALL_USERS"]),
            True,
            "admin@acme.com",
            _utc_iso(now - timedelta(hours=5)),
        ),
        (
            "ann-ltv-v2",
            "Updated Customer Lifetime Value & Retention scorecard",
            "Commercial and Finance teams can now explore customer cohort definitions directly from the Customer LTV dashboard card.",
            "release",
            json.dumps(["sales_group", "finance_group", "executive_group", "admin_group"]),
            True,
            "lucas.moreau@acme.com",
            _utc_iso(now - timedelta(days=1)),
        ),
        (
            "ann-q4-close",
            "Q4 fiscal close reporting schedule",
            "Operating Margin & Budget Variance reports refresh every two hours throughout the five-day close window.",
            "maintenance",
            json.dumps(["finance_group", "executive_group", "admin_group"]),
            True,
            "chloe.ouellet@acme.com",
            _utc_iso(now - timedelta(days=2)),
        ),
    ]
    conn.executemany(
        "INSERT INTO user_data.portal_announcements VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        announcements,
    )

    # Default pins for finance persona so initial shelf looks alive
    prefs = [
        ("mock-oid-finance", "dashboard", "db-budget-variance", "pin", now_iso),
        ("mock-oid-finance", "dashboard", "db-customer-ltv", "pin", now_iso),
        ("mock-oid-finance", "table", "main.finance.budget_variance", "pin", now_iso),
        ("mock-oid-admin", "dashboard", "db-company-okr", "pin", now_iso),
        ("mock-oid-admin", "dashboard", "db-budget-variance", "pin", now_iso),
        ("mock-oid-admin", "table", "main.sales.customer_ltv", "pin", now_iso),
    ]
    conn.executemany("INSERT INTO user_data.portal_preferences VALUES (?, ?, ?, ?, ?)", prefs)

    access_reqs = [
        (
            "req-seed-01",
            "mock-oid-sales",
            "lucas.moreau@acme.com",
            "Lucas Moreau",
            "workspace",
            "ws-finance-treasury",
            "Finance & Treasury Analytics",
            "chloe.ouellet@acme.com",
            "Need read access to Operating Margin report for quarterly commercial pricing review.",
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
        ("mock-oid-finance", "chloe.ouellet@acme.com", "Finance", ["finance_group", "all_employees"]),
        ("mock-oid-sales", "lucas.moreau@acme.com", "Sales", ["sales_group", "all_employees"]),
        ("mock-oid-hr", "sophie.tremblay@acme.com", "HR", ["hr_group", "all_employees"]),
        ("mock-oid-research", "ma.gagnon@acme.com", "Research", ["research_group", "all_employees"]),
        ("mock-oid-executive", "nadia.lavoie@acme.com", "Executive", ["executive_group", "finance_group", "sales_group", "all_employees"]),
        ("mock-oid-it", "karim.benali@acme.com", "IT", ["it_group", "all_employees"]),
    ]
    popular_assets = [
        ("dashboard", "db-company-okr", "dashboard_open"),
        ("dashboard", "db-budget-variance", "dashboard_open"),
        ("dashboard", "db-customer-ltv", "dashboard_open"),
        ("dashboard", "db-order-funnel", "dashboard_open"),
        ("dashboard", "db-workforce-headcount", "dashboard_open"),
        ("dashboard", "db-experiment-velocity", "dashboard_open"),
        ("table", "main.sales.customer_ltv", "dictionary_handoff"),
        ("table", "main.finance.budget_variance", "dictionary_handoff"),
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
                "mock-oid-sales",
                "lucas.moreau@acme.com",
                "Sales",
                json.dumps(["sales_group", "all_employees"]),
                "search",
                None,
                None,
                "supplier_rebate_tier",
                0,
                (ts_base - timedelta(hours=2)).replace(tzinfo=None),
            ))
        if day_offset % 4 == 0:
            sample_events.append((
                str(uuid.uuid4()),
                "mock-oid-finance",
                "chloe.ouellet@acme.com",
                "Finance",
                json.dumps(["finance_group", "all_employees"]),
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
            "chloe.ouellet@acme.com",
            "Finance",
            json.dumps(["finance_group", "all_employees"]),
            "search",
            None,
            None,
            "budget_variance",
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
        "sales_group",
        "hr_group",
        "research_group",
        "it_group",
        "executive_group",
        "admin_group",
        "all_employees",
        "SELECT_ALL_USERS",
    }
    for r in rows:
        base.add(r[0])
    return sorted(base)
