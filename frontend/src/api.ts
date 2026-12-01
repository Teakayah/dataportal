import type {
  AccessRequestOut,
  AnnouncementOut,
  AssistantResponse,
  AuthConfigResponse,
  BootstrapResponse,
  BrandPreviewResponse,
  BrandProfile,
  BrandVersion,
  DashboardOut,
  DictionaryTableDetail,
  MockPersona,
  PreferenceItem,
  ThemeMode,
  UnifiedSearchResponse,
  UserProfile,
  UtilizationAnalytics,
  WorkspaceOut,
} from "./types";

/** Structured API error carrying HTTP status code and server detail string. */
export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

let inMemoryToken: string | null = null;
const CSRF_COOKIE_NAME = "dd_csrf_token";
const MUTATING_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

/**
 * Validates that a URL uses an allowed web or same-origin relative scheme
 * (`https:`, `http:`, or a single-slash relative path `/...`) before passing
 * it to `<a href>` or `window.open`.
 *
 * @param url - Candidate URL or path from catalog/backend metadata.
 * @returns Normalized safe URL string, or `null` if missing or unsafe (e.g. `javascript:`, `data:`, `//`).
 */
export function safeHref(url: string | null | undefined): string | null {
  if (!url) return null;
  const trimmed = url.trim();
  if (!trimmed || /[\u0000-\u001F\u007F]/.test(trimmed)) {
    return null;
  }
  if (trimmed.startsWith("/") && !trimmed.startsWith("//")) {
    return trimmed;
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === "https:" || parsed.protocol === "http:") {
      return parsed.href;
    }
  } catch {
    return null;
  }
  return null;
}

function getCookie(name: string): string | null {
  if (typeof document === "undefined" || !document.cookie) return null;
  const prefix = `${name}=`;
  for (const part of document.cookie.split(";")) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) {
      try {
        return decodeURIComponent(trimmed.slice(prefix.length));
      } catch {
        return trimmed.slice(prefix.length);
      }
    }
  }
  return null;
}

/**
 * Retrieves the optional in-memory bearer authentication token.
 * Session cookies (`HttpOnly` `dd_portal_session`) are used for browser persistence;
 * tokens are never persisted in `localStorage`.
 *
 * @returns In-memory bearer token string, or `null` when unset.
 */
export function getStoredToken(): string | null {
  return inMemoryToken;
}

/**
 * Sets or clears the optional in-memory bearer authentication token without
 * persisting credentials to browser `localStorage`.
 *
 * @param token - JWT/mock bearer token for the current page session, or `null` to clear.
 */
export function setStoredToken(token: string | null): void {
  inMemoryToken = token || null;
}

/**
 * Executes an authenticated JSON request against the Data Portal backend API,
 * sending same-origin `HttpOnly` session cookies, `X-CSRF-Token` on mutating
 * requests, optional bearer credentials, and admin role-simulation headers.
 */
async function apiFetch<T>(
  path: string,
  options: RequestInit = {},
  simulateGroups?: string[] | null
): Promise<T> {
  const method = (options.method || "GET").toUpperCase();
  const headers: Record<string, string> = {
    ...(options.headers as Record<string, string> | undefined),
  };
  if (inMemoryToken && !headers["Authorization"]) {
    headers["Authorization"] = `Bearer ${inMemoryToken}`;
  }
  if (MUTATING_METHODS.has(method) && !headers["X-CSRF-Token"]) {
    const csrfToken = getCookie(CSRF_COOKIE_NAME);
    if (csrfToken) {
      headers["X-CSRF-Token"] = csrfToken;
    }
  }
  const isFormData = typeof FormData !== "undefined" && options.body instanceof FormData;
  if (options.body && !isFormData && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  if (simulateGroups && simulateGroups.length > 0) {
    headers["X-Simulate-Groups"] = simulateGroups.join(",");
  } else if (simulateGroups && simulateGroups.length === 0) {
    headers["X-Simulate-Groups"] = "";
  }

  const resp = await fetch(path, {
    ...options,
    headers,
    credentials: "same-origin",
  });
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const err = await resp.json();
      if (err?.detail) detail = String(err.detail);
    } catch {
      // ignore json parse error
    }
    throw new ApiError(resp.status, detail);
  }
  return (await resp.json()) as T;
}

/**
 * Typed client for all Data Portal backend REST endpoints (`/api/v1/...`).
 */
