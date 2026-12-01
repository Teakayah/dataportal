import { GENERATED_MESSAGES } from "./generated_messages";
import type { Locale } from "./types";

const MESSAGES: Record<Locale, Record<string, string>> = GENERATED_MESSAGES;

/**
 * Looks up a localized UI message for the given locale, falling back to English
 * and finally the raw key if no translation is registered.
 */
export function t(locale: Locale, key: string, values?: Record<string, string | number>): string {
  const message = MESSAGES[locale]?.[key] || MESSAGES.en[key] || key;
  return values
    ? message.replace(/\{(\w+)\}/g, (placeholder, name) =>
        values[name] !== undefined ? String(values[name]) : placeholder
      )
    : message;
}

/** Formats an Entra security group identifier into a localized friendly label. */
export function formatGroupName(locale: Locale, group: string): string {
  const slug = group.toLowerCase();
  const key = `groups.${slug}`;
  if (MESSAGES[locale]?.[key]) return MESSAGES[locale][key];
  return group
    .replace(/_group$/i, "")
    .replace(/_/g, " ")
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

/** Formats a list of Entra security groups into a deduplicated, localized comma-separated string. */
export function formatGroupList(locale: Locale, groups: string[]): string {
  const seen = new Set<string>();
  const labels: string[] = [];
  for (const g of groups) {
    const label = formatGroupName(locale, g);
    if (!seen.has(label)) {
      seen.add(label);
      labels.push(label);
    }
  }
  return labels.join(", ");
}

/**
 * Converts a three-part Unity Catalog table name (e.g., `"research_org.finance.grant_awards"`)
 * into a readable business title with recognized acronyms uppercased.
 */
export function formatTableTitle(fullName: string): string {
  const parts = fullName.split(".");
  const raw = parts[parts.length - 1] || fullName;
  const ACRONYMS = new Set(["kpi", "ltv", "gl", "fct", "dim", "okrs", "okr", "hr", "it"]);
  return raw
    .split("_")
    .filter((w) => w.length > 0)
    .map((word) => {
      const lower = word.toLowerCase();
      if (lower === "fct") return "Fact";
      if (lower === "dim") return "Dimension";
      if (ACRONYMS.has(lower)) return lower.toUpperCase();
      return lower.charAt(0).toUpperCase() + lower.slice(1);
    })
    .join(" ");
}

/** Localizes built-in department labels used in headers, footers, and the Reference Shelf. */
export function formatShelfDepartment(locale: Locale, department: string): string {
  const slug = department
    .toLowerCase()
    .replace(/&/g, "")
    .replace(/\s+/g, "_")
    .replace(/_+/g, "_")
    .replace(/^_|_$/g, "");
  return MESSAGES[locale]?.[`shelf.department.${slug}`] || department;
}

/** Localizes catalog domain labels (`Enterprise`, `Finance`, `Research`, `HR`, `IT`, etc.). */
export function formatDomain(locale: Locale, domain: string): string {
  if (!domain) return domain;
  const slug = domain.toLowerCase().trim();
  return MESSAGES[locale]?.[`workspaces.domain.${slug}`] || domain;
}

/** Localizes Power BI asset types (`Dashboard`, `Report`). */
export function formatReportType(locale: Locale, reportType: string): string {
  const slug = reportType.toLowerCase().trim();
  return MESSAGES[locale]?.[`workspaces.report_type.${slug}`] || reportType;
}

/** Formats a numeric value using `en-CA` or `fr-CA` locale conventions. */
export function formatNumber(locale: Locale, value: number): string {
  try {
    return new Intl.NumberFormat(locale === "fr" ? "fr-CA" : "en-CA").format(value);
  } catch {
    return String(value);
  }
}

/** Formats a percentage value using `en-CA` or `fr-CA` locale conventions. */
export function formatPercent(locale: Locale, value: number): string {
  try {
    const formatted = new Intl.NumberFormat(locale === "fr" ? "fr-CA" : "en-CA", {
      maximumFractionDigits: 1,
    }).format(value);
    return locale === "fr" ? `${formatted} %` : `${formatted}%`;
  } catch {
    return `${value}%`;
  }
}

/** Formats an ISO timestamp using `en-CA` or `fr-CA` date/time conventions. */
export function formatDateTime(locale: Locale, iso: string | null | undefined): string {
  if (!iso) return "—";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  try {
    return new Intl.DateTimeFormat(locale === "fr" ? "fr-CA" : "en-CA", {
      dateStyle: "medium",
      timeStyle: "short",
    }).format(parsed);
  } catch {
    return iso;
  }
}

/** Translates HTTP/API error responses into localized user-facing messages. */
export function translateApiError(locale: Locale, err: unknown, fallbackKey = "errors.generic"): string {
  if (err && typeof err === "object" && "status" in err) {
    const status = Number((err as { status?: number }).status || 0);
    const key = `errors.http_${status}`;
    if (status === 422 && err instanceof Error && err.message && locale === "en") {
      return err.message;
    }
    if (MESSAGES[locale]?.[key]) {
      return MESSAGES[locale][key];
    }
  }
  if (err instanceof TypeError) {
    return t(locale, "errors.network");
  }
  if (err instanceof Error && err.message && locale === "en") {
    return err.message;
  }
  return t(locale, fallbackKey);
}
