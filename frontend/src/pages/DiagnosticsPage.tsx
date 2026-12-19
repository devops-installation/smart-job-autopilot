import { useEffect, useState } from "react";
import { Copy, Download, RefreshCw, Trash2, X } from "lucide-react";
import { api } from "../services/api";
import type {
  DiagnosticEvent,
  DiagnosticRun,
  DiagnosticsOverviewResponse,
  SnapshotDiagnostic,
} from "../types";

function statusPillClass(st: string): string {
  const s = (st || "").toLowerCase();
  if (["connected", "passed", "verified", "saved", "ok", "success", "captured"].includes(s)) return "ok";
  if (["degraded", "warning", "review_required", "retrying", "rerouted", "not tested", "unknown"].includes(s)) return "warn";
  return "err";
}

function describeDiagnosticEvent(evt: DiagnosticEvent) {
  const code = (evt.error_code || "").toUpperCase();
  let why = "Root cause under investigation from captured telemetry.";
  let next = evt.user_action_required || "Inspect technical details and retry safely.";
  if (code === "SNAPSHOT_TARGET_MISMATCH") {
    why = "Confirmed: Extension active tab was an AI Bridge or Control Room tab instead of the application portal tab.";
    next = evt.user_action_required || "Switch to the intended job application tab (e.g. Greenhouse/Naukri) and retry Snapshot.";
  } else if (code === "CONTENT_SCRIPT_MISSING" || code === "CONTENT_SCRIPT_UNAVAILABLE") {
    why = "Confirmed: Content script did not respond on the target tab (tab not reloaded after extension update or restricted frame).";
    next = evt.user_action_required || "Reload the portal tab once if reinjection failed, then retry.";
  } else if (code === "FIELD_VALUE_MISMATCH") {
    why = "Confirmed: Existing DOM value did not match the expected semantic category or candidate fact (e.g. location vs salary).";
    next = evt.user_action_required || "Review the field mapping and correct the value in the form before submitting.";
  } else if (code === "STALE_LOCATOR") {
    why = "Confirmed: Target DOM element changed or unmounted after initial extraction.";
    next = evt.user_action_required || "Re-scan the form to refresh DOM UIDs.";
  }
  return {
    what: evt.message || evt.event_name,
    where: `${evt.component || "backend"} · ${evt.portal || "portal"} · tab ${evt.tab_id || "-"} · field ${evt.field_id || evt.question_id || "-"}`,
    why,
    expected: evt.expected_value_safe || "Valid verified state",
    actual: evt.actual_value_safe || evt.status || evt.level,
    tried: evt.recovery_action ? `${evt.recovery_action} (${evt.recovery_result || "recorded"})` : "No automated recovery attempted",
    next,
  };
}

