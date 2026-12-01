"""Interactive 'Where do I find X?' guided support assistant."""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

import httpx

from src.config import get_assistant_llm_endpoint
from src.db import list_authorized_dashboards
from src.services.dd_client import list_authorized_tables

logger = logging.getLogger(__name__)

_SYNONYMS: dict[str, list[str]] = {
    "grant": ["award", "awards", "funding", "sponsor", "application", "encumbrance", "finance"],
    "grants": ["grant", "award", "awards", "funding", "sponsor", "application", "finance"],
    "award": ["grant", "grants", "funding", "sponsor", "budget", "finance"],
    "awards": ["grant", "grants", "funding", "sponsor", "budget", "finance"],
    "encumbrance": ["encumbrances", "committed", "purchase", "grant", "budget", "finance"],
    "encumbrances": ["encumbrance", "committed", "purchase", "grant", "budget", "finance"],
    "budget": ["variance", "encumbrance", "period", "grant", "fund", "finance"],
    "fund": ["balance", "balances", "treasury", "account", "journal", "finance"],
    "funds": ["fund", "balance", "balances", "treasury", "account", "finance"],
    "margin": ["budget", "variance", "fund", "finance"],
    "payroll": ["salary", "compensation", "fringe", "employee", "employees", "hr"],
    "salary": ["compensation", "bands", "payroll", "hr", "pay", "headcount"],
    "compensation": ["salary", "bands", "payroll", "equity", "hr"],
    "employee": ["employees", "headcount", "fte", "positions", "roster", "hr"],
    "employees": ["employee", "headcount", "fte", "positions", "roster", "hr"],
    "headcount": ["employees", "positions", "fte", "hr"],
    "turnover": ["attrition", "headcount", "employees", "leave", "hr"],
    "publication": ["publications", "citation", "doi", "preprint", "research"],
    "publications": ["publication", "citation", "doi", "preprint", "research"],
    "ethics": ["protocol", "protocols", "consent", "reb", "research"],
    "experiment": ["experiments", "runs", "telemetry", "variant", "research"],
    "cost": ["finops", "cloud", "budget", "spend", "encumbrance"],
    "cloud": ["finops", "aws", "azure", "resources", "it", "etl"],
    "pipeline": ["pipelines", "etl", "sync", "lineage", "it"],
    "pipelines": ["pipeline", "etl", "sync", "lineage", "it"],
    "okr": ["kpi", "scorecard", "enterprise", "organizational"],
}


def _tokenize(text: str) -> set[str]:
    """Tokenize free-text question into lowercase terms and expand domain synonyms."""
    tokens = set(re.findall(r"[a-z0-9_]+", text.lower()))
    expanded = set(tokens)
    for tok in tokens:
        for syn in _SYNONYMS.get(tok, []):
            expanded.add(syn)
    return expanded


def _score_text(haystack: str, tokens: set[str], domain_match: bool) -> int:
    """Compute a keyword-overlap relevance score for an asset haystack."""
    lower = haystack.lower()
    score = 3 if domain_match else 0
    for tok in tokens:
        if len(tok) >= 2 and tok in lower:
            score += 4
    return score


