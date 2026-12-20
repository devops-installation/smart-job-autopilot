import { useEffect, useRef, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  Briefcase,
  CheckCircle2,
  FileText,
  GraduationCap,
  Link2,
  Plus,
  RefreshCw,
  Shield,
  Sliders,
  Trash2,
  User,
  Users,
} from "lucide-react";
import { api } from "../services/api";
import "../styles/profile.css";

type SectionKey =
  | "personal"
  | "profile_info"
  | "education"
  | "experience"
  | "references"
  | "documents"
  | "work_preferences"
  | "links"
  | "demographics";

const SECTIONS: Array<{ key: SectionKey; label: string; icon: any }> = [
  { key: "personal", label: "Personal Information", icon: User },
  { key: "profile_info", label: "Profile Information", icon: CheckCircle2 },
  { key: "education", label: "Academic & Professional", icon: GraduationCap },
  { key: "experience", label: "Experience", icon: Briefcase },
  { key: "references", label: "References", icon: Users },
  { key: "documents", label: "Documents", icon: FileText },
  { key: "work_preferences", label: "Work Preferences", icon: Sliders },
  { key: "links", label: "Links & Social Media", icon: Link2 },
  { key: "demographics", label: "Demographics", icon: Shield },
];

export function ProfilePage({ user }: { user?: any }) {
  const [section, setSection] = useState<SectionKey>("personal");
  const [loading, setLoading] = useState(true);
  const [saveState, setSaveState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [statusMsg, setStatusMsg] = useState("");
  const hydratedRef = useRef(false);
  const autosaveTimerRef = useRef<number | null>(null);
  const saveSeqRef = useRef(0);

  const [profile, setProfile] = useState<any>({});
  const [contacts, setContacts] = useState<any[]>([]);
  const [education, setEducation] = useState<any[]>([]);
  const [employment, setEmployment] = useState<any[]>([]);
  const [skills, setSkills] = useState<any[]>([]);
  const [certs, setCerts] = useState<any[]>([]);
  const [languages, setLanguages] = useState<any[]>([]);
  const [references, setReferences] = useState<any[]>([]);
  const [documents, setDocuments] = useState<any[]>([]);
  const [availability, setAvailability] = useState<any>({});
  const [onboarding, setOnboarding] = useState<any>({});
  const [completion, setCompletion] = useState<any | null>(null);

  // Local editable fields (synced from backend)
  const [headline, setHeadline] = useState("");
  const [aboutYou, setAboutYou] = useState("");
  const [timezone, setTimezone] = useState("");
  const [includePhoto, setIncludePhoto] = useState(false);
  const [sendCoverLetter, setSendCoverLetter] = useState(false);
  const [coverLetterTemplate, setCoverLetterTemplate] = useState("");

  const [firstName, setFirstName] = useState("");
  const [middleName, setMiddleName] = useState("");
  const [lastName, setLastName] = useState("");

  // Quick-add states
  const [newSkill, setNewSkill] = useState("");
  const [newCert, setNewCert] = useState("");
  const [newLang, setNewLang] = useState("");
  const [newRef, setNewRef] = useState({ name: "", designation: "", company: "", email: "", phone_number: "", relationship: "" });
  const [newLink, setNewLink] = useState({ contact_type: "linkedin", link_label: "", contact_value: "" });
  const [newEdu, setNewEdu] = useState({ degree: "", specialization: "", institution: "", end_year: "" });
  const [newEmp, setNewEmp] = useState({ job_title: "", company_name: "", location: "", start_year: "" });
  const [workPrefsExt, setWorkPrefsExt] = useState({
    security_clearance: "",
    willing_to_relocate: "",
    willing_to_travel: "",
    drivers_license: "",
    background_check_consent: "",
    drug_test_consent: "",
    no_work_authorization: false,
  });

  async function loadAll(preserveStatus = false) {
    setLoading(true);
    if (!preserveStatus) setStatusMsg("");
    try {
      const [me, eduRes, empRes, skRes, ctRes, lgRes, rfRes, dcRes, obRes, cpRes] = await Promise.all([
        api.getCandidateMe(),
        api.getEducation(),
        api.getEmployment(),
        api.getSkills(),
        api.getCertifications(),
        api.getLanguages(),
        api.getReferences(),
        api.getDocuments(),
        api.getOnboarding(),
        api.getProfileCompletion(),
      ]);
      const p = me?.profile || me || {};
      setProfile(p);
      setContacts(me?.contacts || []);
      setFirstName(p.first_name || "");
      setMiddleName(p.middle_name || "");
      setLastName(p.last_name || "");
      setHeadline(p.headline || "");
      setAboutYou(p.about_you || "");
      setTimezone(p.timezone || "");
      setIncludePhoto(Boolean(p.include_photo_in_applications));
      setSendCoverLetter(Boolean(p.send_cover_letter));
      setCoverLetterTemplate(p.cover_letter_template || "");
      const av = me?.availability || {};
      setAvailability(av);
      setWorkPrefsExt({
        security_clearance: av.security_clearance || "",
        willing_to_relocate: av.willing_to_relocate || "",
        willing_to_travel: av.willing_to_travel || "",
        drivers_license: av.drivers_license || "",
        background_check_consent: av.background_check_consent || "",
        drug_test_consent: av.drug_test_consent || "",
        no_work_authorization: Boolean(av.no_work_authorization),
      });
      setEducation(eduRes?.items || []);
      setEmployment(empRes?.items || []);
      setSkills(skRes?.items || []);
      setCerts(ctRes?.items || []);
      setLanguages(lgRes?.items || []);
      setReferences(rfRes?.items || []);
      setDocuments(dcRes?.items || []);
      setOnboarding(obRes || {});
      setCompletion(cpRes || null);
      hydratedRef.current = true;
    } catch (e: any) {
      setStatusMsg(e.message || "Failed to load profile from backend");
      setSaveState("error");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadAll();
  }, []);

  // Debounced autosave (800ms) with monotonic sequence guard for extended profile fields
  useEffect(() => {
    if (!hydratedRef.current || loading) return;
    if (autosaveTimerRef.current) window.clearTimeout(autosaveTimerRef.current);
    const seq = ++saveSeqRef.current;
    autosaveTimerRef.current = window.setTimeout(async () => {
      setSaveState("saving");
      try {
        await api.updateExtendedProfile({
          timezone,
          include_photo_in_applications: includePhoto,
          headline,
          about_you: aboutYou,
          send_cover_letter: sendCoverLetter,
          cover_letter_template: coverLetterTemplate,
        });
        if (seq === saveSeqRef.current) {
          setSaveState("saved");
          setStatusMsg("Profile changes autosaved.");
        }
      } catch (e: any) {
        if (seq === saveSeqRef.current) {
          setSaveState("error");
          setStatusMsg(e.message || "Autosave failed");
        }
      }
    }, 800);
    return () => {
      if (autosaveTimerRef.current) window.clearTimeout(autosaveTimerRef.current);
    };
  }, [headline, aboutYou, timezone, includePhoto, sendCoverLetter, coverLetterTemplate]);

  async function runSave(action: () => Promise<any>, okMsg: string) {
    setSaveState("saving");
    setStatusMsg("");
    try {
      await action();
      setSaveState("saved");
      setStatusMsg(okMsg);
      await loadAll(true);
    } catch (e: any) {
      setSaveState("error");
      setStatusMsg(e.message || "Save failed");
    }
  }

  async function moveEdu(idx: number, dir: -1 | 1) {
    const next = [...education];
    const target = idx + dir;
    if (target < 0 || target >= next.length) return;
    [next[idx], next[target]] = [next[target], next[idx]];
    await runSave(
      () => api.reorderEducation(next.map((r) => r.record_id)),
      "Education order updated"
    );
  }

  async function moveEmp(idx: number, dir: -1 | 1) {
    const next = [...employment];
    const target = idx + dir;
    if (target < 0 || target >= next.length) return;
    [next[idx], next[target]] = [next[target], next[idx]];
    await runSave(
      () => api.reorderEmployment(next.map((r) => r.record_id)),
      "Experience order updated"
    );
  }

  const displayName =
    profile.display_name ||
    profile.full_name ||
    [profile.first_name, profile.last_name].filter(Boolean).join(" ") ||
    user?.full_name ||
    user?.username ||
    "Candidate Profile";

  const pct = completion ? Math.round((completion.completion_ratio || 0) * 100) : null;
  const links = contacts.filter((c) => ["linkedin", "github", "portfolio", "twitter_x", "other"].includes(c.contact_type));
  const eeo = onboarding?.eeo_declarations || {};
  const eeoKeys = Object.keys(eeo);

  const badgeStyle =
    saveState === "saved"
      ? { background: "#dcfce7", color: "#166534", borderColor: "#bbf7d0" }
      : saveState === "saving"
        ? { background: "#dbeafe", color: "#1e40af", borderColor: "#bfdbfe" }
        : saveState === "error"
          ? { background: "#fee2e2", color: "#991b1b", borderColor: "#fecaca" }
          : { background: "#f1f5f9", color: "#475569", borderColor: "#e2e8f0" };

  return (
    <div className="sja-profile-wrap">
      {/* Profile Header */}
      <div className="card sja-profile-header">
        <div className="sja-profile-identity">
          <div className="sja-avatar">
            {displayName.slice(0, 2).toUpperCase()}
          </div>
          <div>
            <h2 style={{ margin: 0, fontSize: 20 }}>{displayName}</h2>
            <div style={{ fontSize: 13, color: "var(--text-muted, #64748b)", marginTop: 2 }}>
              {profile.headline || "No professional headline set yet"}
            </div>
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 16, flexWrap: "wrap" }}>
          <div style={{ minWidth: 190 }}>
            <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, color: "#475569", marginBottom: 4 }}>
              <span>Profile completion</span>
              <strong>{completion ? `${completion.completed_components}/${completion.total_components} (${pct}%)` : "Loading…"}</strong>
            </div>
            <div style={{ height: 8, background: "#e2e8f0", borderRadius: 99, overflow: "hidden" }}>
              <div style={{ width: `${pct ?? 0}%`, height: "100%", background: "#2563eb", transition: "width 0.25s" }} />
            </div>
          </div>

          <span style={{ fontSize: 12, padding: "4px 10px", borderRadius: 99, border: "1px solid", ...badgeStyle }}>
            {saveState === "saving" ? "Saving…" : saveState === "saved" ? "Saved" : saveState === "error" ? "Error" : "Synced"}
          </span>

          <button type="button" className="btn-secondary" onClick={() => loadAll()} style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            <RefreshCw size={14} /> Refresh
          </button>
        </div>
      </div>

      {statusMsg && (
        <div
          className="card"
          style={{
            padding: "10px 14px",
            fontSize: 13,
            background: saveState === "error" ? "#fef2f2" : "#f0fdf4",
            borderColor: saveState === "error" ? "#fecaca" : "#bbf7d0",
            color: saveState === "error" ? "#991b1b" : "#166534",
          }}
        >
          {statusMsg}
        </div>
      )}

      {/* Main 2-column Responsive Layout */}
      <div className="sja-profile-layout">
        {/* Left 9-Section Navigation */}
        <nav className="card sja-profile-nav" aria-label="Profile sections">
          {SECTIONS.map((s) => {
            const Icon = s.icon;
            const active = section === s.key;
            const done =
              s.key === "personal" ? Boolean(completion?.components?.personal)
              : s.key === "profile_info" ? Boolean(completion?.components?.profile_info)
              : s.key === "education" ? education.length > 0
              : s.key === "experience" ? employment.length > 0
              : s.key === "references" ? references.length > 0
              : s.key === "documents" ? documents.length > 0
              : s.key === "work_preferences" ? Boolean(completion?.components?.work_preferences)
              : s.key === "links" ? links.length > 0
              : eeoKeys.length > 0;
            return (
              <button
                key={s.key}
                type="button"
                onClick={() => setSection(s.key)}
                className={`sja-nav-btn ${active ? "active" : ""}`}
                aria-current={active ? "page" : undefined}
              >
                <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
                  <Icon size={15} /> {s.label}
                </span>
                <span className={`sja-nav-dot ${done ? "done" : "empty"}`} title={done ? "Completed" : "Optional / Incomplete"} />
              </button>
            );
          })}
        </nav>

        {/* Active Section Panel */}
        <div className="card" style={{ minHeight: 360 }}>
          {loading ? (
            <div style={{ color: "#64748b", fontSize: 14 }}>Loading persisted candidate profile…</div>
          ) : section === "personal" ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              <h3 style={{ margin: 0 }}>1. Personal Information</h3>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 12 }}>
                <label style={{ fontSize: 12, color: "#475569" }}>First Name
                  <input value={firstName} onChange={(e) => setFirstName(e.target.value)} style={{ width: "100%", marginTop: 4, padding: 8, borderRadius: 6, border: "1px solid #cbd5e1" }} />
                </label>
                <label style={{ fontSize: 12, color: "#475569" }}>Middle Name
                  <input value={middleName} onChange={(e) => setMiddleName(e.target.value)} style={{ width: "100%", marginTop: 4, padding: 8, borderRadius: 6, border: "1px solid #cbd5e1" }} />
                </label>
                <label style={{ fontSize: 12, color: "#475569" }}>Last Name
                  <input value={lastName} onChange={(e) => setLastName(e.target.value)} style={{ width: "100%", marginTop: 4, padding: 8, borderRadius: 6, border: "1px solid #cbd5e1" }} />
                </label>
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
                <label style={{ fontSize: 12, color: "#475569" }}>Timezone
                  <input value={timezone} onChange={(e) => setTimezone(e.target.value)} placeholder="e.g. Asia/Kolkata" style={{ width: "100%", marginTop: 4, padding: 8, borderRadius: 6, border: "1px solid #cbd5e1" }} />
                </label>
                <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, color: "#334155", marginTop: 18 }}>
                  <input type="checkbox" checked={includePhoto} onChange={(e) => setIncludePhoto(e.target.checked)} />
                  Include profile photo in applications (opt-in)
                </label>
              </div>
              <div>
                <button
                  type="button"
                  className="btn-primary"
                  disabled={saveState === "saving"}
                  onClick={() =>
                    runSave(
                      async () => {
                        await api.updateCandidateMe({ first_name: firstName, middle_name: middleName, last_name: lastName });
                        await api.updateExtendedProfile({ timezone, include_photo_in_applications: includePhoto });
                      },
                      "Personal information saved."
                    )
                  }
                >
                  Save Personal Information
                </button>
              </div>
              <hr style={{ border: "none", borderTop: "1px solid #e2e8f0" }} />
              <div>
                <h4 style={{ margin: "0 0 8px" }}>Languages ({languages.length})</h4>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 8 }}>
                  {languages.length === 0 && <span style={{ fontSize: 13, color: "#64748b" }}>No languages recorded yet.</span>}
                  {languages.map((l) => (
                    <span key={l.language_id} style={{ display: "inline-flex", alignItems: "center", gap: 6, padding: "4px 10px", background: "#f1f5f9", borderRadius: 99, fontSize: 12 }}>
                      {l.language_name} {l.proficiency ? `(${l.proficiency})` : ""}
                      <button type="button" onClick={() => runSave(() => api.deleteLanguage(l.language_id), "Language removed.")} style={{ border: "none", background: "transparent", cursor: "pointer", padding: 0, color: "#64748b" }}><Trash2 size={12} /></button>
                    </span>
                  ))}
                </div>
                <div style={{ display: "flex", gap: 8 }}>
                  <input value={newLang} onChange={(e) => setNewLang(e.target.value)} placeholder="Add language" style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
                  <button type="button" className="btn-secondary" onClick={() => newLang.trim() && runSave(() => api.addLanguage({ language_name: newLang.trim() }).then(() => setNewLang("")), "Language added.")}><Plus size={14} /> Add</button>
                </div>
              </div>
            </div>
          ) : section === "profile_info" ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              <h3 style={{ margin: 0 }}>2. Profile Information</h3>
              <label style={{ fontSize: 12, color: "#475569" }}>Professional Headline
                <input value={headline} onChange={(e) => setHeadline(e.target.value)} placeholder="e.g. Cloud & DevOps Engineer" style={{ width: "100%", marginTop: 4, padding: 8, borderRadius: 6, border: "1px solid #cbd5e1" }} />
              </label>
              <label style={{ fontSize: 12, color: "#475569" }}>About You ({aboutYou.length}/3000)
                <textarea rows={4} value={aboutYou} onChange={(e) => setAboutYou(e.target.value)} placeholder="Concise professional summary" style={{ width: "100%", marginTop: 4, padding: 8, borderRadius: 6, border: "1px solid #cbd5e1" }} />
              </label>
              <div>
                <button
                  type="button"
                  className="btn-primary"
                  disabled={saveState === "saving"}
                  onClick={() => runSave(() => api.updateExtendedProfile({ headline, about_you: aboutYou }), "Profile information saved.")}
                >
                  Save Profile Information
                </button>
              </div>
              <hr style={{ border: "none", borderTop: "1px solid #e2e8f0" }} />
              <div>
                <h4 style={{ margin: "0 0 8px" }}>Skills ({skills.length})</h4>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 8 }}>
                  {skills.length === 0 && <span style={{ fontSize: 13, color: "#64748b" }}>No skills added yet.</span>}
                  {skills.map((sk) => (
                    <span key={sk.id} style={{ display: "inline-flex", alignItems: "center", gap: 6, padding: "4px 10px", background: "#eff6ff", color: "#1e40af", borderRadius: 99, fontSize: 12 }}>
                      {sk.skill_name}
                      <button type="button" onClick={() => runSave(() => api.deleteSkill(String(sk.id)), "Skill removed.")} style={{ border: "none", background: "transparent", cursor: "pointer", padding: 0, color: "#1e40af" }}><Trash2 size={12} /></button>
                    </span>
                  ))}
                </div>
                <div style={{ display: "flex", gap: 8 }}>
                  <input value={newSkill} onChange={(e) => setNewSkill(e.target.value)} placeholder="Add skill (e.g. Kubernetes)" style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
                  <button type="button" className="btn-secondary" onClick={() => newSkill.trim() && runSave(() => api.addSkill({ skill_name: newSkill.trim() }).then(() => setNewSkill("")), "Skill added.")}><Plus size={14} /> Add</button>
                </div>
              </div>
              <div>
                <h4 style={{ margin: "8px 0" }}>Certifications ({certs.length})</h4>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 8 }}>
                  {certs.length === 0 && <span style={{ fontSize: 13, color: "#64748b" }}>No certifications added yet.</span>}
                  {certs.map((c) => (
                    <span key={c.certification_id} style={{ display: "inline-flex", alignItems: "center", gap: 6, padding: "4px 10px", background: "#f0fdf4", color: "#166534", borderRadius: 99, fontSize: 12 }}>
                      {c.name}
                      <button type="button" onClick={() => runSave(() => api.deleteCertification(c.certification_id), "Certification removed.")} style={{ border: "none", background: "transparent", cursor: "pointer", padding: 0, color: "#166534" }}><Trash2 size={12} /></button>
                    </span>
                  ))}
                </div>
                <div style={{ display: "flex", gap: 8 }}>
                  <input value={newCert} onChange={(e) => setNewCert(e.target.value)} placeholder="Add certification" style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
                  <button type="button" className="btn-secondary" onClick={() => newCert.trim() && runSave(() => api.addCertification({ name: newCert.trim() }).then(() => setNewCert("")), "Certification added.")}><Plus size={14} /> Add</button>
                </div>
              </div>
            </div>
          ) : section === "education" ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <h3 style={{ margin: 0 }}>3. Academic &amp; Professional Background ({education.length})</h3>
              {education.length === 0 && <div style={{ fontSize: 13, color: "#64748b" }}>No education records persisted yet.</div>}
              {education.map((ed, idx) => (
                <div key={ed.record_id} style={{ padding: 12, border: "1px solid #e2e8f0", borderRadius: 8, display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
                  <div>
                    <strong>{ed.degree || ed.highest_qualification || "Education"}</strong>{ed.specialization ? ` — ${ed.specialization}` : ""}
                    <div style={{ fontSize: 13, color: "#475569" }}>{ed.institution || "Institution not set"} {ed.end_year || ed.graduation_year ? `· ${ed.end_year || ed.graduation_year}` : ""}</div>
                  </div>
                  <div style={{ display: "flex", gap: 4 }}>
                    <button type="button" className="btn-secondary" disabled={idx === 0} onClick={() => moveEdu(idx, -1)} title="Move up"><ArrowUp size={13} /></button>
                    <button type="button" className="btn-secondary" disabled={idx === education.length - 1} onClick={() => moveEdu(idx, 1)} title="Move down"><ArrowDown size={13} /></button>
                    <button type="button" className="btn-secondary" onClick={() => runSave(() => api.deleteEducation(ed.record_id), "Education record deleted.")} title="Delete"><Trash2 size={13} /></button>
                  </div>
                </div>
              ))}
              <div style={{ borderTop: "1px solid #e2e8f0", paddingTop: 12, display: "grid", gridTemplateColumns: "repeat(4, 1fr) auto", gap: 8 }}>
                <input value={newEdu.degree} onChange={(e) => setNewEdu({ ...newEdu, degree: e.target.value })} placeholder="Degree" style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
                <input value={newEdu.specialization} onChange={(e) => setNewEdu({ ...newEdu, specialization: e.target.value })} placeholder="Specialization" style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
                <input value={newEdu.institution} onChange={(e) => setNewEdu({ ...newEdu, institution: e.target.value })} placeholder="University / School" style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
                <input value={newEdu.end_year} onChange={(e) => setNewEdu({ ...newEdu, end_year: e.target.value })} placeholder="Year" style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
                <button type="button" className="btn-primary" onClick={() => newEdu.institution.trim() && runSave(() => api.addEducation({ ...newEdu, graduation_year: newEdu.end_year }).then(() => setNewEdu({ degree: "", specialization: "", institution: "", end_year: "" })), "Education record added.")}>Add</button>
              </div>
            </div>
          ) : section === "experience" ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <h3 style={{ margin: 0 }}>4. Experience ({employment.length})</h3>
              {employment.length === 0 && <div style={{ fontSize: 13, color: "#64748b" }}>No employment records persisted yet.</div>}
              {employment.map((emp, idx) => (
                <div key={emp.record_id} style={{ padding: 12, border: "1px solid #e2e8f0", borderRadius: 8, display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
                  <div>
                    <strong>{emp.job_title || emp.designation || "Role"}</strong> at <strong>{emp.company_name || emp.company || "Company"}</strong>
                    <div style={{ fontSize: 13, color: "#475569" }}>{emp.location || ""} {emp.start_date || emp.start_year ? `· ${emp.start_date || emp.start_year} – ${emp.end_date || emp.end_year || "Present"}` : ""}</div>
                  </div>
                  <div style={{ display: "flex", gap: 4 }}>
                    <button type="button" className="btn-secondary" disabled={idx === 0} onClick={() => moveEmp(idx, -1)} title="Move up"><ArrowUp size={13} /></button>
                    <button type="button" className="btn-secondary" disabled={idx === employment.length - 1} onClick={() => moveEmp(idx, 1)} title="Move down"><ArrowDown size={13} /></button>
                    <button type="button" className="btn-secondary" onClick={() => runSave(() => api.deleteEmployment(emp.record_id), "Employment record deleted.")} title="Delete"><Trash2 size={13} /></button>
                  </div>
                </div>
              ))}
              <div style={{ borderTop: "1px solid #e2e8f0", paddingTop: 12, display: "grid", gridTemplateColumns: "repeat(4, 1fr) auto", gap: 8 }}>
                <input value={newEmp.job_title} onChange={(e) => setNewEmp({ ...newEmp, job_title: e.target.value })} placeholder="Job title" style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
                <input value={newEmp.company_name} onChange={(e) => setNewEmp({ ...newEmp, company_name: e.target.value })} placeholder="Company" style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
                <input value={newEmp.location} onChange={(e) => setNewEmp({ ...newEmp, location: e.target.value })} placeholder="Location" style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
                <input value={newEmp.start_year} onChange={(e) => setNewEmp({ ...newEmp, start_year: e.target.value })} placeholder="Start year" style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
                <button type="button" className="btn-primary" onClick={() => newEmp.company_name.trim() && runSave(() => api.addEmployment({ ...newEmp, start_date: newEmp.start_year ? `${newEmp.start_year}-01` : "" }).then(() => setNewEmp({ job_title: "", company_name: "", location: "", start_year: "" })), "Employment record added.")}>Add</button>
              </div>
            </div>
          ) : section === "references" ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <h3 style={{ margin: 0 }}>5. References ({references.length})</h3>
              <p style={{ margin: 0, fontSize: 13, color: "#64748b" }}>Optional. References never block profile completion.</p>
              {references.length === 0 && <div style={{ fontSize: 13, color: "#64748b" }}>No references added yet.</div>}
              {references.map((r) => (
                <div key={r.reference_id} style={{ padding: 12, border: "1px solid #e2e8f0", borderRadius: 8, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <div>
                    <strong>{r.name}</strong> {r.designation ? `· ${r.designation}` : ""} {r.company ? `at ${r.company}` : ""}
                    <div style={{ fontSize: 12, color: "#64748b" }}>{[r.relationship, r.email, r.phone_number].filter(Boolean).join(" · ")}</div>
                  </div>
                  <button type="button" className="btn-secondary" onClick={() => runSave(() => api.deleteReference(r.reference_id), "Reference deleted.")}><Trash2 size={13} /></button>
                </div>
              ))}
              <div style={{ borderTop: "1px solid #e2e8f0", paddingTop: 12, display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 8 }}>
                <input value={newRef.name} onChange={(e) => setNewRef({ ...newRef, name: e.target.value })} placeholder="Name *" style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
                <input value={newRef.designation} onChange={(e) => setNewRef({ ...newRef, designation: e.target.value })} placeholder="Designation" style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
                <input value={newRef.company} onChange={(e) => setNewRef({ ...newRef, company: e.target.value })} placeholder="Company" style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
                <input value={newRef.email} onChange={(e) => setNewRef({ ...newRef, email: e.target.value })} placeholder="Email" style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
                <input value={newRef.relationship} onChange={(e) => setNewRef({ ...newRef, relationship: e.target.value })} placeholder="Relationship" style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
                <button type="button" className="btn-primary" onClick={() => newRef.name.trim() && runSave(() => api.addReference(newRef).then(() => setNewRef({ name: "", designation: "", company: "", email: "", phone_number: "", relationship: "" })), "Reference added.")}>Add Reference</button>
              </div>
            </div>
          ) : section === "documents" ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <h3 style={{ margin: 0 }}>6. Documents ({documents.length})</h3>
              {documents.length === 0 && <div style={{ fontSize: 13, color: "#64748b" }}>No documents uploaded yet. Upload your resume below.</div>}
              {documents.map((d) => (
                <div key={d.doc_id} style={{ padding: 12, border: "1px solid #e2e8f0", borderRadius: 8, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <div>
                    <strong>{d.original_filename || d.doc_id}</strong> {d.is_primary ? <span style={{ fontSize: 11, padding: "2px 8px", background: "#dcfce7", color: "#166534", borderRadius: 99, marginLeft: 6 }}>Primary</span> : null}
                    <div style={{ fontSize: 12, color: "#64748b" }}>{d.doc_type} · {d.mime_type || "file"}</div>
                  </div>
                  <div style={{ display: "flex", gap: 6 }}>
                    {!d.is_primary && (
                      <button type="button" className="btn-secondary" onClick={() => runSave(() => api.setPrimaryDocument(d.doc_id), "Primary document updated.")}>Set Primary</button>
                    )}
                    <button type="button" className="btn-secondary" onClick={() => runSave(() => api.deleteDocument(d.doc_id), "Document deleted.")}><Trash2 size={13} /></button>
                  </div>
                </div>
              ))}
              <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
                <label className="btn-secondary" style={{ cursor: "pointer", fontSize: 13 }}>
                  Upload Resume (PDF/DOC/DOCX)
                  <input type="file" accept=".pdf,.doc,.docx" style={{ display: "none" }} onChange={(e) => { const f = e.target.files?.[0]; if (f) runSave(() => api.uploadDocument(f, "resume"), "Resume uploaded."); }} />
                </label>
                <label className="btn-secondary" style={{ cursor: "pointer", fontSize: 13 }}>
                  Upload Showcase Video (MP4/MOV/WEBM)
                  <input type="file" accept=".mp4,.mov,.webm" style={{ display: "none" }} onChange={(e) => { const f = e.target.files?.[0]; if (f) runSave(() => api.uploadVideoDocument(f), "Showcase video uploaded."); }} />
                </label>
              </div>
              <hr style={{ border: "none", borderTop: "1px solid #e2e8f0" }} />
              <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
                <input type="checkbox" checked={sendCoverLetter} onChange={(e) => setSendCoverLetter(e.target.checked)} />
                Include cover letter when supported
              </label>
              <textarea rows={3} value={coverLetterTemplate} onChange={(e) => setCoverLetterTemplate(e.target.value)} placeholder="Optional cover letter template (max 5000 chars)" style={{ width: "100%", padding: 8, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
              <div>
                <button type="button" className="btn-primary" onClick={() => runSave(() => api.updateExtendedProfile({ send_cover_letter: sendCoverLetter, cover_letter_template: coverLetterTemplate }), "Cover letter settings saved.")}>Save Cover Letter Settings</button>
              </div>
            </div>
          ) : section === "work_preferences" ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <h3 style={{ margin: 0 }}>7. Work Preferences</h3>
              <div style={{ fontSize: 13, color: "#475569" }}>Notice period: <strong>{availability.notice_period_days ?? "Not set"}</strong></div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
                <label style={{ fontSize: 12, color: "#475569" }}>Security Clearance
                  <input value={workPrefsExt.security_clearance} onChange={(e) => setWorkPrefsExt({ ...workPrefsExt, security_clearance: e.target.value })} style={{ width: "100%", marginTop: 4, padding: 8, borderRadius: 6, border: "1px solid #cbd5e1" }} />
                </label>
                <label style={{ fontSize: 12, color: "#475569" }}>Willing to Relocate
                  <input value={workPrefsExt.willing_to_relocate} onChange={(e) => setWorkPrefsExt({ ...workPrefsExt, willing_to_relocate: e.target.value })} placeholder="yes / no / maybe" style={{ width: "100%", marginTop: 4, padding: 8, borderRadius: 6, border: "1px solid #cbd5e1" }} />
                </label>
                <label style={{ fontSize: 12, color: "#475569" }}>Willing to Travel
                  <input value={workPrefsExt.willing_to_travel} onChange={(e) => setWorkPrefsExt({ ...workPrefsExt, willing_to_travel: e.target.value })} style={{ width: "100%", marginTop: 4, padding: 8, borderRadius: 6, border: "1px solid #cbd5e1" }} />
                </label>
                <label style={{ fontSize: 12, color: "#475569" }}>Driver&apos;s Licence
                  <input value={workPrefsExt.drivers_license} onChange={(e) => setWorkPrefsExt({ ...workPrefsExt, drivers_license: e.target.value })} style={{ width: "100%", marginTop: 4, padding: 8, borderRadius: 6, border: "1px solid #cbd5e1" }} />
                </label>
              </div>
              <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
                <input type="checkbox" checked={workPrefsExt.no_work_authorization} onChange={(e) => setWorkPrefsExt({ ...workPrefsExt, no_work_authorization: e.target.checked })} />
                I currently do not hold work authorization in target country
              </label>
              <div>
                <button type="button" className="btn-primary" onClick={() => runSave(() => api.updateWorkPrefsExt(workPrefsExt), "Work preferences saved.")}>Save Work Preferences</button>
              </div>
            </div>
          ) : section === "links" ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <h3 style={{ margin: 0 }}>8. Links &amp; Social Media ({links.length})</h3>
              {links.length === 0 && <div style={{ fontSize: 13, color: "#64748b" }}>No professional links added yet.</div>}
              {links.map((lk) => (
                <div key={lk.contact_id} style={{ padding: 10, border: "1px solid #e2e8f0", borderRadius: 8, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <div>
                    <strong style={{ textTransform: "capitalize" }}>{lk.link_label || lk.contact_type}</strong>
                    <div style={{ fontSize: 13, color: "#1d4ed8" }}>{lk.contact_value}</div>
                  </div>
                  <button type="button" className="btn-secondary" onClick={() => runSave(() => api.deleteContact(lk.contact_id), "Link deleted.")}><Trash2 size={13} /></button>
                </div>
              ))}
              <div style={{ borderTop: "1px solid #e2e8f0", paddingTop: 12, display: "grid", gridTemplateColumns: "140px 160px 1fr auto", gap: 8 }}>
                <select value={newLink.contact_type} onChange={(e) => setNewLink({ ...newLink, contact_type: e.target.value })} style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }}>
                  <option value="linkedin">LinkedIn</option>
                  <option value="github">GitHub</option>
                  <option value="portfolio">Portfolio</option>
                  <option value="other">Other</option>
                </select>
                <input value={newLink.link_label} onChange={(e) => setNewLink({ ...newLink, link_label: e.target.value })} placeholder="Label (optional)" style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
                <input value={newLink.contact_value} onChange={(e) => setNewLink({ ...newLink, contact_value: e.target.value })} placeholder="https://..." style={{ padding: 7, borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 }} />
                <button type="button" className="btn-primary" onClick={() => newLink.contact_value.trim() && runSave(() => api.addContact({ contact_type: newLink.contact_type, contact_value: newLink.contact_value.trim() }).then(() => setNewLink({ contact_type: "linkedin", link_label: "", contact_value: "" })), "Link added.")}>Add</button>
              </div>
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <h3 style={{ margin: 0 }}>9. Demographics (Optional)</h3>
              <p style={{ margin: 0, fontSize: 13, color: "#64748b" }}>
                All demographic declarations are optional, never inferred, never preselected, and never automatically shared with employers.
              </p>
              {eeoKeys.length === 0 ? (
                <div style={{ padding: 12, background: "#f8fafc", border: "1px solid #e2e8f0", borderRadius: 8, fontSize: 13, color: "#475569" }}>
                  No demographic declarations saved.
                </div>
              ) : (
                <div style={{ padding: 12, background: "#f8fafc", border: "1px solid #e2e8f0", borderRadius: 8, fontSize: 13 }}>
                  {eeoKeys.map((k) => (
                    <div key={k} style={{ marginBottom: 4 }}><strong>{k}:</strong> {String(eeo[k])}</div>
                  ))}
                </div>
              )}
              <div>
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={saveState === "saving"}
                  onClick={() => {
                    if (window.confirm("Clear all optional demographic declarations? This cannot be undone.")) {
                      runSave(() => api.deleteDemographics(), "All demographic declarations cleared.");
                    }
                  }}
                >
                  Withdraw &amp; Clear All Demographics
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
export default ProfilePage;
