import React from "react";
import { formatGroupName, formatShelfDepartment, t } from "../i18n";
import type { Locale, MockPersona } from "../types";
import { Icon } from "./Icon";

/** Props for the admin {@link SimulatorBar} role-preview strip. */
export interface SimulatorBarProps {
  locale: Locale;
  personas: MockPersona[];
  availableGroups: string[];
  simulatedGroups: string[] | null;
  onApplyGroups: (groups: string[] | null) => void;
}

/**
 * Renders an admin-only control bar allowing stewards to preview the portal
 * through another department's Entra group memberships.
 */
export function SimulatorBar({
  locale,
  personas,
  availableGroups,
  simulatedGroups,
  onApplyGroups,
}: SimulatorBarProps) {
  const active = simulatedGroups || [];

  const toggleGroup = (grp: string) => {
    const set = new Set(active);
    if (set.has(grp)) {
      set.delete(grp);
    } else {
      set.add(grp);
    }
    onApplyGroups(Array.from(set));
  };

  const isAllEmployeesOnly =
    simulatedGroups !== null &&
    simulatedGroups.length === 1 &&
    simulatedGroups[0] === "all_employees";

  return (
    <section
      id="role-simulator-bar"
      className="simulator-bar"
      aria-label={t(locale, "a11y.role_preview")}
    >
      <div className="simulator-inner">
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <span className="eyebrow" style={{ color: "var(--accent-ink)" }}>
            {t(locale, "simulator.eyebrow")}
          </span>
          <span className="p-small" style={{ margin: 0 }}>
            {t(locale, "simulator.prompt")}
          </span>
          {personas
            .filter((p) => p.id !== "admin")
            .map((p) => {
              const matches =
                simulatedGroups !== null &&
                p.groups.length === simulatedGroups.length &&
                p.groups.every((g) => simulatedGroups.includes(g));
              return (
                <button
                  key={p.id}
                  type="button"
                  className={`btn sm ${matches ? "accent" : "sec"}`}
                  aria-pressed={matches ? "true" : "false"}
                  onClick={() => onApplyGroups([...p.groups])}
                >
                  {formatShelfDepartment(locale, p.department)}
                </button>
              );
            })}
          <button
            type="button"
            className={`btn sm ${isAllEmployeesOnly ? "accent" : "sec"}`}
            aria-pressed={isAllEmployeesOnly ? "true" : "false"}
            onClick={() => onApplyGroups(["all_employees"])}
          >
            {t(locale, "simulator.all_employees")}
          </button>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
          {availableGroups
            .filter((g) => g !== "SELECT_ALL_USERS")
            .map((grp) => {
              const selected = active.includes(grp);
              return (
                <button
                  key={grp}
                  type="button"
                  onClick={() => toggleGroup(grp)}
                  aria-pressed={selected ? "true" : "false"}
                  className={`badge ${selected ? "accent" : ""}`}
                  style={{ cursor: "pointer" }}
                >
                  {selected ? <Icon name="check" size={11} /> : null}
                  <span>{formatGroupName(locale, grp)}</span>
                </button>
              );
            })}
          {simulatedGroups !== null ? (
            <button
              type="button"
              className="btn ghost sm"
              onClick={() => onApplyGroups(null)}
            >
              {t(locale, "simulator.reset_view")}
            </button>
          ) : null}
        </div>
      </div>
    </section>
  );
}