async def answer_where_to_find(
    intent: str,
    question: str,
    effective_groups: list[str],
    domain: Optional[str] = None,
    bearer_token: Optional[str] = None,
    is_simulating: bool = False,
) -> dict[str, Any]:
    """Recommend authorized dashboards, Unity Catalog tables, and stewards for a user question.

    Security invariant: candidate dashboards (including discoverable ones) and UC tables
    are strictly scoped to ``effective_groups``. If ``ASSISTANT_LLM_ENDPOINT`` is configured,
    optionally enriches the deterministic editorial summary with an external LLM call,
    falling back seamlessly to the rule-based summary on timeout or HTTP error.
    """
    tokens = _tokenize(question)
    dashboards = list_authorized_dashboards(
        effective_groups,
        include_discoverable=True,
    )
    tables = await list_authorized_tables(
        effective_groups,
        bearer_token=bearer_token,
        is_simulating=is_simulating,
    )

    scored_dashboards = []
    for d in dashboards:
        haystack = " ".join(
            [
                d["name"],
                d["description"],
                d["domain"],
                " ".join(d.get("tags", [])),
                " ".join(d.get("linked_tables", [])),
            ]
        )
        dom_match = bool(domain and d["domain"].lower() == domain.lower())
        sc = _score_text(haystack, tokens, dom_match)
        # Prefer already-granted dashboards over discoverable-only ones when scores tie.
        if d["has_access"]:
            sc += 2
        if sc > 0:
            scored_dashboards.append((sc, d))

    scored_dashboards.sort(key=lambda x: x[0], reverse=True)
    top_dashboards = [item[1] for item in scored_dashboards[:4]]

    scored_tables = []
    for t in tables or []:
        haystack = " ".join(
            [
                t["full_name"],
                t.get("table_description") or "",
                t.get("domain") or "",
                t.get("schema_name") or "",
            ]
        )
        dom_match = bool(domain and (t.get("domain") or "").lower() == domain.lower())
        sc = _score_text(haystack, tokens, dom_match)
        if sc > 0:
            scored_tables.append((sc, t))

    scored_tables.sort(key=lambda x: x[0], reverse=True)
    top_tables = [item[1] for item in scored_tables[:4]]

    # Build steward map from matched items
    steward_map: dict[tuple[str, str], list[str]] = {}
    for d in top_dashboards:
        key = (d["steward_email"], d["domain"])
        steward_map.setdefault(key, []).append(d["name"])
    for t in top_tables:
        if t.get("steward_email"):
            key = (t["steward_email"], t.get("domain") or "Data Governance")
            steward_map.setdefault(key, []).append(t["full_name"])

    stewards = [
        {"steward_email": email, "domain": dom, "asset_names": assets[:3]}
        for (email, dom), assets in list(steward_map.items())[:3]
    ]

    # Compose editorial guidance
    granted_dash = [d for d in top_dashboards if d["has_access"]]
    locked_dash = [d for d in top_dashboards if not d["has_access"]]

    if intent == "table_definition" or intent == "lineage_trace":
        if top_tables:
            lead = f"Start with Unity Catalog table `{top_tables[0]['full_name']}` in Data Dictionary."
            action = "Inspect columns in Data Dictionary"
        elif granted_dash:
            lead = f"Open Power BI report \"{granted_dash[0]['name']}\" and trace its linked tables."
            action = "Open Power BI report"
        else:
            lead = "No matching granted Unity Catalog tables were found for your current Entra groups."
            action = "Browse catalog or request access"
    elif intent == "access_help":
        if locked_dash:
            lead = f"\"{locked_dash[0]['name']}\" exists in the catalog under restricted access. Submit an access request to {locked_dash[0]['steward_email']}."
            action = "Request workspace access"
        elif granted_dash:
            lead = f"You already have access to \"{granted_dash[0]['name']}\" via {', '.join(granted_dash[0]['granted_via'])}."
            action = "Open Power BI report"
        else:
            lead = "Contact the domain data steward to confirm which Entra security group grants the dataset you need."
            action = "Contact data steward"
    else:
        if granted_dash:
            lead = f"Open \"{granted_dash[0]['name']}\" in the {granted_dash[0]['workspace_name']} workspace. It refreshes {granted_dash[0]['refresh_cadence'].lower()}."
            action = "Open Power BI dashboard"
        elif locked_dash:
            lead = f"The closest match is \"{locked_dash[0]['name']}\", which requires Entra group access. You can preview it and submit an access request below."
            action = "Request access"
        elif top_tables:
            lead = f"No dashboard matched directly, but Unity Catalog table `{top_tables[0]['full_name']}` covers this topic."
            action = "Inspect table in Data Dictionary"
        else:
            lead = "No granted dashboards or Unity Catalog tables matched that phrasing. Try broadening your terms or toggling discoverable workspaces."
            action = "Refine query"

    used_llm = False
    llm_url, llm_key = get_assistant_llm_endpoint()
    # Optional LLM enrichment: pass only authorized candidate asset names, never raw table data.
    if llm_url:
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                headers = {"Authorization": f"Bearer {llm_key}"} if llm_key else {}
                resp = await client.post(
                    llm_url,
                    headers=headers,
                    json={
                        "intent": intent,
                        "domain": domain,
                        "question": question,
                        "candidate_dashboards": [d["name"] for d in top_dashboards],
                        "candidate_tables": [t["full_name"] for t in top_tables],
                    },
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, dict):
                        summary = data.get("summary")
                        if isinstance(summary, str) and summary.strip():
                            lead = summary.strip()[:2000]
                            used_llm = True
        except Exception as exc:
            logger.debug("Optional assistant LLM endpoint skipped: %s", exc)

    return {
        "intent": intent,
        "question": question,
        "summary": lead,
        "recommended_action": action,
        "dashboards": top_dashboards,
        "tables": top_tables,
        "stewards": stewards,
        "used_llm": used_llm,
    }