export const api = {
  /** Fetches runtime authentication configuration (environment, mock auth, OIDC, and current session state). */
  getAuthConfig(): Promise<AuthConfigResponse> {
    return apiFetch<AuthConfigResponse>("/api/v1/auth/config");
  },
  /** Fetches available development/preview personas when mock auth is enabled. */
  getPersonas(): Promise<MockPersona[]> {
    return apiFetch<MockPersona[]>("/api/v1/auth/personas");
  },
  /** Signs in as a development persona and returns an access token plus user profile. */
  mockLogin(persona: string): Promise<{ access_token: string; user: UserProfile }> {
    return apiFetch<{ access_token: string; user: UserProfile }>(
      "/api/v1/auth/mock-login",
      {
        method: "POST",
        body: JSON.stringify({ persona }),
      }
    );
  },
  /** Terminates the current authenticated session on the backend. */
  logout(): Promise<{ status: string; logout_url?: string | null }> {
    return apiFetch<{ status: string; logout_url?: string | null }>("/api/v1/auth/logout", {
      method: "POST",
    });
  },
  /** Fetches the public active company brand profile. */
  getActiveBrand(): Promise<BrandProfile> {
    return apiFetch<BrandProfile>("/api/v1/brand/active");
  },
  /** Persists the authenticated user's preferred theme mode. */
  saveThemeMode(themeMode: ThemeMode): Promise<{ theme_mode: ThemeMode }> {
    return apiFetch<{ theme_mode: ThemeMode }>("/api/v1/portal/theme", {
      method: "PUT",
      body: JSON.stringify({ theme_mode: themeMode }),
    });
  },
  /** Loads the portal bootstrap payload (user profile, workspaces, dashboards, tables, announcements, preferences, and stats). */
  bootstrap(
    includeDiscoverable: boolean,
    simulateGroups?: string[] | null
  ): Promise<BootstrapResponse> {
    return apiFetch<BootstrapResponse>(
      `/api/v1/portal/bootstrap?include_discoverable=${includeDiscoverable}`,
      {},
      simulateGroups
    );
  },
  /** Searches across Power BI workspaces, dashboards, and Data Dictionary datasets. */
  unifiedSearch(
    query: string,
    includeDiscoverable: boolean,
    simulateGroups?: string[] | null
  ): Promise<UnifiedSearchResponse> {
    const params = new URLSearchParams({
      q: query,
      include_discoverable: String(includeDiscoverable),
    });
    return apiFetch<UnifiedSearchResponse>(
      `/api/v1/portal/search?${params.toString()}`,
      {},
      simulateGroups
    );
  },
  /** Fetches column-level metadata and Data Dictionary links for a specific three-part table name. */
  inspectTable(
    fullName: string,
    simulateGroups?: string[] | null
  ): Promise<DictionaryTableDetail> {
    const [cat, sch, tbl] = fullName.split(".");
    return apiFetch<DictionaryTableDetail>(
      `/api/v1/portal/tables/${encodeURIComponent(cat)}/${encodeURIComponent(sch)}/${encodeURIComponent(tbl)}`,
      {},
      simulateGroups
    );
  },
  /** Submits a natural-language question to the Guided Helper recommendation endpoint. */
  askAssistant(
    payload: { intent: string; domain?: string; question: string },
    simulateGroups?: string[] | null
  ): Promise<AssistantResponse> {
    return apiFetch<AssistantResponse>(
      "/api/v1/portal/assistant",
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
      simulateGroups
    );
  },
  /** Pins or unpins a workspace, dashboard, or table on the user's reference shelf. */
  pinItem(
    assetType: "workspace" | "dashboard" | "table",
    assetId: string,
    pinned: boolean
  ): Promise<{ pinned_items: PreferenceItem[]; recent_items: PreferenceItem[] }> {
    if (pinned) {
      return apiFetch("/api/v1/portal/preferences", {
        method: "POST",
        body: JSON.stringify({ asset_type: assetType, asset_id: assetId, pref_type: "pin" }),
      });
    }
    const params = new URLSearchParams({
      asset_type: assetType,
      asset_id: assetId,
      pref_type: "pin",
    });
    return apiFetch(`/api/v1/portal/preferences?${params.toString()}`, {
      method: "DELETE",
    });
  },
  /** Records a portal telemetry event (dashboard open, workspace open, or dictionary handoff). */
  logEvent(payload: {
    event_type: string;
    asset_type?: string;
    asset_id?: string;
    query_text?: string;
    results_count?: number;
  }, simulateGroups?: string[] | null): Promise<{ status: string }> {
    return apiFetch(
      "/api/v1/portal/events",
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
      simulateGroups
    );
  },
  /** Submits a conditional access request for a discoverable workspace or dashboard. */
  submitAccessRequest(
    assetType: "workspace" | "dashboard",
    assetId: string,
    justification: string
  ): Promise<AccessRequestOut> {
    return apiFetch<AccessRequestOut>("/api/v1/portal/access-requests", {
      method: "POST",
      body: JSON.stringify({
        asset_type: assetType,
        asset_id: assetId,
        justification,
      }),
    });
  },
  /** Fetches aggregated portal utilization analytics for the specified rolling window (admin only). */
  getAnalytics(days = 30): Promise<UtilizationAnalytics> {
    return apiFetch<UtilizationAnalytics>(`/api/v1/admin/analytics?days=${days}`);
  },
  /** Enqueues a utilization telemetry snapshot into the Databricks outbox (`user_data.pending_sync`). */
  syncUtilization(): Promise<{
    sync_id: string;
    status: string;
    queued_at: string;
    pending_queue_depth: number;
    target_table: string;
  }> {
    return apiFetch("/api/v1/admin/sync-utilization", { method: "POST" });
  },
  /** Triggers Power BI metadata and permission reconciliation (admin only). */
  triggerPbiSync(): Promise<{
    sync_mode: string;
    workspaces_checked: number;
    dashboards_updated: number;
    permissions_verified: number;
    timestamp: string;
  }> {
    return apiFetch("/api/v1/admin/pbi-sync", { method: "POST" });
  },
  /** Creates or updates a Power BI workspace entry in the portal catalog (admin only). */
  saveWorkspace(payload: Record<string, unknown>, workspaceId?: string): Promise<WorkspaceOut> {
    const url = workspaceId
      ? `/api/v1/admin/workspaces/${encodeURIComponent(workspaceId)}`
      : "/api/v1/admin/workspaces";
    return apiFetch<WorkspaceOut>(url, {
      method: workspaceId ? "PUT" : "POST",
      body: JSON.stringify(payload),
    });
  },
  /** Deletes a Power BI workspace from the portal catalog (admin only). */
  deleteWorkspace(workspaceId: string): Promise<{ status: string }> {
    return apiFetch(`/api/v1/admin/workspaces/${encodeURIComponent(workspaceId)}`, {
      method: "DELETE",
    });
  },
  /** Creates or updates a Power BI dashboard entry in the portal catalog (admin only). */
  saveDashboard(payload: Record<string, unknown>, dashboardId?: string): Promise<DashboardOut> {
    const url = dashboardId
      ? `/api/v1/admin/dashboards/${encodeURIComponent(dashboardId)}`
      : "/api/v1/admin/dashboards";
    return apiFetch<DashboardOut>(url, {
      method: dashboardId ? "PUT" : "POST",
      body: JSON.stringify(payload),
    });
  },
  /** Deletes a Power BI dashboard from the portal catalog (admin only). */
  deleteDashboard(dashboardId: string): Promise<{ status: string }> {
    return apiFetch(`/api/v1/admin/dashboards/${encodeURIComponent(dashboardId)}`, {
      method: "DELETE",
    });
  },
  /** Publishes a new catalog announcement targeted to specific Entra groups (admin only). */
  createAnnouncement(payload: {
    title: string;
    body: string;
    category: string;
    target_groups: string[];
  }): Promise<AnnouncementOut> {
    return apiFetch("/api/v1/admin/announcements", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  /** Deletes a catalog announcement by ID (admin only). */
  deleteAnnouncement(id: string): Promise<{ status: string }> {
    return apiFetch(`/api/v1/admin/announcements/${encodeURIComponent(id)}`, {
      method: "DELETE",
    });
  },
  /** Lists all user-submitted conditional access requests (admin only). */
  listAllAccessRequests(): Promise<AccessRequestOut[]> {
    return apiFetch("/api/v1/admin/access-requests");
  },
  /** Approves or rejects a pending conditional access request, optionally granting an Entra group (admin only). */
  resolveAccessRequest(
    requestId: string,
    status: "approved" | "rejected",
    grantGroup?: string
  ): Promise<AccessRequestOut> {
    return apiFetch(`/api/v1/admin/access-requests/${encodeURIComponent(requestId)}`, {
      method: "PUT",
      body: JSON.stringify({ status, grant_group: grantGroup || null }),
    });
  },
  /** Lists versioned company brand profiles (brand_administrator or admin). */
  listBrandProfiles(): Promise<BrandVersion[]> {
    return apiFetch<BrandVersion[]>("/api/v1/admin/brand/profiles");
  },
  /** Validates candidate brand tokens and WCAG 2.1 AA contrast without persisting. */
  previewBrandProfile(payload: Record<string, unknown>): Promise<BrandPreviewResponse> {
    return apiFetch<BrandPreviewResponse>("/api/v1/admin/brand/preview", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  /** Publishes a new active company brand profile version. */
  publishBrandProfile(payload: Record<string, unknown>): Promise<BrandProfile> {
    return apiFetch<BrandProfile>("/api/v1/admin/brand/publish", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  /** Restores a prior brand profile version as a new active version. */
  restoreBrandProfile(version: number): Promise<BrandProfile> {
    return apiFetch<BrandProfile>(`/api/v1/admin/brand/restore/${version}`, {
      method: "POST",
    });
  },
  /** Resets company branding to editorial defaults. */
  resetBrandProfile(): Promise<BrandProfile> {
    return apiFetch<BrandProfile>("/api/v1/admin/brand/reset", {
      method: "POST",
    });
  },
  /** Uploads a validated PNG/JPEG/WEBP company logo with localized alt text. */
  uploadBrandLogo(
    file: File,
    altEn: string,
    altFr: string
  ): Promise<{ asset_id: string; logo_url: string; content_type: string; size_bytes: number; alt_en: string; alt_fr: string }> {
    const form = new FormData();
    form.append("file", file);
    form.append("alt_en", altEn);
    form.append("alt_fr", altFr);
    return apiFetch("/api/v1/admin/brand/logo", {
      method: "POST",
      body: form,
    });
  },
};
