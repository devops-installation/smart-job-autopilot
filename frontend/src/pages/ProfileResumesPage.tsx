import { useEffect, useState } from "react";
import { FileText, Save, Sparkles } from "lucide-react";
import { api } from "../services/api";
import type { ResumeItem } from "../types";

export function ProfileResumesPage() {
  const [profile, setProfile] = useState<Record<string, any> | null>(null);
  const [resumes, setResumes] = useState<ResumeItem[]>([]);
  const [testTitle, setTestTitle] = useState("Senior AWS Cloud DevOps Engineer");
  const [recommendation, setRecommendation] = useState<Record<string, any> | null>(null);
  const [engineCfg, setEngineCfg] = useState<Record<string, any> | null>(null);
  const [saveNotice, setSaveNotice] = useState("");

  useEffect(() => {
    Promise.all([api.getProfile(), api.getResumes(testTitle), api.getPortalsConfig()]).then(([p, r, c]) => {
      setProfile(p);
      setResumes(r.items);
      setRecommendation(r.recommendation);
      setEngineCfg(c.engine_config);
    });
  }, []);

  if (!profile) return <div className="card">Loading candidate profile &amp; resume vault...</div>;

  const personal = profile.personal || {};

  function updatePersonal(key: string, value: any) {
    setProfile({
      ...profile,
      personal: { ...personal, [key]: value },
    });
  }

  async function saveProfile() {
    if (!profile) return;
    await api.saveProfile(profile);
    setSaveNotice("Saved candidate profile to backend/profile_data.json");
    setTimeout(() => setSaveNotice(""), 3000);
  }

  async function testResumeMatch() {
    const res = await api.getResumes(testTitle, "");
    setRecommendation(res.recommendation);
  }

  async function saveEngineCfg() {
    if (!engineCfg) return;
    await api.savePortalsConfig({ engine_config: engineCfg });
    setSaveNotice("Saved engine behavior to backend/config.json");
    setTimeout(() => setSaveNotice(""), 3000);
  }

  return (
    <div>
      <div className="section-head">
        <div>
          <h1 style={{ margin: 0, fontSize: 22 }}>Candidate Profile, Resumes &amp; Engine Settings</h1>
          <div style={{ fontSize: 13, color: "#64748b", marginTop: 3 }}>
            Single source of truth synced across Chrome Extension, Playwright, and Knowledge Base.
          </div>
        </div>
        {saveNotice && <span className="pill ok">{saveNotice}</span>}
      </div>

      <div className="two-col">
        <div className="card">
          <div className="section-head">
            <h2 className="section-title">Personal &amp; Career Profile</h2>
            <button className="btn btn-primary btn-sm" onClick={saveProfile}><Save size={14} /> Save Profile</button>
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <div>
              <label style={{ fontSize: 11, fontWeight: 700 }}>Full Name</label>
              <input className="input" value={personal.full_name || ""} onChange={(e) => updatePersonal("full_name", e.target.value)} />
            </div>
            <div>
              <label style={{ fontSize: 11, fontWeight: 700 }}>Current Role</label>
              <input className="input" value={personal.current_title || ""} onChange={(e) => updatePersonal("current_title", e.target.value)} />
            </div>
            <div>
              <label style={{ fontSize: 11, fontWeight: 700 }}>Experience (Yrs)</label>
              <input className="input" value={personal.total_experience_years || ""} onChange={(e) => updatePersonal("total_experience_years", e.target.value)} />
            </div>
            <div>
              <label style={{ fontSize: 11, fontWeight: 700 }}>Last Working Day</label>
              <input className="input" value={personal.last_working_day || ""} onChange={(e) => updatePersonal("last_working_day", e.target.value)} />
            </div>
            <div>
              <label style={{ fontSize: 11, fontWeight: 700 }}>Current CTC</label>
              <input className="input" value={personal.current_ctc || ""} onChange={(e) => updatePersonal("current_ctc", e.target.value)} />
            </div>
            <div>
              <label style={{ fontSize: 11, fontWeight: 700 }}>Expected CTC</label>
              <input className="input" value={personal.expected_ctc || ""} onChange={(e) => updatePersonal("expected_ctc", e.target.value)} />
            </div>
          </div>

          <div style={{ marginTop: 10 }}>
            <label style={{ fontSize: 11, fontWeight: 700 }}>Preferred Locations (comma-separated, priority order)</label>
            <input
              className="input"
              value={(personal.preferred_locations || []).join(", ")}
              onChange={(e) =>
                updatePersonal(
                  "preferred_locations",
                  e.target.value.split(",").map((s) => s.trim()).filter(Boolean)
                )
              }
            />
          </div>

          <div style={{ marginTop: 10 }}>
            <label style={{ fontSize: 11, fontWeight: 700 }}>Technical Skills Summary</label>
            <textarea className="textarea" rows={3} value={personal.skills_summary || ""} onChange={(e) => updatePersonal("skills_summary", e.target.value)} />
          </div>
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
          <div className="card">
            <h2 className="section-title" style={{ marginBottom: 10 }}>Resume Library ({resumes.length} PDFs)</h2>
            <div style={{ display: "flex", gap: 8, marginBottom: 10 }}>
              <input className="input" value={testTitle} onChange={(e) => setTestTitle(e.target.value)} placeholder="Test JD title for auto-selection..." />
              <button className="btn btn-outline btn-sm" onClick={testResumeMatch}><Sparkles size={13} /> Test Match</button>
            </div>
            {recommendation && (
              <div style={{ fontSize: 12, padding: "8px 10px", background: "#eff6ff", borderRadius: 8, marginBottom: 10, border: "1px solid #bfdbfe" }}>
                Auto-selected: <strong>{recommendation.filename}</strong> (Track: {recommendation.track})
              </div>
            )}
            <div style={{ display: "flex", flexDirection: "column", gap: 6, maxHeight: 220, overflowY: "auto" }}>
              {resumes.map((r) => (
                <div key={r.filename} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "8px 10px", border: "1px solid #e2e8f0", borderRadius: 8, fontSize: 12 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <FileText size={15} color="#2563eb" />
                    <div>
                      <strong>{r.filename}</strong>
                      <div style={{ fontSize: 11, color: "#64748b" }}>{r.track} · {r.size_kb} KB</div>
                    </div>
                  </div>
                  {r.primary && <span className="pill ok">Primary</span>}
                </div>
              ))}
            </div>
          </div>

          {engineCfg && (
            <div className="card">
              <div className="section-head">
                <h2 className="section-title">Chat Turn &amp; Portal Settings</h2>
                <button className="btn btn-outline btn-sm" onClick={saveEngineCfg}>Save Settings</button>
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10, fontSize: 12 }}>
                <div>
                  <label style={{ fontWeight: 700, display: "block", marginBottom: 4 }}>Unmatched Location Rule</label>
                  <select className="select" value={engineCfg.on_no_matching_location || "skip"} onChange={(e) => setEngineCfg({ ...engineCfg, on_no_matching_location: e.target.value })}>
                    <option value="skip">skip (safe default)</option>
                    <option value="ask_ai">ask_ai</option>
                  </select>
                </div>
                <div>
                  <label style={{ fontWeight: 700, display: "block", marginBottom: 4 }}>Pause Before Chat Save</label>
                  <select className="select" value={String(Boolean(engineCfg.pause_before_chat_save))} onChange={(e) => setEngineCfg({ ...engineCfg, pause_before_chat_save: e.target.value === "true" })}>
                    <option value="false">false (auto-step chat turns)</option>
                    <option value="true">true (pause every turn)</option>
                  </select>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
