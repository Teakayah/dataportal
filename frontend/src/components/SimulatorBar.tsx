import React from "react";
import { formatGroupName } from "../i18n";
import type { MockPersona } from "../types";
import { Icon } from "./Icon";

/** Props for the admin {@link SimulatorBar} role-preview strip. */
export interface SimulatorBarProps {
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
    <section id="role-simulator-bar" className="simulator-bar" aria-label="Role view preview">
      <div className="simulator-inner">
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <span className="eyebrow" style={{ color: "var(--accent-ink)" }}>
            Role preview
          </span>
          <span className="p-small" style={{ margin: 0 }}>
            View the portal as a colleague from:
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
                  {p.department}
                </button>
              );
            })}
          <button
            type="button"
            className={`btn sm ${isAllEmployeesOnly ? "accent" : "sec"}`}
            aria-pressed={isAllEmployeesOnly ? "true" : "false"}
            onClick={() => onApplyGroups(["all_employees"])}
          >
            All Employees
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
                  <span>{formatGroupName(grp)}</span>
                </button>
              );
            })}
          {simulatedGroups !== null ? (
            <button
              type="button"
              className="btn ghost sm"
              onClick={() => onApplyGroups(null)}
            >
              Reset view
            </button>
          ) : null}
        </div>
      </div>
    </section>
  );
}
