import React, { useEffect, useState } from "react";
import { adminApi, customerApi, DEFAULT_PUBLIC_WEBSITE_ID } from "./api";

const ALLOWED_EMAIL_DOMAINS = [
  "gmail.com",
  "yahoo.com",
  "yahoo.in",
  "hotmail.com",
  "hotmail.co.uk",
];
const STRICT_EMAIL_REGEX =
  /^[a-zA-Z0-9](?:[a-zA-Z0-9._%+-]{0,62}[a-zA-Z0-9])?@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+$/;
const UNSUPPORTED_PROVIDER_MSG = "Please use a Gmail, Yahoo, or Hotmail email address.";

function validateCustomerEmail(rawEmail) {
  const cleaned = (rawEmail || "").trim();
  if (!cleaned || cleaned.includes("..") || !STRICT_EMAIL_REGEX.test(cleaned)) {
    return { valid: false, error: "Please enter a valid email address." };
  }
  const parts = cleaned.split("@");
  const domain = parts[1].toLowerCase();
  if (!ALLOWED_EMAIL_DOMAINS.includes(domain)) {
    return { valid: false, error: UNSUPPORTED_PROVIDER_MSG };
  }
  return { valid: true, email: `${parts[0].toLowerCase()}@${domain}` };
}

function getOrCreateVisitorId(pubId) {
  const key = `gc_visitor_id_${pubId}`;
  let vid = localStorage.getItem(key);
  if (!vid) {
    vid = `vis_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`;
    localStorage.setItem(key, vid);
  }
  return vid;
}

function isAdminRoute() {
  const params = new URLSearchParams(window.location.search);
  return params.get("admin") === "1" || window.location.hash.startsWith("#/admin");
}

