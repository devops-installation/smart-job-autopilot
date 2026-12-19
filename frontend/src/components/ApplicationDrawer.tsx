import { useEffect, useState } from "react";
import { ExternalLink, X } from "lucide-react";
import { api } from "../services/api";
import type { ApplicationRecord, PipelineStage } from "../types";

const STAGES: PipelineStage[] = ["APPLIED", "INTERVIEW", "SHORTLISTED", "OFFER", "REJECTED", "PENDING", "SKIPPED"];

export function ApplicationDrawer({
  appId,
  onClose,
  onUpdated,
}: {
  appId: number | null;
  onClose: () => void;
  onUpdated: () => void;
}) {
  const [detail, setDetail] = useState<ApplicationRecord | null>(null);
  const [stage, setStage] = useState<PipelineStage>("APPLIED");
  const [notes, setNotes] = useState("");
  const [resumeUsed, setResumeUsed] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!appId) {
      setDetail(null);
      return;
    }
    api.getApplicationDetail(appId).then((res) => {
      setDetail(res);
      setStage(res.pipeline_stage || "APPLIED");
      setNotes(res.notes || "");
      setResumeUsed(res.resume_used || "");
    });
  }, [appId]);

  if (!appId || !detail) return null;

  async function handleSave() {
    setSaving(true);
    try {
      const upd = await api.updateApplication(detail!.id, {
        pipeline_stage: stage,
        notes,
        resume_used: resumeUsed,
      });
      setDetail(upd);
      onUpdated();
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <div className="drawer-panel" onClick={(e) => e.stopPropagation()}>
        <div className="section-head">
          <div>
            <span className={`badge st-${detail.pipeline_stage}`}>{detail.pipeline_stage}</span>
            <h2 style={{ margin: "6px 0 2px", fontSize: 18 }}>{detail.job_title}</h2>
            <div style={{ fontSize: 13, color: "#475569" }}>
              {detail.company} · {detail.portal.toUpperCase()} · {detail.location || "Remote / India"}
            </div>
          </div>
          <button className="btn btn-outline btn-sm" onClick={onClose}>
            <X size={15} /> Close
          </button>
        </div>

        <div style={{ fontSize: 12, color: "#64748b", marginBottom: 14 }}>
          Applied / Logged: <strong>{detail.applied_at}</strong>
          {detail.job_url && (
            <>
              {" · "}
              <a href={detail.job_url} target="_blank" rel="noreferrer" style={{ color: "#2563eb", inlineSize: "fit-content" }}>
                Open Job Link <ExternalLink size={12} style={{ verticalAlign: "middle" }} />
              </a>
            </>
          )}
        </div>

        <div className="card" style={{ marginBottom: 14, background: "#f8fafc" }}>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <div>
              <label style={{ fontSize: 11, fontWeight: 700, display: "block", marginBottom: 4 }}>Pipeline Stage</label>
              <select className="select" value={stage} onChange={(e) => setStage(e.target.value as PipelineStage)}>
                {STAGES.map((s) => (
                  <option key={s} value={s}>{s}</option>
                ))}
              </select>
            </div>
            <div>
              <label style={{ fontSize: 11, fontWeight: 700, display: "block", marginBottom: 4 }}>Resume Submitted</label>
              <input className="input" value={resumeUsed} onChange={(e) => setResumeUsed(e.target.value)} placeholder="e.g. Shubham_Phanse_DevOps_Resume.pdf" />
            </div>
          </div>
          <div style={{ marginTop: 10 }}>
            <label style={{ fontSize: 11, fontWeight: 700, display: "block", marginBottom: 4 }}>Notes &amp; Interview Follow-ups</label>
            <textarea className="textarea" rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Add recruiter call notes, feedback, CTC discussion..." />
          </div>
          <button className="btn btn-primary" style={{ marginTop: 10 }} disabled={saving} onClick={handleSave}>
            {saving ? "Saving..." : "Save Application Update"}
          </button>
        </div>

        <h3 style={{ fontSize: 14, margin: "16px 0 8px" }}>Screening Questions &amp; Answers ({detail.qa_pairs?.length || 0})</h3>
        {detail.qa_pairs && detail.qa_pairs.length > 0 ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {detail.qa_pairs.map((qa, i) => (
              <div key={i} className="card" style={{ padding: 12 }}>
                <div style={{ fontSize: 12, fontWeight: 700 }}>{qa.q}</div>
                <div style={{ fontSize: 12, color: "#0f172a", marginTop: 4 }}>{qa.a || "-"}</div>
              </div>
            ))}
          </div>
        ) : (
          <div style={{ fontSize: 12, color: "#64748b" }}>No screening Q&amp;A stored for this record.</div>
        )}

        <h3 style={{ fontSize: 14, margin: "18px 0 8px" }}>Audit Event History ({detail.events?.length || 0})</h3>
        {detail.events && detail.events.length > 0 ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {detail.events.map((ev) => (
              <div key={ev.id} style={{ fontSize: 12, padding: "6px 10px", background: "#f8fafc", borderRadius: 6, border: "1px solid #e2e8f0" }}>
                <strong>[{ev.event_type}]</strong> {ev.message} <span style={{ color: "#64748b", fontSize: 11 }}>({ev.created_at})</span>
              </div>
            ))}
          </div>
        ) : (
          <div style={{ fontSize: 12, color: "#64748b" }}>Logged prior to event-timeline migration.</div>
        )}
      </div>
    </div>
  );
}
