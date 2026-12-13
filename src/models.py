"""Pydantic request and response schemas for the Data Portal API."""
from __future__ import annotations

from typing import Optional
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator


def validate_http_url(value: str) -> str:
    """Validate that ``value`` is a well-formed ``http://`` or ``https://`` URL."""
    stripped = value.strip()
    parsed = urlparse(stripped)
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.netloc
        or any(ch in stripped for ch in ("\r", "\n", "\x00"))
    ):
        raise ValueError("URL must use an http:// or https:// scheme with a valid host.")
    return stripped


class UserProfile(BaseModel):
    """Authenticated user profile returned to the frontend, including simulation state."""

    oid: str
    email: str
    name: str
    department: str
    groups: list[str]
    effective_groups: list[str]
    simulated_groups: Optional[list[str]] = None
    is_admin: bool
    is_editor: bool
    is_simulating: bool = False
    roles: list[str] = Field(default_factory=list)


class MockPersona(BaseModel):
    """Pre-configured development persona exposed by the mock login switcher."""

    id: str
    label: str
    name: str
    email: str
    department: str
    groups: list[str]
    is_admin: bool
    description: str


class MockLoginRequest(BaseModel):
    """Request payload for selecting a development mock persona."""

    persona: str = Field(..., min_length=1, max_length=64)


class WorkspaceOut(BaseModel):
    """Power BI workspace catalog item enriched with RBAC access status and pin state."""

    workspace_id: str
    name: str
    description: str
    domain: str
    steward_email: str
    pbi_workspace_guid: str
    workspace_url: str
    is_discoverable: bool
    sync_source: str
    last_synced_at: Optional[str] = None
    has_access: bool
    access_status: str  # "granted" | "discoverable"
    granted_via: list[str] = Field(default_factory=list)
    required_groups: list[str] = Field(default_factory=list)
    dashboard_count: int = 0
    is_pinned: bool = False


class DashboardOut(BaseModel):
    """Power BI dashboard/report catalog item enriched with RBAC access status and lineage links."""

    dashboard_id: str
    workspace_id: str
    workspace_name: Optional[str] = None
    name: str
    description: str
    report_type: str
    pbi_report_guid: str
    embed_or_deep_url: str
    domain: str
    steward_email: str
    refresh_cadence: str
    last_refreshed_at: Optional[str] = None
    is_featured: bool
    is_discoverable: bool
    linked_tables: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    has_access: bool
    access_status: str  # "granted" | "discoverable"
    granted_via: list[str] = Field(default_factory=list)
    required_groups: list[str] = Field(default_factory=list)
    is_pinned: bool = False


class AnnouncementOut(BaseModel):
    """Targeted portal governance notice or release announcement."""

    announcement_id: str
    title: str
    body: str
    category: str
    target_groups: list[str] = Field(default_factory=list)
    is_active: bool
    created_by: str
    created_at: str


class DictionaryTableSummary(BaseModel):
    """Summary metadata for a Unity Catalog table authorized for the caller."""

    full_name: str
    catalog_name: str
    schema_name: str
    table_name: str
    table_description: Optional[str] = None
    table_type: Optional[str] = None
    dq_score: Optional[str] = None
    dq_status: Optional[str] = None
    steward_email: Optional[str] = None
    domain: Optional[str] = None
    updated_at: Optional[str] = None
    is_pinned: bool = False


class ColumnInfo(BaseModel):
    """Column-level schema and business definition for a Data Dictionary table."""

    column_name: str
    data_type: str
    description: Optional[str] = None


class DictionaryTableDetail(BaseModel):
    """Detailed Data Dictionary view of a table, including columns and deep-link URL."""

    full_name: str
    description: Optional[str] = None
    steward_email: Optional[str] = None
    domain: Optional[str] = None
    dq_score: Optional[str] = None
    dq_status: Optional[str] = None
    columns: list[ColumnInfo] = Field(default_factory=list)
    dd_app_link: str


class PreferenceItem(BaseModel):
    """Persisted user shelf item (either a pin or a recently opened asset)."""

    asset_type: str  # "workspace" | "dashboard" | "table"
    asset_id: str
    pref_type: str = "pin"  # "pin" | "recent"
    updated_at: Optional[str] = None


