import React, { useMemo, useState } from "react";
import { formatGroupList, formatTableTitle, t } from "../i18n";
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
    <section aria-label="Power BI workspaces and dashboards">
      <div className="section-header">
        <div>
          <div className="eyebrow" style={{ marginBottom: 4 }}>
            § Your dashboards &amp; workspaces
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
            style={{ accentColor: "#B8362A" }}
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
            {dom}
          </button>
        ))}
      </div>

      <h2 className="eyebrow" style={{ margin: "0 0 12px" }}>
        Workspaces ({filteredWorkspaces.length})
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
              <span className="eyebrow">{w.domain}</span>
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
                Owner: {w.steward_email} · {w.dashboard_count} dashboards
              </div>
              <div>
                {w.has_access
                  ? `Shared with: ${formatGroupList(w.granted_via)}`
                  : w.required_groups && w.required_groups.length > 0
                  ? `Steward review required (${formatGroupList(w.required_groups)})`
                  : "Steward review required"}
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
                    <span>Open workspace</span>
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
                      {selectedWorkspaceId === w.workspace_id ? "Show all" : "Filter reports"}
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
                <Icon name="pin" size={13} color={w.is_pinned ? "#B8362A" : undefined} />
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
          Power BI dashboards &amp; reports ({filteredDashboards.length})
        </h2>
        {selectedWorkspaceId !== "All" ? (
          <button
            type="button"
            className="btn ghost sm"
            onClick={() => setSelectedWorkspaceId("All")}
          >
            Clear workspace filter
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
                {d.domain} · {d.report_type}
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
              {d.workspace_name || d.workspace_id} · Refreshes {d.refresh_cadence}
            </div>
            <p className="p-small" style={{ margin: "0 0 12px" }}>
              {d.description}
            </p>

            {d.linked_tables.length > 0 ? (
              <div style={{ marginBottom: 14 }}>
                <div className="meta" style={{ marginBottom: 6 }}>
                  Underlying dataset definitions:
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
                <Icon name="pin" size={13} color={d.is_pinned ? "#B8362A" : undefined} />
                <span>{d.is_pinned ? t(locale, "workspaces.pinned") : t(locale, "workspaces.pin")}</span>
              </button>
            </div>
          </article>
        ))}
      </div>
    </section>
  );
}
