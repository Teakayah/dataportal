-- Set USE CATALOG and USE SCHEMA to the dedicated Portal schema before running.
CREATE TABLE IF NOT EXISTS portal_workspaces (
  workspace_id STRING NOT NULL, name STRING, description STRING, domain STRING,
  steward_email STRING, pbi_workspace_guid STRING, workspace_url STRING, is_discoverable BOOLEAN,
  sync_source STRING, last_synced_at STRING, created_at STRING, updated_at STRING
) USING DELTA;

CREATE TABLE IF NOT EXISTS portal_dashboards (
  dashboard_id STRING NOT NULL, workspace_id STRING, name STRING, description STRING, report_type STRING,
  pbi_report_guid STRING, embed_or_deep_url STRING, domain STRING, steward_email STRING, refresh_cadence STRING,
  last_refreshed_at STRING, is_featured BOOLEAN, is_discoverable BOOLEAN, linked_tables STRING, tags STRING,
  created_at STRING, updated_at STRING
) USING DELTA;

CREATE TABLE IF NOT EXISTS portal_permissions (
  perm_id STRING NOT NULL, asset_type STRING, asset_id STRING, principal STRING, privilege STRING
) USING DELTA;

CREATE TABLE IF NOT EXISTS portal_announcements (
  announcement_id STRING NOT NULL, title STRING, body STRING, category STRING, target_groups STRING,
  is_active BOOLEAN, created_by STRING, created_at STRING
) USING DELTA;

CREATE TABLE IF NOT EXISTS portal_preferences (
  pref_id STRING NOT NULL, user_oid STRING, asset_type STRING, asset_id STRING, pref_type STRING, updated_at STRING
) USING DELTA;

CREATE TABLE IF NOT EXISTS access_requests (
  request_id STRING NOT NULL, user_oid STRING, user_email STRING, user_name STRING, asset_type STRING,
  asset_id STRING, asset_name STRING, steward_email STRING, justification STRING, status STRING, created_at STRING,
  resolved_at STRING, resolved_by STRING
) USING DELTA;

CREATE TABLE IF NOT EXISTS brand_profiles (
  version BIGINT NOT NULL, company_name STRING, logo_url STRING, logo_alt_en STRING, logo_alt_fr STRING,
  default_theme_mode STRING, light_tokens_json STRING, dark_tokens_json STRING, is_active BOOLEAN,
  published_by STRING, published_at STRING
) USING DELTA;

CREATE TABLE IF NOT EXISTS brand_logos (
  asset_id STRING NOT NULL, content_type STRING, data_b64 STRING, alt_en STRING, alt_fr STRING,
  uploaded_by STRING, created_at STRING
) USING DELTA;

CREATE TABLE IF NOT EXISTS user_settings (
  user_oid STRING NOT NULL, theme_mode STRING, updated_at STRING
) USING DELTA;

CREATE TABLE IF NOT EXISTS portal_events (
  event_id STRING NOT NULL, user_oid STRING, user_email STRING, department STRING, user_groups STRING,
  event_type STRING, asset_type STRING, asset_id STRING, query_text STRING, results_count BIGINT, `timestamp` STRING
) USING DELTA;

CREATE TABLE IF NOT EXISTS admin_audit_log (
  event_id STRING NOT NULL, correlation_id STRING, service STRING, environment STRING,
  actor_email STRING, actor_role STRING, action STRING, resource STRING, outcome STRING,
  created_at STRING, details_json STRING
) USING DELTA;

CREATE TABLE IF NOT EXISTS portal_utilization_snapshots (
  sync_id STRING NOT NULL, entity_type STRING, entity_id STRING, payload_json STRING,
  status STRING, created_at STRING, created_by STRING
) USING DELTA;

CREATE TABLE IF NOT EXISTS ui_theme_preferences (
  id STRING NOT NULL, theme_mode STRING
) USING DELTA;
