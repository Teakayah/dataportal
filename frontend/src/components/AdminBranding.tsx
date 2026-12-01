import React, { useEffect, useState } from "react";
import { api } from "../api";
import { formatDateTime, formatNumber, t, translateApiError } from "../i18n";
import type { BrandProfile, BrandVersion, ContrastCheck, Locale, ThemeMode } from "../types";
import { Icon } from "./Icon";

/** Props for the {@link AdminBranding} company branding & WCAG contrast studio. */
export interface AdminBrandingProps {
  locale: Locale;
  activeBrand: BrandProfile | null;
  onBrandUpdated: (brand: BrandProfile) => void;
}

const EDITABLE_TOKEN_KEYS = [
  "paper",
  "paper_deep",
  "ink",
  "ink_60",
  "ink_40",
  "border_control",
  "accent",
  "accent_ink",
] as const;

/**
 * Provides company branding management: organization name, validated logo upload,
 * light/dark editorial token editing, live WCAG 2.1 AA contrast checking, and version rollback.
 */
export function AdminBranding({ locale, activeBrand, onBrandUpdated }: AdminBrandingProps) {
  const [companyName, setCompanyName] = useState(activeBrand?.company_name || "Data Platform");
  const [logoUrl, setLogoUrl] = useState(activeBrand?.logo_url || "/logo-mark.svg");
  const [logoAltEn, setLogoAltEn] = useState(
    activeBrand?.logo_alt_en || t("en", "branding.default_logo_alt")
  );
  const [logoAltFr, setLogoAltFr] = useState(
    activeBrand?.logo_alt_fr || t("fr", "branding.default_logo_alt")
  );
  const [defaultTheme, setDefaultTheme] = useState<ThemeMode>(activeBrand?.default_theme_mode || "system");
  const [lightTokens, setLightTokens] = useState<Record<string, string>>(
    activeBrand?.light_tokens || {}
  );
  const [darkTokens, setDarkTokens] = useState<Record<string, string>>(
    activeBrand?.dark_tokens || {}
  );

  const [versions, setVersions] = useState<BrandVersion[]>([]);
  const [contrastChecks, setContrastChecks] = useState<ContrastCheck[] | null>(null);
  const [contrastValid, setContrastValid] = useState<boolean | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [logoFile, setLogoFile] = useState<File | null>(null);

  const loadVersions = async () => {
    try {
      const list = await api.listBrandProfiles();
      setVersions(list);
    } catch {
      // ignore if caller lacks brand_administrator role
    }
  };

  useEffect(() => {
    loadVersions();
  }, []);

  useEffect(() => {
    if (!activeBrand) return;
    setCompanyName(activeBrand.company_name);
    setLogoUrl(activeBrand.logo_url);
    setLogoAltEn(activeBrand.logo_alt_en);
    setLogoAltFr(activeBrand.logo_alt_fr);
    setDefaultTheme(activeBrand.default_theme_mode);
    setLightTokens({ ...activeBrand.light_tokens });
    setDarkTokens({ ...activeBrand.dark_tokens });
  }, [activeBrand]);

  const buildPayload = () => ({
    company_name: companyName.trim(),
    logo_url: logoUrl.trim(),
    logo_alt_en: logoAltEn.trim(),
    logo_alt_fr: logoAltFr.trim(),
    default_theme_mode: defaultTheme,
    light_tokens: lightTokens,
    dark_tokens: darkTokens,
  });

  const handlePreview = async () => {
    setBusy(true);
    setStatusMsg(null);
    try {
      const res = await api.previewBrandProfile(buildPayload());
      setContrastChecks(res.contrast_checks);
      setContrastValid(res.valid);
      setStatusMsg(t(locale, res.valid ? "branding.preview_passed" : "branding.preview_failed"));
    } catch (err) {
      setStatusMsg(translateApiError(locale, err, "branding.action_failed"));
    } finally {
      setBusy(false);
    }
  };

  const handlePublish = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setStatusMsg(null);
    try {
      const published = await api.publishBrandProfile(buildPayload());
      onBrandUpdated(published);
      setStatusMsg(t(locale, "branding.published_msg", { version: formatNumber(locale, published.version) }));
      await loadVersions();
    } catch (err) {
      setStatusMsg(translateApiError(locale, err, "branding.action_failed"));
    } finally {
      setBusy(false);
    }
  };

  const handleReset = async () => {
    setBusy(true);
    setStatusMsg(null);
    try {
      const reset = await api.resetBrandProfile();
      onBrandUpdated(reset);
      setContrastChecks(null);
      setContrastValid(null);
      setStatusMsg(t(locale, "branding.reset_msg", { version: formatNumber(locale, reset.version) }));
      await loadVersions();
    } catch (err) {
      setStatusMsg(translateApiError(locale, err, "branding.action_failed"));
    } finally {
      setBusy(false);
    }
  };

  const handleRestore = async (ver: number) => {
    setBusy(true);
    setStatusMsg(null);
    try {
      const restored = await api.restoreBrandProfile(ver);
      onBrandUpdated(restored);
      setStatusMsg(
        t(locale, "branding.restored_msg", {
          source: formatNumber(locale, ver),
          version: formatNumber(locale, restored.version),
        })
      );
      await loadVersions();
    } catch (err) {
      setStatusMsg(translateApiError(locale, err, "branding.action_failed"));
    } finally {
      setBusy(false);
    }
  };

  const handleUploadLogo = async () => {
    if (!logoFile) return;
    setBusy(true);
    setStatusMsg(null);
    try {
      const uploaded = await api.uploadBrandLogo(logoFile, logoAltEn.trim(), logoAltFr.trim());
      setLogoUrl(uploaded.logo_url);
      setStatusMsg(
        t(locale, "branding.logo_uploaded", {
          size: formatNumber(locale, Math.max(1, Math.round(uploaded.size_bytes / 1024))),
        })
      );
      setLogoFile(null);
    } catch (err) {
      setStatusMsg(translateApiError(locale, err, "branding.logo_upload_failed"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ display: "grid", gap: 28 }}>
      <div>
        <div className="eyebrow">{t(locale, "branding.eyebrow")}</div>
        <h2 className="h3" style={{ margin: "4px 0 6px" }}>
          {t(locale, "branding.title")}
        </h2>
        <p className="p-small" style={{ margin: 0 }}>
          {t(locale, "branding.subtitle")}
        </p>
      </div>

      <div role="status" aria-live="polite">
        {statusMsg ? (
          <div className="notice-strip">
            <span>{statusMsg}</span>
          </div>
        ) : null}
      </div>

      <div className="two-col-grid">
        <form onSubmit={handlePublish} className="card-surface featured" style={{ display: "grid", gap: 16 }}>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
            <div>
              <label htmlFor="brand-company-name" className="field-label">
                {t(locale, "branding.company_name")}
              </label>
              <input
                id="brand-company-name"
                className="input"
                required
                value={companyName}
                onChange={(e) => setCompanyName(e.target.value)}
              />
            </div>
            <div>
              <label htmlFor="brand-default-theme" className="field-label">
                {t(locale, "branding.default_theme")}
              </label>
              <select
                id="brand-default-theme"
                className="select"
                value={defaultTheme}
                onChange={(e) => setDefaultTheme(e.target.value as ThemeMode)}
              >
                <option value="system">{t(locale, "theme.system")}</option>
                <option value="light">{t(locale, "theme.light")}</option>
                <option value="dark">{t(locale, "theme.dark")}</option>
              </select>
            </div>
          </div>

          <div className="card-rule" style={{ padding: "12px 0", display: "grid", gap: 10 }}>
            <h3 className="eyebrow" style={{ margin: 0 }}>
              {t(locale, "branding.logo_upload_title")}
            </h3>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
              <div>
                <label htmlFor="brand-alt-en" className="field-label">
                  {t(locale, "branding.logo_alt_en")}
                </label>
                <input
                  id="brand-alt-en"
                  className="input"
                  required
                  value={logoAltEn}
                  onChange={(e) => setLogoAltEn(e.target.value)}
                />
              </div>
              <div>
                <label htmlFor="brand-alt-fr" className="field-label">
                  {t(locale, "branding.logo_alt_fr")}
                </label>
                <input
                  id="brand-alt-fr"
                  className="input"
                  required
                  value={logoAltFr}
                  onChange={(e) => setLogoAltFr(e.target.value)}
                />
              </div>
            </div>
            <div style={{ display: "flex", gap: 10, alignItems: "end", flexWrap: "wrap" }}>
              <div style={{ flex: 1, minWidth: 200 }}>
                <label htmlFor="brand-logo-file" className="field-label">
                  {t(locale, "branding.logo_file")}
                </label>
                <input
                  id="brand-logo-file"
                  type="file"
                  accept="image/png,image/jpeg,image/webp"
                  className="input"
                  onChange={(e) => setLogoFile(e.target.files?.[0] || null)}
                />
              </div>
              <button
                type="button"
                className="btn sec sm"
                disabled={busy || !logoFile}
                onClick={handleUploadLogo}
              >
                <Icon name="plus" size={13} />
                <span>{t(locale, "branding.upload_logo")}</span>
              </button>
            </div>
            <div className="meta mono">{t(locale, "branding.logo_hint", { url: logoUrl })}</div>
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16 }}>
            <div>
              <h3 className="eyebrow" style={{ margin: "0 0 8px" }}>
                {t(locale, "branding.light_palette")}
              </h3>
              <div style={{ display: "grid", gap: 8 }}>
                {EDITABLE_TOKEN_KEYS.map((key) => (
                  <div key={`light-${key}`} style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <label htmlFor={`light-tok-${key}`} className="field-label" style={{ margin: 0, flex: 1 }}>
                      {t(locale, `branding.token_${key}`)}
                    </label>
                    <input
                      id={`light-tok-${key}`}
                      type="color"
                      value={lightTokens[key] || "#FAF7F0"}
                      onChange={(e) => setLightTokens({ ...lightTokens, [key]: e.target.value.toUpperCase() })}
                      style={{ width: 34, height: 28, border: "1px solid var(--border-control)", padding: 0, background: "transparent" }}
                    />
                    <input
                      aria-label={`${t(locale, "branding.light_palette")} — ${t(locale, `branding.token_${key}`)}`}
                      className="input mono"
                      style={{ width: 92, padding: "4px 6px", fontSize: 12 }}
                      value={lightTokens[key] || ""}
                      onChange={(e) => setLightTokens({ ...lightTokens, [key]: e.target.value })}
                    />
                  </div>
                ))}
              </div>
            </div>

            <div>
              <h3 className="eyebrow" style={{ margin: "0 0 8px" }}>
                {t(locale, "branding.dark_palette")}
              </h3>
              <div style={{ display: "grid", gap: 8 }}>
                {EDITABLE_TOKEN_KEYS.map((key) => (
                  <div key={`dark-${key}`} style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <label htmlFor={`dark-tok-${key}`} className="field-label" style={{ margin: 0, flex: 1 }}>
                      {t(locale, `branding.token_${key}`)}
                    </label>
                    <input
                      id={`dark-tok-${key}`}
                      type="color"
                      value={darkTokens[key] || "#161412"}
                      onChange={(e) => setDarkTokens({ ...darkTokens, [key]: e.target.value.toUpperCase() })}
                      style={{ width: 34, height: 28, border: "1px solid var(--border-control)", padding: 0, background: "transparent" }}
                    />
                    <input
                      aria-label={`${t(locale, "branding.dark_palette")} — ${t(locale, `branding.token_${key}`)}`}
                      className="input mono"
                      style={{ width: 92, padding: "4px 6px", fontSize: 12 }}
                      value={darkTokens[key] || ""}
                      onChange={(e) => setDarkTokens({ ...darkTokens, [key]: e.target.value })}
                    />
                  </div>
                ))}
              </div>
            </div>
          </div>

          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", justifyContent: "space-between", paddingTop: 8 }}>
            <button type="button" className="btn sec sm" disabled={busy} onClick={handleReset}>
              <Icon name="refresh" size={13} />
              <span>{t(locale, "branding.reset_btn")}</span>
            </button>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <button type="button" className="btn sec sm" disabled={busy} onClick={handlePreview}>
                <Icon name="shield" size={13} />
                <span>{t(locale, "branding.preview_btn")}</span>
              </button>
              <button type="submit" className="btn accent sm" disabled={busy}>
                <Icon name="check" size={13} />
                <span>{t(locale, "branding.publish_btn")}</span>
              </button>
            </div>
          </div>
        </form>

        <div style={{ display: "grid", gap: 20 }}>
          {contrastChecks ? (
            <div className="card-surface">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
                <h3 className="eyebrow" style={{ margin: 0 }}>
                  {t(locale, "branding.contrast_title")}
                </h3>
                <span className={`badge ${contrastValid ? "granted" : "accent"}`}>
                  {t(locale, contrastValid ? "branding.contrast_pass" : "branding.contrast_fail")}
                </span>
              </div>
              <div style={{ display: "grid", gap: 6, maxHeight: 280, overflowY: "auto" }}>
                {contrastChecks.map((c, idx) => (
                  <div
                    key={`${c.mode}-${c.pair}-${idx}`}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      fontSize: 12,
                      padding: "4px 0",
                      borderBottom: "var(--rule-soft)",
                    }}
                  >
                    <span className="mono">
                      [{t(locale, `theme.${c.mode}`)}] {c.pair}
                    </span>
                    <span className={`badge ${c.passed ? "granted" : "accent"}`}>
                      {t(locale, c.passed ? "branding.contrast_pass" : "branding.contrast_fail")} ·{" "}
                      {t(locale, "branding.contrast_ratio_label", {
                        ratio: c.ratio.toFixed(2),
                        required: c.required.toFixed(1),
                      })}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          ) : null}

          <div className="card-surface">
            <h3 className="eyebrow" style={{ margin: "0 0 12px" }}>
              {t(locale, "branding.history_title")}
            </h3>
            <table className="editorial-table">
              <caption className="sr-only">{t(locale, "branding.history_caption")}</caption>
              <thead>
                <tr>
                  <th scope="col">{t(locale, "branding.col_version")}</th>
                  <th scope="col">{t(locale, "branding.col_company")}</th>
                  <th scope="col">{t(locale, "branding.col_published")}</th>
                  <th scope="col">{t(locale, "branding.col_state")}</th>
                </tr>
              </thead>
              <tbody>
                {versions.map((v) => (
                  <tr key={v.version}>
                    <td className="mono">v{formatNumber(locale, v.version)}</td>
                    <td>{v.company_name}</td>
                    <td className="mono" style={{ fontSize: 11 }}>
                      <div>{v.published_by}</div>
                      <div>{formatDateTime(locale, v.published_at)}</div>
                    </td>
                    <td>
                      {v.is_active ? (
                        <span className="badge granted">{t(locale, "branding.active_badge")}</span>
                      ) : (
                        <button
                          type="button"
                          className="btn sec sm"
                          disabled={busy}
                          onClick={() => handleRestore(v.version)}
                        >
                          {t(locale, "branding.restore_btn")}
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
}
