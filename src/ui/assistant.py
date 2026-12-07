"""Guided Helper view ('Where do I find X?'): 2x2 intent cards + area pills + question -> recommendations."""
from __future__ import annotations

import streamlit as st
from platform_ui.components import (
    render_editorial_card_body,
    render_eyebrow,
    render_notice_strip,
    render_section_header,
    render_selector_grid,
    render_suggestion_chips,
)
from platform_ui.icons import material_icon

from src.auth import AuthenticatedUser
from src.platform_auth import dictionary_access_token
from src.services.assistant import answer_where_to_find
from src.services.demo_handoff import dictionary_table_link
from src.ui.i18n import format_domain, format_number_locale, format_table_title, t
from src.ui.state import log_ui_event, run_async, tracked_asset_url

_INTENTS = (
    ("kpi_dashboard", "barChart"),
    ("table_definition", "book"),
    ("lineage_trace", "link"),
    ("access_help", "shield"),
)
_DOMAINS = ("", "Enterprise", "Finance", "Research", "HR", "IT")
_EXAMPLE_KEYS = (
    "assistant.example.1",
    "assistant.example.2",
    "assistant.example.3",
    "assistant.example.4",
)


def _set_example_question(example_text: str) -> None:
    st.session_state["portal_pending_assistant_question"] = example_text
    st.session_state["portal_assistant_question"] = example_text


def render_assistant(user: AuthenticatedUser, *, locale: str) -> None:
    """Render Guided Helper view with rich intent cards, area pills, examples, and in-place modal links."""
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
                st.rerun()

            pending_q = st.session_state.pop("portal_pending_assistant_question", None)
            if pending_q is not None:
                st.session_state["assistant_question_input"] = str(pending_q)
                st.session_state["portal_assistant_question"] = str(pending_q)
            elif "assistant_question_input" not in st.session_state:
                st.session_state["assistant_question_input"] = str(st.session_state.get("portal_assistant_question", ""))

            question = st.text_area(
                t("assistant.step_question", locale=locale),
                placeholder=t("assistant.question_placeholder", locale=locale),
                height=68,
                key="assistant_question_input",
            )
            st.session_state["portal_assistant_question"] = question

            render_suggestion_chips(
                [t(key, locale=locale) for key in _EXAMPLE_KEYS],
                key_prefix="assistant_example_",
                columns=2,
                icon="tag",
                gap="small",
                on_select=_set_example_question,
                container_key="portal_example_chips",
            )

            if st.button(
                t("assistant.ask_button", locale=locale),
                key="assistant_submit_btn",
                type="primary",
                icon=material_icon("compass"),
                width="stretch",
            ):
                if len(question.strip()) < 2:
                    st.warning(t("assistant.question_placeholder", locale=locale))
                else:
                    result = run_async(
                        answer_where_to_find(
                            intent=cur_intent,
                            question=question.strip(),
                            effective_groups=user.effective_groups,
                            domain=cur_dom or None,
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
            st.subheader(t("assistant.results_title", locale=locale), anchor=False)
            res = st.session_state.get("portal_assistant_result")
            if not res:
                st.info(t("assistant.empty_results", locale=locale))
                return

            render_notice_strip(res["summary"], title=res["recommended_action"], icon="compass")

            if res["dashboards"]:
                render_eyebrow(
                    t(
                        "assistant.matching_reports",
                        locale=locale,
                        count=format_number_locale(len(res["dashboards"]), locale=locale),
                    )
                )
                for db in res["dashboards"]:
                    db_id = db["dashboard_id"]
                    with st.container(key=f"portal_card_asst_db_{db_id}"):
                        render_editorial_card_body(
                            eyebrow=format_domain(db["domain"], locale=locale),
                            title=db["name"],
                            description=db["description"],
                            badge=(
                                t("workspaces.granted" if db["has_access"] else "workspaces.restricted", locale=locale),
                                "granted" if db["has_access"] else "restricted",
                                "check" if db["has_access"] else "lock",
                            ),
                        )
                        tracked_db = tracked_asset_url(
                            "dashboard",
                            db_id,
                            db.get("embed_or_deep_url"),
                            is_simulating=user.is_simulating,
                        )
                        if db["has_access"] and tracked_db:
                            st.link_button(
                                t("workspaces.open_pbi", locale=locale),
                                tracked_db,
                                type="primary",
                                icon=material_icon("external"),
                            )
                        else:
                            if st.button(
                                t("workspaces.request_access", locale=locale),
                                key=f"asst_req_{db_id}",
                                type="primary",
                                icon=material_icon("lock"),
                            ):
                                st.session_state["portal_selected_table"] = None
                                st.session_state["portal_access_target"] = {
                                    "asset_type": "dashboard",
                                    "asset_id": db_id,
                                    "name": db["name"],
                                }
                                st.rerun()

            if res["tables"]:
                render_eyebrow(
                    t(
                        "assistant.verified_datasets",
                        locale=locale,
                        count=format_number_locale(len(res["tables"]), locale=locale),
                    )
                )
                for tb in res["tables"]:
                    full_name = tb["full_name"]
                    with st.container(key=f"portal_card_asst_tbl_{full_name}"):
                        render_editorial_card_body(
                            eyebrow=format_domain(str(tb.get("domain") or "Data Dictionary"), locale=locale),
                            title=format_table_title(full_name),
                            description=tb.get("table_description") or "—",
                            meta_lines=[full_name],
                        )
                        with st.container(horizontal=True, gap="small"):
                            if st.button(
                                t("search.definition_btn", locale=locale),
                                key=f"asst_tbl_{full_name}",
                                icon=material_icon("book"),
                            ):
                                st.session_state["portal_access_target"] = None
                                st.session_state["portal_selected_table"] = full_name
                                st.session_state["portal_last_logged_table"] = None
                                st.rerun()
                            tracked_tbl = tracked_asset_url(
                                "table",
                                full_name,
                                dictionary_table_link(full_name, is_simulating=user.is_simulating),
                                is_simulating=user.is_simulating,
                            )
                            if tracked_tbl:
                                st.link_button(
                                    t("overview.open_dictionary", locale=locale),
                                    tracked_tbl,
                                    icon=material_icon("external"),
                                )

            if res["stewards"]:
                render_eyebrow(t("assistant.data_stewards", locale=locale))
                for stw in res["stewards"]:
                    dom = format_domain(stw["domain"], locale=locale)
                    email = stw["steward_email"]
                    assets = ", ".join(stw["asset_names"])
                    st.markdown(f"- **{dom}**: [`{email}`](mailto:{email}) — {assets}")
