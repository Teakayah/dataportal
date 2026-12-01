import React, { useEffect, useRef, useState } from "react";
import { safeHref } from "../api";
import { formatTableTitle, t } from "../i18n";
import type {
  DashboardOut,
  DictionaryTableSummary,
  Locale,
  UnifiedSearchResponse,
  WorkspaceOut,
} from "../types";
import { Icon } from "./Icon";

/** Props for the {@link UnifiedSearch} view spanning Power BI and Data Dictionary assets. */
export interface UnifiedSearchProps {
  locale: Locale;
  query: string;
  onQueryChange: (q: string) => void;
  onRunSearch: (q: string) => void;
  results: UnifiedSearchResponse | null;
  loading: boolean;
  includeDiscoverable: boolean;
  onToggleDiscoverable: (val: boolean) => void;
  onOpenDashboard: (d: DashboardOut) => void;
  onOpenWorkspace: (w: WorkspaceOut) => void;
  onInspectTable: (fullName: string) => void;
  onRequestAccess: (assetType: "workspace" | "dashboard", assetId: string, name: string) => void;
  onAskAssistant: (q: string) => void;
  ddAppUrl: string;
  ddHandoffUrl?: string | null;
  focusTrigger?: number;
}

const SAMPLE_TOPICS = [
  { label: "Grants", query: "grant" },
  { label: "Encumbrances", query: "encumbrance" },
  { label: "Compensation", query: "compensation" },
  { label: "Cloud & ETL", query: "cloud" },
];

/**
 * Renders the unified search interface across Power BI dashboards, workspaces,
 * and verified Data Dictionary datasets, with resource-type filtering and live announcements.
 */
