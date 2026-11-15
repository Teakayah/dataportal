import React from "react";
import { t } from "../i18n";
import type { Locale, MockPersona } from "../types";
import { BackgroundAnimation } from "./BackgroundAnimation";
import { Icon } from "./Icon";

/** Props for the unauthenticated {@link SignInView} landing page. */
export interface SignInViewProps {
  personas: MockPersona[];
  locale: Locale;
  onToggleLocale: () => void;
  onSelectPersona: (personaId: string) => void;
  mockAuthEnabled?: boolean;
  oidcEnabled?: boolean;
  loading: boolean;
  error: string | null;
}

/**
 * Renders the unauthenticated portal landing view with SSO login, department
 * role-preview buttons (when enabled in development), and an overview of Data Portal's three pillars.
 */
export function SignInView({
  personas,
  locale,
  onToggleLocale,
  onSelectPersona,
  mockAuthEnabled,
  oidcEnabled: _oidcEnabled,
  loading,
  error,
}: SignInViewProps) {
  const isMockEnabled = mockAuthEnabled ?? personas.length > 0;
  const handleSsoSignIn = () => {
    if (isMockEnabled) {
      onSelectPersona("admin");
      return;
    }
    window.location.assign("/api/v1/auth/login");
  };

  return (
    <div className="portal-shell">
      <a href="#main-content" className="skip-link">
        {t(locale, "a11y.skip_to_main")}
      </a>
      <BackgroundAnimation />

      <header className="portal-header">
        <div className="portal-header-inner">
          <div className="brand-link">
            <img src="/logo-mark.svg" alt="" aria-hidden="true" style={{ height: 28 }} />
            <span className="brand-wordmark">{t(locale, "app.title")}</span>
            <span className="brand-pill">{t(locale, "app.badge")}</span>
          </div>
          <div className="header-actions">
            <button
              type="button"
              className="btn sec sm"
              onClick={onToggleLocale}
              aria-label="Toggle language"
            >
              <span className="mono">{locale.toUpperCase()}</span>
            </button>
            <span className="meta">Your unified data &amp; reporting home</span>
          </div>
        </div>
      </header>

      <main id="main-content" tabIndex={-1} className="portal-main">
        <div className="signin-hero-grid">
          <section className="hero-banner" style={{ marginBottom: 0 }}>
            <img
              src="/logo-wordmark.svg"
              alt="Data Portal"
              style={{ height: 48, marginBottom: 24 }}
            />
            <div className="eyebrow" style={{ marginBottom: 12 }}>
              {t(locale, "auth.eyebrow")}
            </div>
            <h1 className="h1" style={{ margin: "0 0 18px", fontSize: 52 }}>
              {t(locale, "auth.headline")}
            </h1>
            <p className="p-lead" style={{ margin: "0 0 24px" }}>
              {t(locale, "auth.subcopy")}
            </p>
            <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
              <span className="badge granted">
                <Icon name="barChart" size={12} />
                <span>Power BI Dashboards</span>
              </span>
              <span className="badge info">
                <Icon name="book" size={12} />
                <span>Business Data Dictionary</span>
              </span>
              <span className="badge accent">
                <Icon name="compass" size={12} />
                <span>Guided Metric Discovery</span>
              </span>
            </div>
          </section>

          <aside className="card-surface featured" aria-labelledby="signin-panel-heading">
            <div className="eyebrow" style={{ marginBottom: 8 }}>
              Sign in
            </div>
            <h2 id="signin-panel-heading" className="h3" style={{ margin: "0 0 14px", fontSize: 26 }}>
              {t(locale, "auth.sign_in_entra")}
            </h2>

            {error ? (
              <div className="notice-strip" role="alert" style={{ marginBottom: 16 }}>
                <span>{error}</span>
              </div>
            ) : null}

            <button
              type="button"
              className="btn"
              style={{ width: "100%", padding: "13px 16px", marginBottom: isMockEnabled && personas.length > 0 ? 20 : 0 }}
              disabled={loading}
              onClick={handleSsoSignIn}
            >
              <svg width="16" height="16" viewBox="0 0 23 23" fill="none" aria-hidden="true">
                <rect x="1" y="1" width="10" height="10" fill="#F25022" />
                <rect x="12" y="1" width="10" height="10" fill="#7FBA00" />
                <rect x="1" y="12" width="10" height="10" fill="#00A4EF" />
                <rect x="12" y="12" width="10" height="10" fill="#FFB900" />
              </svg>
              <span>{t(locale, "auth.sign_in_entra")}</span>
            </button>

            {isMockEnabled && personas.length > 0 ? (
              <>
                <div className="eyebrow" style={{ marginBottom: 10 }}>
                  {t(locale, "auth.dev_personas")}
                </div>
                <div style={{ display: "grid", gap: 8 }}>
                  {personas.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      disabled={loading}
                      onClick={() => onSelectPersona(p.id)}
                      className="btn sec"
                      style={{
                        width: "100%",
                        justifyContent: "space-between",
                        textAlign: "left",
                        padding: "10px 12px",
                      }}
                    >
                      <div>
                        <div style={{ fontWeight: 600, fontSize: 14 }}>
                          {p.name} · {p.label}
                        </div>
                        <div style={{ fontSize: 12, color: "var(--ink-60)", fontWeight: 400 }}>
                          {p.department} — {p.description}
                        </div>
                      </div>
                      <Icon name="arrow" size={14} />
                    </button>
                  ))}
                </div>
              </>
            ) : null}
          </aside>
        </div>

        <section style={{ marginTop: 48 }} aria-label="Product overview">
          <div className="eyebrow" style={{ marginBottom: 6 }}>
            {t(locale, "pillar.section_eyebrow")}
          </div>
          <h2 className="h3" style={{ margin: "0 0 20px" }}>
            {t(locale, "pillar.section_title")}
          </h2>

          <div className="product-pillars-grid">
            <article className="pillar-card">
              <div className="pillar-index mono">01 · Power BI</div>
              <h3 className="h4" style={{ margin: "6px 0 8px" }}>
                {t(locale, "pillar.1.title")}
              </h3>
              <p className="p-small" style={{ margin: 0 }}>
                {t(locale, "pillar.1.desc")}
              </p>
            </article>

            <article className="pillar-card">
              <div className="pillar-index mono">02 · Data Dictionary</div>
              <h3 className="h4" style={{ margin: "6px 0 8px" }}>
                {t(locale, "pillar.2.title")}
              </h3>
              <p className="p-small" style={{ margin: 0 }}>
                {t(locale, "pillar.2.desc")}
              </p>
            </article>

            <article className="pillar-card">
              <div className="pillar-index mono">03 · Guided Helper</div>
              <h3 className="h4" style={{ margin: "6px 0 8px" }}>
                {t(locale, "pillar.3.title")}
              </h3>
              <p className="p-small" style={{ margin: 0 }}>
                {t(locale, "pillar.3.desc")}
              </p>
            </article>
          </div>
        </section>
      </main>

      <footer className="portal-footer">
        <div className="portal-footer-inner">
          <span>
            Data Portal — Your organization&apos;s home for business reporting &amp; trusted data definitions
          </span>
          <span>{t(locale, "app.companion")}</span>
        </div>
      </footer>
    </div>
  );
}