class PreferenceRequest(BaseModel):
    """Request body to pin or mark an asset as recently accessed."""

    asset_type: str = Field(..., pattern="^(workspace|dashboard|table)$")
    asset_id: str = Field(..., min_length=1, max_length=255)
    pref_type: str = Field("pin", pattern="^(pin|recent)$")


class EventRequest(BaseModel):
    """Client-side telemetry event payload logged to ``user_data.portal_events``."""

    event_type: str = Field(
        ...,
        pattern="^(page_view|dashboard_open|workspace_open|dictionary_handoff|search|assistant_query|access_request)$",
    )
    asset_type: Optional[str] = None
    asset_id: Optional[str] = None
    query_text: Optional[str] = None
    results_count: Optional[int] = None


class AccessRequestCreate(BaseModel):
    """User submission requesting Entra group access to a discoverable asset."""

    asset_type: str = Field(..., pattern="^(workspace|dashboard)$")
    asset_id: str = Field(..., min_length=1, max_length=128)
    justification: str = Field(..., min_length=4, max_length=1000)


class AccessRequestOut(BaseModel):
    """Persisted access request record with resolution metadata."""

    request_id: str
    user_oid: str
    user_email: str
    user_name: str
    asset_type: str
    asset_id: str
    asset_name: str
    steward_email: str
    justification: str
    status: str  # "pending" | "approved" | "rejected"
    created_at: str
    resolved_at: Optional[str] = None
    resolved_by: Optional[str] = None


class AccessRequestUpdate(BaseModel):
    """Administrator decision payload to approve or reject an access request."""

    status: str = Field(..., pattern="^(approved|rejected|denied)$")
    grant_group: Optional[str] = None


class UnifiedSearchResponse(BaseModel):
    """Cross-catalog search results grouped across workspaces, dashboards, and tables."""

    query: str
    workspaces: list[WorkspaceOut] = Field(default_factory=list)
    dashboards: list[DashboardOut] = Field(default_factory=list)
    tables: list[DictionaryTableSummary] = Field(default_factory=list)
    total_count: int = 0
    dataset_total_count: int = 0
    dictionary_catalog_available: bool = True


class AssistantQueryRequest(BaseModel):
    """Input payload for the 'Where do I find X?' guided support assistant."""

    intent: str = Field(
        "kpi_dashboard",
        pattern="^(kpi_dashboard|table_definition|lineage_trace|access_help)$",
    )
    domain: Optional[str] = Field(None, max_length=100)
    question: str = Field(..., min_length=2, max_length=500)
    locale: str = Field("en", pattern="^(en|fr)$")


class StewardRecommendation(BaseModel):
    """Recommended data steward contact and the matched assets they own."""

    steward_email: str
    domain: str
    asset_names: list[str] = Field(default_factory=list)


class AssistantResponse(BaseModel):
    """Guided assistant response combining editorial guidance, ranked assets, and stewards."""

    intent: str
    question: str
    domain: Optional[str] = None
    summary: str
    recommended_action: str
    dashboards: list[DashboardOut] = Field(default_factory=list)
    tables: list[DictionaryTableSummary] = Field(default_factory=list)
    stewards: list[StewardRecommendation] = Field(default_factory=list)
    used_llm: bool = False


class WorkspaceUpsert(BaseModel):
    """Admin payload to create or update a curated Power BI workspace entry."""

    workspace_id: Optional[str] = None
    name: str = Field(..., min_length=2, max_length=160)
    description: str = Field(..., min_length=2, max_length=1000)
    domain: str = Field(..., min_length=2, max_length=100)
    steward_email: str = Field(..., min_length=3, max_length=160)
    pbi_workspace_guid: Optional[str] = None
    workspace_url: str = Field(..., min_length=4, max_length=500)
    is_discoverable: bool = True
    groups: list[str] = Field(default_factory=lambda: ["SELECT_ALL_USERS"])

    @field_validator("workspace_url")
    @classmethod
    def _validate_workspace_url(cls, value: str) -> str:
        """Ensure ``workspace_url`` uses an ``http://`` or ``https://`` scheme."""
        return validate_http_url(value)


