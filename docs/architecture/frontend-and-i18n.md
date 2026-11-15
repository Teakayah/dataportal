# Frontend SPA, Build Pipeline & i18n

The Data Portal frontend is a **React 18 + TypeScript** single-page application served directly by FastAPI (`src/main.py`) in production and via Vite's dev proxy (`frontend/vite.config.ts`) during hot-reload development.

## Application Views & Component Architecture (`frontend/src/`)

| File | Responsibility |
| :--- | :--- |
| `main.tsx` | Mounts `<App />` into `#root`. |
| `App.tsx` | Top-level session initialization (`GET /api/v1/auth/config` before `/personas` or `/bootstrap` to avoid unauthenticated 401/404 noise), dynamic `<html lang>` and per-tab `document.title`, `⌘K` / `Ctrl+K` global search shortcut (`searchFocusTrigger`), locale state (`en` / `fr`), `includeDiscoverable` and `simulatedGroups` state, `safeHref`-guarded URL navigation, accessible native `<dialog>` modals with focus capture/restoration (`restoreLastFocus`), `.skip-link` to `#main-content`, live toast announcements, and tab routing (`overview`, `workspaces`, `search`, `assistant`, `admin`). |
| `api.ts` | Fetch wrapper (`apiFetch`) using `credentials: "same-origin"` (`HttpOnly` `dd_portal_session` cookie; zero `localStorage` credential persistence, with optional in-memory token helper), `X-CSRF-Token` sourced from `dd_csrf_token` cookie on `POST`/`PUT`/`PATCH`/`DELETE` mutations, optional `X-Simulate-Groups` header, and `safeHref(url)` validator (allowing `https:`, `http:`, and single-slash `/...` paths only). |
| `types.ts` | TypeScript interfaces mirroring `src/models.py` and `analytics.py` responses (`AuthConfigResponse`, `UserProfile`, `WorkspaceOut`, `DashboardOut`, `DictionaryTableSummary`, `DictionaryTableDetail`, `BootstrapResponse`, `UnifiedSearchResponse`, `AssistantResponse`, `UtilizationAnalytics`). |
| `i18n.ts` | Bilingual `en` / `fr` message lookup (`t`) across 80 synchronized keys (including 15 `a11y.*` keys), human-friendly Entra group label formatting (`formatGroupName`, `formatGroupList`), and Unity Catalog table title formatting (`formatTableTitle`). |
| `components/SignInView.tsx` | Unauthenticated editorial landing view with `.skip-link`, `<aside aria-labelledby="signin-panel-heading">`, SSO button (navigating to `/api/v1/auth/login` when `mockAuthEnabled` is false, or selecting `admin` in mock mode), conditional development persona quick-login cards, `role="alert"` error strip, and three product pillars. |
| `components/Header.tsx` | Sticky top bar with brand link, `aria-label` primary `<nav>`, `aria-current="page"` tab navigation (`01`–`06`), `safeHref`-guarded companion Data Dictionary link with `.sr-only` new-tab hint, department badge, `EN`/`FR` toggle, admin role preview toggle (`aria-expanded` / `aria-controls`), and sign-out button. |
| `components/SimulatorBar.tsx` | Admin-only role preview bar (`id="role-simulator-bar"`) with `aria-pressed` states for one-click persona switching and custom Entra group pill toggling (`X-Simulate-Groups`). |
| `components/WorkspaceGrid.tsx` | Domain-filterable Power BI workspace and dashboard catalog with `aria-pressed` domain filter group, `includeDiscoverable` toggle, workspace-scoped dashboard filtering, scrubbed discoverable fallback (`"Steward review required"` when `required_groups` is `[]`), pin/unpin actions, linked Unity Catalog pills, and access request triggers. |
| `components/UnifiedSearch.tsx` | Unified search (`⌘K`) across Power BI dashboards, workspaces, and Data Dictionary tables with `aria-pressed` scope filters (`all`, `pbi`, `tables`), `.sr-only` `aria-live="polite"` result announcements, `safeHref`-guarded external links, sample topic chips, and Guided Helper escalation on empty results. |
| `components/GuidedAssistant.tsx` | Three-step "Where do I find X?" assistant (`intent`, optional `domain`, free-text `question` + example prompts) returning tailored action guidance in an `aria-live="polite"` `<aside>`, matched dashboards, verified datasets, and steward contacts. |
| `components/AdminAnalytics.tsx` | Utilization KPI strip (DAU/WAU/MAU, Power BI opens, dictionary handoffs, zero-result search rate, pending queues), `role="progressbar"` department utilization bars, top assets table, unmet search demand table, CSV export, and Databricks outbox sync trigger. |
| `components/AdminCatalog.tsx` | Keyboard-navigable WAI-ARIA `tablist` stewardship manager (`Dashboards`, `Workspaces`, `Access requests`, `Notices`) with `ArrowLeft`/`ArrowRight`/`Home`/`End` roving tabindex, creation/deletion forms, access approval with optional Entra group grant, and Power BI sync button. |
| `components/BackgroundAnimation.tsx` | Ambient editorial canvas constellation + contour SVG ribbons + radial color washes (`aria-hidden="true"`, live `MediaQueryList` `"change"` listener for `prefers-reduced-motion` with static `drawFrame(0)` fallback). |
| `components/Icon.tsx` | Crisp inline stroke SVG icon library (`25` named icons with `aria-hidden="true"` and `focusable="false"`). |

