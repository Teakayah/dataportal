import React from "react";
import { safeHref } from "../api";
import { t } from "../i18n";
import type { Locale, PortalTab, UserProfile } from "../types";
import { Icon } from "./Icon";

/** Props for the sticky authenticated {@link Header} navigation bar. */
export interface HeaderProps {
  user: UserProfile;
  activeTab: PortalTab;
  onSelectTab: (tab: PortalTab) => void;
  locale: Locale;
  onToggleLocale: () => void;
  ddAppUrl: string;
  onOpenDictionary: () => void;
  simulatorOpen: boolean;
  onToggleSimulator: () => void;
  onLogout: () => void;
}

/**
 * Renders the top sticky portal header containing brand navigation, primary
 * section links, locale toggle, admin role-preview trigger, and sign-out action.
 */
export function Header({
  user,
  activeTab,
  onSelectTab,
  locale,
  onToggleLocale,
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
          <img src="/logo-mark.svg" alt="" aria-hidden="true" style={{ height: 26 }} />
          <span className="brand-wordmark">{t(locale, "app.title")}</span>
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

          {user.is_admin ? (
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
          <span className="badge info header-dept-pill">{user.department}</span>

          <button
            type="button"
            className="btn sec sm"
            onClick={onToggleLocale}
            aria-label="Toggle language"
          >
            <span className="mono">{locale.toUpperCase()}</span>
          </button>

          {user.is_admin ? (
            <button
              type="button"
              className={`btn sm ${simulatorOpen || user.is_simulating ? "accent" : "sec"}`}
              onClick={onToggleSimulator}
              aria-label="Simulate access"
              aria-expanded={simulatorOpen || user.is_simulating ? "true" : "false"}
              aria-controls={simulatorOpen || user.is_simulating ? "role-simulator-bar" : undefined}
            >
              <Icon name="user" size={13} />
              <span>{user.is_simulating ? "Previewing role" : "Preview role"}</span>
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