class DashboardUpsert(BaseModel):
    """Admin payload to create or update a curated Power BI dashboard/report entry."""

    dashboard_id: Optional[str] = None
    workspace_id: str = Field(..., min_length=1, max_length=128)
    name: str = Field(..., min_length=2, max_length=160)
    description: str = Field(..., min_length=2, max_length=1000)
    report_type: str = Field("Report", max_length=40)
    pbi_report_guid: Optional[str] = None
    embed_or_deep_url: str = Field(..., min_length=4, max_length=500)
    domain: str = Field(..., min_length=2, max_length=100)
    steward_email: str = Field(..., min_length=3, max_length=160)
    refresh_cadence: str = Field("Daily · 05:00 UTC", max_length=80)
    is_featured: bool = False
    is_discoverable: bool = True
    linked_tables: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    groups: list[str] = Field(default_factory=list)

    @field_validator("embed_or_deep_url")
    @classmethod
    def _validate_embed_url(cls, value: str) -> str:
        """Ensure ``embed_or_deep_url`` uses an ``http://`` or ``https://`` scheme."""
        return validate_http_url(value)


class AnnouncementCreate(BaseModel):
    """Admin payload to publish a targeted portal announcement."""

    title: str = Field(..., min_length=2, max_length=200)
    body: str = Field(..., min_length=2, max_length=2000)
    category: str = Field("notice", pattern="^(notice|release|maintenance)$")
    target_groups: list[str] = Field(default_factory=lambda: ["SELECT_ALL_USERS"])


class BootstrapResponse(BaseModel):
    """Initial SPA hydration payload containing user profile, authorized catalog, and stats."""

    user: UserProfile
    dd_app_url: str
    dd_handoff_url: str | None = None
    dictionary_catalog_available: bool = True
    workspaces: list[WorkspaceOut]
    dashboards: list[DashboardOut]
    tables: list[DictionaryTableSummary]
    announcements: list[AnnouncementOut]
    pinned_items: list[PreferenceItem]
    recent_items: list[PreferenceItem]
    my_access_requests: list[AccessRequestOut]
    stats: dict[str, str | int]
    available_groups: list[str]
    theme_mode: Optional[str] = None


class ThemePreferenceRequest(BaseModel):
    """Request payload to persist the authenticated user's theme mode."""

    theme_mode: str = Field(..., pattern="^(system|light|dark)$")


class BrandProfileOut(BaseModel):
    """Public active company brand profile consumed by Portal, Dictionary, and Admin Console."""

    version: int
    company_name: str
    logo_url: str
    logo_alt_en: str
    logo_alt_fr: str
    default_theme_mode: str
    light_tokens: dict[str, str]
    dark_tokens: dict[str, str]
    published_by: str
    published_at: str


class BrandVersionOut(BrandProfileOut):
    """Versioned brand profile entry including active flag."""

    is_active: bool = False


class BrandProfilePayload(BaseModel):
    """Candidate brand profile tokens and metadata for preview or publish."""

    company_name: Optional[str] = Field(None, min_length=1, max_length=120)
    logo_url: Optional[str] = Field(None, min_length=1, max_length=500)
    logo_alt_en: Optional[str] = Field(None, min_length=1, max_length=200)
    logo_alt_fr: Optional[str] = Field(None, min_length=1, max_length=200)
    default_theme_mode: Optional[str] = Field(None, pattern="^(system|light|dark)$")
    light_tokens: Optional[dict[str, str]] = None
    dark_tokens: Optional[dict[str, str]] = None


class ContrastCheckOut(BaseModel):
    """WCAG 2.1 AA contrast check outcome for a single foreground/background token pair."""

    mode: str
    pair: str
    fg: str
    bg: str
    ratio: float
    required: float
    passed: bool


class BrandPreviewResponse(BaseModel):
    """Validation result for a candidate brand profile without persistence."""

    valid: bool
    contrast_checks: list[ContrastCheckOut]
    profile: BrandProfileOut


class AdminStatusResponse(BaseModel):
    """Standardized operational status response for Admin Console aggregation."""

    service: str
    environment: str
    version: str
    git_sha: str
    status: str
    checked_at: str
    last_successful_sync_at: Optional[str] = None
    last_failure: Optional[str] = None
    metrics: dict[str, int | str | float | bool] = Field(default_factory=dict)
    diagnostics_url: str = "/health/ready"


class AdminAuditEventOut(BaseModel):
    """Standardized administrative audit log entry."""

    event_id: str
    correlation_id: str
    service: str
    environment: str
    actor_email: str
    actor_role: str
    action: str
    resource: str
    outcome: str
    created_at: str
    details: dict = Field(default_factory=dict)
