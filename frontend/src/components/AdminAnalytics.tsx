import React, { useState } from "react";
import { formatTableTitle } from "../i18n";
import type { UtilizationAnalytics } from "../types";
import { Icon } from "./Icon";

/** Props for the {@link AdminAnalytics} stewardship telemetry dashboard. */
export interface AdminAnalyticsProps {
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
        `Queued ${res.sync_id} to user_data.pending_sync (queue depth: ${res.pending_queue_depth}) for ${res.target_table}.`
      );
      await onRefresh();
    } catch (err) {
      setSyncMessage(err instanceof Error ? err.message : "Databricks sync queue failed.");
    } finally {
      setSyncing(false);
    }
  };

  if (!analytics) {
    return (
      <div className="card-rule" role="status" aria-live="polite">
        <p className="p-small">Loading utilization insights...</p>
      </div>
    );
  }

  const s = analytics.summary;
  const maxDeptEvents = Math.max(1, ...analytics.by_department.map((d) => d.events));

  return (
    <div style={{ display: "grid", gap: 32 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12 }}>
        <div>
          <div className="eyebrow">§ Portal utilization telemetry ({analytics.window_days}d window)</div>
          <h2 className="h3" style={{ margin: "4px 0 0" }}>
            Adoption, handoffs &amp; search coverage
          </h2>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button type="button" className="btn sec sm" onClick={() => onRefresh()}>
            <Icon name="refresh" size={13} />
            <span>Refresh</span>
          </button>
          <a
            href="/api/v1/admin/analytics/export.csv"
            className="btn sec sm"
            download="portal_utilization.csv"
          >
            <Icon name="download" size={13} />
            <span>Export CSV</span>
          </a>
          <button type="button" className="btn accent sm" disabled={syncing} onClick={handleSync}>
            <Icon name="db" size={13} />
            <span>{syncing ? "Queueing..." : "Queue Databricks sync"}</span>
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
          <div className="eyebrow">DAU / MAU</div>
          <div className="kpi-value">
            {s.dau} <span style={{ fontSize: 18, color: "var(--ink-40)" }}>/ {s.mau}</span>
          </div>
          <div className="meta mono">WAU: {s.wau} active users</div>
        </div>
        <div className="kpi-cell">
          <div className="eyebrow">Power BI opens</div>
          <div className="kpi-value">{s.pbi_opens}</div>
          <div className="meta mono">{s.total_events} total events</div>
        </div>
        <div className="kpi-cell">
          <div className="eyebrow">Dictionary handoffs</div>
          <div className="kpi-value">{s.dictionary_handoffs}</div>
          <div className="meta mono">Tables inspected via portal</div>
        </div>
        <div className="kpi-cell">
          <div className="eyebrow">Zero-result search rate</div>
          <div className="kpi-value">{s.zero_result_rate_pct}%</div>
          <div className="meta mono">
            {s.zero_result_searches} of {s.total_searches} searches
          </div>
        </div>
        <div className="kpi-cell">
          <div className="eyebrow">Pending queues</div>
          <div className="kpi-value">{s.pending_access_requests}</div>
          <div className="meta mono">Databricks sync queue: {s.pending_databricks_sync}</div>
        </div>
      </div>

      <div className="admin-two-col-grid">
        <div className="card-surface">
          <h3 className="eyebrow" style={{ margin: "0 0 14px" }}>
            Utilization by department
          </h3>
          <div style={{ display: "grid", gap: 14 }}>
            {analytics.by_department.map((dept) => {
              const pct = Math.round((dept.events / maxDeptEvents) * 100);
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
                    <strong>{dept.department}</strong>
                    <span className="mono" style={{ fontSize: 12, color: "var(--ink-60)" }}>
                      {dept.events} events · {dept.active_users} users · {dept.pbi_opens} PBI · {dept.dd_handoffs} DD
                    </span>
                  </div>
                  <div
                    className="bar-track"
                    role="progressbar"
                    aria-valuenow={pct}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-label={`${dept.department}: ${dept.events} events`}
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
            Top opened reports &amp; tables
          </h3>
          <table className="editorial-table">
            <caption className="sr-only">Top opened Power BI reports and Data Dictionary tables</caption>
            <thead>
              <tr>
                <th scope="col">Asset</th>
                <th scope="col">Domain</th>
                <th scope="col" style={{ textAlign: "right" }}>Opens</th>
                <th scope="col" style={{ textAlign: "right" }}>Users</th>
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
                        ? `${item.asset_type} · ${item.asset_name}`
                        : item.asset_type}
                    </div>
                  </td>
                  <td>{item.domain}</td>
                  <td className="mono" style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                    {item.opens}
                  </td>
                  <td className="mono" style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                    {item.unique_users}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card-surface">
        <h3 className="eyebrow" style={{ margin: "0 0 12px" }}>
          Zero-result search gaps (unmet demand)
        </h3>
        <table className="editorial-table">
          <caption className="sr-only">Queries returning zero search results</caption>
          <thead>
            <tr>
              <th scope="col">Search query</th>
              <th scope="col">Count</th>
              <th scope="col">Department</th>
              <th scope="col">Last seen</th>
              <th scope="col">Action</th>
            </tr>
          </thead>
          <tbody>
            {analytics.zero_result_queries.map((zq) => (
              <tr key={zq.query}>
                <td className="mono">{zq.query}</td>
                <td className="mono">{zq.search_count}</td>
                <td>{zq.department}</td>
                <td className="mono" style={{ fontSize: 12 }}>
                  {zq.last_seen}
                </td>
                <td>
                  <button
                    type="button"
                    className="btn sm sec"
                    onClick={() => onJumpToCatalogWithQuery(zq.query)}
                  >
                    <Icon name="plus" size={12} />
                    <span>Add catalog entry</span>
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