export function DiagnosticsPage({
  status,
  wsEvents,
  apiOffline,
}: {
  status: Record<string, any>;
  wsEvents: Array<{ event: string; message?: string; timestamp?: string }>;
  apiOffline: boolean;
}) {
  const [overview, setOverview] = useState<DiagnosticsOverviewResponse | null>(null);
  const [runs, setRuns] = useState<DiagnosticRun[]>([]);
  const [events, setEvents] = useState<DiagnosticEvent[]>([]);
  const [snapshots, setSnapshots] = useState<SnapshotDiagnostic[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string>("");
  const [runTimeline, setRunTimeline] = useState<DiagnosticEvent[]>([]);
  const [selectedError, setSelectedError] = useState<DiagnosticEvent | null>(null);
  const [showTechDetails, setShowTechDetails] = useState(false);

  const [levelFilter, setLevelFilter] = useState("ALL");
  const [componentFilter, setComponentFilter] = useState("all");
  const [portalFilter, setPortalFilter] = useState("all");
  const [searchText, setSearchText] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [notice, setNotice] = useState("");

  async function loadAll() {
    try {
      const [ov, rns, evts, snaps] = await Promise.all([
        api.getDiagnosticsOverview(),
        api.getDiagnosticsRuns(25),
        api.getDiagnosticsEvents({
          level: levelFilter,
          component: componentFilter,
          portal: portalFilter,
          application_run_id: selectedRunId,
          search: searchText,
          date_from: dateFrom,
          date_to: dateTo,
          limit: 120,
        }),
        api.getDiagnosticsSnapshots(20),
      ]);
      setOverview(ov);
      setRuns(rns.items || []);
      setEvents(evts.items || []);
      setSnapshots(snaps.items || []);
    } catch (_) {
      // Preserve last known diagnostics when backend is offline
    }
  }

  useEffect(() => {
    loadAll();
  }, [wsEvents.length, levelFilter, componentFilter, portalFilter, selectedRunId, searchText, dateFrom, dateTo]);

  async function openRunTimeline(runId: string) {
    setSelectedRunId(runId);
    try {
      const res = await api.getDiagnosticsRunTimeline(runId);
      setRunTimeline(res.timeline || []);
    } catch (_) {}
  }

  async function handleExportJson() {
    try {
      const bundle = await api.exportDiagnosticsBundle();
      const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `sja_diagnostics_${Date.now()}.json`;
      a.click();
      URL.revokeObjectURL(url);
      setNotice("Diagnostic bundle exported.");
    } catch (e: any) {
      setNotice(`Export failed: ${e.message}`);
    }
  }

  async function handleCopyBundle() {
    try {
      const bundle = await api.exportDiagnosticsBundle();
      await navigator.clipboard.writeText(JSON.stringify(bundle, null, 2));
      setNotice("Diagnostic bundle copied to clipboard.");
    } catch (e: any) {
      setNotice(`Copy failed: ${e.message}`);
    }
  }

  async function handleClearLogs() {
    if (!window.confirm("Clear diagnostic logs and snapshot telemetry? Applications, candidate facts, and Q&A records will NOT be deleted.")) {
      return;
    }
    try {
      const res = await api.clearDiagnostics();
      setNotice(`Cleared ${res.deleted_events} diagnostic event(s).`);
      setSelectedRunId("");
      setRunTimeline([]);
      setSelectedError(null);
      loadAll();
    } catch (e: any) {
      setNotice(`Clear failed: ${e.message}`);
    }
  }

  const s = overview?.summary;
  const errorEvents = events.filter((e) => ["ERROR", "CRITICAL", "WARNING"].includes((e.level || "").toUpperCase()));
  const infoEvents = events.filter((e) => !["ERROR", "CRITICAL", "WARNING"].includes((e.level || "").toUpperCase()));

  return (
    <div>
      <div className="section-head">
        <div>
          <h1 style={{ margin: 0, fontSize: 22 }}>Control Room Diagnostics &amp; Observability</h1>
          <div style={{ fontSize: 13, color: "#64748b", marginTop: 3 }}>
            Correlated execution timelines, tab-handshake traces, field-mapping validation, and component health.
          </div>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button className="btn btn-outline btn-sm" onClick={loadAll}><RefreshCw size={14} /> Refresh</button>
          <button className="btn btn-outline btn-sm" onClick={handleExportJson}><Download size={14} /> Export JSON</button>
          <button className="btn btn-outline btn-sm" onClick={handleCopyBundle}><Copy size={14} /> Copy Bundle</button>
          <button className="btn btn-danger btn-sm" onClick={handleClearLogs}><Trash2 size={14} /> Clear Logs</button>
        </div>
      </div>

      {apiOffline && (
        <div className="card" style={{ marginBottom: 14, borderColor: "#fcd34d", background: "#fffbeb", color: "#92400e" }}>
          Backend offline: showing last known diagnostics (data may be stale until reconnected).
        </div>
      )}
      {notice && (
        <div className="card" style={{ marginBottom: 14, padding: 10, fontSize: 12, background: "#f8fafc" }}>
          {notice}
        </div>
      )}

      {/* A. Summary KPIs */}
      <div className="kpi-grid">
        <div className="card"><div className="kpi-label">Active Runs</div><div className="kpi-value">{s?.active_runs ?? 0}</div></div>
        <div className="card"><div className="kpi-label">Total Events</div><div className="kpi-value">{s?.total_events ?? 0}</div></div>
        <div className="card"><div className="kpi-label">Successful Ops</div><div className="kpi-value" style={{ color: "#059669" }}>{s?.successful_ops ?? 0}</div></div>
        <div className="card"><div className="kpi-label">Warnings</div><div className="kpi-value" style={{ color: "#d97706" }}>{s?.warnings ?? 0}</div></div>
        <div className="card"><div className="kpi-label">Errors</div><div className="kpi-value" style={{ color: "#dc2626" }}>{s?.errors ?? 0}</div></div>
        <div className="card"><div className="kpi-label">Critical</div><div className="kpi-value" style={{ color: "#991b1b" }}>{s?.critical_errors ?? 0}</div></div>
        <div className="card">
          <div className="kpi-label">Fields Verified</div>
          <div className="kpi-value" style={{ color: "#2563eb" }}>{s?.fields_verified ?? status?.fields_verified ?? 0}</div>
          <div className="kpi-sub">Detected: {s?.fields_detected ?? 0} · Filled: {s?.fields_filled ?? 0}</div>
        </div>
        <div className="card">
          <div className="kpi-label">Needs Review</div>
          <div className="kpi-value" style={{ color: "#d97706" }}>{s?.fields_requiring_review ?? status?.fields_requiring_review ?? 0}</div>
          <div className="kpi-sub">Submitted: {s?.application_submitted ? "Yes" : "No (Manual Gate)"}</div>
        </div>
      </div>

      {/* B. Component Health */}
      <div className="card" style={{ marginBottom: 16 }}>
        <h2 className="section-title" style={{ marginBottom: 10 }}>Component Health</h2>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(210px, 1fr))", gap: 10 }}>
          {(overview?.component_health || []).map((c) => (
            <div key={c.name} style={{ border: "1px solid #e2e8f0", borderRadius: 8, padding: 10, background: "#f8fafc" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
                <strong style={{ fontSize: 12 }}>{c.name}</strong>
                <span className={`pill ${statusPillClass(c.status)}`}>{c.status}</span>
              </div>
              <div style={{ fontSize: 11, color: "#64748b", marginTop: 4, wordBreak: "break-word" }}>{c.detail || "-"}</div>
            </div>
          ))}
        </div>
      </div>

      {/* C. Application Run Explorer + Correlated Timeline */}
      <div className="two-col" style={{ marginBottom: 16 }}>
        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
            <h2 className="section-title" style={{ margin: 0 }}>Application Runs</h2>
            {selectedRunId && (
              <button className="btn btn-outline btn-sm" onClick={() => { setSelectedRunId(""); setRunTimeline([]); }}>Clear Run Filter</button>
            )}
          </div>
          <div style={{ maxHeight: 280, overflowY: "auto" }}>
            {runs.length === 0 ? (
              <div style={{ fontSize: 12, color: "#64748b" }}>No correlated application runs recorded yet.</div>
            ) : (
              runs.map((r) => (
                <div
                  key={r.application_run_id}
                  onClick={() => openRunTimeline(r.application_run_id)}
                  style={{
                    padding: 10,
                    borderBottom: "1px solid #e2e8f0",
                    cursor: "pointer",
                    background: selectedRunId === r.application_run_id ? "#eff6ff" : "transparent",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12 }}>
                    <strong>{r.company || r.portal || "Run"} · {r.job_title || r.application_run_id}</strong>
                    <span className={`pill ${r.error_count > 0 ? "err" : r.warning_count > 0 ? "warn" : "ok"}`}>
                      {r.error_count} err · {r.warning_count} warn
                    </span>
                  </div>
                  <div style={{ fontSize: 11, color: "#64748b", marginTop: 3 }}>
                    <code>{r.application_run_id}</code> · {r.event_count} events · Last: {r.last_event} ({r.last_status})
                  </div>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="card">
          <h2 className="section-title" style={{ marginBottom: 10 }}>
            Execution Timeline {selectedRunId ? `(${selectedRunId})` : "(Select a Run)"}
          </h2>
          <div style={{ maxHeight: 280, overflowY: "auto" }}>
            {runTimeline.length === 0 ? (
              <div style={{ fontSize: 12, color: "#64748b" }}>Click an application run on the left to inspect its step-by-step timeline.</div>
            ) : (
              runTimeline.map((evt, idx) => (
                <div
                  key={evt.event_id}
                  onClick={() => setSelectedError(evt)}
                  style={{ padding: "8px 6px", borderBottom: "1px solid #e2e8f0", cursor: "pointer", fontSize: 12 }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", gap: 6 }}>
                    <strong>{idx + 1}. {evt.step || evt.event_name}</strong>
                    <span className={`pill ${statusPillClass(evt.status || evt.level)}`}>{evt.status || evt.level}</span>
                  </div>
                  <div style={{ color: "#475569", marginTop: 2 }}>{evt.message}</div>
                  <div style={{ fontSize: 10, color: "#64748b", marginTop: 2 }}>
                    {evt.timestamp} · {evt.component} {evt.field_id ? `· field:${evt.field_id}` : ""}
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </div>

      {/* D. Error Explorer & Filters */}
      <div className="card" style={{ marginBottom: 16 }}>
        <h2 className="section-title" style={{ marginBottom: 10 }}>Error &amp; Event Explorer</h2>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(150px, 1fr))", gap: 8, marginBottom: 12 }}>
          <select value={levelFilter} onChange={(e) => setLevelFilter(e.target.value)}>
            <option value="ALL">All Severities</option>
            <option value="CRITICAL">CRITICAL</option>
            <option value="ERROR">ERROR</option>
            <option value="WARNING">WARNING</option>
            <option value="SUCCESS">SUCCESS</option>
            <option value="INFO">INFO</option>
          </select>
          <select value={componentFilter} onChange={(e) => setComponentFilter(e.target.value)}>
            <option value="all">All Components</option>
            <option value="extension">Extension</option>
            <option value="backend">Backend</option>
            <option value="answer_engine">Answer Engine</option>
            <option value="adapter">Adapter</option>
            <option value="knowledge_bank">Knowledge Bank</option>
          </select>
          <select value={portalFilter} onChange={(e) => setPortalFilter(e.target.value)}>
            <option value="all">All Portals</option>
            <option value="greenhouse">Greenhouse</option>
            <option value="workday">Workday</option>
            <option value="naukri">Naukri</option>
            <option value="linkedin">LinkedIn</option>
            <option value="hirist">Hirist</option>
            <option value="generic">Generic</option>
          </select>
          <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} title="From date" />
          <input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} title="To date" />
          <input
            type="text"
            placeholder="Search req/field/error code..."
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
          />
        </div>

        <h3 style={{ fontSize: 13, margin: "8px 0", color: "#991b1b" }}>Errors &amp; Warnings ({errorEvents.length})</h3>
        <div style={{ maxHeight: 220, overflowY: "auto", marginBottom: 12 }}>
          {errorEvents.length === 0 ? (
            <div style={{ fontSize: 12, color: "#64748b" }}>No errors or warnings matching the current filters.</div>
          ) : (
            errorEvents.map((e) => (
              <div
                key={e.event_id}
                onClick={() => { setSelectedError(e); setShowTechDetails(false); }}
                style={{ padding: 9, borderBottom: "1px solid #fee2e2", cursor: "pointer", background: "#fffafa" }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12 }}>
                  <strong>{e.error_code || e.event_name}</strong>
                  <span className={`pill ${statusPillClass(e.level)}`}>{e.level}</span>
                </div>
                <div style={{ fontSize: 12, color: "#334155", marginTop: 2 }}>{e.message}</div>
                <div style={{ fontSize: 11, color: "#64748b", marginTop: 2 }}>
                  {e.timestamp} · {e.component} · {e.portal || "-"} · {e.request_id || e.snapshot_id || e.event_id}
                </div>
              </div>
            ))
          )}
        </div>

        <h3 style={{ fontSize: 13, margin: "8px 0", color: "#334155" }}>Informational &amp; Success Events ({infoEvents.length})</h3>
        <div style={{ maxHeight: 180, overflowY: "auto" }}>
          {infoEvents.map((e) => (
            <div
              key={e.event_id}
              onClick={() => { setSelectedError(e); setShowTechDetails(false); }}
              style={{ padding: 7, borderBottom: "1px solid #e2e8f0", cursor: "pointer", fontSize: 12 }}
            >
              <span className={`pill ${statusPillClass(e.status || e.level)}`} style={{ marginRight: 8 }}>{e.level}</span>
              <strong>{e.event_name}</strong> — {e.message}
              <span style={{ float: "right", color: "#64748b", fontSize: 11 }}>{e.timestamp}</span>
            </div>
          ))}
        </div>
      </div>

      {/* G. Snapshot Diagnostics */}
      <div className="card">
        <h2 className="section-title" style={{ marginBottom: 10 }}>Snapshot Handshake Diagnostics</h2>
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
            <thead>
              <tr style={{ textAlign: "left", borderBottom: "1px solid #cbd5e1" }}>
                <th style={{ padding: 6 }}>Snapshot ID</th>
                <th style={{ padding: 6 }}>Portal / Tab</th>
                <th style={{ padding: 6 }}>CS Status</th>
                <th style={{ padding: 6 }}>Duration</th>
                <th style={{ padding: 6 }}>Detected / Ans / Unans</th>
                <th style={{ padding: 6 }}>Saved / Dup / Prot / Fail</th>
                <th style={{ padding: 6 }}>Status</th>
              </tr>
            </thead>
            <tbody>
              {snapshots.length === 0 ? (
                <tr><td colSpan={7} style={{ padding: 10, color: "#64748b" }}>No snapshot handshakes recorded yet.</td></tr>
              ) : (
                snapshots.map((sn) => (
                  <tr key={sn.snapshot_id} style={{ borderBottom: "1px solid #e2e8f0" }}>
                    <td style={{ padding: 6 }}><code>{sn.snapshot_id}</code></td>
                    <td style={{ padding: 6 }}>{sn.portal || "-"} · <span style={{ color: "#64748b" }}>{sn.target_tab_url || "-"}</span></td>
                    <td style={{ padding: 6 }}>{sn.content_script_status || "-"}</td>
                    <td style={{ padding: 6 }}>{Math.round(sn.capture_duration_ms || 0)} ms</td>
                    <td style={{ padding: 6 }}>{sn.questions_detected} / {sn.answered_questions} / {sn.unanswered_questions}</td>
                    <td style={{ padding: 6 }}>{sn.records_saved} / {sn.duplicates_skipped} / {sn.protected_records} / {sn.failed_records}</td>
                    <td style={{ padding: 6 }}><span className={`pill ${statusPillClass(sn.status)}`}>{sn.status || "-"}</span></td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* E. Error Detail Drawer */}
      {selectedError && (() => {
        const info = describeDiagnosticEvent(selectedError);
        return (
          <div style={{
            position: "fixed", top: 0, right: 0, bottom: 0, width: 420, maxWidth: "95vw",
            background: "#fff", borderLeft: "1px solid #cbd5e1", boxShadow: "-4px 0 20px rgba(0,0,0,0.12)",
            padding: 18, overflowY: "auto", zIndex: 1000,
          }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
              <h2 style={{ margin: 0, fontSize: 16 }}>{selectedError.error_code || selectedError.event_name}</h2>
              <button className="btn btn-outline btn-sm" onClick={() => setSelectedError(null)}><X size={14} /></button>
            </div>
            <div style={{ display: "grid", gap: 10, fontSize: 12 }}>
              <div><strong>What happened?</strong><div>{info.what}</div></div>
              <div><strong>Where did it happen?</strong><div>{info.where}</div></div>
              <div><strong>Why did it happen?</strong><div>{info.why}</div></div>
              <div><strong>What was expected?</strong><div><code>{info.expected}</code></div></div>
              <div><strong>What actually happened?</strong><div><code>{info.actual}</code></div></div>
              <div><strong>What did the system try?</strong><div>{info.tried}</div></div>
              <div><strong>What should happen next?</strong><div style={{ color: "#1d4ed8" }}>{info.next}</div></div>
              <div>
                <button className="btn btn-outline btn-sm" onClick={() => setShowTechDetails((v) => !v)}>
                  {showTechDetails ? "Hide Technical Details" : "Show Technical Details"}
                </button>
                {showTechDetails && (
                  <pre style={{ background: "#f8fafc", padding: 10, borderRadius: 6, fontSize: 11, overflowX: "auto", marginTop: 8 }}>
                    {JSON.stringify(selectedError, null, 2)}
                  </pre>
                )}
              </div>
            </div>
          </div>
        );
      })()}
    </div>
  );
}
