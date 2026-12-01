# ADR-008: Versioned Company Branding, Dark Mode & Scoped Admin API

- **Status:** Accepted
- **Date:** 2026-12-01
- **Area:** Governance, UX & Cross-App Integration

## Context

The Data Platform suite spans **Data Portal**, **Business Data Dictionary**, **Table Data API**, and the **Internal Admin Console**. Organizations need centralized company branding (name, safe logo, light/dark color palettes) with guaranteed WCAG 2.1 AA contrast across all apps, while operational administration requires least-privilege scoped roles rather than a single monolithic `admin` group.

## Decision

1. **Shared Brand Profile Contract (`src/services/branding.py`, `src/routers/brand.py`)**:
   - Data Portal owns the canonical versioned brand store (`user_data.brand_profiles` and `user_data.brand_logos` in DuckDB, seeded with editorial light/dark defaults at version 1).
   - `GET /api/v1/brand/active` is an unauthenticated public read endpoint returning `{version, company_name, logo_url, logo_alt_en, logo_alt_fr, default_theme_mode, light_tokens, dark_tokens, published_by, published_at}` for Portal, Data Dictionary, and Admin Console.
   - Every candidate light and dark palette is validated by `check_wcag_contrast()` (`>= 4.5:1` for `ink`, `ink_90`, `ink_80`, `ink_60`, `ink_40`, `accent` on `paper`/`paper_deep`; `>= 3.0:1` for `border_control`) before publishing.
   - Logo uploads (`POST /api/v1/admin/brand/logo`) require localized `alt_en`/`alt_fr`, cap payload size at 256 KB, verify PNG/JPEG/WEBP magic bytes, reject SVG/HTML payloads, and serve assets via `GET /api/v1/brand/logo/{asset_id}` with `X-Content-Type-Options: nosniff`.
2. **Dark / Light / System Theme Support**:
   - `colors_and_type.css` and `portal.css` define complete WCAG 2.1 AA dark tokens under `:root[data-theme="dark"]` and `@media (prefers-color-scheme: dark)` for `system` mode.
   - Users toggle `System` / `Light` / `Dark` in `Header.tsx` and `SignInView.tsx`, persisted to `localStorage` and `user_data.user_settings` (`PUT /api/v1/portal/theme`).
3. **Scoped Admin API (`src/auth.py`, `src/routers/admin.py`, `src/services/admin_audit.py`)**:
   - `require_admin_role()` enforces four least-privilege administrative roles (`operations_viewer`, `service_operator`, `brand_administrator`, `access_approver`) extracted from Entra JWT `roles` claims (or dev sentinel tokens `mock-ops-viewer`, `mock-service-operator`, `mock-brand-admin`, `mock-access-approver`), with `admin` / `ADMIN_GROUPS` acting as a backward-compatible superset.
   - Standardized `GET /api/v1/admin/status` and `GET /api/v1/admin/audit` endpoints allow Admin Console aggregation.
   - All `/api/v1/admin/*` endpoints propagate `X-Correlation-ID` (echoed in responses and persisted in `user_data.admin_audit_log`), enforce `X-Target-Environment` (returning `HTTP 409 Conflict` on mismatch), and support `Idempotency-Key` deduplication (`user_data.admin_idempotency`) on mutating actions.

## Consequences

- Admin Console can safely manage Portal branding, Power BI sync, and access approvals using least-privilege Entra app roles without granting full catalog CRUD or user-impersonation rights.
- Storing uploaded logos in DuckDB (`user_data.brand_logos`) maintains compatibility with Kubernetes `readOnlyRootFilesystem: true`.
