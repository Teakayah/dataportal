"""Guided Helper view ('Where do I find X?'): intent + business area + question -> recommendations."""
from __future__ import annotations

import streamlit as st

from src.auth import AuthenticatedUser
from src.services.assistant import answer_where_to_find
from src.platform_auth import dictionary_access_token
from src.ui.i18n import format_domain, t
from src.ui.state import log_ui_event, run_async

_INTENTS = ("kpi_dashboard", "table_definition", "lineage_trace", "access_help")
_DOMAINS = ("", "Enterprise", "Finance", "Research", "HR", "IT")


def render_assistant(user: AuthenticatedUser, *, locale: str) -> None:
    """Render Guided Helper view."""
    st.title(t("assistant.title", locale=locale), anchor=False)
    st.write(t("assistant.subtitle", locale=locale))

    left, right = st.columns([2, 3])
    with left, st.container(key="portal_assistant_prompt"):
        intent = st.radio(
            t("assistant.step_intent", locale=locale),
            options=list(_INTENTS),
            index=_INTENTS.index(st.session_state.get("portal_assistant_intent", "kpi_dashboard")),
            format_func=lambda i: t(f"assistant.intent.{i}.label", locale=locale),
            key="assistant_intent_radio",
        )
        st.session_state["portal_assistant_intent"] = intent

        domain = st.selectbox(
            t("assistant.step_domain", locale=locale),
            options=list(_DOMAINS),
            index=_DOMAINS.index(st.session_state.get("portal_assistant_domain", "")),
            format_func=lambda d: t("assistant.any_area", locale=locale) if not d else format_domain(d, locale=locale),
            key="assistant_domain_select",
        )
        st.session_state["portal_assistant_domain"] = domain

        question = st.text_area(
            t("assistant.step_question", locale=locale),
            value=str(st.session_state.get("portal_assistant_question", "")),
            placeholder=t("assistant.question_placeholder", locale=locale),
            key="assistant_question_input",
        )
        st.session_state["portal_assistant_question"] = question

        if st.button(t("assistant.ask_button", locale=locale), key="assistant_submit_btn", type="primary"):
            if len(question.strip()) >= 2:
                result = run_async(
                    answer_where_to_find(
                        intent=intent,
                        question=question.strip(),
                        effective_groups=user.effective_groups,
                        domain=domain or None,
                        bearer_token=run_async(dictionary_access_token(user)),
                        is_simulating=user.is_simulating,
                    )
                )
                st.session_state["portal_assistant_result"] = result
                log_ui_event(
                    user,
                    "assistant_query",
                    query_text=question.strip(),
                    results_count=len(result["dashboards"]) + len(result["tables"]),
                )

    with right, st.container(key="portal_assistant_results"):
        st.subheader(t("assistant.results_title", locale=locale))
        res = st.session_state.get("portal_assistant_result")
        if not res:
            st.info(t("assistant.empty_results", locale=locale))
            return

        st.success(res["summary"])
        st.caption(res["recommended_action"])

        if res["dashboards"]:
            st.markdown(f"**{t('assistant.matching_reports', locale=locale, count=len(res['dashboards']))}**")
            for db in res["dashboards"]:
                with st.container(border=True):
                    st.markdown(f"**{db['name']}** · {format_domain(db['domain'], locale=locale)}")
                    st.write(db["description"])
                    if db["has_access"] and db.get("embed_or_deep_url"):
                        st.link_button(t("workspaces.open_pbi", locale=locale), db["embed_or_deep_url"])

        if res["tables"]:
            st.markdown(f"**{t('assistant.verified_datasets', locale=locale, count=len(res['tables']))}**")
            for tb in res["tables"]:
                with st.container(border=True):
                    st.markdown(f"**`{tb['full_name']}`**")
                    st.write(tb.get("table_description") or "")

        if res["stewards"]:
            st.markdown(f"**{t('assistant.data_stewards', locale=locale)}**")
            for stw in res["stewards"]:
                st.write(f"- `{stw['steward_email']}` ({stw['domain']}): {', '.join(stw['asset_names'])}")
