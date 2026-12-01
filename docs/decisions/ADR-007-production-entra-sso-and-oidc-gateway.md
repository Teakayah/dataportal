# ADR-007: Production Entra SSO, Session Isolation & OIDC Gateway Hardening

- **Status:** Accepted
- **Date:** 2026-12-01
- **Area:** Security & Identity

## Context

Data Portal acts as a Backend-for-Frontend (BFF) web portal authenticating users via Microsoft Entra ID OIDC Authorization Code + PKCE in production while supporting department preview personas strictly in local development. Storing raw Entra JWTs directly inside browser cookies or reusing OIDC `state` tokens weakens session revocation, increases cookie size, and risks cross-user token leakage during role switches or demo handoffs.

## Decision

1. **Cryptographic Server-Side Session Store (`src/services/session_store.py`)**:
   - After validating OIDC `id_token` (with `audience=CLIENT_ID` and `nonce`) and `access_token` (with `RS256`, `iss`, `aud`, `tid`, and `require_exp=True`) in `/api/v1/auth/callback`, the backend generates a fresh high-entropy cryptographic session ID (`sid-<token_urlsafe>`) stored server-side.
   - `dd_portal_session` (`HttpOnly`, `SameSite=Lax`, `Secure` in production) carries only the opaque `sid-...` reference—never raw Entra tokens—while the server-side store retains the user's claims and delegated `raw_token` strictly scoped to that session ID.
   - Switching personas or signing in again revokes any prior session cookie immediately. `POST /api/v1/auth/logout` revokes the server-side session and returns an RP-initiated Microsoft Entra logout URL (`logout_url`) when OIDC is configured.
2. **Single-Use OIDC State & Open-Redirect Prevention (`src/routers/auth_router.py`)**:
   - `GET /api/v1/auth/login?return_to=...` validates `return_to` via `sanitize_return_to()`, restricting post-login redirects strictly to same-origin relative paths (`/path`, rejecting `//`, backslashes, control characters, and external schemes).
   - Consumed OIDC `state` values are tracked in `_CONSUMED_OIDC_STATES` until expiration to prevent callback replay.
   - `/api/v1/auth/callback` verifies that `id_token` and `access_token` share the same `oid`/`sub` subject.
3. **Strict Development Gate on Demo Handoff**:
   - All `/api/v1/auth/demo-handoff*` and `/api/v1/auth/demo-session*` endpoints require `is_mock_auth_enabled()` (`ENVIRONMENT=development` and `ENABLE_MOCK_AUTH=true`) in addition to `DD_DEMO_HANDOFF_SECRET`.

## Consequences

- Browser cookies remain small and revocable immediately on logout or session expiry without exposing raw JWTs to client storage.
- Single-replica DuckDB deployment (`replicas: 1`) aligns naturally with the in-process cryptographic session store; multi-replica horizontal scaling in the future will migrate `session_store` to a shared Redis backend alongside Postgres `user_data`.
