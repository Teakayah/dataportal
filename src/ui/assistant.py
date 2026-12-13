"""Guided Helper view ('Where do I find X?'): goal-driven prompt and results orchestration."""
from __future__ import annotations

from typing import Any

import streamlit as st
from platform_ui.components import (
    render_badge_row,
    render_notice_strip,
    render_section_header,
    render_selector_grid,
    render_suggestion_chips,
)
from platform_ui.icons import material_icon

from src.auth import AuthenticatedUser
from src.platform_auth import dictionary_access_token
from src.services.assistant import answer_where_to_find
from src.ui.assistant_results import (
    render_access_results,
    render_definition_results,
    render_kpi_results,
    render_lineage_results,
    render_zero_match_recovery,
)
from src.ui.i18n import format_domain, t
from src.ui.state import log_ui_event, run_async

_INTENTS = (
    ("kpi_dashboard", "barChart"),
    ("table_definition", "book"),
    ("lineage_trace", "link"),
    ("access_help", "shield"),
)
_DOMAINS = ("", "Enterprise", "Finance", "Research", "HR", "IT")
_EXAMPLE_SLOTS = (
    ("1", "Finance"),
    ("2", "Research"),
    ("3", "HR"),
    ("4", "IT"),
)

_RESULT_RENDERERS = {
    "kpi_dashboard": render_kpi_results,
    "table_definition": render_definition_results,
    "lineage_trace": render_lineage_results,
    "access_help": render_access_results,
}


def _set_example_question(example_text: str) -> None:
    st.session_state["portal_pending_assistant_question"] = example_text
    st.session_state["portal_assistant_question"] = example_text
    st.session_state["portal_assistant_autorun"] = True


def _run_assistant_lookup(
    user: AuthenticatedUser,
    *,
    intent: str,
    question: str,
    domain: str,
    locale: str,
) -> dict[str, Any]:
    with st.spinner(t("assistant.searching", locale=locale)):
        result = run_async(
            answer_where_to_find(
                intent=intent,
                question=question.strip(),
                effective_groups=user.effective_groups,
                domain=domain or None,
                bearer_token=run_async(dictionary_access_token(user)),
                is_simulating=user.is_simulating,
                locale=locale,
            )
        )
    st.session_state["portal_assistant_result"] = result
    log_ui_event(
        user,
        "assistant_query",
        query_text=question.strip(),
        results_count=len(result["dashboards"]) + len(result["tables"]),
    )
    return result


def _ordered_examples(intent: str, domain: str, *, locale: str) -> list[str]:
    ordered = sorted(
        _EXAMPLE_SLOTS,
        key=lambda item: (0 if domain and item[1].lower() == domain.lower() else 1, int(item[0])),
    )
    return [t(f"assistant.examples.{intent}.{slot}", locale=locale) for slot, _ in ordered]


def _render_results_pane(user: AuthenticatedUser, cur_intent: str, *, locale: str) -> None:
    res = st.session_state.get("portal_assistant_result")
    if not res:
        st.subheader(t("assistant.results_title", locale=locale), anchor=False)
        st.info(t("assistant.empty_results", locale=locale))
        return

    hdr_col, reset_col = st.columns([5, 1], vertical_alignment="center")
    with hdr_col:
        st.subheader(t("assistant.results_title", locale=locale), anchor=False)
    with reset_col:
        if st.button(t("assistant.reset_btn", locale=locale), key="assistant_clear_btn"):
            st.session_state.pop("portal_assistant_result", None)
            st.session_state.pop("portal_assistant_autorun", None)
            st.session_state["portal_assistant_question"] = ""
            st.session_state["portal_pending_assistant_question"] = ""
            st.rerun()

    res_intent = str(res.get("intent") or cur_intent)
    res_dom = str(res.get("domain") or "")
    render_badge_row(
        [
            {
                "label": t(f"assistant.intent.{res_intent}.label", locale=locale),
                "variant": "accent",
                "icon": dict(_INTENTS).get(res_intent, "compass"),
            },
            {
                "label": (
                    f"{t('assistant.context_area', locale=locale)}: "
                    + (format_domain(res_dom, locale=locale) if res_dom else t("assistant.any_area", locale=locale))
                ),
                "variant": "info",
            },
        ]
    )
    render_notice_strip(res["summary"], title=res["recommended_action"], icon="compass")

    if not (res["dashboards"] or res["tables"] or res["stewards"]):
        render_zero_match_recovery(res, locale=locale)
        return

    renderer = _RESULT_RENDERERS.get(res_intent, render_kpi_results)
    renderer(user, res, locale=locale)


