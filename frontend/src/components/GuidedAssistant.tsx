import React, { useState } from "react";
import { formatTableTitle, t } from "../i18n";
import type { AssistantResponse, DashboardOut, Locale } from "../types";
import { Icon } from "./Icon";

/** Props for the {@link GuidedAssistant} natural-language resource finder. */
export interface GuidedAssistantProps {
  locale: Locale;
  initialQuestion?: string;
  onAsk: (payload: { intent: string; domain?: string; question: string }) => Promise<AssistantResponse>;
  onOpenDashboard: (d: DashboardOut) => void;
  onInspectTable: (fullName: string) => void;
  onRequestAccess: (assetType: "workspace" | "dashboard", assetId: string, name: string) => void;
}

const INTENTS = [
  {
    id: "kpi_dashboard",
    label: "KPI or Power BI report",
    desc: "Find an executive scorecard, financial variance view, or operational dashboard.",
  },
  {
    id: "table_definition",
    label: "Metric or dataset definition",
    desc: "Verify business meanings, calculation rules, or column descriptions.",
  },
  {
    id: "lineage_trace",
    label: "Where a number comes from",
    desc: "See which verified datasets feed a Power BI report.",
  },
  {
    id: "access_help",
    label: "Access & steward support",
    desc: "Find out which department team or data steward grants access.",
  },
];

const DOMAINS = ["", "Enterprise", "Finance", "Sales", "HR", "Research", "IT"];

const EXAMPLE_PROMPTS = [
  "Monthly recurring revenue and customer LTV cohorts",
  "Operating margin actuals vs budget variance",
  "Workforce headcount and attrition trends",
  "Cloud compute cost attribution by department",
];

/**
 * Renders the Guided Helper ("Where do I find X?") workflow that matches
 * plain-language business questions to Power BI dashboards, Data Dictionary
 * tables, and data stewards.
 */
