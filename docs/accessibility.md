# Accessibility (WCAG 2.1 AA)

Data Portal is designed to meet **WCAG 2.1 Level AA** across both **English (`en`)** and **French (`fr`)** locales. Accessibility behavior is implemented natively across the React SPA components, CSS design tokens, and bilingual translation dictionaries.

---

## 1. Document Language, Titles & Landmarks

- **Dynamic `<html lang>` & `<title>`**: `frontend/index.html` starts with `<html lang="en">` and a descriptive `<meta name="description">`. In `frontend/src/App.tsx`, an effect synchronizes `document.documentElement.lang` (`"en"` or `"fr"`) and updates `document.title` based on authentication state and the active portal tab.
- **Skip Navigation Link**: Both `frontend/src/components/SignInView.tsx` and authenticated `frontend/src/App.tsx` render `<a href="#main-content" className="skip-link">{t(locale, "a11y.skip_to_main")}</a>` as the first interactive element, jumping keyboard focus directly to `<main id="main-content" tabIndex={-1}>`.
  - In `frontend/public/portal.css`, `.skip-link` uses `position: fixed; left: -9999px; top: 12px;` off-screen until `:focus` or `:focus-visible`, when it moves into view at `left: 16px`.
  - `main#main-content:focus { outline: none; }` prevents an intrusive outline around the entire `<main>` container after skipping.
- **Semantic Landmarks**:
  - `Header.tsx`: `<header className="portal-header">` containing `<nav className="portal-nav" aria-label={t(locale, "a11y.primary_nav")}>`. The active tab carries `aria-current="page"`.
  - `SignInView.tsx`: `<main id="main-content" tabIndex={-1}>`, `<aside className="card-surface featured" aria-labelledby="signin-panel-heading">`, `<section aria-label="Product overview">`, and `<footer className="portal-footer">`.
  - `SimulatorBar.tsx`: `<section id="role-simulator-bar" className="simulator-bar" aria-label="Role view preview">`, linked to the header simulator button via `aria-controls="role-simulator-bar"`.
  - `App.tsx`: `<main id="main-content" tabIndex={-1}>`, `<aside aria-label={t(locale, "a11y.reference_shelf")}>` in the Overview view, and `<footer className="portal-footer">`.
  - `GuidedAssistant.tsx`: `<aside aria-label={t(locale, "a11y.recommended_path")} aria-live="polite">`.
- **Heading Hierarchy**: Every primary view (`SignInView.tsx`, Overview in `App.tsx`, `UnifiedSearch.tsx`, `WorkspaceGrid.tsx`, `GuidedAssistant.tsx`, and Admin in `App.tsx`) exposes a single `<h1>`, with `<h2>` and `<h3>` headings for cards, forms, and result groups.

---

## 2. Keyboard Navigation & Focus Management

### Shortcuts & Interactive Widgets

| Context | Key(s) | Behavior | Implementation |
| :--- | :--- | :--- | :--- |
| Authenticated portal | `⌘K` (`Meta+k`) / `Ctrl+K` (`Control+k`) | Switches to the Unified Search tab and triggers `inputRef.current?.focus()` on the search input (`aria-label="Unified search query"`). Suppressed when unauthenticated or when a `<dialog>` modal is open. | `App.tsx`, `UnifiedSearch.tsx` (`aria-keyshortcuts="Meta+k Control+k"`) |
| Native `<dialog>` modals | `Escape` | Closes the open modal (`tableDialogRef` or `accessDialogRef`) and restores focus to the trigger element via `onClose={() => restoreLastFocus()}`. | `App.tsx` |
| Admin catalog sub-tabs | `ArrowRight`, `ArrowLeft`, `Home`, `End` | Moves focus and selection across `Dashboards`, `Workspaces`, `Access requests`, and `Notices` using roving `tabIndex` (`0` active, `-1` inactive). | `AdminCatalog.tsx` (`handleTabKeyDown`) |
| Skip link | `Tab`, `Enter` | Reveals `.skip-link` on focus (`left: 16px`) and moves focus to `#main-content`. | `App.tsx`, `SignInView.tsx`, `portal.css` |

### Modal Focus Management (`App.tsx`)

- Both modals (`Dataset Definition` and `Request Access`) use native HTML `<dialog>` elements with `aria-modal="true"` and `aria-labelledby` (`table-dialog-title` and `access-dialog-title`).
- Before opening either modal (`handleInspectTable` / `openAccessRequestModal`), `App.tsx` stores `document.activeElement` in `lastFocusedRef`.
- On open, focus moves programmatically into the dialog (`tableCloseBtnRef` for dataset definitions; `accessTextareaRef` for access request justification).
- On `<dialog>` close (`onClose`), `restoreLastFocus()` returns focus to the triggering control if it remains connected to the DOM.

---

## 3. Color Contrast, Focus Indicators & Visual Affordances

