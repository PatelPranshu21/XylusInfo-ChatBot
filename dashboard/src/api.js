const API_BASE = import.meta.env.VITE_API_BASE_URL || "http://localhost:8001";
export const DEFAULT_PUBLIC_WEBSITE_ID =
  import.meta.env.VITE_PUBLIC_WEBSITE_ID || "pub_ab96f89a215b14f5fc6b03e9";

async function jsonFetch(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (${res.status})`);
  }
  return data;
}

// Customer email-based conversation APIs (existing secure visitor JWT flow)
export const customerApi = {
  initSession: ({ publicWebsiteId, email, visitorId, sessionId }) =>
    jsonFetch("/api/widget/session", {
      method: "POST",
      body: JSON.stringify({
        public_website_id: publicWebsiteId,
        email: email,
        visitor_id: visitorId,
        session_id: sessionId || undefined,
      }),
    }),
  listConversations: (sessionToken) =>
    jsonFetch("/api/chat/conversations", {
      headers: { Authorization: `Bearer ${sessionToken}` },
    }),
  getHistory: (sessionId, sessionToken) =>
    jsonFetch(`/api/chat/history/${encodeURIComponent(sessionId)}`, {
      headers: { Authorization: `Bearer ${sessionToken}` },
    }),
  sendMessage: (message, sessionToken) =>
    jsonFetch("/api/chat/message", {
      method: "POST",
      body: JSON.stringify({ message, session_token: sessionToken }),
    }),
};

// Internal Admin-Only APIs (strictly requires X-Admin-Api-Key, never accessible to ordinary customers)
export const adminApi = {
  overview: (adminKey) =>
    jsonFetch("/api/customers/admin/overview", {
      headers: { "X-Admin-Api-Key": adminKey },
    }),
  triggerSync: (websiteId, adminKey) =>
    jsonFetch(`/api/customers/admin/websites/${encodeURIComponent(websiteId)}/sync`, {
      method: "POST",
      headers: { "X-Admin-Api-Key": adminKey },
    }),
  updateSyncSettings: (websiteId, syncEnabled, adminKey) =>
    jsonFetch(`/api/customers/admin/websites/${encodeURIComponent(websiteId)}/sync-settings`, {
      method: "PUT",
      headers: { "X-Admin-Api-Key": adminKey },
      body: JSON.stringify({ sync_enabled: syncEnabled, sync_interval_hours: 168 }),
    }),
};
