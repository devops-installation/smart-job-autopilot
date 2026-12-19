import { useEffect, useState } from "react";
import { Play, RefreshCw, Square } from "lucide-react";
import { api } from "../services/api";
import type { BrowserHealthResponse, EventItem } from "../types";

export function AutomationPage({
  status,
  wsEvents,
  onRefresh,
}: {
  status: Record<string, any>;
  wsEvents: Array<{ event: string; message?: string; timestamp?: string }>;
  onRefresh: () => void;
}) {
  const [browserHealth, setBrowserHealth] = useState<BrowserHealthResponse | null>(null);
  const [events, setEvents] = useState<EventItem[]>([]);
  const [naukriKeywords, setNaukriKeywords] = useState("Cloud Engineer, DevOps Engineer, AWS, Azure, GCP, Kubernetes, SRE");
  const [naukriLocations, setNaukriLocations] = useState("Mumbai, Navi Mumbai, Thane, Pune, Remote");
  const [busyMsg, setBusyMsg] = useState("");

  async function loadHealthAndEvents() {
    const [bh, ev] = await Promise.all([api.getBrowserHealth(), api.getEvents(50)]);
    setBrowserHealth(bh);
    setEvents(ev.items);
  }

  useEffect(() => {
    loadHealthAndEvents();
  }, [wsEvents.length]);

  const detected = Number(status?.questions_detected || 0);
  const verified = Number(status?.fields_verified || 0);
  const pct = detected > 0 ? Math.min(100, Math.round((verified / detected) * 100)) : 0;

  async function triggerFillActivePortal() {
    setBusyMsg("Running unified Playwright CDP fill on active portal tab...");
    try {
      const res = await api.fillActivePortal("chatgpt", true);
      setBusyMsg(
        res.status === "error"
          ? `Error: ${res.message}`
          : `[${res.platform}] Verified ${res.filled_count}/${res.questions_detected} (Semi-Auto Submit highlighted green).`
      );
      onRefresh();
    } catch (e: any) {
      setBusyMsg(`Failed: ${e.message}`);
    }
  }

  async function triggerNaukriSafeBatch() {
    setBusyMsg("Starting Naukri safe batch (max_jobs=2)...");
    await api.startNaukriBatch({
      keywords: naukriKeywords,
      locations: naukriLocations,
      experience: "6",
      freshness: "1",
      work_mode: "Hybrid",
      max_jobs: 2,
      semi_auto: true,
    });
    onRefresh();
  }

  async function stopAll() {
    await api.stopAllAutomation();
    setBusyMsg("Stop signal sent.");
    onRefresh();
  }

  return (
    <div>
      <div className="section-head">
        <div>
          <h1 style={{ margin: 0, fontSize: 22 }}>Live Automation Center</h1>
          <div style={{ fontSize: 13, color: "#64748b", marginTop: 3 }}>
            Monitor Chrome CDP tabs, extension telemetry, Playwright execution, and ChatGPT responses in real time.
          </div>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <button className="btn btn-outline btn-sm" onClick={loadHealthAndEvents}><RefreshCw size={14} /> Refresh Health</button>
          <button className="btn btn-danger btn-sm" onClick={stopAll}><Square size={14} /> Stop Automation</button>
        </div>
      </div>

      <div className="kpi-grid">
        <div className="card">
          <div className="kpi-label">Chrome CDP (:9222)</div>
          <div className="kpi-value" style={{ fontSize: 20, color: browserHealth?.connected ? "#059669" : "#dc2626" }}>
            {browserHealth?.connected ? "Connected" : "Disconnected"}
          </div>
          <div className="kpi-sub">{browserHealth?.tab_count || 0} open HTTP browser tabs</div>
        </div>
        <div className="card">
          <div className="kpi-label">AI Tab (ChatGPT / Gemini)</div>
          <div className="kpi-value" style={{ fontSize: 20, color: browserHealth?.ai_tab_ready ? "#059669" : "#d97706" }}>
            {browserHealth?.ai_tab_ready ? "Available" : "Open Tab Needed"}
          </div>
          <div className="kpi-sub">Single-lock Request ID bridge</div>
        </div>
        <div className="card">
          <div className="kpi-label">Execution State</div>
          <div className="kpi-value" style={{ fontSize: 20 }}>{status?.step || "IDLE"}</div>
          <div className="kpi-sub">{status?.scope || "Scope: page"} · Turn #{status?.turn_number || 0}</div>
        </div>
        <div className="card">
          <div className="kpi-label">Field Verification</div>
          <div className="kpi-value" style={{ fontSize: 20, color: "#2563eb" }}>{verified} / {detected}</div>
          <div style={{ height: 6, background: "#e2e8f0", borderRadius: 999, marginTop: 8, overflow: "hidden" }}>
            <div style={{ width: `${pct}%`, height: "100%", background: "#2563eb" }} />
          </div>
        </div>
      </div>

      <div className="two-col">
        <div className="card">
          <h2 className="section-title" style={{ marginBottom: 12 }}>Controls &amp; Active Context</h2>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, fontSize: 12, background: "#f8fafc", padding: 12, borderRadius: 8, border: "1px solid #e2e8f0", marginBottom: 12 }}>
            <div><strong>Job:</strong> {status?.current_job || "-"}</div>
            <div><strong>Company:</strong> {status?.company || status?.current_company || "-"}</div>
            <div><strong>Question:</strong> {status?.current_question || status?.last_question || "-"}</div>
            <div><strong>Request ID:</strong> {status?.request_id || "-"}</div>
            <div><strong>Answer:</strong> {status?.generated_answer || status?.last_ai_answer || "-"}</div>
            <div><strong>Status:</strong> {status?.execution_status || "-"}</div>
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, marginBottom: 10 }}>
            <input className="input" value={naukriKeywords} onChange={(e) => setNaukriKeywords(e.target.value)} placeholder="Keywords" />
            <input className="input" value={naukriLocations} onChange={(e) => setNaukriLocations(e.target.value)} placeholder="Locations" />
          </div>

          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button className="btn btn-primary" onClick={triggerFillActivePortal}>
              <Play size={14} /> Auto-Fill Open Portal Tab (Semi-Auto)
            </button>
            <button className="btn btn-outline" onClick={triggerNaukriSafeBatch}>
              Start Naukri Safe Batch (Limit 2)
            </button>
          </div>
          {busyMsg && <div style={{ marginTop: 10, fontSize: 12, color: "#1e40af", fontWeight: 600 }}>{busyMsg}</div>}

          <h3 style={{ fontSize: 13, margin: "16px 0 6px" }}>Detected Browser Tabs ({browserHealth?.tabs?.length || 0})</h3>
          <div style={{ display: "flex", flexDirection: "column", gap: 4, maxHeight: 160, overflowY: "auto" }}>
            {(browserHealth?.tabs || []).map((t) => (
              <div key={t.id} style={{ fontSize: 11, padding: "5px 8px", background: "#f8fafc", border: "1px solid #e2e8f0", borderRadius: 6 }}>
                <strong>{t.title || t.url}</strong> — <span style={{ color: "#64748b" }}>{t.url}</span>
              </div>
            ))}
          </div>
        </div>

        <div className="card">
          <h2 className="section-title" style={{ marginBottom: 10 }}>Live Execution Stream &amp; Events</h2>
          <div className="terminal">
            {wsEvents.slice(0, 15).map((ev, idx) => (
              <div key={`ws-${idx}`} className="term-line" style={{ color: "#38bdf8" }}>
                [WS:{ev.event}] {ev.message || JSON.stringify(ev)}
              </div>
            ))}
            {(status?.logs || []).slice().reverse().map((ln: string, i: number) => (
              <div key={`wk-${i}`} className="term-line">{ln}</div>
            ))}
            {events.map((ev) => (
              <div key={ev.id} className="term-line">
                <span style={{ color: "#94a3b8" }}>{ev.created_at}</span> · <strong>{ev.event_type}</strong> — {ev.message}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
