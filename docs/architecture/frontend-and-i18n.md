# Frontend & Internationalization (Streamlit + `platform-ui`)

## Streamlit Application (`app.py` & `src/ui/`)

Data Portal's user interface is built in pure Python 3.11 using **Streamlit** and the shared `platform-ui` package (`data-platform-common`):

- **`app.py`**: Main Streamlit entrypoint that loads the active brand profile (`/api/v1/brand/active` or local service), injects Editorial Light/Dark CSS tokens (`platform_ui.theme.inject_theme_css`), renders the shared header (`platform_ui.chrome.render_header`), enforces sign-in, renders the admin simulator bar, and dispatches to the active view.
- **`src/ui/chrome.py`**: Shared header/footer/sign-in integration and the Admin Role Simulator bar (`user.is_admin` gated).
- **`src/ui/overview.py`**: Reference Shelf (pins), Recently Opened, Featured Dashboards, Targeted Announcements, and verified dataset metrics.
- **`src/ui/workspaces.py`**: Dashboards & Workspaces catalog with *"Include discoverable workspaces"* toggle, domain filter, Unity Catalog definition viewer, and inline Access Request form.
- **`src/ui/search.py`**: Unified Search across Power BI workspaces/dashboards and Data Dictionary Unity Catalog tables.
- **`src/ui/assistant.py`**: Guided Helper (`kpi_dashboard`, `table_definition`, `lineage_trace`, `access_help`).
- **`src/ui/admin.py`**: Stewardship Admin (Utilization Insights, Search gaps, CSV export, Databricks and Power BI sync, and Catalog & Access Requests). Admin Console hosts the company branding editor and uses the Portal branding API.

## Internationalization & Theme Persistence

- **`locale/en.json` & `locale/fr.json`**: Canonical bilingual dictionaries validated by `platform_ui.i18n.assert_locale_parity` (100% key and placeholder parity) and `fr-CA` / `en-CA` date/number formatting (`format_date_locale`, `format_number_locale`).
- **In-Place State Preservation**: Switching `EN`/`FR` or `System`/`Light`/`Dark` preserves `st.session_state` (active tab, search query, discoverable toggle, simulator groups, form inputs) in place.
- **Theme Persistence**: Signed-in users persist theme preferences via `platform_core.preferences.ThemePreferenceStore` (`ui_theme_preferences` table).
