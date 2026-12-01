import React, { useState } from "react";
import { formatDomain, formatNumber, t, translateApiError } from "../i18n";
import type {
  AccessRequestOut,
  AnnouncementOut,
  DashboardOut,
  Locale,
  WorkspaceOut,
} from "../types";
import { Icon } from "./Icon";

/** Props for the {@link AdminCatalog} stewardship catalog and access-request manager. */
export interface AdminCatalogProps {
  locale: Locale;
  workspaces: WorkspaceOut[];
  dashboards: DashboardOut[];
  announcements: AnnouncementOut[];
  accessRequests: AccessRequestOut[];
  availableGroups: string[];
  prefillTitle?: string;
  onSaveWorkspace: (payload: Record<string, unknown>, id?: string) => Promise<void>;
  onDeleteWorkspace: (id: string) => Promise<void>;
  onSaveDashboard: (payload: Record<string, unknown>, id?: string) => Promise<void>;
  onDeleteDashboard: (id: string) => Promise<void>;
  onCreateAnnouncement: (payload: {
    title: string;
    body: string;
    category: string;
    target_groups: string[];
  }) => Promise<void>;
  onDeleteAnnouncement: (id: string) => Promise<void>;
  onResolveRequest: (
    requestId: string,
    status: "approved" | "rejected",
    grantGroup?: string
  ) => Promise<void>;
  onTriggerPbiSync: () => Promise<{
    sync_mode: string;
    workspaces_checked: number;
    dashboards_updated: number;
    permissions_verified: number;
    timestamp: string;
  }>;
}

/**
 * Provides steward CRUD management for Power BI dashboards, workspaces,
 * conditional access requests, catalog notices, and manual Power BI sync.
 */
