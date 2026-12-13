"""Interactive 'Where do I find X?' guided support assistant."""
from __future__ import annotations

import logging
import re
import unicodedata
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
    # French -> English domain synonyms (applied after accent folding)
    "subvention": ["grant", "grants", "award", "awards", "funding", "finance"],
    "subventions": ["grant", "grants", "award", "awards", "funding", "finance"],
    "engagement": ["encumbrance", "encumbrances", "committed", "budget", "finance"],
    "engagements": ["encumbrance", "encumbrances", "committed", "budget", "finance"],
    "budgetaire": ["budget", "variance", "period", "finance"],
    "budgetaires": ["budget", "variance", "period", "finance"],
    "periode": ["period", "periods", "budget", "finance"],
    "periodes": ["period", "periods", "budget", "finance"],
    "ecart": ["variance", "budget", "finance"],
    "effectif": ["headcount", "employees", "positions", "fte", "hr"],
    "effectifs": ["headcount", "employees", "positions", "fte", "hr"],
    "employe": ["employee", "employees", "headcount", "hr"],
    "employes": ["employee", "employees", "headcount", "hr"],
    "salaire": ["salary", "compensation", "bands", "payroll", "hr"],
    "salaires": ["salary", "compensation", "bands", "payroll", "hr"],
    "salariale": ["salary", "compensation", "bands", "payroll", "hr"],
    "salariales": ["salary", "compensation", "bands", "payroll", "hr"],
    "echelle": ["bands", "salary", "compensation", "hr"],
    "echelles": ["bands", "salary", "compensation", "hr"],
    "remuneration": ["compensation", "salary", "bands", "payroll", "hr"],
    "paie": ["payroll", "salary", "compensation", "hr"],
    "recherche": ["research", "project", "projects", "grant", "experiments"],
    "projet": ["project", "projects", "research", "grant"],
    "projets": ["project", "projects", "research", "grant"],
    "demande": ["application", "applications", "request", "grant"],
    "demandes": ["application", "applications", "request", "grant"],
    "infonuagique": ["cloud", "finops", "resources", "it", "etl"],
    "infonuagiques": ["cloud", "finops", "resources", "it", "etl"],
    "ressource": ["resources", "cloud", "finops", "it"],
    "ressources": ["resources", "cloud", "finops", "it"],
    "calendrier": ["etl", "pipeline", "pipelines", "sync", "it"],
    "calendriers": ["etl", "pipeline", "pipelines", "sync", "it"],
    "acces": ["access", "steward", "workspace"],
    "autorisation": ["access", "steward", "workspace"],
    "permission": ["access", "steward", "workspace"],
    "responsable": ["steward", "access"],
    "definition": ["metric", "table", "definition", "kpi"],
    "definitions": ["metric", "table", "definition", "kpi"],
    "indicateur": ["kpi", "metric", "scorecard", "table"],
    "indicateurs": ["kpi", "metric", "scorecard", "table"],
    "metrique": ["metric", "kpi", "table", "definition"],
    "metriques": ["metric", "kpi", "table", "definition"],
    "colonne": ["table", "definition"],
    "colonnes": ["table", "definition"],
    "origine": ["lineage", "etl", "table"],
    "provenance": ["lineage", "etl", "table"],
}


def _fold_accents(text: str) -> str:
    """Lowercase text and strip Unicode combining marks so French queries match ASCII tokens."""
    norm = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in norm if not unicodedata.combining(ch))


def _tokenize(text: str) -> set[str]:
    """Tokenize free-text question into lowercase ASCII-folded terms and expand synonyms."""
    tokens = set(re.findall(r"[a-z0-9_]+", _fold_accents(text)))
    expanded = set(tokens)
    for tok in tokens:
        for syn in _SYNONYMS.get(tok, []):
            expanded.add(syn)
    return expanded


def _score_text(haystack: str, tokens: set[str], domain_match: bool = False) -> int:
    """Compute a keyword-overlap relevance score for an asset haystack."""
    del domain_match  # strict domain filtering is applied to candidates prior to scoring
    lower = _fold_accents(haystack)
    score = 0
    for tok in tokens:
        if len(tok) >= 2 and tok in lower:
            score += 4
    return score


