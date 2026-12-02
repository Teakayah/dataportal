# Authentication & RBAC (`src/auth.py`, `src/platform_auth.py`)

## Entra ID JWT & Browser OIDC

- **JWT Validation (`EntraJWTValidator`)**: Uses `PyJWT[crypto]` (`RS256` only) with JWKS caching and lock-guarded `kid` rotation refresh, verifying `iss`, `aud`, `exp`, and `tid`.
- **Graph Group Overage**: When `_claim_names.groups` is present, exchanges the bearer token via OAuth2 OBO (`httpx`) and paginates `https://graph.microsoft.com/` (SSRF-validated, 50-page cap, fail-closed HTTP 503 on error, Redis-cached only on success).
- **Per-Session MSAL Isolation (`RedisMSALSessionManager` & `BrowserAuth`)**: Every browser session receives a cryptographic session ID and its own Redis-serialized `msal.SerializableTokenCache`, paired with CSRF tokens and `sanitize_return_to` open-redirect protection.

## Mock Personas & Scoped Admin RBAC

- Development mock personas (`mock-finance`, `mock-research`, `mock-hr`, `mock-it`, `mock-admin`, `mock-ops-viewer`, `mock-service-operator`, `mock-brand-admin`, `mock-access-approver`) are strictly gated on `ENVIRONMENT=development` AND `ENABLE_MOCK_AUTH=true`.
- Scoped admin roles (`operations_viewer`, `service_operator`, `brand_administrator`, `access_approver`, `admin` superset) are enforced on both FastAPI endpoints and Stewardship UI tabs.
- Admin role simulation (`X-Simulate-Groups` / Simulator bar) is restricted to `user.is_admin`, ignored by admin routes, and suppresses telemetry writes.