def render_assistant(user: AuthenticatedUser, *, locale: str) -> None:
    """Render Guided Helper view with goal-adapted prompts, auto-refresh, and intent-specific results."""
    with st.container(key="portal_assistant_header"):
        render_section_header(
            t("assistant.title", locale=locale),
            eyebrow=t("assistant.eyebrow", locale=locale),
            subtitle=t("assistant.subtitle", locale=locale),
            level=1,
        )

    with st.container(key="portal_assistant_layout"):
        left, right = st.columns([5, 6], gap="large")
        with left, st.container(key="portal_assistant_prompt"):
            st.caption(t("assistant.step_intent", locale=locale))
            cur_intent = str(st.session_state.get("portal_assistant_intent", "kpi_dashboard"))
            if cur_intent not in {iid for iid, _ in _INTENTS}:
                cur_intent = "kpi_dashboard"

            picked_intent = render_selector_grid(
                [
                    {
                        "id": intent_id,
                        "label": t(f"assistant.intent.{intent_id}.label", locale=locale),
                        "help": t(f"assistant.intent.{intent_id}.desc", locale=locale),
                        "icon": icon_name,
                    }
                    for intent_id, icon_name in _INTENTS
                ],
                selected=cur_intent,
                key_prefix="assistant_intent_card_",
                columns=2,
                gap="small",
                stretch=True,
            )
            if picked_intent is not None:
                st.session_state["portal_assistant_intent"] = picked_intent
                if len(str(st.session_state.get("portal_assistant_question", "")).strip()) >= 2:
                    st.session_state["portal_assistant_autorun"] = True
                st.rerun()
            st.caption(t(f"assistant.intent.{cur_intent}.desc", locale=locale))

            st.caption(t("assistant.step_domain", locale=locale))
            cur_dom = str(st.session_state.get("portal_assistant_domain", ""))
            if cur_dom not in _DOMAINS:
                cur_dom = ""
            picked_dom = render_selector_grid(
                [
                    {
                        "id": dom,
                        "label": t("assistant.any_area", locale=locale) if not dom else format_domain(dom, locale=locale),
                        "key": f"assistant_dom_{dom or 'any'}",
                    }
                    for dom in _DOMAINS
                ],
                selected=cur_dom,
                key_prefix="assistant_dom_",
                columns=0,
                gap="small",
                stretch=False,
                container_key="portal_domain_pills",
            )
            if picked_dom is not None:
                st.session_state["portal_assistant_domain"] = picked_dom
                if len(str(st.session_state.get("portal_assistant_question", "")).strip()) >= 2:
                    st.session_state["portal_assistant_autorun"] = True
                st.rerun()

            pending_q = st.session_state.pop("portal_pending_assistant_question", None)
            if pending_q is not None:
                st.session_state["assistant_question_input"] = str(pending_q)
                st.session_state["portal_assistant_question"] = str(pending_q)
            elif "assistant_question_input" not in st.session_state:
                st.session_state["assistant_question_input"] = str(st.session_state.get("portal_assistant_question", ""))

            placeholder = t(f"assistant.placeholder.{cur_intent}", locale=locale)
            question = st.text_area(
                t("assistant.step_question", locale=locale),
                placeholder=placeholder,
                height=68,
                key="assistant_question_input",
            )
            st.session_state["portal_assistant_question"] = question

            render_suggestion_chips(
                _ordered_examples(cur_intent, cur_dom, locale=locale),
                key_prefix="assistant_example_",
                columns=2,
                icon="tag",
                gap="small",
                on_select=_set_example_question,
                container_key="portal_example_chips",
            )

            autorun = bool(st.session_state.pop("portal_assistant_autorun", False))
            if st.button(
                t(f"assistant.submit.{cur_intent}", locale=locale),
                key="assistant_submit_btn",
                type="primary",
                icon=material_icon("compass"),
                width="stretch",
            ):
                if len(question.strip()) < 2:
                    st.warning(placeholder)
                else:
                    _run_assistant_lookup(
                        user,
                        intent=cur_intent,
                        question=question,
                        domain=cur_dom,
                        locale=locale,
                    )
            elif autorun and len(question.strip()) >= 2:
                _run_assistant_lookup(
                    user,
                    intent=cur_intent,
                    question=question,
                    domain=cur_dom,
                    locale=locale,
                )

        with right, st.container(key="portal_assistant_results"):
            _render_results_pane(user, cur_intent, locale=locale)
