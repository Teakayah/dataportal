# ADR-004: Custom React/TypeScript SPA, Offline Builder & Editorial Design System

- **Status:** Accepted
- **Date:** 2026-11-15
- **Components:** `frontend/`, `scripts/build_frontend.mjs`, `src/main.py`

## Context

Data Portal shares a visual identity with the companion `datadictionnary` application—an editorial "ink-on-paper" aesthetic (`colors_and_type.css`, Fraunces display serif, Manrope body sans, JetBrains Mono, oxidized red `#B8362A` on warm paper `#FAF7F0`). Additionally, the Docker build and offline CI/developer environments may not have `node_modules` pre-installed via `npm install`, yet still need to compile `frontend/src/**/*.ts(x)` into a production `frontend/dist/assets/app.js` bundle served by FastAPI.

## Decision

1. **Dual-Mode Frontend Build (`scripts/build_frontend.mjs`)**:
   - If `frontend/node_modules/.bin/vite` is present, delegate to `vite build` (matching `frontend/vite.config.ts` with dev proxy to `http://localhost:8000`).
   - Otherwise, run the built-in zero-dependency bundler (`buildOffline()`): collect `frontend/src/**/*.ts(x)` in deterministic dependency order (`types.ts` -> `i18n.ts` -> `api.ts` -> `components/Icon.tsx` -> `components/*` -> `App.tsx` -> `main.tsx`), transpile JSX via `transpileJsxToCreateElement`, strip TypeScript types via Node 22's native `stripTypeScriptTypes`, prepend a lightweight React 18-compatible hooks & keyed DOM reconciler (`REACT_RUNTIME` supporting `useState`, `useEffect`, `useMemo`, `useCallback`, `useRef`, `Fragment`, `createElement`, SVG namespaces, and `<dialog>` refs), validate syntax with `node --check`, and emit `frontend/dist/assets/app.js` and `frontend/dist/index.html`.
2. **Single-Origin FastAPI Hosting**: Serve `frontend/dist` directly from FastAPI (`src/main.py`), mounting `/assets` and routing non-API paths to `index.html` with path-traversal protection (`candidate.resolve()` prefix check).
3. **Shared Editorial Design System**: Load `colors_and_type.css` before `portal.css` so Data Portal and Data Dictionary share identical color tokens, typography, spacing, and hairline rule primitives.

## Alternatives Considered

- **Requiring `npm install` + Vite in every environment**: Fails in air-gapped or offline build environments where npm registry access is unavailable (notice `Dockerfile` Stage 1 runs `node scripts/build_frontend.mjs` without `npm ci`).
- **Server-side Jinja/Streamlit templates**: Would prevent rich client-side state (live role simulator bar, `⌘K` shortcut, instant tab switching, native `<dialog>` previews, and canvas constellation animation).

## Consequences

- **Positive:** Works identically with Vite in local HMR dev or completely offline with Node 22+; eliminates CORS complexity in production by serving SPA + API on port `8000`; consistent brand continuity with `datadictionnary`.
- **Negative / Constraints:** Frontend TypeScript code must stay within the subset supported by both Vite/React 18 and `scripts/build_frontend.mjs`'s custom JSX transpiler + `stripTypeScriptTypes` (avoiding third-party UI component libraries, external hook imports beyond the core hooks, or complex TypeScript `enum`/namespace constructs that `stripTypeScriptTypes` rejects without transform flags).
