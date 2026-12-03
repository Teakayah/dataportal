"""Overview view: KPIs, Reference Shelf, Recently Opened, Featured Dashboards, Announcements."""
from __future__ import annotations


import streamlit as st

from src.auth import AuthenticatedUser
from src.config import get_dd_app_url
from src.db import (
    delete_preference,
    get_user_preferences,
    list_announcements_for_groups,
    list_authorized_dashboards,
    list_authorized_workspaces,
    upsert_preference,
)
from src.services.dd_client import list_authorized_tables
from src.services.demo_handoff import dictionary_handoff_url
from src.platform_auth import dictionary_access_token
from src.ui.i18n import (
    format_date_locale,
    format_department,
    format_domain,
    format_number_locale,
    t,
)
from src.ui.state import log_ui_event, run_async


def render_overview(user: AuthenticatedUser, *, locale: str) -> None:
    """Render the Overview home page."""
    st.caption(t("overview.eyebrow", locale=locale))
    st.title(t("overview.headline", locale=locale))
    st.write(t("overview.lead", locale=locale))

    groups = user.effective_groups
    pins, recents = get_user_preferences(user.oid)
    pinned_ws = {p["asset_id"] for p in pins if p["asset_type"] == "workspace"}
    pinned_db = {p["asset_id"] for p in pins if p["asset_type"] == "dashboard"}
    pinned_tbl = {p["asset_id"] for p in pins if p["asset_type"] == "table"}

    workspaces = list_authorized_workspaces(groups, include_discoverable=False, pinned_ids=pinned_ws)
    dashboards = list_authorized_dashboards(groups, include_discoverable=False, pinned_ids=pinned_db)
    tables = run_async(
        list_authorized_tables(
            groups,
            bearer_token=run_async(dictionary_access_token(user)),
            is_simulating=user.is_simulating,
            pinned_ids=pinned_tbl,
        )
    )
    announcements = list_announcements_for_groups(groups)

    granted_ws = sum(1 for w in workspaces if w["has_access"])
    granted_db = sum(1 for d in dashboards if d["has_access"])
    granted_tbl = len(tables or [])

    c1, c2, c3, c4 = st.columns(4)
    c1.metric(
        t("overview.stats_workspaces_many", locale=locale),
        format_number_locale(granted_ws, locale=locale),
    )
    c2.metric(
        t("overview.stats_dashboards_many", locale=locale),
        format_number_locale(granted_db, locale=locale),
    )
    c3.metric(
        t("overview.tables_granted", locale=locale),
        format_number_locale(granted_tbl, locale=locale),
    )
    with c4:
        dd_url = dictionary_handoff_url(is_simulating=user.is_simulating) or get_dd_app_url()
        st.link_button(t("overview.open_dictionary", locale=locale), dd_url)
        if st.button(t("overview.open_assistant", locale=locale), key="ov_goto_assistant"):
            st.session_state["portal_tab"] = "assistant"
            st.rerun()

    if tables is None:
        st.warning(t("app.dictionary_unavailable", locale=locale))

    # Quick topic chips
    st.write(f"**{t('overview.popular_topics', locale=locale)}**")
    t_cols = st.columns(4)
    topics = [
        ("grants", t("overview.topic_grants", locale=locale)),
        ("encumbrances", t("overview.topic_encumbrances", locale=locale)),
        ("okr", t("overview.topic_okrs", locale=locale)),
        ("employees", t("overview.topic_employees", locale=locale)),
    ]
    for idx, (query_term, label) in enumerate(topics):
        with t_cols[idx]:
            if st.button(label, key=f"ov_topic_{query_term}"):
                st.session_state["portal_search_query"] = query_term
                st.session_state["portal_tab"] = "search"
                st.rerun()

    st.divider()
    left_col, right_col = st.columns([3, 2])

    with left_col:
        st.subheader(t("overview.shelf_title", locale=locale))
        dept_label = format_department(user.department, locale=locale)
        st.caption(t("shelf.definitions_title", locale=locale, department=dept_label))
        if not pins:
            st.info(t("shelf.empty", locale=locale))
        else:
            ws_map = {w["workspace_id"]: w for w in workspaces}
            db_map = {d["dashboard_id"]: d for d in dashboards}
            tbl_map = {tb["full_name"]: tb for tb in (tables or [])}
            for item in pins:
                atype = item["asset_type"]
                aid = item["asset_id"]
                title = (
                    (ws_map.get(aid) or {}).get("name")
                    or (db_map.get(aid) or {}).get("name")
                    or aid
                )
                kind_lbl = t(f"shelf.asset.{atype}", locale=locale)
                r1, r2, r3 = st.columns([4, 1, 1])
                r1.write(f"**{title}** · `{kind_lbl}`")
                with r2:
                    if atype == "table" and aid in tbl_map:
                        if st.button(t("shelf.open", locale=locale), key=f"pin_open_{atype}_{aid}"):
                            st.session_state["portal_selected_table"] = aid
                            st.session_state["portal_tab"] = "workspaces"
                            st.rerun()
                    elif atype == "dashboard" and aid in db_map and db_map[aid].get("embed_or_deep_url"):
                        st.link_button(t("shelf.open", locale=locale), db_map[aid]["embed_or_deep_url"])
                with r3:
                    if st.button(
                        t("workspaces.pinned", locale=locale),
                        key=f"pin_rm_{atype}_{aid}",
                        help=t("shelf.remove", locale=locale, item=title),
                    ):
                        delete_preference(user.oid, atype, aid, "pin")
                        st.rerun()

        st.subheader(t("overview.recent_title", locale=locale))
        if not recents:
            st.caption("—")
        else:
            for item in recents[:6]:
                kind_lbl = t(f"shelf.asset.{item['asset_type']}", locale=locale)
                st.write(f"- `{item['asset_id']}` ({kind_lbl})")

        st.subheader(t("overview.featured_title", locale=locale))
        featured = [d for d in dashboards if d.get("is_featured")] or dashboards[:3]
        for dash in featured:
            with st.container(border=True):
                st.markdown(f"**{dash['name']}**")
                st.caption(
                    f"{format_domain(dash['domain'], locale=locale)} · "
                    f"{t('workspaces.refreshes', locale=locale, workspace=dash.get('workspace_name') or '', cadence=dash['refresh_cadence'])}"
                )
                st.write(dash["description"])
                b1, b2 = st.columns(2)
                with b1:
                    if dash.get("embed_or_deep_url"):
                        st.link_button(t("workspaces.open_pbi", locale=locale), dash["embed_or_deep_url"])
                with b2:
                    is_pinned = dash["is_pinned"]
                    lbl = t("workspaces.pinned", locale=locale) if is_pinned else t("workspaces.pin", locale=locale)
                    if st.button(lbl, key=f"ov_feat_pin_{dash['dashboard_id']}"):
                        if is_pinned:
                            delete_preference(user.oid, "dashboard", dash["dashboard_id"], "pin")
                        else:
                            upsert_preference(user.oid, "dashboard", dash["dashboard_id"], "pin")
                            log_ui_event(user, "dashboard_open", asset_type="dashboard", asset_id=dash["dashboard_id"])
                        st.rerun()

    with right_col:
        st.subheader(t("overview.announcements_title", locale=locale))
        for ann in announcements:
            with st.container(border=True):
                cat = t(f"admin.cat_{ann['category']}", locale=locale)
                date_txt = format_date_locale(ann["created_at"], locale=locale) if ann.get("created_at") else ""
                st.caption(f"{cat} · {date_txt}")
                st.markdown(f"**{ann['title']}**")
                st.write(ann["body"])
