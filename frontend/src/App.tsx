import React, { useCallback, useEffect, useRef, useState } from "react";
import { api, safeHref, setStoredToken } from "./api";
import { AdminAnalytics } from "./components/AdminAnalytics";
import { AdminBranding } from "./components/AdminBranding";
import { AdminCatalog } from "./components/AdminCatalog";
import { BackgroundAnimation } from "./components/BackgroundAnimation";
import { GuidedAssistant } from "./components/GuidedAssistant";
import { Header } from "./components/Header";
import { Icon } from "./components/Icon";
import { SignInView } from "./components/SignInView";
import { SimulatorBar } from "./components/SimulatorBar";
import { UnifiedSearch } from "./components/UnifiedSearch";
import { WorkspaceGrid } from "./components/WorkspaceGrid";
import {
  formatDomain,
  formatNumber,
  formatShelfDepartment,
  formatTableTitle,
  t,
  translateApiError,
} from "./i18n";
import type {
  AccessRequestOut,
  AuthConfigResponse,
  BootstrapResponse,
  BrandProfile,
  DashboardOut,
  DictionaryTableDetail,
  Locale,
  MockPersona,
  PortalTab,
  ThemeMode,
  UnifiedSearchResponse,
  UtilizationAnalytics,
  WorkspaceOut,
} from "./types";

const THEME_STORAGE_KEY = "dd_portal_theme_mode";

function readStoredThemeMode(): ThemeMode | null {
  try {
    const val = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (val === "system" || val === "light" || val === "dark") return val;
  } catch {
    // ignore storage restriction
  }
  return null;
}

function saveStoredThemeMode(mode: ThemeMode): void {
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, mode);
  } catch {
    // ignore storage restriction
  }
}

const TOKEN_CSS_MAP: Record<string, string> = {
  paper: "--paper",
  paper_deep: "--paper-deep",
  paper_ink: "--paper-ink",
  ink: "--ink",
  ink_90: "--ink-90",
  ink_80: "--ink-80",
  ink_60: "--ink-60",
  ink_40: "--ink-40",
  ink_20: "--ink-20",
  ink_10: "--ink-10",
  border_control: "--border-control",
  accent: "--accent",
  accent_ink: "--accent-ink",
  accent_wash: "--accent-wash",
  forest: "--forest",
  forest_wash: "--forest-wash",
  ochre: "--ochre",
  ochre_wash: "--ochre-wash",
  deepblue: "--deepblue",
  deepblue_wash: "--deepblue-wash",
};

