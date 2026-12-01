/** Supported UI language codes. */
export type Locale = "en" | "fr";

/** Supported color theme modes. */
export type ThemeMode = "system" | "light" | "dark";

/** Top-level portal navigation views. */
export type PortalTab = "overview" | "workspaces" | "search" | "assistant" | "admin";

/** Authenticated user profile and effective RBAC group context. */
export interface UserProfile {
  oid: string;
  email: string;
  name: string;
  department: string;
  groups: string[];
  effective_groups: string[];
  simulated_groups: string[] | null;
  is_admin: boolean;
  is_editor: boolean;
  is_simulating: boolean;
  roles?: string[];
}

/** Development/preview persona available when mock authentication is enabled. */
export interface MockPersona {
  id: string;
  label: string;
  name: string;
  email: string;
  department: string;
  groups: string[];
  is_admin: boolean;
  description: string;
}

/** Runtime authentication configuration returned by `/api/v1/auth/config`. */
export interface AuthConfigResponse {
  environment: string;
  mock_auth_enabled: boolean;
  oidc_enabled?: boolean;
  authenticated?: boolean;
}

/** Power BI workspace metadata enriched with effective user access and pin state. */
export interface WorkspaceOut {
  workspace_id: string;
  name: string;
  description: string;
  domain: string;
  steward_email: string;
  pbi_workspace_guid: string;
  workspace_url: string;
  is_discoverable: boolean;
  sync_source: string;
  last_synced_at: string | null;
  has_access: boolean;
  access_status: "granted" | "discoverable";
  granted_via: string[];
  required_groups: string[];
  dashboard_count: number;
  is_pinned: boolean;
}

/** Power BI dashboard/report metadata with linked Data Dictionary tables and access status. */
export interface DashboardOut {
  dashboard_id: string;
  workspace_id: string;
  workspace_name: string | null;
  name: string;
  description: string;
  report_type: string;
  pbi_report_guid: string;
  embed_or_deep_url: string;
  domain: string;
  steward_email: string;
  refresh_cadence: string;
  last_refreshed_at: string | null;
  is_featured: boolean;
  is_discoverable: boolean;
  linked_tables: string[];
  tags: string[];
  has_access: boolean;
  access_status: "granted" | "discoverable";
  granted_via: string[];
  required_groups: string[];
  is_pinned: boolean;
}

/** Catalog announcement or maintenance notice targeted to specific Entra groups. */
export interface AnnouncementOut {
  announcement_id: string;
  title: string;
  body: string;
  category: "notice" | "release" | "maintenance";
  target_groups: string[];
  is_active: boolean;
  created_by: string;
  created_at: string;
}

/** Summary metadata for a verified Unity Catalog dataset from Data Dictionary. */
export interface DictionaryTableSummary {
  full_name: string;
  catalog_name: string;
  schema_name: string;
  table_name: string;
  table_description: string | null;
  table_type: string | null;
  dq_score: string | null;
  dq_status: string | null;
  steward_email: string | null;
  domain: string | null;
  updated_at: string | null;
  is_pinned: boolean;
}

/** Column-level schema and business definition for a dataset preview. */
export interface ColumnInfo {
  column_name: string;
  data_type: string;
  description: string | null;
}

/** Detailed Data Dictionary view for a single table including columns and deep link. */
export interface DictionaryTableDetail {
  full_name: string;
  description: string | null;
  steward_email: string | null;
  domain: string | null;
  dq_score: string | null;
  dq_status?: string | null;
  columns: ColumnInfo[];
  dd_app_link: string;
}

/** User preference record representing a pinned item or recently opened asset. */
export interface PreferenceItem {
  asset_type: "workspace" | "dashboard" | "table";
  asset_id: string;
  pref_type: "pin" | "recent";
  updated_at: string | null;
}

