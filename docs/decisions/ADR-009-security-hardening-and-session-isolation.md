# ADR-009: December 2026 Security Hardening & Session Isolation

## Status
Accepted (2026-12-14)

## Context
A full cross-repository security audit of the Common Platform suite surfaced several defense-in-depth gaps in **Data Portal**:
1. **Branding Input Sanitization**: `company_name` and `logo_alt_en` / `logo_alt_fr` needed explicit validation against angle brackets and control characters before storage/rendering.
2. **MSAL Session vs. Raw Token Isolation & CSRF**: Redis session records stored session identifiers alongside raw tokens, session index keys lacked expiration pruning, logout lacked server-side CSRF token verification tied to the session, and upstream IdP outages (`IdentityProviderUnavailable`) were not mapped cleanly to HTTP `503`.
3. **OIDC ID Token Confusion & Group Overage**: API/token validation needed explicit rejection of OIDC `id_token`s (`nonce` present or `aud == CLIENT_ID != API_AUDIENCE` without delegated scope/roles) and support for Entra `hasgroups` overage signaling plus startup auth config validation.
4. **Scoped Token & Catalog Authorization Boundaries**: `table_api_client` risked forwarding session IDs or raw Portal tokens when `PLATFORM_AUTH_TABLE_API_SCOPE` was absent; `dd-api` `401`/`403` responses needed to fail closed rather than falling back to cached/local snapshots; Insights CSV export needed strict admin authorization; UI pods needed isolated NetworkPolicies without `CLIENT_SECRET`.

## Decision
1. **Branding Validation (`src/services/branding.py`)**: Reject `<`, `>`, and ASCII control characters in `company_name`, `logo_alt_en`, and `logo_alt_fr`.
2. **Session, CSRF & IdP Resilience (`src/services/session_store.py`, `src/routers/auth_router.py`, `src/auth.py`, `src/main.py`)**:
   - Store `msal_sid` separately from `raw_token=None`, prune expired entries from `_INDEX_KEY` on `create_session`, bind a server-side `csrf_token` in each session record, and require it (`403`) on cookie-authenticated mutations/logout.
   - Map `IdentityProviderUnavailable` to HTTP `503`, handle `hasgroups` Entra overage claims, reject OIDC `id_token`s when validating API access tokens, and invoke `validate_auth_config()` during FastAPI lifespan startup whenever `platform_auth_enabled()` is active or `ENVIRONMENT != "development"`.
3. **Least-Privilege Forwarding, Fail-Closed `dd-api` & Admin Export Gating (`src/services/table_api_client.py`, `src/config.py`, `src/services/dd_client.py`, `src/ui/admin.py`)**:
   - Never forward `sid-`/`msal-` session IDs or un-scoped Portal tokens when `browser_auth()` lacks `PLATFORM_AUTH_TABLE_API_SCOPE`.
   - Treat HTTP `401`/`403` from live `dd-api` as authoritative denials (`return None`) and enforce `dictionary_api_required() == True` outside `development` when `DD_API_URL` is configured.
   - Require `user.is_admin` before enabling or downloading Insights CSV exports (`export_events_csv`).
4. **Helm & CI Least-Privilege (`charts/data-portal/templates/platform.yaml`, `.github/workflows/cd.yml`, `Dockerfile`)**:
   - Target `$ui` specifically in `platform-app.networkpolicy`, strip `CLIENT_SECRET` from `$ui`, remove unused `security-events: write` from CD workflow permissions, and keep `/app` root-owned inside the container image.

## Consequences
- All security controls are covered by unit and integration tests in `tests/test_security_remediations.py`.
- External third-party GitHub Actions SHA pinning and live PyPI `pip-audit --strict` remain operational follow-ups in connected CI.
