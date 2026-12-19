import { ActivityChart } from "../components/ActivityChart";
import type { DashboardResponse, NavTab } from "../types";

export function DashboardPage({
  data,
  onSelectApp,
  onNavigate,
}: {
  data: DashboardResponse | null;
  onSelectApp: (id: number) => void;
  onNavigate: (tab: NavTab) => void;
}) {
  if (!data) {
    return <div className="card">Loading live SQLite dashboard metrics...</div>;
  }

  const m = data.metrics;
  const maxPortal = Math.max(1, ...(data.portal_breakdown || []).map((p) => p.count));

  return (
    <div>
      <div className="section-head">
        <div>
          <h1 style={{ margin: 0, fontSize: 22 }}>Command Center Overview</h1>
          <div style={{ fontSize: 13, color: "#64748b", marginTop: 3 }}>
            Real-time metrics read directly from <code>backend/naukri_applier.db</code>.
          </div>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <button className="btn btn-outline" onClick={() => onNavigate("applications")}>Open Applications CRM</button>
          <button className="btn btn-primary" onClick={() => onNavigate("automation")}>Open Live Automation</button>
        </div>
      </div>

      <div className="kpi-grid">
        <div className="card">
          <div className="kpi-label">Total Tracked Jobs</div>
          <div className="kpi-value">{m.total_records}</div>
          <div className="kpi-sub">{m.events_total} audit events recorded</div>
        </div>
        <div className="card">
          <div className="kpi-label">Successfully Applied</div>
          <div className="kpi-value" style={{ color: "#2563eb" }}>{m.applied_count}</div>
          <div className="kpi-sub">Confirmed submissions</div>
        </div>
        <div className="card">
          <div className="kpi-label">Interviews &amp; Shortlisted</div>
          <div className="kpi-value" style={{ color: "#7c3aed" }}>{m.interview_count + m.shortlisted_count + m.offer_count}</div>
          <div className="kpi-sub">{m.interview_count} interviews · {m.shortlisted_count} shortlisted · {m.offer_count} offers</div>
        </div>
        <div className="card">
          <div className="kpi-label">Pending / Needs Review</div>
          <div className="kpi-value" style={{ color: "#d97706" }}>{m.pending_count}</div>
          <div className="kpi-sub">{m.pending_questions} pending Q&amp;As in review queue</div>
        </div>
        <div className="card">
          <div className="kpi-label">Knowledge Base (Q&amp;A)</div>
          <div className="kpi-value" style={{ color: "#059669" }}>{m.qa_total}</div>
          <div className="kpi-sub">{m.qa_verified} verified answers cached locally</div>
        </div>
      </div>

      {m.pending_questions > 0 && (
        <div className="card" style={{ marginBottom: 18, background: "#fffbeb", borderColor: "#fde68a", display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <div>
            <strong>{m.pending_questions} unresolved recruiter question(s) need your review.</strong>
            <div style={{ fontSize: 12, color: "#92400e", marginTop: 2 }}>Save a verified answer once in Knowledge Base so future jobs reuse it with zero AI calls.</div>
          </div>
          <button className="btn btn-primary btn-sm" onClick={() => onNavigate("knowledge")}>Review Pending Questions</button>
        </div>
      )}

      <div className="two-col">
        <div className="card">
          <div className="section-head">
            <h2 className="section-title">Application Activity (Daily)</h2>
            <span style={{ fontSize: 11, color: "#64748b" }}>SQLite live series</span>
          </div>
          <ActivityChart data={data.activity_timeline} />
        </div>

        <div className="card">
          <div className="section-head">
            <h2 className="section-title">Portal Breakdown</h2>
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {data.portal_breakdown.map((p) => (
              <div key={p.portal}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 3 }}>
                  <strong style={{ textTransform: "capitalize" }}>{p.portal}</strong>
                  <span>{p.count}</span>
                </div>
                <div style={{ height: 8, background: "#f1f5f9", borderRadius: 999, overflow: "hidden" }}>
                  <div style={{ width: `${Math.round((p.count / maxPortal) * 100)}%`, height: "100%", background: "#2563eb" }} />
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      <div className="card">
        <div className="section-head">
          <h2 className="section-title">Recent Applications</h2>
          <button className="btn btn-outline btn-sm" onClick={() => onNavigate("applications")}>View All ({m.total_records})</button>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Company</th>
                <th>Role</th>
                <th>Portal</th>
                <th>Location</th>
                <th>Stage</th>
                <th>Date</th>
              </tr>
            </thead>
            <tbody>
              {data.recent_applications.map((app) => (
                <tr key={app.id} style={{ cursor: "pointer" }} onClick={() => onSelectApp(app.id)}>
                  <td><strong>{app.company || "-"}</strong></td>
                  <td>{app.job_title}</td>
                  <td style={{ textTransform: "capitalize" }}>{app.portal}</td>
                  <td style={{ color: "#64748b", fontSize: 12 }}>{app.location || "-"}</td>
                  <td><span className={`badge st-${app.pipeline_stage}`}>{app.pipeline_stage}</span></td>
                  <td style={{ color: "#64748b", fontSize: 12 }}>{app.applied_at}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