export function AdminCatalog({
  locale,
  workspaces,
  dashboards,
  announcements,
  accessRequests,
  availableGroups,
  prefillTitle = "",
  onSaveWorkspace,
  onDeleteWorkspace,
  onSaveDashboard,
  onDeleteDashboard,
  onCreateAnnouncement,
  onDeleteAnnouncement,
  onResolveRequest,
  onTriggerPbiSync,
}: AdminCatalogProps) {
  const [subTab, setSubTab] = useState<"dashboards" | "workspaces" | "requests" | "announcements">(
    "dashboards"
  );
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  // Workspace form state
  const [wsName, setWsName] = useState("");
  const [wsDomain, setWsDomain] = useState("Finance");
  const [wsDesc, setWsDesc] = useState("");
  const [wsSteward, setWsSteward] = useState("data.steward@research-org.ca");
  const [wsUrl, setWsUrl] = useState("https://app.powerbi.com/groups/");
  const [wsGroups, setWsGroups] = useState("finance_group");
  const [wsDiscoverable, setWsDiscoverable] = useState(true);

  // Dashboard form state
  const [dbName, setDbName] = useState(prefillTitle);
  const [dbWsId, setDbWsId] = useState(workspaces[0]?.workspace_id || "ws-enterprise-kpis");
  const [dbDomain, setDbDomain] = useState("Finance");
  const [dbDesc, setDbDesc] = useState("");
  const [dbSteward, setDbSteward] = useState("data.steward@research-org.ca");
  const [dbUrl, setDbUrl] = useState("https://app.powerbi.com/groups/");
  const [dbGroups, setDbGroups] = useState("finance_group");
  const [dbTables, setDbTables] = useState("research_org.finance.grant_awards");
  const [dbFeatured, setDbFeatured] = useState(false);

  // Announcement form state
  const [annTitle, setAnnTitle] = useState("");
  const [annBody, setAnnBody] = useState("");
  const [annCat, setAnnCat] = useState("notice");
  const [annGroups, setAnnGroups] = useState("SELECT_ALL_USERS");

  const [grantGroupsByReq, setGrantGroupsByReq] = useState<Record<string, string>>({});

  const runPbiSync = async () => {
    try {
      const res = await onTriggerPbiSync();
      setStatusMsg(
        t(locale, "admin.pbi_sync_done", {
          mode: res.sync_mode,
          workspaces: formatNumber(locale, res.workspaces_checked),
          dashboards: formatNumber(locale, res.dashboards_updated),
          timestamp: res.timestamp,
        })
      );
    } catch (err) {
      setStatusMsg(translateApiError(locale, err, "admin.pbi_sync_failed"));
    }
  };

  const handleAddWorkspace = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await onSaveWorkspace({
        name: wsName,
        domain: wsDomain,
        description: wsDesc,
        steward_email: wsSteward,
        workspace_url: wsUrl,
        is_discoverable: wsDiscoverable,
        groups: wsGroups.split(",").map((s) => s.trim()).filter(Boolean),
      });
      setWsName("");
      setWsDesc("");
      setStatusMsg(t(locale, "admin.workspace_saved"));
    } catch (err) {
      setStatusMsg(translateApiError(locale, err, "admin.workspace_save_failed"));
    }
  };

  const handleAddDashboard = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await onSaveDashboard({
        workspace_id: dbWsId,
        name: dbName,
        domain: dbDomain,
        description: dbDesc,
        steward_email: dbSteward,
        embed_or_deep_url: dbUrl,
        is_featured: dbFeatured,
        is_discoverable: true,
        linked_tables: dbTables.split(",").map((s) => s.trim()).filter(Boolean),
        tags: [dbDomain, "Power BI"],
        groups: dbGroups.split(",").map((s) => s.trim()).filter(Boolean),
      });
      setDbName("");
      setDbDesc("");
      setStatusMsg(t(locale, "admin.dashboard_published"));
    } catch (err) {
      setStatusMsg(translateApiError(locale, err, "admin.dashboard_save_failed"));
    }
  };

  const handleAddAnnouncement = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await onCreateAnnouncement({
        title: annTitle,
        body: annBody,
        category: annCat,
        target_groups: annGroups.split(",").map((s) => s.trim()).filter(Boolean),
      });
      setAnnTitle("");
      setAnnBody("");
      setStatusMsg(t(locale, "admin.notice_published"));
    } catch (err) {
      setStatusMsg(translateApiError(locale, err, "admin.notice_failed"));
    }
  };

  const pendingReqCount = accessRequests.filter((r) => r.status === "pending").length;
  const tabs = [
    ["dashboards", t(locale, "admin.tab_dashboards", { count: formatNumber(locale, dashboards.length) })],
    ["workspaces", t(locale, "admin.tab_workspaces", { count: formatNumber(locale, workspaces.length) })],
    ["requests", t(locale, "admin.tab_requests", { count: formatNumber(locale, pendingReqCount) })],
    ["announcements", t(locale, "admin.tab_notices", { count: formatNumber(locale, announcements.length) })],
  ] as const;

  const handleTabKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>, idx: number) => {
    let nextIdx: number | null = null;
    if (e.key === "ArrowRight") nextIdx = (idx + 1) % tabs.length;
    else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + tabs.length) % tabs.length;
    else if (e.key === "Home") nextIdx = 0;
    else if (e.key === "End") nextIdx = tabs.length - 1;
    if (nextIdx !== null) {
      e.preventDefault();
      const nextId = tabs[nextIdx][0];
      setSubTab(nextId);
      document.getElementById(`catalog-tab-${nextId}`)?.focus();
    }
  };

  return (
    <div style={{ display: "grid", gap: 24 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12 }}>
        <div
          role="tablist"
          aria-label={t(locale, "a11y.catalog_tabs")}
          style={{ display: "flex", gap: 8, flexWrap: "wrap" }}
        >
          {tabs.map(([id, label], idx) => (
            <button
              key={id}
              id={`catalog-tab-${id}`}
              role="tab"
              type="button"
              aria-selected={subTab === id ? "true" : "false"}
              aria-controls={subTab === id ? `catalog-panel-${id}` : undefined}
              tabIndex={subTab === id ? 0 : -1}
              className={`btn sm ${subTab === id ? "" : "sec"}`}
              onClick={() => setSubTab(id)}
              onKeyDown={(e) => handleTabKeyDown(e, idx)}
            >
              {label}
            </button>
          ))}
        </div>

        <button type="button" className="btn sec sm" onClick={runPbiSync}>
          <Icon name="refresh" size={13} />
          <span>{t(locale, "admin.run_pbi_sync")}</span>
        </button>
      </div>

      <div role="status" aria-live="polite">
        {statusMsg ? (
          <div className="notice-strip">
            <span>{statusMsg}</span>
          </div>
        ) : null}
      </div>

      {subTab === "dashboards" ? (
        <div
          role="tabpanel"
          id="catalog-panel-dashboards"
          aria-labelledby="catalog-tab-dashboards"
          className="two-col-grid"
        >
          <div className="card-surface">
            <h2 className="eyebrow" style={{ margin: "0 0 12px" }}>
              {t(locale, "admin.dashboards_registered")}
            </h2>
            <table className="editorial-table">
              <caption className="sr-only">{t(locale, "admin.dashboards_caption")}</caption>
              <thead>
                <tr>
                  <th scope="col">{t(locale, "admin.col_report")}</th>
                  <th scope="col">{t(locale, "admin.col_workspace")}</th>
                  <th scope="col">{t(locale, "admin.col_groups")}</th>
                  <th scope="col">{t(locale, "admin.col_action")}</th>
                </tr>
              </thead>
              <tbody>
                {dashboards.map((d) => (
                  <tr key={d.dashboard_id}>
                    <td>
                      <div style={{ fontWeight: 600 }}>{d.name}</div>
                      <div className="mono" style={{ fontSize: 11, color: "var(--ink-40)" }}>
                        {d.linked_tables.join(", ") || t(locale, "admin.no_linked_tables")}
                      </div>
                    </td>
                    <td>{d.workspace_name || d.workspace_id}</td>
                    <td className="mono" style={{ fontSize: 11 }}>
                      {d.required_groups.join(", ")}
                    </td>
                    <td>
                      <button
                        type="button"
                        className="btn ghost sm"
                        onClick={() => onDeleteDashboard(d.dashboard_id)}
                        aria-label={t(locale, "admin.delete_item", { name: d.name })}
                      >
                        <Icon name="trash" size={14} color="var(--accent)" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <form onSubmit={handleAddDashboard} className="card-surface featured" style={{ display: "grid", gap: 12 }}>
            <h2 className="eyebrow" style={{ margin: 0 }}>{t(locale, "admin.add_dashboard")}</h2>
            <div>
              <label htmlFor="db-name" className="field-label">{t(locale, "admin.db_name")}</label>
              <input id="db-name" className="input" required value={dbName} onChange={(e) => setDbName(e.target.value)} />
            </div>
            <div>
              <label htmlFor="db-workspace" className="field-label">{t(locale, "admin.db_workspace")}</label>
              <select id="db-workspace" className="select" value={dbWsId} onChange={(e) => setDbWsId(e.target.value)}>
                {workspaces.map((w) => (
                  <option key={w.workspace_id} value={w.workspace_id}>
                    {w.name}
                  </option>
                ))}
              </select>
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
              <div>
                <label htmlFor="db-domain" className="field-label">{t(locale, "admin.db_domain")}</label>
                <input id="db-domain" className="input" required value={dbDomain} onChange={(e) => setDbDomain(e.target.value)} />
              </div>
              <div>
                <label htmlFor="db-steward" className="field-label">{t(locale, "admin.db_steward")}</label>
                <input id="db-steward" type="email" className="input" required value={dbSteward} onChange={(e) => setDbSteward(e.target.value)} />
              </div>
            </div>
            <div>
              <label htmlFor="db-desc" className="field-label">{t(locale, "admin.db_desc")}</label>
              <textarea id="db-desc" className="textarea" rows={2} required value={dbDesc} onChange={(e) => setDbDesc(e.target.value)} />
            </div>
            <div>
              <label htmlFor="db-url" className="field-label">{t(locale, "admin.db_url")}</label>
              <input id="db-url" type="url" className="input" required value={dbUrl} onChange={(e) => setDbUrl(e.target.value)} />
            </div>
            <div>
              <label htmlFor="db-groups" className="field-label">{t(locale, "admin.db_groups")}</label>
              <input
                id="db-groups"
                className="input mono"
                value={dbGroups}
                onChange={(e) => setDbGroups(e.target.value)}
                placeholder={availableGroups.slice(0, 3).join(", ")}
              />
            </div>
            <div>
              <label htmlFor="db-tables" className="field-label">{t(locale, "admin.db_tables")}</label>
              <input id="db-tables" className="input mono" value={dbTables} onChange={(e) => setDbTables(e.target.value)} />
            </div>
            <label htmlFor="db-featured" style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
              <input id="db-featured" type="checkbox" checked={dbFeatured} onChange={(e) => setDbFeatured(e.target.checked)} />
              <span>{t(locale, "admin.db_featured")}</span>
            </label>
            <button type="submit" className="btn accent">
              <Icon name="plus" size={15} />
              <span>{t(locale, "admin.publish_dashboard")}</span>
            </button>
          </form>
        </div>
      ) : null}

      {subTab === "workspaces" ? (
        <div
          role="tabpanel"
          id="catalog-panel-workspaces"
          aria-labelledby="catalog-tab-workspaces"
          className="two-col-grid"
        >
          <div className="card-surface">
            <h2 className="eyebrow" style={{ margin: "0 0 12px" }}>
              {t(locale, "admin.workspaces_registered")}
            </h2>
            <table className="editorial-table">
              <caption className="sr-only">{t(locale, "admin.workspaces_caption")}</caption>
              <thead>
                <tr>
                  <th scope="col">{t(locale, "admin.col_workspace")}</th>
                  <th scope="col">{t(locale, "admin.col_domain")}</th>
                  <th scope="col">{t(locale, "admin.col_groups")}</th>
                  <th scope="col">{t(locale, "admin.col_action")}</th>
                </tr>
              </thead>
              <tbody>
                {workspaces.map((w) => (
                  <tr key={w.workspace_id}>
                    <td>
                      <strong>{w.name}</strong>
                      <div className="meta mono">{w.steward_email}</div>
                    </td>
                    <td>{formatDomain(locale, w.domain)}</td>
                    <td className="mono" style={{ fontSize: 11 }}>
                      {w.required_groups.join(", ")}
                    </td>
                    <td>
                      <button
                        type="button"
                        className="btn ghost sm"
                        onClick={() => onDeleteWorkspace(w.workspace_id)}
                        aria-label={t(locale, "admin.delete_item", { name: w.name })}
                      >
                        <Icon name="trash" size={14} color="var(--accent)" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <form onSubmit={handleAddWorkspace} className="card-surface featured" style={{ display: "grid", gap: 12 }}>
            <h2 className="eyebrow" style={{ margin: 0 }}>{t(locale, "admin.add_workspace")}</h2>
            <div>
              <label htmlFor="ws-name" className="field-label">{t(locale, "admin.ws_name")}</label>
              <input id="ws-name" className="input" required value={wsName} onChange={(e) => setWsName(e.target.value)} />
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
              <div>
                <label htmlFor="ws-domain" className="field-label">{t(locale, "admin.db_domain")}</label>
                <input id="ws-domain" className="input" required value={wsDomain} onChange={(e) => setWsDomain(e.target.value)} />
              </div>
              <div>
                <label htmlFor="ws-steward" className="field-label">{t(locale, "admin.db_steward")}</label>
                <input id="ws-steward" type="email" className="input" required value={wsSteward} onChange={(e) => setWsSteward(e.target.value)} />
              </div>
            </div>
            <div>
              <label htmlFor="ws-desc" className="field-label">{t(locale, "admin.db_desc")}</label>
              <textarea id="ws-desc" className="textarea" rows={2} required value={wsDesc} onChange={(e) => setWsDesc(e.target.value)} />
            </div>
            <div>
              <label htmlFor="ws-url" className="field-label">{t(locale, "admin.ws_url")}</label>
              <input id="ws-url" type="url" className="input" required value={wsUrl} onChange={(e) => setWsUrl(e.target.value)} />
            </div>
            <div>
              <label htmlFor="ws-groups" className="field-label">{t(locale, "admin.ws_groups")}</label>
              <input id="ws-groups" className="input mono" required value={wsGroups} onChange={(e) => setWsGroups(e.target.value)} />
            </div>
            <label htmlFor="ws-discoverable" style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
              <input
                id="ws-discoverable"
                type="checkbox"
                checked={wsDiscoverable}
                onChange={(e) => setWsDiscoverable(e.target.checked)}
              />
              <span>{t(locale, "admin.ws_discoverable")}</span>
            </label>
            <button type="submit" className="btn accent">
              <Icon name="plus" size={15} />
              <span>{t(locale, "admin.save_workspace")}</span>
            </button>
          </form>
        </div>
      ) : null}

      {subTab === "requests" ? (
        <div
          role="tabpanel"
          id="catalog-panel-requests"
          aria-labelledby="catalog-tab-requests"
          className="card-surface"
        >
          <h2 className="eyebrow" style={{ margin: "0 0 12px" }}>
            {t(locale, "admin.requests_title")}
          </h2>
          <table className="editorial-table">
            <caption className="sr-only">{t(locale, "admin.requests_caption")}</caption>
            <thead>
              <tr>
                <th scope="col">{t(locale, "admin.col_requester")}</th>
                <th scope="col">{t(locale, "admin.col_asset")}</th>
                <th scope="col">{t(locale, "admin.col_justification")}</th>
                <th scope="col">{t(locale, "admin.col_status")}</th>
                <th scope="col">{t(locale, "admin.col_decision")}</th>
              </tr>
            </thead>
            <tbody>
              {accessRequests.map((req) => (
                <tr key={req.request_id}>
                  <td>
                    <strong>{req.user_name}</strong>
                    <div className="mono" style={{ fontSize: 11, color: "var(--ink-60)" }}>
                      {req.user_email}
                    </div>
                  </td>
                  <td>
                    <div>{req.asset_name}</div>
                    <div className="mono" style={{ fontSize: 11, color: "var(--ink-40)" }}>
                      {t(locale, `shelf.asset.${req.asset_type}`)}: {req.asset_id}
                    </div>
                  </td>
                  <td style={{ maxWidth: 260 }}>{req.justification}</td>
                  <td>
                    <span className={`badge ${req.status === "approved" ? "granted" : req.status === "pending" ? "restricted" : "accent"}`}>
                      {t(locale, `admin.status_${req.status}`)}
                    </span>
                  </td>
                  <td>
                    {req.status === "pending" ? (
                      <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
                        <input
                          className="input mono"
                          style={{ width: 130, padding: "4px 8px", fontSize: 12 }}
                          placeholder={t(locale, "admin.optional_group")}
                          aria-label={t(locale, "admin.optional_group_aria", {
                            user: req.user_name,
                            asset: req.asset_name,
                          })}
                          value={grantGroupsByReq[req.request_id] || ""}
                          onChange={(e) =>
                            setGrantGroupsByReq({
                              ...grantGroupsByReq,
                              [req.request_id]: e.target.value,
                            })
                          }
                        />
                        <button
                          type="button"
                          className="btn sm"
                          onClick={() =>
                            onResolveRequest(
                              req.request_id,
                              "approved",
                              grantGroupsByReq[req.request_id]
                            )
                          }
                        >
                          {t(locale, "admin.approve")}
                        </button>
                        <button
                          type="button"
                          className="btn sm sec"
                          onClick={() => onResolveRequest(req.request_id, "rejected")}
                        >
                          {t(locale, "admin.reject")}
                        </button>
                      </div>
                    ) : (
                      <span className="meta mono">
                        {req.resolved_by || "—"}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      {subTab === "announcements" ? (
        <div
          role="tabpanel"
          id="catalog-panel-announcements"
          aria-labelledby="catalog-tab-announcements"
          className="two-col-grid"
        >
          <div className="card-surface">
            <h2 className="eyebrow" style={{ margin: "0 0 12px" }}>
              {t(locale, "admin.notices_title")}
            </h2>
            <div style={{ display: "grid", gap: 12 }}>
              {announcements.map((a) => (
                <div key={a.announcement_id} className="card-rule" style={{ display: "flex", justifyContent: "space-between", gap: 12 }}>
                  <div>
                    <div className="eyebrow">{t(locale, `admin.cat_${a.category}`)}</div>
                    <strong>{a.title}</strong>
                    <p className="p-small" style={{ margin: "4px 0" }}>
                      {a.body}
                    </p>
                    <div className="mono" style={{ fontSize: 11, color: "var(--ink-40)" }}>
                      {t(locale, "admin.target_prefix", { groups: a.target_groups.join(", ") })}
                    </div>
                  </div>
                  <button
                    type="button"
                    className="btn ghost sm"
                    aria-label={t(locale, "admin.delete_item", { name: a.title })}
                    onClick={() => onDeleteAnnouncement(a.announcement_id)}
                  >
                    <Icon name="trash" size={14} color="var(--accent)" />
                  </button>
                </div>
              ))}
            </div>
          </div>

          <form onSubmit={handleAddAnnouncement} className="card-surface featured" style={{ display: "grid", gap: 12 }}>
            <h2 className="eyebrow" style={{ margin: 0 }}>{t(locale, "admin.post_notice")}</h2>
            <div>
              <label htmlFor="ann-title" className="field-label">{t(locale, "admin.notice_title")}</label>
              <input id="ann-title" className="input" required value={annTitle} onChange={(e) => setAnnTitle(e.target.value)} />
            </div>
            <div>
              <label htmlFor="ann-category" className="field-label">{t(locale, "admin.notice_category")}</label>
              <select id="ann-category" className="select" value={annCat} onChange={(e) => setAnnCat(e.target.value)}>
                <option value="notice">{t(locale, "admin.cat_notice")}</option>
                <option value="release">{t(locale, "admin.cat_release")}</option>
                <option value="maintenance">{t(locale, "admin.cat_maintenance")}</option>
              </select>
            </div>
            <div>
              <label htmlFor="ann-body" className="field-label">{t(locale, "admin.notice_body")}</label>
              <textarea id="ann-body" className="textarea" rows={3} required value={annBody} onChange={(e) => setAnnBody(e.target.value)} />
            </div>
            <div>
              <label htmlFor="ann-groups" className="field-label">{t(locale, "admin.notice_groups")}</label>
              <input id="ann-groups" className="input mono" value={annGroups} onChange={(e) => setAnnGroups(e.target.value)} />
            </div>
            <button type="submit" className="btn accent">
              <Icon name="plus" size={15} />
              <span>{t(locale, "admin.publish_notice")}</span>
            </button>
          </form>
        </div>
      ) : null}
    </div>
  );
}
