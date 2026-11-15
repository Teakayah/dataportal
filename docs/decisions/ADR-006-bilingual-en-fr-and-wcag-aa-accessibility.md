# ADR-006: Bilingual EN/FR Localization & WCAG 2.1 AA Accessibility

- **Status:** Accepted
- **Date:** 2026-11-15
- **Components:** `frontend/index.html`, `frontend/public/*.css`, `frontend/src/**/*`, `locale/en.json`, `locale/fr.json`

## Context

Data Portal serves a bilingual (English and French) enterprise audience across finance, commercial, HR, research, IT, and executive teams. As the organization's central front door for governed analytics, it must be usable by keyboard-only users, screen reader users, and users sensitive to motion or low contrast, meeting **WCAG 2.1 Level AA** without sacrificing the editorial ink-on-paper design language.

## Decision

1. **Bilingual EN/FR Support**: Provide instantaneous client-side switching between English (`en`) and French (`fr`) via `frontend/src/i18n.ts` backed by synchronized `locale/en.json` and `locale/fr.json` message catalogs, updating document language (`<html lang>`) and UI labels consistently.
2. **WCAG 2.1 AA Baseline**:
   - **Landmarks & Structure**: Skip-to-main-content link, semantic `<header>`, `<nav>`, `<main>`, `<footer>`, `<section>`, `<article>` landmarks, and clean `h1` -> `h2` -> `h3` heading hierarchy.
   - **Keyboard & Focus Management**: High-contrast `:focus-visible` outlines (`2px solid var(--accent)`), global `⌘K` / `Ctrl+K` search shortcut, native `<dialog>` modals with Escape handling and focus restoration, and proper tab/toggle/disclosure ARIA attributes (`aria-expanded`, `aria-controls`, `role="tablist"`/`"tab"`/`"tabpanel"` where applicable).
   - **Accessible Names & Live Announcements**: Explicit `<label htmlFor>` / `aria-label` on form controls and icon-only buttons, `aria-hidden="true"` on decorative icons and background animations, and `aria-live="polite"` / `role="status"` / `role="alert"` regions for toasts, errors, and dynamic updates.
   - **Contrast & Reduced Motion**: Maintain WCAG AA contrast ratios on `#FAF7F0` paper surfaces and buttons, honor `@media (prefers-reduced-motion: reduce)` in `portal.css`, and pause canvas/parallax animation loops in `BackgroundAnimation.tsx` when reduced motion is preferred.

## Alternatives Considered

- **English-only UI with browser auto-translate**: Produces inaccurate translations of domain-specific governance terminology (`Data Dictionary`, `steward`, `Power BI`).
- **Third-party widget libraries for dialogs/tabs**: Adds external bundle dependencies incompatible with the zero-dependency offline build mode in `scripts/build_frontend.mjs`.

## Consequences

- **Positive:** Inclusive experience for keyboard and assistive-technology users in both English and French; native `<dialog>` and semantic HTML minimize custom JavaScript while remaining compatible with both Vite and the offline bundler.
- **Negative / Constraints:** Any new UI string must be added to both `en` and `fr` translation dictionaries, and any new custom interactive control must preserve keyboard and ARIA semantics verified in `tests/test_ui_e2e.py`.
