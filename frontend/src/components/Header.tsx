import React from "react";
import { safeHref } from "../api";
import { formatShelfDepartment, t } from "../i18n";
import type { BrandProfile, Locale, PortalTab, ThemeMode, UserProfile } from "../types";
import { Icon } from "./Icon";

/** Props for the sticky authenticated {@link Header} navigation bar. */
export interface HeaderProps {
  user: UserProfile;
  activeTab: PortalTab;
  onSelectTab: (tab: PortalTab) => void;
  locale: Locale;
  onToggleLocale: () => void;
  themeMode: ThemeMode;
  onChangeTheme: (mode: ThemeMode) => void;
  brandProfile: BrandProfile | null;
  ddAppUrl: string;
  onOpenDictionary: () => void;
  simulatorOpen: boolean;
  onToggleSimulator: () => void;
  onLogout: () => void;
}

/**
 * Renders the top sticky portal header containing brand navigation, primary
 * section links, theme & locale toggles, admin role-preview trigger, and sign-out action.
 */
export function Header({
  user,
  activeTab,
  onSelectTab,
  locale,
  onToggleLocale,
  themeMode,
  onChangeTheme,
  brandProfile,
  ddAppUrl,
  onOpenDictionary,
  simulatorOpen,
  onToggleSimulator,
  onLogout,
}: HeaderProps) {
  const primaryTabs: Array<{ id: PortalTab; idx: string; label: string }> = [
    { id: "overview", idx: "01", label: t(locale, "nav.overview") },
    { id: "workspaces", idx: "02", label: t(locale, "nav.workspaces") },
    { id: "search", idx: "03", label: t(locale, "nav.search") },
    { id: "assistant", idx: "04", label: t(locale, "nav.assistant") },
  ];

  const logoSrc = safeHref(brandProfile?.logo_url) || "/logo-mark.svg";
  const logoAlt =
    locale === "fr"
      ? brandProfile?.logo_alt_fr || t(locale, "app.title")
      : brandProfile?.logo_alt_en || t(locale, "app.title");
  const isCustomBrand = Boolean(brandProfile && brandProfile.logo_url !== "/logo-mark.svg");
  const canAccessStewardship =
    user.is_admin ||
    Boolean(
      user.roles?.some((r) =>
        ["operations_viewer", "service_operator", "brand_administrator", "access_approver", "admin"].includes(r)
      )
    );

  return (
    <header className="portal-header">
      <div className="portal-header-inner">
        <a
          href="#overview"
          className="brand-link"
          onClick={(e) => {
            e.preventDefault();
            onSelectTab("overview");
          }}
        >
          <img
            src={logoSrc}
            alt={isCustomBrand ? logoAlt : ""}
            aria-hidden={isCustomBrand ? undefined : "true"}
            style={{ height: 26, maxWidth: 120, objectFit: "contain" }}
            onError={(e) => {
              if (!e.currentTarget.src.endsWith("/logo-mark.svg")) {
                e.currentTarget.src = "/logo-mark.svg";
              }
            }}
          />
          <span className="brand-wordmark">
            {brandProfile && brandProfile.company_name !== "Data Platform"
              ? brandProfile.company_name
              : t(locale, "app.title")}
          </span>
        </a>

        <nav className="portal-nav" aria-label={t(locale, "a11y.primary_nav")}>
          {primaryTabs.map((item) => (
            <button
              key={item.id}
              type="button"
              className={`nav-tab ${activeTab === item.id ? "active" : ""}`}
              aria-current={activeTab === item.id ? "page" : undefined}
              onClick={() => onSelectTab(item.id)}
            >
              <span className="nav-index" aria-hidden="true">{item.idx}</span>
              <span>{item.label}</span>
            </button>
          ))}

          {safeHref(ddAppUrl) ? (
            <a
              href={safeHref(ddAppUrl)!}
              target="_blank"
              rel="noopener noreferrer"
              className="nav-tab"
              style={{ textDecoration: "none" }}
              onClick={() => onOpenDictionary()}
            >
              <span className="nav-index" aria-hidden="true">05</span>
              <span>{t(locale, "nav.dictionary")}</span>
              <Icon name="external" size={12} />
              <span className="sr-only"> ({t(locale, "a11y.opens_new_tab")})</span>
            </a>
          ) : null}

          {canAccessStewardship ? (
            <button
              type="button"
              className={`nav-tab ${activeTab === "admin" ? "active" : ""}`}
              aria-current={activeTab === "admin" ? "page" : undefined}
              onClick={() => onSelectTab("admin")}
            >
              <span className="nav-index" aria-hidden="true">06</span>
              <span>{t(locale, "nav.admin")}</span>
            </button>
          ) : null}
        </nav>

        <div className="header-actions">
          <span className="badge info header-dept-pill">
            {formatShelfDepartment(locale, user.department)}
          </span>

          <div className="theme-switch" role="group" aria-label={t(locale, "theme.aria_group")}>
            {(["system", "light", "dark"] as const).map((mode) => (
              <button
                key={mode}
                type="button"
                aria-pressed={themeMode === mode ? "true" : "false"}
                onClick={() => onChangeTheme(mode)}
              >
                {t(locale, `theme.${mode}`)}
              </button>
            ))}
          </div>

          <button
            type="button"
            className="btn sec sm"
            onClick={onToggleLocale}
            aria-label={t(locale, "a11y.toggle_language")}
          >
            <span className="mono">{locale.toUpperCase()}</span>
          </button>

          {user.is_admin ? (
            <button
              type="button"
              className={`btn sm ${simulatorOpen || user.is_simulating ? "accent" : "sec"}`}
              onClick={onToggleSimulator}
              aria-label={t(locale, "a11y.simulate_access")}
              aria-expanded={simulatorOpen || user.is_simulating ? "true" : "false"}
              aria-controls={simulatorOpen || user.is_simulating ? "role-simulator-bar" : undefined}
            >
              <Icon name="user" size={13} />
              <span>
                {user.is_simulating
                  ? t(locale, "simulator.previewing_role")
                  : t(locale, "simulator.preview_role")}
              </span>
            </button>
          ) : null}

          <span className="meta header-user-name">{user.name}</span>

          <button type="button" className="btn ghost sm" onClick={onLogout}>
            {t(locale, "auth.sign_out")}
          </button>
        </div>
      </div>
    </header>
  );
}