def _compose_table_definition_guidance(
    is_fr: bool,
    top_tables: list[dict[str, Any]],
    granted_dash: list[dict[str, Any]],
) -> tuple[str, str]:
    if top_tables:
        tbl_name = top_tables[0]["full_name"]
        return (
            f"Commencez par la table Unity Catalog `{tbl_name}` dans le Dictionnaire de données."
            if is_fr else f"Start with Unity Catalog table `{tbl_name}` in Data Dictionary.",
            "Consulter les colonnes" if is_fr else "Inspect columns in Data Dictionary",
        )
    if granted_dash:
        dash_name = granted_dash[0]["name"]
        return (
            f"Ouvrez le rapport Power BI « {dash_name} » pour remonter jusqu'aux tables liées."
            if is_fr else f'Open Power BI report "{dash_name}" and trace its linked tables.',
            "Ouvrir le rapport Power BI" if is_fr else "Open Power BI report",
        )
    return (
        "Aucune table Unity Catalog autorisée ne correspond à vos groupes Entra actuels."
        if is_fr else "No matching granted Unity Catalog tables were found for your current Entra groups.",
        "Élargir la recherche" if is_fr else "Browse catalog or request access",
    )


def _compose_lineage_guidance(
    is_fr: bool,
    top_dashboards: list[dict[str, Any]],
    top_tables: list[dict[str, Any]],
    granted_dash: list[dict[str, Any]],
) -> tuple[str, str]:
    linked_dash = next((d for d in top_dashboards if d.get("linked_tables")), None)
    if linked_dash:
        srcs = ", ".join(f"`{t}`" for t in linked_dash.get("linked_tables", [])[:3])
        return (
            f"Le rapport « {linked_dash['name']} » s'alimente auprès de {srcs}. Vérifiez les définitions ci-dessous."
            if is_fr else f'"{linked_dash["name"]}" reads from {srcs}. Inspect the connected source definitions below.',
            "Tracer les jeux de données sources" if is_fr else "Trace source datasets",
        )
    if top_tables or granted_dash:
        return _compose_table_definition_guidance(is_fr, top_tables, granted_dash)
    return (
        "Aucune lignée de rapport ou de table correspondante n'a été trouvée pour vos accès actuels."
        if is_fr else "No matching report lineage or Unity Catalog tables were found for your current Entra groups.",
        "Élargir la recherche" if is_fr else "Browse catalog or request access",
    )


def _compose_access_guidance(
    is_fr: bool,
    locked_dash: list[dict[str, Any]],
    granted_dash: list[dict[str, Any]],
) -> tuple[str, str]:
    if locked_dash:
        steward = locked_dash[0]["steward_email"]
        return (
            f"« {locked_dash[0]['name']} » existe au catalogue avec accès restreint. Soumettez une demande à {steward}."
            if is_fr else f'"{locked_dash[0]["name"]}" exists in the catalog under restricted access. Submit an access request to {steward}.',
            "Demander l'accès à l'espace" if is_fr else "Request workspace access",
        )
    if granted_dash:
        groups = ", ".join(granted_dash[0]["granted_via"])
        return (
            f"Vous avez déjà accès à « {granted_dash[0]['name']} » via {groups}."
            if is_fr else f'You already have access to "{granted_dash[0]["name"]}" via {groups}.',
            "Ouvrir le rapport Power BI" if is_fr else "Open Power BI report",
        )
    return (
        "Contactez le responsable des données du domaine pour confirmer quel groupe Entra accorde l'accès."
        if is_fr else "Contact the domain data steward to confirm which Entra security group grants the dataset you need.",
        "Contacter un responsable" if is_fr else "Contact data steward",
    )


def _compose_kpi_guidance(
    is_fr: bool,
    granted_dash: list[dict[str, Any]],
    locked_dash: list[dict[str, Any]],
    top_tables: list[dict[str, Any]],
) -> tuple[str, str]:
    if granted_dash:
        top = granted_dash[0]
        return (
            f"Ouvrez « {top['name']} » dans l'espace {top['workspace_name']} (actualisation : {top['refresh_cadence'].lower()})."
            if is_fr else f'Open "{top["name"]}" in the {top["workspace_name"]} workspace. It refreshes {top["refresh_cadence"].lower()}.',
            "Ouvrir dans Power BI" if is_fr else "Open Power BI dashboard",
        )
    if locked_dash:
        top_locked = locked_dash[0]
        return (
            f"La meilleure correspondance est « {top_locked['name']} », dont l'accès est restreint. Vous pouvez soumettre une demande ci-dessous."
            if is_fr else f'The closest match is "{top_locked["name"]}", which requires Entra group access. You can preview it and submit an access request below.',
            "Demander l'accès" if is_fr else "Request access",
        )
    if top_tables:
        tbl_name = top_tables[0]["full_name"]
        return (
            f"Aucun tableau de bord ne correspond directement, mais le jeu `{tbl_name}` couvre ce sujet."
            if is_fr else f"No dashboard matched directly, but Unity Catalog table `{tbl_name}` covers this topic.",
            "Consulter dans le Dictionnaire" if is_fr else "Inspect table in Data Dictionary",
        )
    return (
        "Aucun tableau de bord ni jeu de données autorisé ne correspond à cette formulation. Essayez d'élargir vos termes ou de changer de domaine."
        if is_fr else "No granted dashboards or Unity Catalog tables matched that phrasing. Try broadening your terms or toggling discoverable workspaces.",
        "Affiner la recherche" if is_fr else "Refine query",
    )


