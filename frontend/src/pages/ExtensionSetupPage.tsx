import React, { useEffect, useState } from "react";
import { Chrome, Copy, Link2, RefreshCw, ShieldCheck, Unlink } from "lucide-react";
import { api } from "../services/api";

interface ExtensionSetupPageProps {
  user: any;
}

function fmtLocal(iso: string | undefined): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

export const ExtensionSetupPage: React.FC<ExtensionSetupPageProps> = ({ user }) => {
  const [statusData, setStatusData] = useState<any | null>(null);
  const [handoff, setHandoff] = useState<any | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const [confirmDisconnect, setConfirmDisconnect] = useState(false);
  const [error, setError] = useState("");

  async function loadStatus() {
    setLoading(true);
    setError("");
    try {
      setStatusData(await api.getExtensionStatus());
    } catch (e: any) {
      setError(e?.message || "Could not load extension status.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadStatus();
  }, []);

  async function handleRequestCode() {
    setBusy(true);
    setError("");
    setCopied(false);
    try {
      const res = await api.requestExtensionConnect();
      setHandoff(res);
    } catch (e: any) {
      setError(e?.message || "Failed to generate connection code.");
    } finally {
      setBusy(false);
    }
  }

  async function handleDisconnect() {
    setBusy(true);
    setError("");
    try {
      const res = await api.disconnectExtension(statusData?.active_session?.session_id);
      setStatusData(res);
      setHandoff(null);
      setConfirmDisconnect(false);
    } catch (e: any) {
      setError(e?.message || "Failed to disconnect extension.");
    } finally {
      setBusy(false);
    }
  }

  async function handleCopy() {
    if (!handoff?.handoff_code) return;
    try {
      await navigator.clipboard.writeText(handoff.handoff_code);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  const connStatus = statusData?.connection_status || "NOT_CONNECTED";
  const active = statusData?.active_session;
  const badgeStyle: React.CSSProperties =
    connStatus === "CONNECTED"
      ? { background: "#dcfce7", color: "#166534", border: "1px solid #86efac" }
      : connStatus === "EXPIRED"
        ? { background: "#fef2f2", color: "#991b1b", border: "1px solid #fecaca" }
        : { background: "#f1f5f9", color: "#334155", border: "1px solid #cbd5e1" };

  return (
    <div style={{ maxWidth: 880, margin: "0 auto", display: "grid", gap: 16 }}>
      <div className="card" style={{ padding: 24 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <Chrome size={24} color="#1d4ed8" />
            <div>
              <h2 style={{ margin: 0 }}>Chrome Extension Setup &amp; Connection</h2>
              <div style={{ fontSize: 13, color: "#475569" }}>
                Signed-in account: <strong>{user?.full_name || user?.username}</strong> ({user?.email})
              </div>
            </div>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <span style={{ ...badgeStyle, padding: "5px 12px", borderRadius: 999, fontSize: 12, fontWeight: 700 }}>
              {connStatus}
            </span>
            <button
              type="button"
              onClick={loadStatus}
              disabled={loading}
              style={{ padding: "6px 10px", background: "#f8fafc", border: "1px solid #cbd5e1", borderRadius: 6, cursor: "pointer", display: "inline-flex", alignItems: "center", gap: 4, fontSize: 12 }}
            >
              <RefreshCw size={13} /> Refresh
            </button>
          </div>
        </div>

        {error && (
          <div role="alert" style={{ marginTop: 12, padding: 10, borderRadius: 8, background: "#fef2f2", border: "1px solid #fecaca", color: "#991b1b", fontSize: 13 }}>
            {error}
          </div>
        )}

        <div style={{ marginTop: 16, padding: 14, background: "#f8fafc", borderRadius: 8, border: "1px solid #e2e8f0", fontSize: 13 }}>
          {active ? (
            <div style={{ display: "grid", gap: 4 }}>
              <div><strong>Session ID:</strong> <code>{active.session_id}</code></div>
              <div><strong>Browser:</strong> {active.browser_info || "Chrome Extension"}</div>
              <div><strong>Last Successful Connection:</strong> {fmtLocal(active.last_seen)}</div>
              <div><strong>Expires:</strong> {fmtLocal(active.expires_at)}</div>
            </div>
          ) : (
            <div style={{ color: "#475569" }}>
              No active Chrome extension connection. Generate a one-time connection code below and paste it into the extension side panel.
            </div>
          )}
        </div>

        <div style={{ marginTop: 16, display: "flex", gap: 10, flexWrap: "wrap" }}>
          <button
            type="button"
            onClick={handleRequestCode}
            disabled={busy}
            style={{ padding: "10px 18px", background: "#1d4ed8", color: "#fff", border: "none", borderRadius: 8, fontWeight: 600, cursor: "pointer", display: "inline-flex", alignItems: "center", gap: 6 }}
          >
            <Link2 size={15} /> {connStatus === "CONNECTED" ? "Reconnect Extension" : "Connect Extension"}
          </button>

          {connStatus === "CONNECTED" && !confirmDisconnect && (
            <button
              type="button"
              onClick={() => setConfirmDisconnect(true)}
              disabled={busy}
              style={{ padding: "10px 16px", background: "#fff", color: "#b91c1c", border: "1px solid #fca5a5", borderRadius: 8, fontWeight: 600, cursor: "pointer", display: "inline-flex", alignItems: "center", gap: 6 }}
            >
              <Unlink size={15} /> Disconnect
            </button>
          )}

          {confirmDisconnect && (
            <div style={{ display: "inline-flex", alignItems: "center", gap: 8, padding: "6px 10px", background: "#fef2f2", border: "1px solid #fecaca", borderRadius: 8 }}>
              <span style={{ fontSize: 12, color: "#991b1b" }}>Revoke extension access?</span>
              <button type="button" onClick={handleDisconnect} disabled={busy} style={{ padding: "5px 10px", background: "#dc2626", color: "#fff", border: "none", borderRadius: 6, fontSize: 12, cursor: "pointer" }}>
                Confirm Disconnect
              </button>
              <button type="button" onClick={() => setConfirmDisconnect(false)} style={{ padding: "5px 10px", background: "#fff", border: "1px solid #cbd5e1", borderRadius: 6, fontSize: 12, cursor: "pointer" }}>
                Cancel
              </button>
            </div>
          )}
        </div>

        {handoff && (
          <div style={{ marginTop: 16, padding: 14, borderRadius: 8, background: "#eff6ff", border: "1px solid #bfdbfe" }}>
            <div style={{ fontWeight: 700, fontSize: 13, color: "#1e40af" }}>
              Single-Use Connection Code (expires in 5 minutes)
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 8, flexWrap: "wrap" }}>
              <code style={{ padding: "8px 12px", background: "#fff", border: "1px solid #93c5fd", borderRadius: 6, fontSize: 13, fontWeight: 700 }}>
                {handoff.handoff_code}
              </code>
              <button type="button" onClick={handleCopy} style={{ padding: "7px 12px", background: "#1d4ed8", color: "#fff", border: "none", borderRadius: 6, fontSize: 12, cursor: "pointer", display: "inline-flex", alignItems: "center", gap: 4 }}>
                <Copy size={13} /> {copied ? "Copied!" : "Copy Code"}
              </button>
            </div>
            <div style={{ fontSize: 12, color: "#334155", marginTop: 6 }}>
              Paste this code into the <strong>Account Connection</strong> box in the Smart Job Autopilot Chrome extension side panel, then click <strong>Connect</strong>.
            </div>
          </div>
        )}
      </div>

      <div className="card" style={{ padding: 24 }}>
        <h3 style={{ marginTop: 0, display: "flex", alignItems: "center", gap: 8 }}>
          <ShieldCheck size={18} color="#15803d" /> Local Developer Installation (Chrome Load Unpacked)
        </h3>
        <p style={{ fontSize: 13, color: "#475569", marginTop: 0 }}>
          Smart Job Autopilot (Waiter) v3.0 is loaded locally in Developer Mode (not published to the Chrome Web Store).
        </p>
        <ol style={{ margin: 0, paddingLeft: 20, fontSize: 13, lineHeight: 1.8, color: "#1e293b" }}>
          <li>Open <code>chrome://extensions</code> in Google Chrome.</li>
          <li>Enable <strong>Developer mode</strong> (toggle in the top-right corner).</li>
          <li>Click <strong>Load unpacked</strong> and select the repository directory: <code>chrome-extension/</code> (<code>D:\shubham\AiDevopsAgent\extensioncrome\chrome-extension</code>).</li>
          <li>Click the puzzle-piece Extensions icon in Chrome&apos;s toolbar and <strong>Pin</strong> <em>Smart Job Autopilot (Waiter)</em>.</li>
          <li>Click the pinned icon to open the side panel, paste your single-use code above, and click <strong>Connect</strong>.</li>
        </ol>

        <h4 style={{ marginBottom: 6, marginTop: 18 }}>Troubleshooting</h4>
        <ul style={{ margin: 0, paddingLeft: 20, fontSize: 13, color: "#475569", lineHeight: 1.7 }}>
          <li><strong>Backend unavailable:</strong> Confirm FastAPI is running on <code>http://127.0.0.1:8765</code>.</li>
          <li><strong>Code expired or already used:</strong> Codes expire after 5 minutes and are single-use — click <strong>Connect Extension</strong> again.</li>
          <li><strong>Disconnected / Expired session:</strong> Click <strong>Reconnect Extension</strong> to issue a fresh code.</li>
        </ul>
      </div>
    </div>
  );
};