/** Conditional access request submitted by a user and reviewed by a steward. */
export interface AccessRequestOut {
  request_id: string;
  user_oid: string;
  user_email: string;
  user_name: string;
  asset_type: "workspace" | "dashboard";
  asset_id: string;
  asset_name: string;
  steward_email: string;
  justification: string;
  status: "pending" | "approved" | "rejected";
  created_at: string;
  resolved_at: string | null;
  resolved_by: string | null;
}

/** Initial portal bootstrap payload returned for the authenticated user. */
export interface BootstrapResponse {
  user: UserProfile;
  dd_app_url: string;
  dd_handoff_url?: string | null;
  dictionary_catalog_available?: boolean;
  workspaces: WorkspaceOut[];
  dashboards: DashboardOut[];
  tables: DictionaryTableSummary[];
  announcements: AnnouncementOut[];
  pinned_items: PreferenceItem[];
  recent_items: PreferenceItem[];
  my_access_requests: AccessRequestOut[];
  stats: {
    granted_workspaces: number;
    granted_dashboards: number;
    granted_tables: number;
    last_synced: string;
  };
  available_groups: string[];
  theme_mode?: ThemeMode | null;
}

/** Public active company brand profile returned by `/api/v1/brand/active`. */
export interface BrandProfile {
  version: number;
  company_name: string;
  logo_url: string;
  logo_alt_en: string;
  logo_alt_fr: string;
  default_theme_mode: ThemeMode;
  light_tokens: Record<string, string>;
  dark_tokens: Record<string, string>;
  published_by: string;
  published_at: string;
}

/** Versioned company brand profile item returned by `/api/v1/admin/brand/profiles`. */
export interface BrandVersion extends BrandProfile {
  is_active: boolean;
}

/** Single WCAG 2.1 AA contrast check outcome. */
export interface ContrastCheck {
  mode: string;
  pair: string;
  fg: string;
  bg: string;
  ratio: number;
  required: number;
  passed: boolean;
}

/** Preview validation response from `/api/v1/admin/brand/preview`. */
export interface BrandPreviewResponse {
  valid: boolean;
  contrast_checks: ContrastCheck[];
  profile: BrandProfile;
}

/** Combined search response spanning workspaces, dashboards, and Data Dictionary tables. */
export interface UnifiedSearchResponse {
  query: string;
  workspaces: WorkspaceOut[];
  dashboards: DashboardOut[];
  tables: DictionaryTableSummary[];
  total_count: number;
}

/** Data steward contact recommendation returned by the Guided Helper. */
export interface StewardRecommendation {
  steward_email: string;
  domain: string;
  asset_names: string[];
}

/** Guided Helper recommendation payload matching a user question to reports, datasets, and stewards. */
export interface AssistantResponse {
  intent: string;
  question: string;
  summary: string;
  recommended_action: string;
  dashboards: DashboardOut[];
  tables: DictionaryTableSummary[];
  stewards: StewardRecommendation[];
  used_llm: boolean;
}

/** Aggregated portal adoption, handoff, and search-gap telemetry for stewards. */
export interface UtilizationAnalytics {
  window_days: number;
  summary: {
    dau: number;
    wau: number;
    mau: number;
    total_events: number;
    pbi_opens: number;
    dictionary_handoffs: number;
    total_searches: number;
    zero_result_searches: number;
    zero_result_rate_pct: number;
    pending_access_requests: number;
    pending_databricks_sync: number;
  };
  by_department: Array<{
    department: string;
    events: number;
    active_users: number;
    pbi_opens: number;
    dd_handoffs: number;
  }>;
  top_assets: Array<{
    asset_id: string;
    asset_name: string;
    asset_type: string;
    domain: string;
    opens: number;
    unique_users: number;
  }>;
  zero_result_queries: Array<{
    query: string;
    search_count: number;
    last_seen: string;
    department: string;
  }>;
  daily_trend: Array<{
    day: string;
    total_events: number;
    pbi_opens: number;
    dd_handoffs: number;
  }>;
}