Defined in `frontend/public/colors_and_type.css` and `frontend/public/portal.css`:

- **Visible Focus Rings**:
  - Global `:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }`.
  - `.search-box:focus-within { outline: 2px solid var(--accent); outline-offset: 2px; }` highlights composite search containers (`#overview-search-input` in `App.tsx` and the Unified Search input in `UnifiedSearch.tsx`) when their inner `<input>` receives keyboard focus.
- **WCAG AA Text & Non-Text Contrast**:
  - Primary ink `--ink: #14110C` and secondary ink `--ink-60: #6B645A` (`>= 5.0:1` on `--paper-deep: #F2EDE1`).
  - Muted metadata ink `--ink-40: #6E675C` (`>= 4.78:1` on `--paper-deep: #F2EDE1`).
  - Interactive control border token `--border-control: #857D72` (`>= 3.47:1` against paper surfaces, meeting WCAG 1.4.11 non-text contrast) applied to `.input`, `.select`, `.textarea`, `.btn.sec`, `.table-pill`, and `.kbd-hint`.
  - Search input placeholders use `color: var(--ink-60)` for legible hint text.

---

## 4. ARIA Patterns, Tables, Forms & Live Announcements

### Toggle & Disclosure Controls
- **Header Simulator Toggle** (`Header.tsx`): `aria-expanded` (`"true"` / `"false"`) and `aria-controls="role-simulator-bar"` when the role preview bar is mounted (`simulatorOpen || user.is_simulating`).
- **Pressed-State Controls (`aria-pressed`)**:
  - `SimulatorBar.tsx`: persona preset buttons, `All Employees` button, and individual Entra group pills.
  - `UnifiedSearch.tsx`: scope buttons (`All resources`, `Dashboards`, `Data Dictionary`) inside `<div role="group" aria-label={t(locale, "a11y.search_scope")}>`.
  - `WorkspaceGrid.tsx`: domain filter chips inside `<div role="group" aria-label={t(locale, "a11y.filter_by_domain")}>`.
  - `GuidedAssistant.tsx`: intent and domain chips inside `role="group"` containers paired with `aria-labelledby`.
  - `App.tsx` (Overview & Workspaces): pin/unpin buttons on dashboard cards (`aria-pressed`).
  - `App.tsx` (Admin view): `Utilization insights` (`admin.insights_tab`) and `Catalog & access manager` (`admin.catalog_tab`) buttons inside `role="group" aria-label="Stewardship sections"` with `aria-controls="admin-subview"`.

### Tables, Progress Bars & Forms
- **Data Tables**: Column definitions (`App.tsx`), search dataset results (`UnifiedSearch.tsx`), admin dashboards and access requests (`AdminCatalog.tsx`), and admin analytics tables (*Top opened reports & tables* and *Zero-result search gaps* in `AdminAnalytics.tsx`) render `<caption className="sr-only">` and `<th scope="col">` headers.
- **Progress Bars** (`AdminAnalytics.tsx`): Department utilization bars use `role="progressbar"` with `aria-valuenow`, `aria-valuemin={0}`, `aria-valuemax={100}`, and `aria-label={`${dept.department}: ${dept.events} events`}`.
- **Explicit Labels & Descriptive Icon Buttons**:
  - Form inputs in `AdminCatalog.tsx`, `GuidedAssistant.tsx`, and the access request modal in `App.tsx` pair `<label htmlFor="...">` with matching `id` attributes.
  - Inline per-row controls (such as delete dashboard buttons, unpin buttons, and optional grant-group inputs in `AdminCatalog.tsx`) carry asset-specific `aria-label` strings.
- **Decorative Icons & External Link Notices**:
  - `Icon.tsx` sets `"aria-hidden": "true"` and `focusable="false"` on all 25 inline stroke SVGs.
  - Numeric nav indices (`.nav-index`), keyboard hint badges (`.kbd-hint`), brand logo images (`alt=""`), and `BackgroundAnimation.tsx` canvases/contour SVGs (`focusable="false"`) are hidden from assistive technologies via `aria-hidden="true"`.
  - External links opening in a new tab use `a11y.opens_new_tab`: `Header.tsx` and `App.tsx` append `<span className="sr-only"> ({t(locale, "a11y.opens_new_tab")})</span>`, while `UnifiedSearch.tsx` embeds `a11y.opens_new_tab` directly inside the icon-only external link's `aria-label`.

### Live Regions (`aria-live`)
- **Polite announcements (`role="status" aria-live="polite"`)**:
  - Initial session bootstrap loading state (`App.tsx`)
  - Toast notification banner (`App.tsx`, with `aria-atomic="true"`)
  - Dataset modal loading indicator (`App.tsx`)
  - Search status and visible result count (`UnifiedSearch.tsx`, `.sr-only`)
  - Power BI sync feedback (`AdminCatalog.tsx`) and Databricks outbox sync feedback (`AdminAnalytics.tsx`)
  - Assistant recommendation output (`GuidedAssistant.tsx`, `<aside aria-live="polite">`)