All files under `frontend/src/` include module-level and symbol-level JSDoc/TSDoc documentation comments.

## Editorial Design System (`frontend/public/`)

Data Portal shares the ink-on-paper visual language of `datadictionnary`:

- **`colors_and_type.css`**: Warm paper surfaces (`--paper: #FAF7F0`, `--paper-deep: #F2EDE1`, `--paper-ink: #E8E1D0`), ink hierarchy (`--ink: #14110C`, `--ink-60: #6B645A`, `--ink-40: #6E675C`, `--ink-20`, `--ink-10`), control border token (`--border-control: #857D72` for >= 3:1 non-text contrast), oxidized red accent (`--accent: #B8362A`, `--accent-ink: #8C271E`, `--accent-wash: #F3DFD9`), semantic status tokens (`--forest`, `--ochre`, `--deepblue`), Google Fonts (`Fraunces`, `Manrope`, `JetBrains Mono`), `:focus-visible` outline (`2px solid var(--accent)`), and subtle `.paper-grain` texture.
- **`portal.css`**: Sticky backdrop-blurred header, `.skip-link` and `.sr-only` accessibility utilities, `.search-box:focus-within` accent outline, editorial rule-topped `.card-surface` containers, `.kpi-strip`, `.editorial-table`, `.simulator-bar`, `.notice-strip`, native `dialog.editorial-dialog` styling, responsive breakpoints (`1120px`, `960px`, `900px`), and `@media (prefers-reduced-motion: reduce)` rules.

## Dual-Mode Build Pipeline (`scripts/build_frontend.mjs`)

`node scripts/build_frontend.mjs` supports two build paths:

1. **Vite Build (when `frontend/node_modules/.bin/vite` exists)**: Executes `vite build` using `frontend/vite.config.ts`.
2. **Zero-Dependency Offline Build (used by `Dockerfile` and offline environments)**:
   - Copies `frontend/public/*` into `frontend/dist/`.
   - Collects `frontend/src/**/*.ts(x)` in dependency order (`types.ts` -> `i18n.ts` -> `api.ts` -> `Icon.tsx` -> `components/*` -> `App.tsx` -> `main.tsx`).
   - Strips `import`/`export` statements, transpiles JSX to `React.createElement(...)` via `transpileJsxToCreateElement`, and strips TypeScript type annotations via Node 22's `stripTypeScriptTypes(..., { mode: "strip" })`.
   - Prepends an embedded React 18-compatible hooks and keyed DOM reconciler runtime (`REACT_RUNTIME`), emits `frontend/dist/assets/app.js`, validates syntax with `node --check`, and writes `frontend/dist/index.html`.

## Internationalization (`frontend/src/i18n.ts` & `locale/`)

- UI copy is maintained in `en` and `fr` across 80 synchronized keys in `frontend/src/i18n.ts` (`MESSAGES`) and mirrored JSON dictionaries in `locale/en.json` and `locale/fr.json` (including 15 `a11y.*` keys and `app.tagline`).
- `t(locale, key)` resolves the active locale with fallback to `MESSAGES.en` and finally the raw key.
- `formatGroupName` / `formatGroupList` translate internal group IDs (e.g. `finance_group` -> `Finance`, `SELECT_ALL_USERS` -> `All Employees`), and `formatTableTitle` converts `catalog.schema.table_name` identifiers into readable titles (expanding `fct` -> `Fact`, `dim` -> `Dimension`, and preserving acronyms like `KPI`, `LTV`, `GL`).
- See [Accessibility (WCAG 2.1 AA)](../accessibility.md) for full keyboard, contrast, ARIA, and reduced-motion documentation.