function resolveEffectiveDark(mode: ThemeMode): boolean {
  if (mode === "dark") return true;
  if (mode === "light") return false;
  return Boolean(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
}

function applyBrandAndTheme(mode: ThemeMode, brand: BrandProfile | null): void {
  const root = document.documentElement;
  root.setAttribute("data-theme", mode);
  const isDark = resolveEffectiveDark(mode);
  if (!brand) {
    for (const cssVar of Object.values(TOKEN_CSS_MAP)) {
      root.style.removeProperty(cssVar);
    }
    return;
  }
  const palette = isDark ? brand.dark_tokens : brand.light_tokens;
  for (const [tokenKey, cssVar] of Object.entries(TOKEN_CSS_MAP)) {
    const val = palette?.[tokenKey];
    if (val) {
      root.style.setProperty(cssVar, val);
    } else {
      root.style.removeProperty(cssVar);
    }
  }
}

function returnToDictionary(handoffUrl?: string | null) {
  const current = new URLSearchParams(window.location.search);
  if (!handoffUrl || current.get("open_dictionary") !== "1") return;
  const query = new URLSearchParams();
  const table = current.get("table");
  if (table) query.set("table", table);
  window.location.replace(query.size ? `${handoffUrl}?${query}` : handoffUrl);
}

/**
 * Root Data Portal application component managing authentication, locale & theme state,
 * dynamic company branding, top-level navigation, global `⌘K` search shortcut, and accessible `<dialog>` modals.
 */
export function App() {
  const [locale, setLocale] = useState<Locale>("en");
  const [themeMode, setThemeMode] = useState<ThemeMode>(() => readStoredThemeMode() || "system");
  const [brandProfile, setBrandProfile] = useState<BrandProfile | null>(null);
  const [activeTab, setActiveTab] = useState<PortalTab>("overview");
  const [adminSubTab, setAdminSubTab] = useState<"insights" | "catalog" | "branding">("insights");

  const [authConfig, setAuthConfig] = useState<AuthConfigResponse | null>(null);
  const [personas, setPersonas] = useState<MockPersona[]>([]);
  const [bootstrap, setBootstrap] = useState<BootstrapResponse | null>(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [authError, setAuthError] = useState<string | null>(null);

  const [includeDiscoverable, setIncludeDiscoverable] = useState(false);
  const [simulatorOpen, setSimulatorOpen] = useState(false);
  const [simulatedGroups, setSimulatedGroups] = useState<string[] | null>(null);

  // Unified search state
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<UnifiedSearchResponse | null>(null);
  const [searchLoading, setSearchLoading] = useState(false);
  const [searchFocusTrigger, setSearchFocusTrigger] = useState(0);

  // Assistant prefill
  const [assistantInitialQuery, setAssistantInitialQuery] = useState("");

  // Admin state
  const [analytics, setAnalytics] = useState<UtilizationAnalytics | null>(null);
  const [allAccessRequests, setAllAccessRequests] = useState<AccessRequestOut[]>([]);
  const [catalogPrefill, setCatalogPrefill] = useState("");

  // Native <dialog> modals and focus-return tracking
  const tableDialogRef = useRef<HTMLDialogElement | null>(null);
  const tableCloseBtnRef = useRef<HTMLButtonElement | null>(null);
  const [tableDetail, setTableDetail] = useState<DictionaryTableDetail | null>(null);
  const [tableError, setTableError] = useState<string | null>(null);

  const accessDialogRef = useRef<HTMLDialogElement | null>(null);
  const accessTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const lastFocusedRef = useRef<HTMLElement | null>(null);
  const [accessTarget, setAccessTarget] = useState<{
    assetType: "workspace" | "dashboard";
    assetId: string;
    name: string;
  } | null>(null);
  const [accessJustification, setAccessJustification] = useState("");
  const [accessSubmitting, setAccessSubmitting] = useState(false);

  const [toast, setToast] = useState<{ message: string; isMessageKey: boolean; values?: Record<string, string | number> } | null>(null);

  const restoreLastFocus = useCallback(() => {
    const target = lastFocusedRef.current;
    lastFocusedRef.current = null;
    if (target && typeof target.focus === "function") {
      window.requestAnimationFrame(() => target.focus());
    }
  }, []);

  const showToast = (message: string, isMessageKey = false, values?: Record<string, string | number>) => {
    setToast({ message, isMessageKey, values });
    window.setTimeout(() => setToast(null), 4000);
  };

  const loadBootstrap = useCallback(
    async (discoverable: boolean, simGroups: string[] | null) => {
      const data = await api.bootstrap(discoverable, simGroups);
      setBootstrap(data);
      if (data.theme_mode && !readStoredThemeMode()) {
        setThemeMode(data.theme_mode);
      }
      return data;
    },
    []
  );

  const loadAdminData = useCallback(async () => {
    const [an, reqs] = await Promise.all([
      api.getAnalytics(30).catch(() => null),
      api.listAllAccessRequests().catch(() => []),
    ]);
    if (an) setAnalytics(an);
    setAllAccessRequests(reqs);
  }, []);

  useEffect(() => {
    applyBrandAndTheme(themeMode, brandProfile);
    if (themeMode !== "system" || !window.matchMedia) return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const listener = () => applyBrandAndTheme("system", brandProfile);
    if (mq.addEventListener) {
      mq.addEventListener("change", listener);
      return () => mq.removeEventListener("change", listener);
    }
    return undefined;
  }, [themeMode, brandProfile]);

  const handleChangeTheme = (mode: ThemeMode) => {
    setThemeMode(mode);
    saveStoredThemeMode(mode);
    if (bootstrap) {
      api.saveThemeMode(mode).catch(() => {});
    }
  };

  useEffect(() => {
    let mounted = true;
    async function init() {
      try {
        const [cfg, activeBrand] = await Promise.all([
          api.getAuthConfig(),
          api.getActiveBrand().catch(() => null),
        ]);
        if (!mounted) return;
        setAuthConfig(cfg);
        if (activeBrand) {
          setBrandProfile(activeBrand);
          if (!readStoredThemeMode() && activeBrand.default_theme_mode) {
            setThemeMode(activeBrand.default_theme_mode);
          }
        }
        if (cfg.mock_auth_enabled) {
          try {
            const p = await api.getPersonas();
            if (mounted) setPersonas(p);
          } catch {
            // personas disabled in production
          }
        }
        if (cfg.authenticated) {
          const data = await loadBootstrap(false, null);
          if (mounted) returnToDictionary(data.dd_handoff_url);
        }
      } catch {
        setStoredToken(null);
        if (mounted) {
          setBootstrap(null);
        }
      } finally {
        if (mounted) setAuthLoading(false);
      }
    }
    init();
    return () => {
      mounted = false;
    };
  }, [loadBootstrap]);

  useEffect(() => {
    if (!bootstrap) return;
    loadBootstrap(includeDiscoverable, simulatedGroups).catch(() => {});
  }, [includeDiscoverable, simulatedGroups, loadBootstrap]);

  useEffect(() => {
    if (activeTab === "admin" && bootstrap) {
      loadAdminData().catch(() => {});
    }
  }, [activeTab, bootstrap, loadAdminData]);

  useEffect(() => {
    document.documentElement.lang = locale;
    const brandName =
      brandProfile && brandProfile.company_name !== "Data Platform"
        ? brandProfile.company_name
        : t(locale, "app.title");
    const sectionTitle = !bootstrap
      ? brandName
      : `${t(locale, `nav.${activeTab}`)} — ${brandName}`;
    document.title = !bootstrap
      ? `${brandName} — Power BI & ${t(locale, "app.companion")}`
      : sectionTitle;
  }, [locale, activeTab, bootstrap, brandProfile]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        if (!bootstrap) return;
        if (tableDialogRef.current?.open || accessDialogRef.current?.open) return;
        e.preventDefault();
        setActiveTab("search");
        setSearchFocusTrigger((prev) => prev + 1);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [bootstrap]);

  const handleSelectPersona = async (personaId: string) => {
    setAuthLoading(true);
    setAuthError(null);
    try {
      await api.mockLogin(personaId);
      setStoredToken(null);
      setSimulatedGroups(null);
      setSimulatorOpen(false);
      setSearchResults(null);
      setActiveTab("overview");
      const data = await loadBootstrap(includeDiscoverable, null);
      returnToDictionary(data.dd_handoff_url);
    } catch (err) {
      setAuthError(translateApiError(locale, err, "auth.signin_failed"));
    } finally {
      setAuthLoading(false);
    }
  };

  const handleLogout = async () => {
    let logoutUrl: string | null | undefined = null;
    try {
      const res = await api.logout();
      logoutUrl = res.logout_url;
    } catch {
      // ignore
    }
    setStoredToken(null);
    setBootstrap(null);
    setSimulatedGroups(null);
    setSimulatorOpen(false);
    setAuthConfig((prev) => (prev ? { ...prev, authenticated: false } : prev));
    if (logoutUrl) {
      window.location.assign(logoutUrl);
    }
  };

  const handleRunSearch = async (q: string) => {
    setSearchLoading(true);
    setActiveTab("search");
    try {
      const res = await api.unifiedSearch(q, includeDiscoverable, simulatedGroups);
      setSearchResults(res);
    } catch (err) {
      showToast(translateApiError(locale, err, "search.failed"));
    } finally {
      setSearchLoading(false);
    }
  };

  const handleOpenDashboard = (d: DashboardOut) => {
    const targetUrl = safeHref(d.embed_or_deep_url);
    if (!targetUrl) {
      showToast("workspaces.link_unavailable", true);
      return;
    }
    api
      .logEvent(
        {
          event_type: "dashboard_open",
          asset_type: "dashboard",
          asset_id: d.dashboard_id,
        },
        simulatedGroups
      )
      .then(() => loadBootstrap(includeDiscoverable, simulatedGroups))
      .catch(() => {});
    window.open(targetUrl, "_blank", "noopener,noreferrer");
  };

  const handleOpenWorkspace = (w: WorkspaceOut) => {
    const targetUrl = safeHref(w.workspace_url);
    if (!targetUrl) {
      showToast("workspaces.workspace_link_unavailable", true);
      return;
    }
    api
      .logEvent(
        {
          event_type: "workspace_open",
          asset_type: "workspace",
          asset_id: w.workspace_id,
        },
        simulatedGroups
      )
      .then(() => loadBootstrap(includeDiscoverable, simulatedGroups))
      .catch(() => {});
    window.open(targetUrl, "_blank", "noopener,noreferrer");
  };

  const handleInspectTable = async (fullName: string) => {
    lastFocusedRef.current = document.activeElement as HTMLElement | null;
    setTableDetail(null);
    setTableError(null);
    tableDialogRef.current?.showModal();
    window.requestAnimationFrame(() => tableCloseBtnRef.current?.focus());
    try {
      const detail = await api.inspectTable(fullName, simulatedGroups);
      setTableDetail(detail);
      api
        .logEvent(
          {
            event_type: "dictionary_handoff",
            asset_type: "table",
            asset_id: fullName,
          },
          simulatedGroups
        )
        .catch(() => {});
    } catch (err) {
      setTableError(translateApiError(locale, err, "dialog.table_not_accessible"));
    }
  };

  const handlePin = async (
    assetType: "workspace" | "dashboard" | "table",
    assetId: string,
    pinned: boolean
  ) => {
    try {
      await api.pinItem(assetType, assetId, pinned);
      await loadBootstrap(includeDiscoverable, simulatedGroups);
      showToast(pinned ? "shelf.toast_pinned" : "shelf.toast_removed", true);
    } catch {
      showToast("shelf.toast_error", true);
    }
  };

  const openAccessRequestModal = (
    assetType: "workspace" | "dashboard",
    assetId: string,
    name: string
  ) => {
    lastFocusedRef.current = document.activeElement as HTMLElement | null;
    setAccessTarget({ assetType, assetId, name });
    setAccessJustification("");
    accessDialogRef.current?.showModal();
    window.requestAnimationFrame(() => accessTextareaRef.current?.focus());
  };

  const submitAccessRequest = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!accessTarget || accessJustification.trim().length < 4) return;
    setAccessSubmitting(true);
    try {
      await api.submitAccessRequest(
        accessTarget.assetType,
        accessTarget.assetId,
        accessJustification.trim()
      );
      accessDialogRef.current?.close();
      await loadBootstrap(includeDiscoverable, simulatedGroups);
      showToast("dialog.access_submitted", true, { name: accessTarget.name });
    } catch (err) {
      showToast(translateApiError(locale, err, "dialog.access_failed"));
    } finally {
      setAccessSubmitting(false);
    }
  };

  if (authLoading && !bootstrap) {
    return (
      <div
        className="portal-shell"
        role="status"
        aria-live="polite"
        style={{ justifyContent: "center", alignItems: "center" }}
      >
        <p className="mono" style={{ color: "var(--ink-60)" }}>
          {t(locale, "a11y.loading_portal")}
        </p>
      </div>
    );
  }

  if (!bootstrap) {
    return (
      <SignInView
        personas={personas}
        locale={locale}
        onToggleLocale={() => setLocale(locale === "en" ? "fr" : "en")}
        themeMode={themeMode}
        onChangeTheme={handleChangeTheme}
        brandProfile={brandProfile}
        onSelectPersona={handleSelectPersona}
        mockAuthEnabled={authConfig?.mock_auth_enabled}
        oidcEnabled={authConfig?.oidc_enabled}
        loading={authLoading}
        error={authError}
      />
    );
  }

  const { user, workspaces, dashboards, tables, announcements, pinned_items, recent_items, stats } =
    bootstrap;
  const dictionaryUrl = bootstrap.dd_handoff_url || bootstrap.dd_app_url;
  const safeDdAppUrl = safeHref(dictionaryUrl);
  const safeTableDetailLink = tableDetail ? safeHref(tableDetail.dd_app_link) : null;

  const pinnedDashboards = dashboards.filter((d) =>
    pinned_items.some((p) => p.asset_type === "dashboard" && p.asset_id === d.dashboard_id)
  );
  const pinnedTables = tables.filter((tbl) =>
    pinned_items.some((p) => p.asset_type === "table" && p.asset_id === tbl.full_name)
  );
  const featuredDashboards = dashboards.filter((d) => d.is_featured && d.has_access);

  const dashboardNameById = new Map<string, string>();
  for (const d of dashboards) {
    dashboardNameById.set(d.dashboard_id, d.name);
  }
  const workspaceNameById = new Map<string, string>();
  for (const w of workspaces) {
    workspaceNameById.set(w.workspace_id, w.name);
  }

  const formatRecentLabel = (assetType: string, assetId: string): string => {
    if (assetType === "dashboard") return dashboardNameById.get(assetId) || assetId;
    if (assetType === "workspace") return workspaceNameById.get(assetId) || assetId;
    if (assetType === "table") return formatTableTitle(assetId);
    return assetId;
  };

  const canBrandAdmin =
    user.is_admin || Boolean(user.roles?.includes("brand_administrator"));
  const canFullAdmin = user.is_admin;

  const wsCount = Number(stats.granted_workspaces || 0);
  const dbCount = Number(stats.granted_dashboards || 0);
  const tblCount = Number(stats.granted_tables || 0);

  return (
    <div className="portal-shell">
      <a href="#main-content" className="skip-link">
        {t(locale, "a11y.skip_to_main")}
      </a>
      <BackgroundAnimation />

      <Header
        user={user}
        activeTab={activeTab}
        onSelectTab={setActiveTab}
        locale={locale}
        onToggleLocale={() => setLocale(locale === "en" ? "fr" : "en")}
        themeMode={themeMode}
        onChangeTheme={handleChangeTheme}
        brandProfile={brandProfile}
        ddAppUrl={dictionaryUrl}
        onOpenDictionary={() => {
          api.logEvent({ event_type: "dictionary_handoff", asset_type: "app", asset_id: "datadictionary" }, simulatedGroups).catch(() => {});
        }}
        simulatorOpen={simulatorOpen}
        onToggleSimulator={() => setSimulatorOpen(!simulatorOpen)}
        onLogout={handleLogout}
      />

      {user.is_admin && (simulatorOpen || user.is_simulating) ? (
        <SimulatorBar
          locale={locale}
          personas={personas}
          availableGroups={bootstrap.available_groups ?? []}
          simulatedGroups={simulatedGroups}
          onApplyGroups={(groups) => setSimulatedGroups(groups)}
        />
      ) : null}

      <main id="main-content" tabIndex={-1} className="portal-main">
        {bootstrap.dictionary_catalog_available === false ? (
          <div className="notice-strip" role="status">
            {t(locale, "app.dictionary_unavailable")}
          </div>
        ) : null}
        <div role="status" aria-live="polite" aria-atomic="true">
          {toast ? (
            <div className="notice-strip" style={{ marginBottom: 24 }}>
              <Icon name="check" size={16} color="var(--accent)" />
              <span>{toast.isMessageKey ? t(locale, toast.message, toast.values) : toast.message}</span>
            </div>
          ) : null}
        </div>

        {activeTab === "overview" ? (
          <div style={{ display: "grid", gap: 44 }}>
            <section className="hero-banner">
              <div className="eyebrow" style={{ marginBottom: 10 }}>
                {t(locale, "overview.eyebrow")} · {formatShelfDepartment(locale, user.department)}
              </div>
              <h1 className="h1" style={{ margin: "0 0 14px" }}>
                {t(locale, "overview.headline")}
              </h1>
              <p className="p-lead" style={{ margin: "0 0 24px" }}>
                {t(locale, "overview.lead")}
              </p>

              <form
                role="search"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (searchQuery.trim()) handleRunSearch(searchQuery.trim());
                }}
                className="search-box"
                style={{ marginBottom: 14 }}
              >
                <Icon name="search" size={18} />
                <input
                  id="overview-search-input"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder={t(locale, "search.placeholder")}
                  aria-label={t(locale, "a11y.search_overview_label")}
                  aria-keyshortcuts="Meta+k Control+k"
                />
                <span className="kbd-hint" aria-hidden="true">⌘K</span>
                <button type="submit" className="btn sm" disabled={!searchQuery.trim()}>
                  {t(locale, "search.submit")}
                </button>
              </form>

              <div
                style={{
                  display: "flex",
                  gap: 8,
                  flexWrap: "wrap",
                  alignItems: "center",
                  marginBottom: 18,
                }}
              >
                <span className="meta">{t(locale, "overview.popular_topics")}</span>
                {[
                  { key: "overview.topic_grants", q: "grant" },
                  { key: "overview.topic_encumbrances", q: "encumbrance" },
                  { key: "overview.topic_okrs", q: "okr" },
                  { key: "overview.topic_employees", q: "employees" },
                ].map((topic) => (
                  <button
                    key={topic.q}
                    type="button"
                    className="table-pill"
                    onClick={() => {
                      setSearchQuery(topic.q);
                      handleRunSearch(topic.q);
                    }}
                  >
                    <span>{t(locale, topic.key)}</span>
                  </button>
                ))}
              </div>

              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  flexWrap: "wrap",
                  gap: 12,
                  paddingTop: 14,
                  borderTop: "var(--rule-soft)",
                }}
              >
                <div style={{ fontSize: 13, color: "var(--ink-60)" }}>
                  <strong style={{ color: "var(--ink)" }}>{formatNumber(locale, wsCount)}</strong>{" "}
                  {t(locale, wsCount === 1 ? "overview.stats_workspaces_one" : "overview.stats_workspaces_many")} ·{" "}
                  <strong style={{ color: "var(--ink)" }}>{formatNumber(locale, dbCount)}</strong>{" "}
                  {t(locale, dbCount === 1 ? "overview.stats_dashboards_one" : "overview.stats_dashboards_many")} ·{" "}
                  <strong style={{ color: "var(--ink)" }}>{formatNumber(locale, tblCount)}</strong>{" "}
                  {t(locale, tblCount === 1 ? "overview.stats_datasets_one" : "overview.stats_datasets_many")}
                </div>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="btn sec sm"
                    onClick={() => setActiveTab("assistant")}
                  >
                    <Icon name="compass" size={14} />
                    <span>{t(locale, "overview.open_assistant")}</span>
                  </button>
                  {safeDdAppUrl ? (
                    <a
                      href={safeDdAppUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="btn accent sm"
                      onClick={() => {
                        api.logEvent({ event_type: "dictionary_handoff", asset_type: "app", asset_id: "datadictionary" }, simulatedGroups).catch(() => {});
                      }}
                    >
                      <Icon name="book" size={14} />
                      <span>{t(locale, "overview.open_dictionary")}</span>
                      <Icon name="external" size={12} />
                      <span className="sr-only"> ({t(locale, "a11y.opens_new_tab")})</span>
                    </a>
                  ) : null}
                </div>
              </div>
            </section>

            <section aria-label={t(locale, "a11y.product_overview")}>
              <div className="eyebrow" style={{ marginBottom: 6 }}>
                {t(locale, "pillar.section_eyebrow")}
              </div>
              <h2 className="h3" style={{ margin: "0 0 20px" }}>
                {t(locale, "pillar.section_title")}
              </h2>

              <div className="product-pillars-grid">
                <article className="pillar-card">
                  <div className="pillar-index mono">{t(locale, "overview.pillar_label_1")}</div>
                  <h3 className="h4" style={{ margin: "6px 0 8px" }}>
                    {t(locale, "pillar.1.title")}
                  </h3>
                  <p className="p-small" style={{ margin: "0 0 16px" }}>
                    {t(locale, "pillar.1.desc")}
                  </p>
                  <button
                    type="button"
                    className="btn sec sm"
                    onClick={() => setActiveTab("workspaces")}
                  >
                    <span>{t(locale, "pillar.1.cta")}</span>
                    <Icon name="arrow" size={13} />
                  </button>
                </article>

                <article className="pillar-card">
                  <div className="pillar-index mono">{t(locale, "overview.pillar_label_2")}</div>
                  <h3 className="h4" style={{ margin: "6px 0 8px" }}>
                    {t(locale, "pillar.2.title")}
                  </h3>
                  <p className="p-small" style={{ margin: "0 0 16px" }}>
                    {t(locale, "pillar.2.desc")}
                  </p>
                  {safeDdAppUrl ? (
                    <a
                      href={safeDdAppUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="btn sec sm"
                      onClick={() => {
                        api.logEvent({ event_type: "dictionary_handoff", asset_type: "app", asset_id: "datadictionary" }, simulatedGroups).catch(() => {});
                      }}
                    >
                      <span>{t(locale, "pillar.2.cta")}</span>
                      <Icon name="external" size={12} />
                      <span className="sr-only"> ({t(locale, "a11y.opens_new_tab")})</span>
                    </a>
                  ) : null}
                </article>

                <article className="pillar-card">
                  <div className="pillar-index mono">{t(locale, "overview.pillar_label_3")}</div>
                  <h3 className="h4" style={{ margin: "6px 0 8px" }}>
                    {t(locale, "pillar.3.title")}
                  </h3>
                  <p className="p-small" style={{ margin: "0 0 16px" }}>
                    {t(locale, "pillar.3.desc")}
                  </p>
                  <button
                    type="button"
                    className="btn sec sm"
                    onClick={() => setActiveTab("assistant")}
                  >
                    <span>{t(locale, "pillar.3.cta")}</span>
                    <Icon name="arrow" size={13} />
                  </button>
                </article>
              </div>
            </section>

            <section className="two-col-grid" aria-labelledby="featured-dashboards-heading">
              <div>
                <div className="section-header">
                  <h2 id="featured-dashboards-heading" className="h3" style={{ margin: 0 }}>
                    {t(locale, "overview.featured_title")}
                  </h2>
                  <button
                    type="button"
                    className="btn ghost sm"
                    onClick={() => setActiveTab("workspaces")}
                  >
                    <span>{t(locale, "overview.all_dashboards")}</span>
                    <Icon name="arrow" size={13} />
                  </button>
                </div>

                <div style={{ display: "grid", gap: 16 }}>
                  {featuredDashboards.map((d) => (
                    <article key={d.dashboard_id} className="card-surface featured">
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
                          {formatDomain(locale, d.domain)} · {d.workspace_name}
                        </span>
                        <span className="badge granted">
                          <Icon name="check" size={11} />
                          <span>{t(locale, "overview.included_access")}</span>
                        </span>
                      </div>

                      <h3 className="h4" style={{ margin: "0 0 6px" }}>
                        {d.name}
                      </h3>
                      <p className="p-small" style={{ margin: "0 0 12px" }}>
                        {d.description}
                      </p>

                      {d.linked_tables.length > 0 ? (
                        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 14 }}>
                          {d.linked_tables.map((tbl) => (
                            <button
                              key={tbl}
                              type="button"
                              className="table-pill"
                              title={tbl}
                              onClick={() => handleInspectTable(tbl)}
                            >
                              <Icon name="book" size={11} />
                              <span>{formatTableTitle(tbl)}</span>
                            </button>
                          ))}
                        </div>
                      ) : null}

                      <div style={{ display: "flex", gap: 8 }}>
                        <button
                          type="button"
                          className="btn sm"
                          onClick={() => handleOpenDashboard(d)}
                        >
                          <Icon name="external" size={13} />
                          <span>{t(locale, "workspaces.open_pbi")}</span>
                        </button>
                        <button
                          type="button"
                          className="btn sm ghost"
                          aria-pressed={d.is_pinned ? "true" : "false"}
                          onClick={() => handlePin("dashboard", d.dashboard_id, !d.is_pinned)}
                        >
                          <Icon
                            name="pin"
                            size={13}
                            color={d.is_pinned ? "var(--accent)" : undefined}
                          />
                          <span>
                            {d.is_pinned
                              ? t(locale, "workspaces.pinned")
                              : t(locale, "workspaces.pin")}
                          </span>
                        </button>
                      </div>
                    </article>
                  ))}
                </div>
              </div>

              <aside aria-label={t(locale, "a11y.reference_shelf")} style={{ display: "grid", gap: 24 }}>
                <div className="card-surface">
                  <h2 className="eyebrow" style={{ margin: "0 0 12px" }}>
                    {t(locale, "overview.shelf_title")}
                  </h2>
                  {pinnedDashboards.length === 0 && pinnedTables.length === 0 ? (
                    <p className="p-small" style={{ margin: 0 }}>
                      {t(locale, "shelf.empty")}
                    </p>
                  ) : (
                    <div style={{ display: "grid", gap: 10 }}>
                      {pinnedDashboards.map((d) => (
                        <div
                          key={d.dashboard_id}
                          className="card-rule"
                          style={{
                            padding: "10px 0",
                            display: "flex",
                            justifyContent: "space-between",
                            alignItems: "center",
                            gap: 8,
                          }}
                        >
                          <div>
                            <div style={{ fontWeight: 600, fontSize: 13 }}>{d.name}</div>
                            <div className="meta">{formatDomain(locale, d.domain)}</div>
                          </div>
                          <button
                            type="button"
                            className="btn sm sec"
                            onClick={() => handleOpenDashboard(d)}
                          >
                            {t(locale, "shelf.open")}
                          </button>
                        </div>
                      ))}

                      {pinnedTables.map((tbl) => (
                        <div
                          key={tbl.full_name}
                          className="card-rule"
                          style={{
                            padding: "10px 0",
                            display: "flex",
                            justifyContent: "space-between",
                            alignItems: "center",
                            gap: 8,
                          }}
                        >
                          <button
                            type="button"
                            className="table-pill"
                            title={tbl.full_name}
                            onClick={() => handleInspectTable(tbl.full_name)}
                          >
                            <Icon name="book" size={11} />
                            <span>{formatTableTitle(tbl.full_name)}</span>
                          </button>
                          <button
                            type="button"
                            className="btn ghost sm"
                            onClick={() => handlePin("table", tbl.full_name, false)}
                            aria-label={t(locale, "shelf.remove", { item: formatTableTitle(tbl.full_name) })}
                          >
                            <Icon name="x" size={12} />
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="card-surface">
                  <h2 className="eyebrow" style={{ margin: "0 0 8px" }}>
                    {t(locale, "shelf.definitions_title", { department: formatShelfDepartment(locale, user.department) })}
                  </h2>
                  <p className="p-small" style={{ margin: "0 0 12px" }}>
                    {t(locale, "shelf.definitions_help")}
                  </p>
                  <div style={{ display: "grid", gap: 8 }}>
                    {tables.slice(0, 5).map((tbl) => (
                      <div
                        key={tbl.full_name}
                        style={{
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          gap: 8,
                        }}
                      >
                        <button
                          type="button"
                          className="table-pill"
                          title={tbl.table_description || tbl.full_name}
                          onClick={() => handleInspectTable(tbl.full_name)}
                        >
                          <Icon name="book" size={11} />
                          <span>{formatTableTitle(tbl.full_name)}</span>
                        </button>
                        <button
                          type="button"
                          className="btn ghost sm"
                          aria-pressed={tbl.is_pinned ? "true" : "false"}
                          onClick={() => handlePin("table", tbl.full_name, !tbl.is_pinned)}
                          aria-label={t(locale, tbl.is_pinned ? "shelf.unpin" : "shelf.pin", {
                            item: formatTableTitle(tbl.full_name),
                          })}
                        >
                          <Icon
                            name="pin"
                            size={12}
                            color={tbl.is_pinned ? "var(--accent)" : undefined}
                          />
                        </button>
                      </div>
                    ))}
                  </div>
                </div>

                {recent_items.length > 0 ? (
                  <div className="card-surface">
                    <h2 className="eyebrow" style={{ margin: "0 0 10px" }}>
                      {t(locale, "overview.recent_title")}
                    </h2>
                    <div style={{ display: "grid", gap: 6 }}>
                      {recent_items.slice(0, 4).map((r) => (
                        <div key={`${r.asset_type}-${r.asset_id}`} style={{ fontSize: 13, color: "var(--ink-60)" }}>
                          <span className="meta">
                            {t(locale, `shelf.asset.${r.asset_type}`)}
                          </span>{" "}
                          <span style={{ color: "var(--ink-80)" }}>
                            {formatRecentLabel(r.asset_type, r.asset_id)}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                ) : null}
              </aside>
            </section>

            {announcements.length > 0 ? (
              <section aria-label={t(locale, "a11y.notices_section")}>
                <h2 className="eyebrow" style={{ margin: "0 0 10px" }}>
                  {t(locale, "overview.announcements_title")}
                </h2>
                <div style={{ display: "grid", gap: 8 }}>
                  {announcements.map((ann) => (
                    <div key={ann.announcement_id} className="notice-strip">
                      <span className="badge">{t(locale, `admin.cat_${ann.category}`)}</span>
                      <div>
                        <strong>{ann.title}</strong> — {ann.body}
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            ) : null}
          </div>
        ) : null}

        {activeTab === "workspaces" ? (
          <WorkspaceGrid
            locale={locale}
            workspaces={workspaces}
            dashboards={dashboards}
            includeDiscoverable={includeDiscoverable}
            onToggleDiscoverable={setIncludeDiscoverable}
            onOpenWorkspace={handleOpenWorkspace}
            onOpenDashboard={handleOpenDashboard}
            onPin={(at, id, p) => handlePin(at, id, p)}
            onInspectTable={handleInspectTable}
            onRequestAccess={openAccessRequestModal}
          />
        ) : null}

        {activeTab === "search" ? (
          <UnifiedSearch
            locale={locale}
            query={searchQuery}
            onQueryChange={setSearchQuery}
            onRunSearch={handleRunSearch}
            results={searchResults}
            loading={searchLoading}
            includeDiscoverable={includeDiscoverable}
            onToggleDiscoverable={setIncludeDiscoverable}
            onOpenDashboard={handleOpenDashboard}
            onOpenWorkspace={handleOpenWorkspace}
            onInspectTable={handleInspectTable}
            onRequestAccess={openAccessRequestModal}
            onAskAssistant={(q) => {
              setAssistantInitialQuery(q);
              setActiveTab("assistant");
            }}
            ddAppUrl={bootstrap.dd_app_url}
            ddHandoffUrl={bootstrap.dd_handoff_url}
            focusTrigger={searchFocusTrigger}
          />
        ) : null}

        {activeTab === "assistant" ? (
          <GuidedAssistant
            locale={locale}
            initialQuestion={assistantInitialQuery}
            onAsk={(payload) => api.askAssistant(payload, simulatedGroups)}
            onOpenDashboard={handleOpenDashboard}
            onInspectTable={handleInspectTable}
            onRequestAccess={openAccessRequestModal}
          />
        ) : null}

        {activeTab === "admin" && (canFullAdmin || canBrandAdmin) ? (
          <section aria-label={t(locale, "a11y.admin_section")}>
            <div className="section-header">
              <div>
                <div className="eyebrow" style={{ marginBottom: 4 }}>
                  {t(locale, "admin.eyebrow")}
                </div>
                <h1 className="h2" style={{ margin: 0, fontSize: 36 }}>
                  {t(locale, "nav.admin")}
                </h1>
              </div>

              <div role="group" aria-label={t(locale, "a11y.stewardship_sections")} style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                {canFullAdmin ? (
                  <>
                    <button
                      type="button"
                      className={`btn sm ${adminSubTab === "insights" ? "accent" : "sec"}`}
                      aria-pressed={adminSubTab === "insights" ? "true" : "false"}
                      aria-controls="admin-subview"
                      onClick={() => setAdminSubTab("insights")}
                    >
                      <Icon name="barChart" size={14} />
                      <span>{t(locale, "admin.insights_tab")}</span>
                    </button>
                    <button
                      type="button"
                      className={`btn sm ${adminSubTab === "catalog" ? "accent" : "sec"}`}
                      aria-pressed={adminSubTab === "catalog" ? "true" : "false"}
                      aria-controls="admin-subview"
                      onClick={() => setAdminSubTab("catalog")}
                    >
                      <Icon name="edit" size={14} />
                      <span>{t(locale, "admin.catalog_tab")}</span>
                    </button>
                  </>
                ) : null}
                {canBrandAdmin ? (
                  <button
                    type="button"
                    className={`btn sm ${adminSubTab === "branding" ? "accent" : "sec"}`}
                    aria-pressed={adminSubTab === "branding" ? "true" : "false"}
                    aria-controls="admin-subview"
                    onClick={() => setAdminSubTab("branding")}
                  >
                    <Icon name="tag" size={14} />
                    <span>{t(locale, "admin.branding_tab")}</span>
                  </button>
                ) : null}
              </div>
            </div>

            <div id="admin-subview">
              {adminSubTab === "insights" && canFullAdmin ? (
                <AdminAnalytics
                  locale={locale}
                  analytics={analytics}
                  onRefresh={loadAdminData}
                  onSyncDatabricks={() => api.syncUtilization()}
                  onJumpToCatalogWithQuery={(q) => {
                    setCatalogPrefill(q);
                    setAdminSubTab("catalog");
                  }}
                />
              ) : adminSubTab === "branding" && canBrandAdmin ? (
                <AdminBranding
                  locale={locale}
                  activeBrand={brandProfile}
                  onBrandUpdated={(updated) => setBrandProfile(updated)}
                />
              ) : canFullAdmin ? (
                <AdminCatalog
                  locale={locale}
                  workspaces={workspaces}
                  dashboards={dashboards}
                  announcements={announcements}
                  accessRequests={allAccessRequests}
                  availableGroups={bootstrap.available_groups ?? []}
                  prefillTitle={catalogPrefill}
                  onSaveWorkspace={async (payload, id) => {
                    await api.saveWorkspace(payload, id);
                    await Promise.all([
                      loadBootstrap(includeDiscoverable, simulatedGroups),
                      loadAdminData(),
                    ]);
                  }}
                  onDeleteWorkspace={async (id) => {
                    await api.deleteWorkspace(id);
                    await Promise.all([
                      loadBootstrap(includeDiscoverable, simulatedGroups),
                      loadAdminData(),
                    ]);
                  }}
                  onSaveDashboard={async (payload, id) => {
                    await api.saveDashboard(payload, id);
                    await Promise.all([
                      loadBootstrap(includeDiscoverable, simulatedGroups),
                      loadAdminData(),
                    ]);
                  }}
                  onDeleteDashboard={async (id) => {
                    await api.deleteDashboard(id);
                    await Promise.all([
                      loadBootstrap(includeDiscoverable, simulatedGroups),
                      loadAdminData(),
                    ]);
                  }}
                  onCreateAnnouncement={async (payload) => {
                    await api.createAnnouncement(payload);
                    await loadBootstrap(includeDiscoverable, simulatedGroups);
                  }}
                  onDeleteAnnouncement={async (id) => {
                    await api.deleteAnnouncement(id);
                    await loadBootstrap(includeDiscoverable, simulatedGroups);
                  }}
                  onResolveRequest={async (reqId, st, grantGroup) => {
                    await api.resolveAccessRequest(reqId, st, grantGroup);
                    await Promise.all([
                      loadBootstrap(includeDiscoverable, simulatedGroups),
                      loadAdminData(),
                    ]);
                  }}
                  onTriggerPbiSync={() => api.triggerPbiSync()}
                />
              ) : null}
            </div>
          </section>
        ) : null}
      </main>

      <footer className="portal-footer">
        <div className="portal-footer-inner">
          <span>
            {t(locale, "app.footer_home", {
              department: formatShelfDepartment(locale, user.department),
            })}
          </span>
          <span>
            {t(locale, "app.footer_companion")}{" "}
            {safeDdAppUrl ? (
              <a href={safeDdAppUrl} target="_blank" rel="noopener noreferrer">
                {t(locale, "app.companion")}
                <span className="sr-only"> ({t(locale, "a11y.opens_new_tab")})</span>
              </a>
            ) : (
              <span>{t(locale, "app.companion")}</span>
            )}
          </span>
        </div>
      </footer>

      {/* Native <dialog> for Dataset Business Definition Preview */}
      <dialog
        ref={tableDialogRef}
        className="editorial-dialog"
        aria-modal="true"
        aria-labelledby="table-dialog-title"
        onClose={() => restoreLastFocus()}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "start", gap: 16 }}>
          <div>
            <div className="eyebrow">{t(locale, "dialog.table_eyebrow")}</div>
            <h2 id="table-dialog-title" className="h3" style={{ margin: "4px 0 0", fontSize: 24 }}>
              {tableDetail ? formatTableTitle(tableDetail.full_name) : t(locale, "dialog.table_loading_title")}
            </h2>
          </div>
          <button
            ref={tableCloseBtnRef}
            type="button"
            className="btn ghost sm"
            onClick={() => tableDialogRef.current?.close()}
            aria-label={t(locale, "a11y.close_table_preview")}
          >
            <Icon name="x" size={16} />
          </button>
        </div>

        {tableError ? (
          <div className="notice-strip" role="alert" style={{ marginTop: 16 }}>
            <span>{tableError}</span>
          </div>
        ) : tableDetail ? (
          <div style={{ marginTop: 16 }}>
            <p className="p-small" style={{ margin: "0 0 12px" }}>
              {tableDetail.description || t(locale, "dialog.table_no_desc")}
            </p>
            <div style={{ fontSize: 12, color: "var(--ink-60)", marginBottom: 16 }}>
              {t(locale, "dialog.table_meta", {
                domain: tableDetail.domain ? formatDomain(locale, tableDetail.domain) : "—",
                steward: tableDetail.steward_email || "—",
                quality:
                  tableDetail.dq_score && tableDetail.dq_status
                    ? `${tableDetail.dq_score} (${tableDetail.dq_status})`
                    : tableDetail.dq_score || tableDetail.dq_status || "—",
              })}
            </div>
            <table className="editorial-table">
              <caption className="sr-only">
                {t(locale, "dialog.table_caption", { name: formatTableTitle(tableDetail.full_name) })}
              </caption>
              <thead>
                <tr>
                  <th scope="col">{t(locale, "dialog.col_field")}</th>
                  <th scope="col">{t(locale, "dialog.col_format")}</th>
                  <th scope="col">{t(locale, "dialog.col_definition")}</th>
                </tr>
              </thead>
              <tbody>
                {tableDetail.columns.map((col) => (
                  <tr key={col.column_name}>
                    <td className="mono" style={{ fontSize: 12 }}>
                      {col.column_name}
                    </td>
                    <td className="mono" style={{ fontSize: 12, color: "var(--ink-60)" }}>
                      {col.data_type}
                    </td>
                    <td>{col.description || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 18 }}>
              {safeTableDetailLink ? (
                <a
                  href={safeTableDetailLink}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="btn accent sm"
                >
                  <Icon name="book" size={14} />
                  <span>{t(locale, "dialog.open_dictionary")}</span>
                  <Icon name="external" size={12} />
                  <span className="sr-only"> ({t(locale, "a11y.opens_new_tab")})</span>
                </a>
              ) : null}
            </div>
          </div>
        ) : (
          <div role="status" aria-live="polite" style={{ marginTop: 16 }}>
            <p className="p-small">{t(locale, "dialog.table_loading_body")}</p>
          </div>
        )}
      </dialog>

      {/* Native <dialog> for Workspace & Report Access Request */}
      <dialog
        ref={accessDialogRef}
        className="editorial-dialog"
        aria-modal="true"
        aria-labelledby="access-dialog-title"
        onClose={() => restoreLastFocus()}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "start", gap: 16 }}>
          <div>
            <div className="eyebrow">{t(locale, "dialog.access_eyebrow")}</div>
            <h2 id="access-dialog-title" className="h3" style={{ margin: "4px 0 0", fontSize: 24 }}>
              {accessTarget?.name}
            </h2>
          </div>
          <button
            type="button"
            className="btn ghost sm"
            onClick={() => accessDialogRef.current?.close()}
            aria-label={t(locale, "a11y.close_access_request")}
          >
            <Icon name="x" size={16} />
          </button>
        </div>

        <form onSubmit={submitAccessRequest} style={{ display: "grid", gap: 14, marginTop: 16 }}>
          <div>
            <label htmlFor="access-justification" className="field-label">
              {t(locale, "dialog.access_justification_label")}
            </label>
            <textarea
              ref={accessTextareaRef}
              id="access-justification"
              className="textarea"
              rows={3}
              required
              minLength={4}
              value={accessJustification}
              onChange={(e) => setAccessJustification(e.target.value)}
              placeholder={t(locale, "dialog.access_placeholder")}
            />
          </div>
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
            <button
              type="button"
              className="btn sec sm"
              onClick={() => accessDialogRef.current?.close()}
            >
              {t(locale, "dialog.cancel")}
            </button>
            <button type="submit" className="btn accent sm" disabled={accessSubmitting}>
              {accessSubmitting ? t(locale, "dialog.submitting") : t(locale, "dialog.submit_access")}
            </button>
          </div>
        </form>
      </dialog>
    </div>
  );
}
