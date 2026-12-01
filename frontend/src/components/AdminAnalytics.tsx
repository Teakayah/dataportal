import React, { useState } from "react";
import {
  formatDateTime,
  formatDomain,
  formatNumber,
  formatPercent,
  formatShelfDepartment,
  formatTableTitle,
  t,
  translateApiError,
} from "../i18n";
import type { Locale, UtilizationAnalytics } from "../types";
import { Icon } from "./Icon";

/** Props for the {@link AdminAnalytics} stewardship telemetry dashboard. */
export interface AdminAnalyticsProps {
  locale: Locale;
  analytics: UtilizationAnalytics | null;
  onRefresh: () => Promise<void>;
  onSyncDatabricks: () => Promise<{
    sync_id: string;
    status: string;
    queued_at: string;
    pending_queue_depth: number;
    target_table: string;
  }>;
  onJumpToCatalogWithQuery: (query: string) => void;
}

/**
 * Renders portal utilization KPIs, department activity breakdowns, top opened
 * assets, zero-result search gaps, CSV export, and Databricks outbox sync controls.
 */
export function AdminAnalytics({
  locale,
  analytics,
  onRefresh,
  onSyncDatabricks,
  onJumpToCatalogWithQuery,
}: AdminAnalyticsProps) {
  const [syncMessage, setSyncMessage] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);

  const handleSync = async () => {
    setSyncing(true);
    try {
      const res = await onSyncDatabricks();
      setSyncMessage(
        t(locale, "admin.sync_queued", {
          sync_id: res.sync_id,
          depth: formatNumber(locale, res.pending_queue_depth),
          target: res.target_table,
        })
      );
      await onRefresh();
    } catch (err) {
      setSyncMessage(translateApiError(locale, err, "admin.sync_failed"));
    } finally {
      setSyncing(false);
    }
  };

  if (!analytics) {
    return (
      <div className="card-rule" role="status" aria-live="polite">
        <p className="p-small">{t(locale, "admin.loading_insights")}</p>
      </div>
    );
  }

  const s = analytics.summary;
  const maxDeptEvents = Math.max(1, ...analytics.by_department.map((d) => d.events));

  return (
    <div style={{ display: "grid", gap: 32 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12 }}>
        <div>
          <div className="eyebrow">
            {t(locale, "admin.analytics_eyebrow", { days: formatNumber(locale, analytics.window_days) })}
          </div>
          <h2 className="h3" style={{ margin: "4px 0 0" }}>
            {t(locale, "admin.analytics_title")}
          </h2>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button type="button" className="btn sec sm" onClick={() => onRefresh()}>
            <Icon name="refresh" size={13} />
            <span>{t(locale, "admin.refresh")}</span>
          </button>
          <a
            href="/api/v1/admin/analytics/export.csv"
            className="btn sec sm"
            download="portal_utilization.csv"
          >
            <Icon name="download" size={13} />
            <span>{t(locale, "admin.export_csv")}</span>
          </a>
          <button type="button" className="btn accent sm" disabled={syncing} onClick={handleSync}>
            <Icon name="db" size={13} />
            <span>{syncing ? t(locale, "admin.syncing_databricks") : t(locale, "admin.sync_databricks")}</span>
          </button>
        </div>
      </div>

      <div role="status" aria-live="polite">
        {syncMessage ? (
          <div className="notice-strip">
            <span>{syncMessage}</span>
          </div>
        ) : null}
      </div>

      <div className="kpi-strip">
        <div className="kpi-cell">
          <div className="eyebrow">{t(locale, "admin.kpi_dau_mau")}</div>
          <div className="kpi-value">
            {formatNumber(locale, s.dau)}{" "}
            <span style={{ fontSize: 18, color: "var(--ink-40)" }}>/ {formatNumber(locale, s.mau)}</span>
          </div>
          <div className="meta mono">{t(locale, "admin.kpi_wau_active", { wau: formatNumber(locale, s.wau) })}</div>
        </div>
        <div className="kpi-cell">
          <div className="eyebrow">{t(locale, "admin.kpi_pbi_opens")}</div>
          <div className="kpi-value">{formatNumber(locale, s.pbi_opens)}</div>
          <div className="meta mono">
            {t(locale, "admin.kpi_total_events", { count: formatNumber(locale, s.total_events) })}
          </div>
        </div>
        <div className="kpi-cell">
          <div className="eyebrow">{t(locale, "admin.kpi_dd_handoffs")}</div>
          <div className="kpi-value">{formatNumber(locale, s.dictionary_handoffs)}</div>
          <div className="meta mono">{t(locale, "admin.kpi_tables_inspected")}</div>
        </div>
        <div className="kpi-cell">
          <div className="eyebrow">{t(locale, "admin.kpi_zero_rate")}</div>
          <div className="kpi-value">{formatPercent(locale, s.zero_result_rate_pct)}</div>
          <div className="meta mono">
            {t(locale, "admin.kpi_zero_of_total", {
              zero: formatNumber(locale, s.zero_result_searches),
              total: formatNumber(locale, s.total_searches),
            })}
          </div>
        </div>
        <div className="kpi-cell">
          <div className="eyebrow">{t(locale, "admin.kpi_pending_queues")}</div>
          <div className="kpi-value">{formatNumber(locale, s.pending_access_requests)}</div>
          <div className="meta mono">
            {t(locale, "admin.kpi_databricks_queue", { count: formatNumber(locale, s.pending_databricks_sync) })}
          </div>
        </div>
      </div>

      <div className="admin-two-col-grid">
        <div className="card-surface">
          <h3 className="eyebrow" style={{ margin: "0 0 14px" }}>
            {t(locale, "admin.dept_title")}
          </h3>
          <div style={{ display: "grid", gap: 14 }}>
            {analytics.by_department.map((dept) => {
              const pct = Math.round((dept.events / maxDeptEvents) * 100);
              const deptName = formatShelfDepartment(locale, dept.department);
              return (
                <div key={dept.department}>
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "baseline",
                      flexWrap: "wrap",
                      gap: 6,
                      fontSize: 13,
                      marginBottom: 4,
                    }}
                  >
                    <strong>{deptName}</strong>
                    <span className="mono" style={{ fontSize: 12, color: "var(--ink-60)" }}>
                      {t(locale, "admin.dept_summary", {
                        events: formatNumber(locale, dept.events),
                        users: formatNumber(locale, dept.active_users),
                        pbi: formatNumber(locale, dept.pbi_opens),
                        dd: formatNumber(locale, dept.dd_handoffs),
                      })}
                    </span>
                  </div>
                  <div
                    className="bar-track"
                    role="progressbar"
                    aria-valuenow={pct}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-label={t(locale, "admin.dept_aria", {
                      dept: deptName,
                      events: formatNumber(locale, dept.events),
                    })}
                  >
                    <div className="bar-fill accent" style={{ width: `${pct}%` }} />
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        <div className="card-surface">
          <h3 className="eyebrow" style={{ margin: "0 0 14px" }}>
            {t(locale, "admin.top_assets_title")}
          </h3>
          <table className="editorial-table">
            <caption className="sr-only">{t(locale, "admin.top_assets_caption")}</caption>
            <thead>
              <tr>
                <th scope="col">{t(locale, "admin.col_asset")}</th>
                <th scope="col">{t(locale, "admin.col_domain")}</th>
                <th scope="col" style={{ textAlign: "right" }}>{t(locale, "admin.col_opens")}</th>
                <th scope="col" style={{ textAlign: "right" }}>{t(locale, "admin.col_users")}</th>
              </tr>
            </thead>
            <tbody>
              {analytics.top_assets.map((item) => (
                <tr key={item.asset_id}>
                  <td>
                    <div style={{ fontWeight: 500 }}>
                      {item.asset_type === "table"
                        ? formatTableTitle(item.asset_name)
                        : item.asset_name}
                    </div>
                    <div className="mono" style={{ fontSize: 11, color: "var(--ink-40)" }}>
                      {item.asset_type === "table"
                        ? `${t(locale, "shelf.asset.table")} · ${item.asset_name}`
                        : t(locale, `shelf.asset.${item.asset_type}`)}
                    </div>
                  </td>
                  <td>{formatDomain(locale, item.domain)}</td>
                  <td className="mono" style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                    {formatNumber(locale, item.opens)}
                  </td>
                  <td className="mono" style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                    {formatNumber(locale, item.unique_users)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card-surface">
        <h3 className="eyebrow" style={{ margin: "0 0 12px" }}>
          {t(locale, "admin.gaps_title")}
        </h3>
        <table className="editorial-table">
          <caption className="sr-only">{t(locale, "admin.gaps_caption")}</caption>
          <thead>
            <tr>
              <th scope="col">{t(locale, "admin.col_query")}</th>
              <th scope="col">{t(locale, "admin.col_count")}</th>
              <th scope="col">{t(locale, "admin.col_dept")}</th>
              <th scope="col">{t(locale, "admin.col_last_seen")}</th>
              <th scope="col">{t(locale, "admin.col_action")}</th>
            </tr>
          </thead>
          <tbody>
            {analytics.zero_result_queries.map((zq) => (
              <tr key={zq.query}>
                <td className="mono">{zq.query}</td>
                <td className="mono">{formatNumber(locale, zq.search_count)}</td>
                <td>{formatShelfDepartment(locale, zq.department)}</td>
                <td className="mono" style={{ fontSize: 12 }}>
                  {formatDateTime(locale, zq.last_seen)}
                </td>
                <td>
                  <button
                    type="button"
                    className="btn sm sec"
                    onClick={() => onJumpToCatalogWithQuery(zq.query)}
                  >
                    <Icon name="plus" size={12} />
                    <span>{t(locale, "admin.add_catalog_entry")}</span>
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