export function GuidedAssistant({
  locale,
  initialQuestion = "",
  onAsk,
  onOpenDashboard,
  onInspectTable,
  onRequestAccess,
}: GuidedAssistantProps) {
  const [intent, setIntent] = useState<string>("kpi_dashboard");
  const [domain, setDomain] = useState<string>("");
  const [question, setQuestion] = useState<string>(initialQuestion);
  const [loading, setLoading] = useState<boolean>(false);
  const [result, setResult] = useState<AssistantResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!question.trim()) return;
    setLoading(true);
    setError(null);
    try {
      const res = await onAsk({
        intent,
        domain: domain || undefined,
        question: question.trim(),
      });
      setResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Assistant lookup failed.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-label="Guided support assistant">
      <div className="section-header">
        <div>
          <div className="eyebrow" style={{ marginBottom: 4 }}>
            {t(locale, "assistant.eyebrow")}
          </div>
          <h1 className="h2" style={{ margin: 0, fontSize: 36 }}>
            {t(locale, "assistant.title")}
          </h1>
        </div>
      </div>

      <p className="p-lead" style={{ margin: "0 0 28px" }}>
        {t(locale, "assistant.subtitle")}
      </p>

      <div className="two-col-grid">
        <form onSubmit={handleSubmit} className="card-surface" style={{ display: "grid", gap: 20 }}>
          <div>
            <div id="assistant-intent-label" className="field-label">
              {t(locale, "assistant.step_intent")}
            </div>
            <div
              role="group"
              aria-labelledby="assistant-intent-label"
              style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))", gap: 10 }}
            >
              {INTENTS.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  aria-pressed={intent === item.id ? "true" : "false"}
                  onClick={() => setIntent(item.id)}
                  className={`btn sec ${intent === item.id ? "accent" : ""}`}
                  style={{
                    flexDirection: "column",
                    alignItems: "flex-start",
                    textAlign: "left",
                    padding: "12px",
                    height: "auto",
                    borderColor: intent === item.id ? "var(--accent)" : undefined,
                  }}
                >
                  <span style={{ fontWeight: 600, fontSize: 13 }}>{item.label}</span>
                  <span
                    style={{
                      fontSize: 12,
                      fontWeight: 400,
                      color: intent === item.id ? "var(--paper)" : "var(--ink-60)",
                    }}
                  >
                    {item.desc}
                  </span>
                </button>
              ))}
            </div>
          </div>

          <div>
            <div id="assistant-domain-label" className="field-label">
              {t(locale, "assistant.step_domain")}
            </div>
            <div
              role="group"
              aria-labelledby="assistant-domain-label"
              style={{ display: "flex", gap: 6, flexWrap: "wrap" }}
            >
              {DOMAINS.map((dom) => (
                <button
                  key={dom || "any"}
                  type="button"
                  aria-pressed={domain === dom ? "true" : "false"}
                  className={`btn sm ${domain === dom ? "" : "sec"}`}
                  onClick={() => setDomain(dom)}
                >
                  {dom || "Any area"}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label htmlFor="assistant-question" className="field-label">
              {t(locale, "assistant.step_question")}
            </label>
            <textarea
              id="assistant-question"
              className="textarea"
              rows={3}
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder="e.g. Where can I verify quarterly customer retention and lifetime value?"
            />
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 10 }}>
              {EXAMPLE_PROMPTS.map((ex) => (
                <button
                  key={ex}
                  type="button"
                  className="table-pill"
                  onClick={() => setQuestion(ex)}
                >
                  <span>{ex}</span>
                </button>
              ))}
            </div>
          </div>

          {error ? (
            <div className="notice-strip" role="alert">
              <span>{error}</span>
            </div>
          ) : null}

          <div style={{ display: "flex", justifyContent: "flex-end" }}>
            <button type="submit" className="btn accent" disabled={loading || question.trim().length < 2}>
              <Icon name="compass" size={16} />
              <span>{loading ? "Searching..." : t(locale, "assistant.ask_button")}</span>
            </button>
          </div>
        </form>

        <aside
          className="card-surface featured"
          aria-label={t(locale, "a11y.recommended_path")}
          aria-live="polite"
        >
          <h2 className="eyebrow" style={{ margin: "0 0 8px" }}>
            {t(locale, "assistant.results_title")}
          </h2>
          {result ? (
            <div style={{ display: "grid", gap: 18 }}>
              <div className="notice-strip">
                <div>
                  <div style={{ fontWeight: 600, marginBottom: 4 }}>
                    {result.recommended_action}
                  </div>
                  <div>{result.summary}</div>
                </div>
              </div>

              {result.dashboards.length > 0 ? (
                <div>
                  <h3 className="eyebrow" style={{ margin: "0 0 8px" }}>
                    Matching Power BI reports ({result.dashboards.length})
                  </h3>
                  <div style={{ display: "grid", gap: 10 }}>
                    {result.dashboards.map((d) => (
                      <div key={d.dashboard_id} className="card-rule" style={{ padding: "12px 0" }}>
                        <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                          <strong style={{ fontSize: 14 }}>{d.name}</strong>
                          <span className={`badge ${d.has_access ? "granted" : "restricted"}`}>
                            {d.has_access ? "Available" : "Request required"}
                          </span>
                        </div>
                        <p className="p-small" style={{ margin: "4px 0 8px" }}>
                          {d.description}
                        </p>
                        {d.has_access ? (
                          <button
                            type="button"
                            className="btn sm"
                            onClick={() => onOpenDashboard(d)}
                          >
                            <Icon name="external" size={12} />
                            <span>Open in Power BI</span>
                          </button>
                        ) : (
                          <button
                            type="button"
                            className="btn sm accent"
                            onClick={() => onRequestAccess("dashboard", d.dashboard_id, d.name)}
                          >
                            <Icon name="lock" size={12} />
                            <span>Request access</span>
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}

              {result.tables.length > 0 ? (
                <div>
                  <h3 className="eyebrow" style={{ margin: "0 0 8px" }}>
                    Verified datasets ({result.tables.length})
                  </h3>
                  <div style={{ display: "grid", gap: 8 }}>
                    {result.tables.map((tbl) => (
                      <div key={tbl.full_name} className="card-rule" style={{ padding: "10px 0" }}>
                        <button
                          type="button"
                          className="table-pill"
                          title={tbl.full_name}
                          onClick={() => onInspectTable(tbl.full_name)}
                        >
                          <Icon name="book" size={12} />
                          <span>{formatTableTitle(tbl.full_name)}</span>
                        </button>
                        <p className="p-small" style={{ margin: "6px 0 0" }}>
                          {tbl.table_description}
                        </p>
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}

              {result.stewards.length > 0 ? (
                <div>
                  <h3 className="eyebrow" style={{ margin: "0 0 6px" }}>
                    Data stewards
                  </h3>
                  {result.stewards.map((st) => (
                    <div key={st.steward_email} style={{ fontSize: 13, color: "var(--ink-80)", marginBottom: 4 }}>
                      {st.domain}: {st.steward_email}
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          ) : (
            <p className="p-small" style={{ margin: 0 }}>
              Submit a question on the left to receive tailored dashboard links, plain-language dataset definitions, and the responsible steward to contact.
            </p>
          )}
        </aside>
      </div>
    </section>
  );
}