def _compose_guidance(
    *,
    intent: str,
    locale: str,
    granted_dash: list[dict[str, Any]],
    locked_dash: list[dict[str, Any]],
    top_dashboards: list[dict[str, Any]],
    top_tables: list[dict[str, Any]],
) -> tuple[str, str]:
    """Build localized editorial guidance summary and recommended primary CTA."""
    is_fr = str(locale or "en").strip().lower() == "fr"
    if intent == "table_definition":
        return _compose_table_definition_guidance(is_fr, top_tables, granted_dash)
    if intent == "lineage_trace":
        return _compose_lineage_guidance(is_fr, top_dashboards, top_tables, granted_dash)
    if intent == "access_help":
        return _compose_access_guidance(is_fr, locked_dash, granted_dash)
    return _compose_kpi_guidance(is_fr, granted_dash, locked_dash, top_tables)


def _score_tables(
    tables: list[dict[str, Any]],
    tokens: set[str],
    *,
    intent: str,
) -> list[tuple[int, dict[str, Any]]]:
    scored: list[tuple[int, dict[str, Any]]] = []
    for t in tables:
        haystack = " ".join(
            [
                t["full_name"],
                t.get("table_description") or "",
                t.get("domain") or "",
                t.get("schema_name") or "",
            ]
        )
        sc = _score_text(haystack, tokens)
        if sc > 0 and intent == "table_definition":
            folded_name = _fold_accents(t["full_name"])
            if any(len(tok) >= 2 and tok in folded_name for tok in tokens):
                sc += 2
        if sc > 0:
            scored.append((sc, t))
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored


def _score_dashboards(
    dashboards: list[dict[str, Any]],
    tokens: set[str],
    matched_table_names: set[str],
    *,
    intent: str,
) -> list[dict[str, Any]]:
    scored: list[tuple[tuple[int, int], dict[str, Any]]] = []
    for d in dashboards:
        linked = d.get("linked_tables", [])
        haystack = " ".join(
            [
                d["name"],
                d["description"],
                d["domain"],
                " ".join(d.get("tags", [])),
                " ".join(linked),
            ]
        )
        sc = _score_text(haystack, tokens)
        if sc <= 0:
            continue
        if intent == "access_help":
            scored.append(((1 if not d["has_access"] else 0, sc), d))
            continue
        if intent == "lineage_trace":
            if linked:
                sc += 3
            if matched_table_names and any(lt in matched_table_names for lt in linked):
                sc += 4
        elif intent == "table_definition":
            if matched_table_names and any(lt in matched_table_names for lt in linked):
                sc += 3
        elif d["has_access"]:
            sc += 2
        scored.append(((0, sc), d))

    scored.sort(key=lambda x: x[0], reverse=True)
    dash_limit = 3 if intent == "table_definition" else 4
    return [item[1] for item in scored[:dash_limit]]


def _select_top_tables(
    scored_tables: list[tuple[int, dict[str, Any]]],
    top_dashboards: list[dict[str, Any]],
    all_tables: list[dict[str, Any]],
    *,
    intent: str,
) -> list[dict[str, Any]]:
    if intent == "table_definition":
        return [item[1] for item in scored_tables[:5]]
    if intent != "lineage_trace":
        return [item[1] for item in scored_tables[:3]]

    top_tables = [item[1] for item in scored_tables[:4]]
    seen_names = {t["full_name"] for t in top_tables}
    table_by_name = {t["full_name"]: t for t in all_tables}
    for d in top_dashboards:
        for lt in d.get("linked_tables", []):
            if lt not in seen_names and lt in table_by_name:
                top_tables.append(table_by_name[lt])
                seen_names.add(lt)
    return top_tables[:6]


