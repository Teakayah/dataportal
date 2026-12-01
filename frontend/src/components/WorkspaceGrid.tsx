import React, { useMemo, useState } from "react";
import { formatDomain, formatGroupList, formatNumber, formatReportType, formatTableTitle, t } from "../i18n";
import type { DashboardOut, Locale, WorkspaceOut } from "../types";
import { Icon } from "./Icon";

/** Props for the {@link WorkspaceGrid} workspace and dashboard catalog browser. */
export interface WorkspaceGridProps {
  locale: Locale;
  workspaces: WorkspaceOut[];
  dashboards: DashboardOut[];
  includeDiscoverable: boolean;
  onToggleDiscoverable: (val: boolean) => void;
  onOpenWorkspace: (w: WorkspaceOut) => void;
  onOpenDashboard: (d: DashboardOut) => void;
  onPin: (assetType: "workspace" | "dashboard", assetId: string, pinned: boolean) => void;
  onInspectTable: (fullName: string) => void;
  onRequestAccess: (assetType: "workspace" | "dashboard", assetId: string, name: string) => void;
}

/**
 * Displays the user's accessible (and optionally discoverable) Power BI
 * workspaces and reports with domain/workspace filters, pin toggles, and
 * Data Dictionary definition pills.
 */
export function WorkspaceGrid({
  locale,
  workspaces,
  dashboards,
  includeDiscoverable,
  onToggleDiscoverable,
  onOpenWorkspace,
  onOpenDashboard,
  onPin,
  onInspectTable,
  onRequestAccess,
}: WorkspaceGridProps) {
  const [selectedDomain, setSelectedDomain] = useState<string>("All");
  const [selectedWorkspaceId, setSelectedWorkspaceId] = useState<string>("All");

  const domains = useMemo(() => {
    const set = new Set<string>(["All"]);
    workspaces.forEach((w) => set.add(w.domain));
    dashboards.forEach((d) => set.add(d.domain));
    return Array.from(set);
  }, [workspaces, dashboards]);

  const filteredWorkspaces = workspaces.filter(
    (w) => selectedDomain === "All" || w.domain === selectedDomain
  );

  const filteredDashboards = dashboards.filter((d) => {
    if (selectedDomain !== "All" && d.domain !== selectedDomain) return false;
    if (selectedWorkspaceId !== "All" && d.workspace_id !== selectedWorkspaceId) return false;
    return true;
  });

  return (
    <section aria-label={t(locale, "a11y.workspaces_section")}>
      <div className="section-header">
        <div>
          <div className="eyebrow" style={{ marginBottom: 4 }}>
            {t(locale, "workspaces.eyebrow")}
          </div>
          <h1 className="h2" style={{ margin: 0, fontSize: 36 }}>
            {t(locale, "workspaces.title")}
          </h1>
        </div>

        <label
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: 8,
            fontSize: 13,
            color: "var(--ink-80)",
            cursor: "pointer",
          }}
        >
          <input
            type="checkbox"
            checked={includeDiscoverable}
            onChange={(e) => onToggleDiscoverable(e.target.checked)}
            style={{ accentColor: "var(--accent)" }}
          />
          <span>{t(locale, "workspaces.show_discoverable")}</span>
        </label>
      </div>

      <div
        role="group"
        aria-label={t(locale, "a11y.filter_by_domain")}
        style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 24 }}
      >
        {domains.map((dom) => (
          <button
            key={dom}
            type="button"
            className={`btn sm ${selectedDomain === dom ? "" : "sec"}`}
            aria-pressed={selectedDomain === dom ? "true" : "false"}
            onClick={() => {
              setSelectedDomain(dom);
              setSelectedWorkspaceId("All");
            }}
          >
            {dom === "All" ? t(locale, "workspaces.all_domains") : formatDomain(locale, dom)}
          </button>
        ))}
      </div>

      <h2 className="eyebrow" style={{ margin: "0 0 12px" }}>
        {t(locale, "workspaces.workspaces_heading", { count: formatNumber(locale, filteredWorkspaces.length) })}
      </h2>
      <div className="card-grid" style={{ marginBottom: 40 }}>
        {filteredWorkspaces.map((w) => (
          <article
            key={w.workspace_id}
            className={`card-surface ${selectedWorkspaceId === w.workspace_id ? "featured" : ""}`}
          >
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: 8,
                marginBottom: 10,
              }}
            >
              <span className="eyebrow">{formatDomain(locale, w.domain)}</span>
              <span className={`badge ${w.has_access ? "granted" : "restricted"}`}>
                <Icon name={w.has_access ? "check" : "lock"} size={11} />
                <span>
                  {w.has_access
                    ? t(locale, "workspaces.granted")
                    : t(locale, "workspaces.restricted")}
                </span>
              </span>
            </div>

            <h3 className="h4" style={{ margin: "0 0 6px" }}>
              {w.name}
            </h3>
            <p className="p-small" style={{ margin: "0 0 12px" }}>
              {w.description}
            </p>

            <div
              style={{ fontSize: 12, color: "var(--ink-60)", marginBottom: 14, display: "grid", gap: 3 }}
            >
              <div>
                {t(
                  locale,
                  w.dashboard_count === 1
                    ? "workspaces.owner_dashboards_one"
                    : "workspaces.owner_dashboards_many",
                  { owner: w.steward_email, count: formatNumber(locale, w.dashboard_count) }
                )}
              </div>
              <div>
                {w.has_access
                  ? t(locale, "workspaces.shared_with", { groups: formatGroupList(locale, w.granted_via) })
                  : w.required_groups && w.required_groups.length > 0
                  ? t(locale, "workspaces.steward_review_with_groups", {
                      groups: formatGroupList(locale, w.required_groups),
                    })
                  : t(locale, "workspaces.steward_review_required")}
              </div>
            </div>

            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              {w.has_access ? (
                <>
                  <button
                    type="button"
                    className="btn sm"
                    onClick={() => onOpenWorkspace(w)}
                  >
                    <Icon name="external" size={13} />
                    <span>{t(locale, "workspaces.open_workspace")}</span>
                  </button>
                  <button
                    type="button"
                    className="btn sm sec"
                    aria-pressed={selectedWorkspaceId === w.workspace_id ? "true" : "false"}
                    onClick={() =>
                      setSelectedWorkspaceId(
                        selectedWorkspaceId === w.workspace_id ? "All" : w.workspace_id
                      )
                    }
                  >
                    <Icon name="filter" size={13} />
                    <span>
                      {selectedWorkspaceId === w.workspace_id
                        ? t(locale, "workspaces.show_all")
                        : t(locale, "workspaces.filter_reports")}
                    </span>
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  className="btn sm accent"
                  onClick={() => onRequestAccess("workspace", w.workspace_id, w.name)}
                >
                  <Icon name="lock" size={13} />
                  <span>{t(locale, "workspaces.request_access")}</span>
                </button>
              )}

              <button
                type="button"
                className="btn sm ghost"
                aria-pressed={w.is_pinned ? "true" : "false"}
                onClick={() => onPin("workspace", w.workspace_id, !w.is_pinned)}
              >
                <Icon name="pin" size={13} color={w.is_pinned ? "var(--accent)" : undefined} />
                <span>{w.is_pinned ? t(locale, "workspaces.pinned") : t(locale, "workspaces.pin")}</span>
              </button>
            </div>
          </article>
        ))}
      </div>

      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          marginBottom: 12,
        }}
      >
        <h2 className="eyebrow" style={{ margin: 0 }}>
          {t(locale, "workspaces.dashboards_heading", { count: formatNumber(locale, filteredDashboards.length) })}
        </h2>
        {selectedWorkspaceId !== "All" ? (
          <button
            type="button"
            className="btn ghost sm"
            onClick={() => setSelectedWorkspaceId("All")}
          >
            {t(locale, "workspaces.clear_workspace_filter")}
          </button>
        ) : null}
      </div>

      <div className="card-grid">
        {filteredDashboards.map((d) => (
          <article
            key={d.dashboard_id}
            className={`card-surface ${d.is_featured ? "featured" : ""}`}
          >
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: 8,
                marginBottom: 8,
              }}
            >
              <span className="eyebrow">
                {formatDomain(locale, d.domain)} · {formatReportType(locale, d.report_type)}
              </span>
              <span className={`badge ${d.has_access ? "granted" : "restricted"}`}>
                <Icon name={d.has_access ? "check" : "lock"} size={11} />
                <span>
                  {d.has_access
                    ? t(locale, "workspaces.granted")
                    : t(locale, "workspaces.restricted")}
                </span>
              </span>
            </div>

            <h3 className="h4" style={{ margin: "0 0 6px" }}>
              {d.name}
            </h3>
            <div className="meta" style={{ marginBottom: 8 }}>
              {t(locale, "workspaces.refreshes", {
                workspace: d.workspace_name || d.workspace_id,
                cadence: d.refresh_cadence,
              })}
            </div>
            <p className="p-small" style={{ margin: "0 0 12px" }}>
              {d.description}
            </p>

            {d.linked_tables.length > 0 ? (
              <div style={{ marginBottom: 14 }}>
                <div className="meta" style={{ marginBottom: 6 }}>
                  {t(locale, "workspaces.underlying_definitions")}
                </div>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {d.linked_tables.map((tbl) => (
                    <button
                      key={tbl}
                      type="button"
                      className="table-pill"
                      title={tbl}
                      onClick={() => onInspectTable(tbl)}
                    >
                      <Icon name="book" size={11} />
                      <span>{formatTableTitle(tbl)}</span>
                    </button>
                  ))}
                </div>
              </div>
            ) : null}

            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              {d.has_access ? (
                <button type="button" className="btn sm" onClick={() => onOpenDashboard(d)}>
                  <Icon name="external" size={13} />
                  <span>{t(locale, "workspaces.open_pbi")}</span>
                </button>
              ) : (
                <button
                  type="button"
                  className="btn sm accent"
                  onClick={() => onRequestAccess("dashboard", d.dashboard_id, d.name)}
                >
                  <Icon name="lock" size={13} />
                  <span>{t(locale, "workspaces.request_access")}</span>
                </button>
              )}

              <button
                type="button"
                className="btn sm ghost"
                aria-pressed={d.is_pinned ? "true" : "false"}
                onClick={() => onPin("dashboard", d.dashboard_id, !d.is_pinned)}
              >
                <Icon name="pin" size={13} color={d.is_pinned ? "var(--accent)" : undefined} />
                <span>{d.is_pinned ? t(locale, "workspaces.pinned") : t(locale, "workspaces.pin")}</span>
              </button>
            </div>
          </article>
        ))}
      </div>
    </section>
  );
}