function CustomerChatExperience() {
  const params = new URLSearchParams(window.location.search);
  const publicWebsiteId = params.get("website_id") || DEFAULT_PUBLIC_WEBSITE_ID;

  const [email, setEmail] = useState(() => localStorage.getItem(`gc_email_${publicWebsiteId}`) || "");
  const [sessionToken, setSessionToken] = useState("");
  const [sessionId, setSessionId] = useState("");
  const [conversations, setConversations] = useState([]);
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function identifyAndEnter(e) {
    e.preventDefault();
    const check = validateCustomerEmail(email);
    if (!check.valid) {
      setError(check.error);
      return;
    }
    const trimmed = check.email;
    setEmail(trimmed);
    setBusy(true);
    setError("");
    try {
      const visitorId = getOrCreateVisitorId(publicWebsiteId);
      const res = await customerApi.initSession({
        publicWebsiteId,
        email: trimmed,
        visitorId,
      });
      localStorage.setItem(`gc_email_${publicWebsiteId}`, trimmed);
      setSessionToken(res.session_token);
      setSessionId(res.session_id);
      const convRes = await customerApi.listConversations(res.session_token);
      setConversations(convRes.conversations || []);
      setMessages([]);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function startNewConversation() {
    setBusy(true);
    setError("");
    try {
      const visitorId = getOrCreateVisitorId(publicWebsiteId);
      const res = await customerApi.initSession({
        publicWebsiteId,
        email: email.trim().toLowerCase(),
        visitorId,
      });
      setSessionToken(res.session_token);
      setSessionId(res.session_id);
      setMessages([]);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function openConversation(targetSessionId) {
    setBusy(true);
    setError("");
    try {
      const hist = await customerApi.getHistory(targetSessionId, sessionToken);
      setSessionId(targetSessionId);
      setMessages(hist.messages || []);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleSend(e) {
    e.preventDefault();
    const text = input.trim();
    if (!text || !sessionToken || busy) return;
    setInput("");
    setMessages((prev) => [...prev, { role: "user", content: text }]);
    setBusy(true);
    setError("");
    try {
      const res = await customerApi.sendMessage(text, sessionToken);
      setMessages((prev) => [...prev, { role: "assistant", content: res.answer }]);
      const convRes = await customerApi.listConversations(sessionToken);
      setConversations(convRes.conversations || []);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  if (!sessionToken) {
    return (
      <div className="gc-auth-wrap">
        <div className="gc-card gc-auth-card">
          <h1>Start a Conversation</h1>
          <p className="gc-muted">Enter your email address to chat with our AI assistant or continue a previous conversation.</p>
          {error && <div className="gc-alert gc-alert-error">{error}</div>}
          <form onSubmit={identifyAndEnter} className="gc-form">
            <input
              type="email"
              required
              placeholder="you@example.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
            <button type="submit" className="gc-btn" disabled={busy}>
              {busy ? "Continuing..." : "Continue to Chat"}
            </button>
          </form>
        </div>
      </div>
    );
  }

  return (
    <div className="gc-layout">
      <aside className="gc-sidebar">
        <div className="gc-brand">AI Support Chat</div>
        <div className="gc-user">{email}</div>
        <button className="gc-btn" onClick={startNewConversation} disabled={busy}>
          + New Conversation
        </button>
        <div className="gc-nav" style={{ marginTop: "0.75rem" }}>
          <div className="gc-muted" style={{ fontSize: "0.8rem", marginBottom: "0.25rem" }}>Previous Conversations</div>
          {conversations.length === 0 ? (
            <div className="gc-muted" style={{ fontSize: "0.85rem" }}>No previous conversations yet.</div>
          ) : (
            conversations.map((c) => (
              <button
                key={c.session_id}
                className={c.session_id === sessionId ? "active" : ""}
                onClick={() => openConversation(c.session_id)}
              >
                {c.title || c.preview || "Conversation"}
              </button>
            ))
          )}
        </div>
        <button
          className="gc-btn gc-btn-outline"
          onClick={() => {
            setSessionToken("");
            setMessages([]);
          }}
        >
          Switch Email
        </button>
      </aside>

      <main className="gc-main" style={{ display: "flex", flexDirection: "column", height: "100vh" }}>
        {error && <div className="gc-alert gc-alert-error">{error}</div>}
        <div style={{ flex: 1, overflowY: "auto", paddingBottom: "1rem" }}>
          {messages.length === 0 ? (
            <div className="gc-card">
              <p className="gc-muted">Ask a question below to start your conversation.</p>
            </div>
          ) : (
            messages.map((m, idx) => (
              <div
                key={idx}
                className="gc-card"
                style={{
                  background: m.role === "user" ? "#eef2ff" : "#ffffff",
                  marginBottom: "0.75rem",
                }}
              >
                <div className="gc-muted" style={{ fontSize: "0.75rem", marginBottom: "0.25rem" }}>
                  {m.role === "user" ? "You" : "AI Assistant"}
                </div>
                <div style={{ whiteSpace: "pre-wrap" }}>{m.content}</div>
              </div>
            ))
          )}
        </div>
        <form onSubmit={handleSend} style={{ display: "flex", gap: "0.5rem" }}>
          <input
            style={{ flex: 1, padding: "0.7rem", borderRadius: "8px", border: "1px solid var(--border)" }}
            placeholder="Type your message..."
            value={input}
            onChange={(e) => setInput(e.target.value)}
            disabled={busy}
          />
          <button type="submit" className="gc-btn" disabled={busy || !input.trim()}>
            Send
          </button>
        </form>
      </main>
    </div>
  );
}

function InternalAdminDashboard() {
  const [adminKey, setAdminKey] = useState("");
  const [authenticated, setAuthenticated] = useState(false);
  const [websites, setWebsites] = useState([]);
  const [selectedSite, setSelectedSite] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [statusMsg, setStatusMsg] = useState("");

  async function loadOverview(keyToUse) {
    const k = keyToUse ?? adminKey;
    setBusy(true);
    setError("");
    try {
      const data = await adminApi.overview(k);
      const list = data.websites || [];
      setWebsites(list);
      setAuthenticated(true);
      if (list.length > 0) {
        const current = selectedSite ? list.find((w) => w.id === selectedSite.id) || list[0] : list[0];
        setSelectedSite(current);
      }
    } catch (err) {
      setAuthenticated(false);
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleAdminLogin(e) {
    e.preventDefault();
    if (!adminKey.trim()) return;
    await loadOverview(adminKey.trim());
  }

  async function handleSyncNow(siteId) {
    setBusy(true);
    setStatusMsg("");
    setError("");
    try {
      await adminApi.triggerSync(siteId, adminKey);
      setStatusMsg("Manual sync scheduled.");
      await loadOverview(adminKey);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleToggleSync(siteId, enabled) {
    setBusy(true);
    setStatusMsg("");
    setError("");
    try {
      await adminApi.updateSyncSettings(siteId, enabled, adminKey);
      setStatusMsg(`Weekly sync ${enabled ? "enabled" : "disabled"}.`);
      await loadOverview(adminKey);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  if (!authenticated) {
    return (
      <div className="gc-auth-wrap">
        <div className="gc-card gc-auth-card">
          <h1>Internal Admin Dashboard</h1>
          <p className="gc-muted">Authorized administrators only. Enter your Admin API Key.</p>
          {error && <div className="gc-alert gc-alert-error">{error}</div>}
          <form onSubmit={handleAdminLogin} className="gc-form">
            <input
              type="password"
              required
              placeholder="X-Admin-Api-Key"
              value={adminKey}
              onChange={(e) => setAdminKey(e.target.value)}
            />
            <button type="submit" className="gc-btn" disabled={busy}>
              {busy ? "Verifying..." : "Sign In as Admin"}
            </button>
          </form>
        </div>
      </div>
    );
  }

  return (
    <div className="gc-layout">
      <aside className="gc-sidebar">
        <div className="gc-brand">Internal Admin</div>
        <div className="gc-user">{websites.length} Tenants</div>
        <button className="gc-btn gc-btn-outline" onClick={() => loadOverview(adminKey)} disabled={busy}>
          Refresh All
        </button>
        <button
          className="gc-btn gc-btn-outline"
          onClick={() => {
            setAuthenticated(false);
            setAdminKey("");
            setWebsites([]);
          }}
        >
          Lock Admin
        </button>
      </aside>

      <main className="gc-main">
        <h2>Tenant Knowledge & Weekly Sync Operations</h2>
        {statusMsg && <div className="gc-alert">{statusMsg}</div>}
        {error && <div className="gc-alert gc-alert-error">{error}</div>}

        <div className="gc-table-wrap">
          <table className="gc-table">
            <thead>
              <tr>
                <th>Website</th>
                <th>Public ID</th>
                <th>Indexed Chunks</th>
                <th>Indexed Pages</th>
                <th>Weekly Sync</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {websites.map((w) => (
                <tr key={w.id} onClick={() => setSelectedSite(w)} style={{ cursor: "pointer" }}>
                  <td>{w.website_name}</td>
                  <td><code>{w.public_website_id}</code></td>
                  <td>{w.total_chunks}</td>
                  <td>{w.total_pages}</td>
                  <td>{w.sync_enabled ? "Enabled (7d)" : "Disabled"}</td>
                  <td>{w.sync_status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {selectedSite && (
          <div className="gc-card" style={{ marginTop: "1.25rem" }}>
            <div className="gc-row-between">
              <h3>{selectedSite.website_name} ({selectedSite.domain})</h3>
              <div style={{ display: "flex", gap: "0.5rem" }}>
                <button
                  className="gc-btn gc-btn-outline"
                  disabled={busy}
                  onClick={() => handleToggleSync(selectedSite.id, !selectedSite.sync_enabled)}
                >
                  {selectedSite.sync_enabled ? "Disable Weekly Sync" : "Enable Weekly Sync"}
                </button>
                <button className="gc-btn" disabled={busy} onClick={() => handleSyncNow(selectedSite.id)}>
                  Sync Now
                </button>
              </div>
            </div>

            <div className="gc-grid">
              <div className="gc-stat"><span>Indexed Chunks</span><strong>{selectedSite.total_chunks}</strong></div>
              <div className="gc-stat"><span>Indexed Pages / URLs</span><strong>{selectedSite.total_pages}</strong></div>
              <div className="gc-stat"><span>Weekly Sync</span><strong>{selectedSite.sync_enabled ? "Enabled" : "Disabled"}</strong></div>
              <div className="gc-stat"><span>Last Successful Sync</span><strong>{selectedSite.last_synced_at ? new Date(selectedSite.last_synced_at).toLocaleString() : "Never"}</strong></div>
              <div className="gc-stat"><span>Next Scheduled Sync</span><strong>{selectedSite.next_sync_at ? new Date(selectedSite.next_sync_at).toLocaleString() : "Not scheduled"}</strong></div>
            </div>

            {selectedSite.last_sync_summary && (
              <div className="gc-grid">
                <div className="gc-stat"><span>Pages Checked</span><strong>{selectedSite.last_sync_summary.pages_checked ?? 0}</strong></div>
                <div className="gc-stat"><span>Pages Updated</span><strong>{selectedSite.last_sync_summary.pages_updated ?? 0}</strong></div>
                <div className="gc-stat"><span>Pages Unchanged</span><strong>{selectedSite.last_sync_summary.pages_unchanged ?? 0}</strong></div>
                <div className="gc-stat"><span>Pages Deleted</span><strong>{selectedSite.last_sync_summary.pages_deleted ?? 0}</strong></div>
                <div className="gc-stat"><span>Pages Failed</span><strong>{selectedSite.last_sync_summary.pages_failed ?? 0}</strong></div>
              </div>
            )}
            {selectedSite.last_sync_summary?.error_summary && (
              <div className="gc-alert gc-alert-error">Last Sync Error: {selectedSite.last_sync_summary.error_summary}</div>
            )}

            <h4>Recent Crawl History</h4>
            <div className="gc-table-wrap">
              <table className="gc-table">
                <thead>
                  <tr>
                    <th>Status</th>
                    <th>Discovered</th>
                    <th>Crawled</th>
                    <th>Failed</th>
                    <th>Chunks</th>
                    <th>Completed</th>
                  </tr>
                </thead>
                <tbody>
                  {(selectedSite.recent_crawls || []).map((c) => (
                    <tr key={c.id}>
                      <td>{c.status}</td>
                      <td>{c.pages_discovered}</td>
                      <td>{c.pages_crawled}</td>
                      <td>{c.pages_failed}</td>
                      <td>{c.total_chunks}</td>
                      <td>{c.completed_at ? new Date(c.completed_at).toLocaleString() : "-"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}

export default function App() {
  const [adminMode, setAdminMode] = useState(isAdminRoute);

  useEffect(() => {
    const onHash = () => setAdminMode(isAdminRoute());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  return adminMode ? <InternalAdminDashboard /> : <CustomerChatExperience />;
}