def _collect_stewards(
    top_dashboards: list[dict[str, Any]],
    top_tables: list[dict[str, Any]],
    domain_dashboards: list[dict[str, Any]],
    *,
    intent: str,
    clean_domain: Optional[str],
) -> list[dict[str, Any]]:
    steward_map: dict[tuple[str, str], list[str]] = {}
    for d in top_dashboards:
        steward_map.setdefault((d["steward_email"], d["domain"]), []).append(d["name"])
    for t in top_tables:
        if t.get("steward_email"):
            steward_map.setdefault((t["steward_email"], t.get("domain") or "Data Governance"), []).append(t["full_name"])
    if intent == "access_help" and not steward_map and clean_domain:
        for d in domain_dashboards:
            steward_map.setdefault((d["steward_email"], d["domain"]), []).append(d["name"])
    return [
        {"steward_email": email, "domain": dom, "asset_names": assets[:3]}
        for (email, dom), assets in list(steward_map.items())[:3]
    ]


async def _maybe_enrich_with_llm(
    *,
    default_lead: str,
    intent: str,
    domain: Optional[str],
    locale: str,
    question: str,
    top_dashboards: list[dict[str, Any]],
    top_tables: list[dict[str, Any]],
) -> tuple[str, bool]:
    llm_url, llm_key = get_assistant_llm_endpoint()
    if not llm_url:
        return default_lead, False
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            headers = {"Authorization": f"Bearer {llm_key}"} if llm_key else {}
            resp = await client.post(
                llm_url,
                headers=headers,
                json={
                    "intent": intent,
                    "domain": domain,
                    "locale": locale,
                    "question": question,
                    "candidate_dashboards": [d["name"] for d in top_dashboards],
                    "candidate_tables": [t["full_name"] for t in top_tables],
                },
            )
            if resp.status_code == 200:
                data = resp.json()
                summary = data.get("summary") if isinstance(data, dict) else None
                if isinstance(summary, str) and summary.strip():
                    return summary.strip()[:2000], True
    except Exception as exc:
        logger.debug("Optional assistant LLM endpoint skipped: %s", exc)
    return default_lead, False


async def answer_where_to_find(
    intent: str,
    question: str,
    effective_groups: list[str],
    domain: Optional[str] = None,
    bearer_token: Optional[str] = None,
    is_simulating: bool = False,
    locale: str = "en",
) -> dict[str, Any]:
    """Recommend authorized dashboards, Unity Catalog tables, and stewards for a user question.

    Security invariant: candidate dashboards (including discoverable ones) and UC tables
    are strictly scoped to ``effective_groups``. If ``ASSISTANT_LLM_ENDPOINT`` is configured,
    optionally enriches the deterministic editorial summary with an external LLM call,
    falling back seamlessly to the rule-based summary on timeout or HTTP error.
    """
    tokens = _tokenize(question)
    clean_domain = domain.strip() if isinstance(domain, str) and domain.strip() else None

    all_dashboards = list_authorized_dashboards(effective_groups, include_discoverable=True)
    all_tables = (
        await list_authorized_tables(
            effective_groups,
            bearer_token=bearer_token,
            is_simulating=is_simulating,
        )
        or []
    )

    if clean_domain:
        dom_low = clean_domain.lower()
        dashboards = [d for d in all_dashboards if d["domain"].lower() == dom_low]
        tables = [t for t in all_tables if (t.get("domain") or "").lower() == dom_low]
    else:
        dashboards = all_dashboards
        tables = all_tables

    scored_tables = _score_tables(tables, tokens, intent=intent)
    matched_table_names = {item[1]["full_name"] for item in scored_tables}
    top_dashboards = _score_dashboards(dashboards, tokens, matched_table_names, intent=intent)
    top_tables = _select_top_tables(scored_tables, top_dashboards, all_tables, intent=intent)
    stewards = _collect_stewards(top_dashboards, top_tables, dashboards, intent=intent, clean_domain=clean_domain)

    base_lead, action = _compose_guidance(
        intent=intent,
        locale=locale,
        granted_dash=[d for d in top_dashboards if d["has_access"]],
        locked_dash=[d for d in top_dashboards if not d["has_access"]],
        top_dashboards=top_dashboards,
        top_tables=top_tables,
    )
    lead, used_llm = await _maybe_enrich_with_llm(
        default_lead=base_lead,
        intent=intent,
        domain=clean_domain,
        locale=locale,
        question=question,
        top_dashboards=top_dashboards,
        top_tables=top_tables,
    )

    return {
        "intent": intent,
        "question": question,
        "domain": clean_domain,
        "summary": lead,
        "recommended_action": action,
        "dashboards": top_dashboards,
        "tables": top_tables,
        "stewards": stewards,
        "used_llm": used_llm,
    }