export function UnifiedSearch({
  locale,
  query,
  onQueryChange,
  onRunSearch,
  results,
  loading,
  includeDiscoverable,
  onToggleDiscoverable,
  onOpenDashboard,
  onOpenWorkspace,
  onInspectTable,
  onRequestAccess,
  onAskAssistant,
  ddAppUrl,
  ddHandoffUrl,
  focusTrigger = 0,
}: UnifiedSearchProps) {
  const [scope, setScope] = useState<"all" | "pbi" | "tables">("all");
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (focusTrigger > 0) {
      inputRef.current?.focus();
    }
  }, [focusTrigger]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (query.trim()) {
      onRunSearch(query.trim());
    }
  };

  const workspaces = scope === "tables" ? [] : results?.workspaces || [];
  const dashboards = scope === "tables" ? [] : results?.dashboards || [];
  const tables = scope === "pbi" ? [] : results?.tables || [];
  const visibleCount = workspaces.length + dashboards.length + tables.length;

  return (
    <section aria-label="Unified search">
      <div className="section-header">
        <div>
          <div className="eyebrow" style={{ marginBottom: 4 }}>
            § Search reports &amp; definitions
          </div>
          <h1 className="h2" style={{ margin: 0, fontSize: 36 }}>
            {t(locale, "nav.search")}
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

      <form role="search" onSubmit={handleSubmit} className="search-box" style={{ marginBottom: 16 }}>
        <Icon name="search" size={18} />
        <input
          ref={inputRef}
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
          placeholder={t(locale, "search.placeholder")}
          aria-label="Unified search query"
          aria-keyshortcuts="Meta+k Control+k"
        />
        <span className="kbd-hint" aria-hidden="true">⌘K</span>
        <button type="submit" className="btn sm" disabled={loading || !query.trim()}>
          {loading ? "..." : t(locale, "search.submit")}
        </button>
      </form>

      <div
        role="group"
        aria-label={t(locale, "a11y.search_scope")}
        style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginBottom: 28 }}
      >
        {(
          [
            ["all", t(locale, "search.all")],
            ["pbi", t(locale, "search.pbi_only")],
            ["tables", t(locale, "search.tables_only")],
          ] as const
        ).map(([k, label]) => (
          <button
            key={k}
            type="button"
            className={`btn sm ${scope === k ? "" : "sec"}`}
            aria-pressed={scope === k ? "true" : "false"}
            onClick={() => setScope(k)}
          >
            {label}
          </button>
        ))}

        <span className="meta" style={{ marginLeft: 8 }}>
          Try:
        </span>
        {SAMPLE_TOPICS.map((sample) => (
          <button
            key={sample.query}
            type="button"
            className="table-pill"
            onClick={() => {
              onQueryChange(sample.query);
              onRunSearch(sample.query);
            }}
          >
            <span>{sample.label}</span>
          </button>
        ))}
      </div>

      <div className="sr-only" role="status" aria-live="polite">
        {loading
          ? t(locale, "a11y.searching")
          : results
          ? visibleCount === 0
            ? t(locale, "a11y.search_results_none")
            : `${visibleCount} results found for ${results.query}`
          : ""}
      </div>

      {results ? (
        visibleCount === 0 ? (
          <div className="card-rule" style={{ textAlign: "center", padding: "48px 16px" }}>
            <h2 className="h3" style={{ margin: "0 0 8px" }}>
              {t(locale, "search.empty_title")}
            </h2>
            <p className="p" style={{ margin: "0 auto 18px", color: "var(--ink-60)" }}>
              {t(locale, "search.empty_body")}
            </p>
            <button
              type="button"
              className="btn accent"
              onClick={() => onAskAssistant(results.query)}
            >
              <Icon name="compass" size={15} />
              <span>{t(locale, "overview.open_assistant")}</span>
            </button>
          </div>
        ) : (
          <div style={{ display: "grid", gap: 32 }}>
            {dashboards.length > 0 ? (
              <div>
                <h2 className="eyebrow" style={{ margin: "0 0 12px" }}>
                  Power BI dashboards ({dashboards.length})
                </h2>
                <div className="card-grid">
                  {dashboards.map((d) => (
                    <article
                      key={d.dashboard_id}
                      className={`card-surface ${d.is_featured ? "featured" : ""}`}
                    >
                      <div
                        style={{
                          display: "flex",
                          justifyContent: "space-between",
                          gap: 8,
                          marginBottom: 8,
                        }}
                      >
                        <span className="eyebrow">{d.domain}</span>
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
                      <p className="p-small" style={{ margin: "0 0 12px" }}>
                        {d.description}
                      </p>
                      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                        {d.has_access ? (
                          <button
                            type="button"
                            className="btn sm"
                            onClick={() => onOpenDashboard(d)}
                          >
                            <Icon name="external" size={13} />
                            <span>{t(locale, "workspaces.open_pbi")}</span>
                          </button>
                        ) : (
                          <button
                            type="button"
                            className="btn sec sm"
                            onClick={() => onRequestAccess("dashboard", d.dashboard_id, d.name)}
                          >
                            <Icon name="lock" size={13} />
                            <span>{t(locale, "workspaces.request_access")}</span>
                          </button>
                        )}
                      </div>
                    </article>
                  ))}
                </div>
              </div>
            ) : null}

            {workspaces.length > 0 ? (
              <div>
                <h2 className="eyebrow" style={{ margin: "0 0 12px" }}>
                  Workspaces ({workspaces.length})
                </h2>
                <div className="card-grid">
                  {workspaces.map((w) => (
                    <article key={w.workspace_id} className="card-surface">
                      <div
                        style={{
                          display: "flex",
                          justifyContent: "space-between",
                          gap: 8,
                          marginBottom: 8,
                        }}
                      >
                        <span className="eyebrow">{w.domain}</span>
                        <span className={`badge ${w.has_access ? "granted" : "restricted"}`}>
                          {w.has_access
                            ? t(locale, "workspaces.granted")
                            : t(locale, "workspaces.restricted")}
                        </span>
                      </div>
                      <h3 className="h4" style={{ margin: "0 0 6px" }}>
                        {w.name}
                      </h3>
                      <p className="p-small" style={{ margin: "0 0 12px" }}>
                        {w.description}
                      </p>
                      {w.has_access ? (
                        <button
                          type="button"
                          className="btn sm sec"
                          onClick={() => onOpenWorkspace(w)}
                        >
                          <Icon name="external" size={13} />
                          <span>Open workspace</span>
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="btn sm sec"
                          onClick={() => onRequestAccess("workspace", w.workspace_id, w.name)}
                        >
                          <Icon name="lock" size={13} />
                          <span>{t(locale, "workspaces.request_access")}</span>
                        </button>
                      )}
                    </article>
                  ))}
                </div>
              </div>
            ) : null}

            {tables.length > 0 ? (
              <div>
                <h2 className="eyebrow" style={{ margin: "0 0 12px" }}>
                  Verified dataset definitions via Data Dictionary ({tables.length})
                </h2>
                <table className="editorial-table">
                  <caption className="sr-only">
                    Verified dataset definitions matching search query
                  </caption>
                  <thead>
                    <tr>
                      <th scope="col">Dataset</th>
                      <th scope="col">Description</th>
                      <th scope="col">Domain</th>
                      <th scope="col">Quality</th>
                      <th scope="col">Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {tables.map((tbl: DictionaryTableSummary) => (
                      <tr key={tbl.full_name}>
                        <td>
                          <div style={{ fontWeight: 600, fontSize: 14 }}>
                            {formatTableTitle(tbl.full_name)}
                          </div>
                          <div className="meta mono" style={{ fontSize: 11 }}>
                            {tbl.full_name}
                          </div>
                        </td>
                        <td>{tbl.table_description || "—"}</td>
                        <td>{tbl.domain || tbl.schema_name}</td>
                        <td>
                          <span className="badge granted">
                            {tbl.dq_score && tbl.dq_status
                              ? `${tbl.dq_score} (${tbl.dq_status})`
                              : tbl.dq_score || tbl.dq_status || "—"}
                          </span>
                        </td>
                        <td>
                          <div style={{ display: "flex", gap: 6 }}>
                            <button
                              type="button"
                              className="btn sm sec"
                              onClick={() => onInspectTable(tbl.full_name)}
                            >
                              <Icon name="book" size={12} />
                              <span>Definition</span>
                            </button>
                            {safeHref(`${ddHandoffUrl || `${ddAppUrl}/`}?table=${encodeURIComponent(tbl.full_name)}`) ? (
                              <a
                                href={safeHref(`${ddHandoffUrl || `${ddAppUrl}/`}?table=${encodeURIComponent(tbl.full_name)}`)!}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="btn sm ghost"
                                aria-label={`Open ${formatTableTitle(tbl.full_name)} in Data Dictionary (${t(locale, "a11y.opens_new_tab")})`}
                              >
                                <Icon name="external" size={12} />
                              </a>
                            ) : null}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
          </div>
        )
      ) : (
        <div className="card-rule">
          <p className="p" style={{ color: "var(--ink-60)", margin: 0 }}>
            Enter a business term, Power BI report title, or metric name above to search across your dashboards and verified Data Dictionary definitions together.
          </p>
        </div>
      )}
    </section>
  );
}