- **Urgent alerts (`role="alert"`)**:
  - Sign-in errors (`SignInView.tsx`)
  - Guided helper errors (`GuidedAssistant.tsx`)
  - Dataset definition fetch errors (`App.tsx`)

---

## 5. Reduced Motion (`prefers-reduced-motion`)

Motion reduction is enforced at both the CSS and canvas-animation layers:

1. **CSS (`colors_and_type.css` & `portal.css`)**: `@media (prefers-reduced-motion: reduce)` disables transitions and animations on `a`, `.bg-wash`, `.bg-contour-line`, `.pillar-card`, `.nav-tab`, `.btn`, `.input`, `.select`, `.textarea`, `.table-pill`, and `.bar-fill` (including card hover transforms).
2. **Canvas Animation (`BackgroundAnimation.tsx`)**: Subscribes to `window.matchMedia("(prefers-reduced-motion: reduce)")` via an `onMotionChange` listener. When reduced motion is active, the `requestAnimationFrame` loop stops immediately and renders a single static `drawFrame(0)` composition; if the user toggles OS reduced-motion preferences off while the tab is open, the loop resumes cleanly.

---

## 6. Bilingual `a11y.*` Translation Keys

All assistive labels, announcements, and screen-reader suffixes are translated across `locale/en.json`, `locale/fr.json`, and `frontend/src/i18n.ts`:

| Key | Purpose |
| :--- | :--- |
| `a11y.skip_to_main` | Skip navigation link target text (`#main-content`) |
| `a11y.primary_nav` | Accessible label for the header `<nav>` |
| `a11y.opens_new_tab` | Screen-reader suffix/label for `target="_blank"` links |
| `a11y.search_overview_label` | `aria-label` on `#overview-search-input` |
| `a11y.search_scope` | `aria-label` on the Unified Search scope filter group |
| `a11y.filter_by_domain` | `aria-label` on the Workspaces domain filter group |
| `a11y.loading_portal` | Loading announcement during `/api/bootstrap` |
| `a11y.reference_shelf` | `aria-label` on the Overview reference shelf `<aside>` |
| `a11y.recommended_path` | `aria-label` on the Guided Helper recommendation `<aside>` |
| `a11y.intent_group` | Accessible group name for Guided Helper intent selector |
| `a11y.domain_group` | Accessible group name for Guided Helper domain selector |
| `a11y.catalog_tabs` | Translated label in locale dictionaries for catalog management tabs |
| `a11y.role_preview` | Translated label in locale dictionaries for admin role view preview |
| `a11y.search_results_none` | Live announcement when Unified Search returns zero results |
| `a11y.searching` | Live announcement while a Unified Search request is in flight |

---

## 7. Accessibility Testing & Verification Checklist

- **Automated Accessibility & i18n Suite (`tests/test_accessibility_and_i18n.py`)**: Verifies 100% key parity across `locale/en.json`, `locale/fr.json`, and `frontend/src/i18n.ts`, validates CSS contrast/focus/reduced-motion tokens, and runs Playwright + `axe-core` WCAG 2.1 AA scans across sign-in, authenticated tabs, modals, `⌘K` shortcut, admin `tablist` arrow navigation, and `prefers-reduced-motion` toggles. Run via:
  ```bash
  pytest tests/test_accessibility_and_i18n.py -v
  ```
- **Automated Playwright E2E Suite (`tests/test_ui_e2e.py`)**: Exercises persona sign-in, EN/FR toggle, Unified Search (via the `.portal-nav button` `"Search"` tab), dataset definition dialog, admin role simulator, and access request workflow against a live Uvicorn server. Run via:
  ```bash
  pytest tests/test_ui_e2e.py -v
  ```
- **Manual Verification Checklist for UI Changes**:
  1. Verify every interactive flow using keyboard only (`Tab`, `Shift+Tab`, `Enter`, `Space`, `Escape`, `⌘K`/`Ctrl+K`, and `ArrowLeft`/`ArrowRight`/`Home`/`End` inside `AdminCatalog` tabs).
  2. Confirm visible `:focus-visible` outlines on every button, link, pill, input, and `.search-box`.
  3. Toggle the OS **Reduce Motion** setting and verify `BackgroundAnimation` freezes cleanly to a static frame and CSS transitions/hover lifts stop.
  4. Toggle **EN / FR** in the header and confirm `<html lang>`, `document.title`, skip link, live search counts, and `.sr-only` new-tab strings update without missing-key fallbacks.
  5. Keep `locale/en.json`, `locale/fr.json`, and `frontend/src/i18n.ts` strictly synchronized whenever adding or editing `a11y.*` keys (80 total keys per locale).
