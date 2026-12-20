import React, { useEffect, useState } from "react";
import { api } from "../services/api";

const STEPS = [
  "Personal Info",
  "Contact & Address",
  "Education",
  "Employment & Projects",
  "Skills & Certifications",
  "Passport & Work Auth",
  "Job Preferences",
  "Documents",
  "Review & Confirm",
];

const inp: React.CSSProperties = { width: "100%", padding: "8px 10px", borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 13 };
const lbl: React.CSSProperties = { display: "block", fontSize: 12, fontWeight: 600, color: "#334155", marginBottom: 4 };
const btnPrimary: React.CSSProperties = { padding: "9px 16px", background: "#1d4ed8", color: "#fff", border: "none", borderRadius: 7, fontWeight: 600, cursor: "pointer", fontSize: 13 };
const btnGhost: React.CSSProperties = { padding: "9px 14px", background: "#f1f5f9", color: "#0f172a", border: "1px solid #cbd5e1", borderRadius: 7, fontWeight: 500, cursor: "pointer", fontSize: 13 };

export const OnboardingPage: React.FC<{ user: any; onConfirmed?: () => void }> = ({ user, onConfirmed }) => {
  const [step, setStep] = useState(1);
  const [completedSteps, setCompletedSteps] = useState<number[]>([]);
  const [status, setStatus] = useState("IN_PROGRESS");
  const [confirmedAt, setConfirmedAt] = useState("");
  const [eeo, setEeo] = useState<Record<string, string>>({});
  const [profile, setProfile] = useState<Record<string, any>>({});
  const [contacts, setContacts] = useState<any[]>([]);
  const [addresses, setAddresses] = useState<any[]>([]);
  const [education, setEducation] = useState<any[]>([]);
  const [employment, setEmployment] = useState<any[]>([]);
  const [skills, setSkills] = useState<any[]>([]);
  const [certs, setCerts] = useState<any[]>([]);
  const [languages, setLanguages] = useState<any[]>([]);
  const [passports, setPassports] = useState<any[]>([]);
  const [visas, setVisas] = useState<any[]>([]);
  const [workAuths, setWorkAuths] = useState<any[]>([]);
  const [prefs, setPrefs] = useState<any>({});
  const [documents, setDocuments] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  // Section draft forms
  const [addrForm, setAddrForm] = useState({ address_type: "current", address_line_1: "", city: "", state: "", country: "India", postal_code: "" });
  const [eduForm, setEduForm] = useState({ qualification: "", degree: "", specialization: "", institution: "", start_date: "", end_date: "", grade_type: "percentage", grade_value: "" });
  const [empForm, setEmpForm] = useState({ employer_name: "", job_title: "", employment_type: "Full-time", start_date: "", end_date: "", is_current: false, description: "" });
  const [projForm, setProjForm] = useState<Record<string, { project_name: string; client_name: string; project_role: string; technologies: string }>>({});
  const [skillForm, setSkillForm] = useState({ skill_name: "", experience_years: "", proficiency_level: "" });
  const [certForm, setCertForm] = useState({ certification_name: "", issuing_organization: "", issue_date: "" });
  const [langForm, setLangForm] = useState({ language_name: "", proficiency: "Professional" });
  const [passForm, setPassForm] = useState({ has_passport: true, holder_name: "", passport_number: "", issuing_country: "India", expiry_date: "" });
  const [visaForm, setVisaForm] = useState({ has_visa: false, visa_country: "", visa_type: "", visa_status: "" });
  const [waForm, setWaForm] = useState({ country: "India", authorization_status: "authorized", requires_sponsorship: false });
  const [availForm, setAvailForm] = useState({ notice_period_value: "", notice_period_unit: "days", employment_status: "employed" });
  const [compForm, setCompForm] = useState({ current_amount: "", expected_amount: "", currency: "INR", period: "annual" });
  const [prefLocs, setPrefLocs] = useState("");
  const [prefModes, setPrefModes] = useState("");
  const [replacePrimary, setReplacePrimary] = useState(false);

  async function loadAll() {
    setLoading(true);
    setErr("");
    try {
      const [me, ob, edu, emp, sk, cr, lg, pf, dc] = await Promise.all([
        api.getCandidateMe(),
        api.getOnboarding(),
        api.getEducation(),
        api.getEmployment(),
        api.getSkills(),
        api.getCertifications(),
        api.getLanguages(),
        api.getPreferences(),
        api.getDocuments(),
      ]);
      setProfile(me.profile || {});
      setContacts(me.contacts || []);
      const addrList = me.addresses || [];
      setAddresses(addrList);
      const primaryAddr = addrList.find((a: any) => a.is_primary) || addrList[0];
      if (primaryAddr) {
        setAddrForm({
          address_type: primaryAddr.address_type || "current",
          address_line_1: primaryAddr.address_line_1 || "",
          city: primaryAddr.city || "",
          state: primaryAddr.state || "",
          country: primaryAddr.country || "India",
          postal_code: primaryAddr.postal_code || "",
        });
      }
      setPassports(me.passports || []);
      setVisas(me.visas || []);
      setWorkAuths(me.work_authorizations || []);
      setStep(ob.current_step || 1);
      setCompletedSteps(ob.completed_steps || []);
      setStatus(ob.onboarding_status || "IN_PROGRESS");
      setConfirmedAt(ob.confirmed_at || "");
      setEeo(ob.eeo_declarations || {});
      setEducation(edu.items || []);
      setEmployment(emp.items || []);
      setSkills(sk.items || []);
      setCerts(cr.items || []);
      setLanguages(lg.items || []);
      setPrefs(pf || {});
      setDocuments(dc.items || []);
      if (pf?.availability) {
        setAvailForm({
          notice_period_value: pf.availability.notice_period_value ?? "",
          notice_period_unit: pf.availability.notice_period_unit || "days",
          employment_status: pf.availability.employment_status || "employed",
        });
      }
      if (pf?.compensation) {
        setCompForm({
          current_amount: pf.compensation.current_amount ?? "",
          expected_amount: pf.compensation.expected_amount ?? "",
          currency: pf.compensation.currency || "INR",
          period: pf.compensation.period || "annual",
        });
      }
      setPrefLocs((pf?.preferences?.preferred_location || []).map((x: any) => x.pref_value).join(", "));
      setPrefModes((pf?.preferences?.preferred_work_mode || []).map((x: any) => x.pref_value).join(", "));
    } catch (e: any) {
      setErr(e?.message || "Failed to load onboarding data.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadAll();
  }, [user?.user_id]);

  async function persistContactAddress() {
    const hasAny =
      addrForm.address_line_1.trim() ||
      addrForm.city.trim() ||
      addrForm.state.trim() ||
      addrForm.postal_code.trim() ||
      addresses.length > 0;
    if (!hasAny) return;
    const savedAddr = await api.upsertPrimaryAddress(addrForm);
    setAddresses((prev) => {
      const others = prev.filter((a) => !a.is_primary && a.address_id !== savedAddr.address_id);
      return [savedAddr, ...others];
    });
  }

  async function saveDraft(nextStep = step, markDone?: number) {
    setSaving(true);
    setMsg("");
    setErr("");
    const done = markDone ? Array.from(new Set([...completedSteps, markDone])) : completedSteps;
    try {
      if (step === 2) {
        await persistContactAddress();
      }
      const saved = await api.saveOnboarding({
        current_step: nextStep,
        completed_steps: done,
        optional_steps: [6, 8],
        onboarding_status: status === "COMPLETED" ? "COMPLETED" : "IN_PROGRESS",
        eeo_declarations: eeo,
      });
      setCompletedSteps(saved.completed_steps || done);
      setStep(saved.current_step || nextStep);
      setMsg("Draft saved.");
    } catch (e: any) {
      setErr(e?.message || "Could not save draft.");
    } finally {
      setSaving(false);
    }
  }

  async function saveContactAndNext() {
    setSaving(true);
    setMsg("");
    setErr("");
    try {
      await persistContactAddress();
      const done = Array.from(new Set([...completedSteps, 2]));
      const saved = await api.saveOnboarding({
        current_step: 3,
        completed_steps: done,
        optional_steps: [6, 8],
        onboarding_status: status === "COMPLETED" ? "COMPLETED" : "IN_PROGRESS",
        eeo_declarations: eeo,
      });
      setCompletedSteps(saved.completed_steps || done);
      setStep(saved.current_step || 3);
      setMsg("Contact & address saved.");
    } catch (e: any) {
      setErr(e?.message || "Failed to save contact & address.");
    } finally {
      setSaving(false);
    }
  }

  async function savePersonal() {
    setSaving(true);
    setMsg("");
    setErr("");
    try {
      const updated = await api.updateCandidateMe({
        first_name: profile.first_name || "",
        middle_name: profile.middle_name || "",
        last_name: profile.last_name || "",
        full_name: profile.full_name || "",
        date_of_birth: profile.date_of_birth || null,
        primary_nationality: profile.primary_nationality || "",
      });
      setProfile(updated);
      await saveDraft(2, 1);
      setMsg("Personal information saved.");
    } catch (e: any) {
      setErr(e?.message || "Failed to save personal info.");
    } finally {
      setSaving(false);
    }
  }

  async function savePreferences() {
    setSaving(true);
    setMsg("");
    setErr("");
    try {
      await api.saveAvailability({
        notice_period_value: availForm.notice_period_value === "" ? null : Number(availForm.notice_period_value),
        notice_period_unit: availForm.notice_period_unit,
        employment_status: availForm.employment_status,
      });
      await api.saveCompensation({
        current_amount: compForm.current_amount === "" ? null : Number(compForm.current_amount),
        expected_amount: compForm.expected_amount === "" ? null : Number(compForm.expected_amount),
        currency: compForm.currency,
        period: compForm.period,
      });
      await api.savePreferenceDomain("preferred_location", prefLocs.split(",").map((s) => s.trim()).filter(Boolean));
      await api.savePreferenceDomain("preferred_work_mode", prefModes.split(",").map((s) => s.trim()).filter(Boolean));
      await saveDraft(8, 7);
      setMsg("Job preferences saved.");
    } catch (e: any) {
      setErr(e?.message || "Failed to save preferences.");
    } finally {
      setSaving(false);
    }
  }

  async function handleConfirm() {
    setSaving(true);
    setErr("");
    setMsg("");
    try {
      await api.saveOnboarding({ current_step: 9, completed_steps: Array.from(new Set([...completedSteps, 9])), optional_steps: [6, 8], eeo_declarations: eeo });
      const res = await api.confirmOnboarding();
      setStatus(res.onboarding_status);
      setConfirmedAt(res.confirmed_at);
      setMsg("Onboarding confirmed! Your unified candidate profile is saved.");
    } catch (e: any) {
      setErr(e?.message || "Confirmation failed.");
    } finally {
      setSaving(false);
    }
  }

  if (loading) return <div className="card">Loading your unified candidate profile...</div>;

  const pct = Math.round((completedSteps.length / STEPS.length) * 100);

  return (
    <div>
      <div className="card" style={{ marginBottom: 16 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
          <div>
            <h2 style={{ margin: 0 }}>Candidate Onboarding Wizard</h2>
            <div style={{ fontSize: 13, color: "#475569", marginTop: 4 }}>
              Account: <strong>{user?.email}</strong> · Status: <strong>{status}</strong> · Progress: <strong>{pct}%</strong>
            </div>
          </div>
          <button style={btnGhost} onClick={() => saveDraft(step)} disabled={saving}>
            {saving ? "Saving..." : "Save Draft"}
          </button>
        </div>

        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 14 }}>
          {STEPS.map((name, idx) => {
            const num = idx + 1;
            const active = step === num;
            const done = completedSteps.includes(num);
            return (
              <button
                key={name}
                onClick={() => saveDraft(num)}
                style={{
                  padding: "6px 10px",
                  borderRadius: 999,
                  fontSize: 12,
                  border: active ? "1px solid #1d4ed8" : "1px solid #cbd5e1",
                  background: active ? "#1d4ed8" : done ? "#dcfce7" : "#f8fafc",
                  color: active ? "#fff" : done ? "#166534" : "#334155",
                  cursor: "pointer",
                  fontWeight: active ? 700 : 500,
                }}
              >
                {done ? "✓ " : `${num}. `}{name}
              </button>
            );
          })}
        </div>
        {msg && <div style={{ marginTop: 10, padding: 8, background: "#f0fdf4", color: "#166534", border: "1px solid #bbf7d0", borderRadius: 6, fontSize: 13 }}>{msg}</div>}
        {err && <div role="alert" style={{ marginTop: 10, padding: 8, background: "#fef2f2", color: "#991b1b", border: "1px solid #fecaca", borderRadius: 6, fontSize: 13 }}>{err}</div>}
      </div>

      <div className="card">
        {step === 1 && (
          <div>
            <h3>Step 1 — Personal Information</h3>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 12 }}>
              <div><label style={lbl}>First Name</label><input style={inp} value={profile.first_name || ""} onChange={(e) => setProfile({ ...profile, first_name: e.target.value })} /></div>
              <div><label style={lbl}>Middle Name</label><input style={inp} value={profile.middle_name || ""} onChange={(e) => setProfile({ ...profile, middle_name: e.target.value })} /></div>
              <div><label style={lbl}>Last Name</label><input style={inp} value={profile.last_name || ""} onChange={(e) => setProfile({ ...profile, last_name: e.target.value })} /></div>
              <div><label style={lbl}>Date of Birth (YYYY-MM-DD)</label><input style={inp} type="date" value={profile.date_of_birth || ""} onChange={(e) => setProfile({ ...profile, date_of_birth: e.target.value })} /></div>
              <div><label style={lbl}>Nationality</label><input style={inp} value={profile.primary_nationality || ""} onChange={(e) => setProfile({ ...profile, primary_nationality: e.target.value })} /></div>
            </div>
            <div style={{ marginTop: 16, display: "flex", gap: 8 }}>
              <button style={btnPrimary} onClick={savePersonal} disabled={saving}>Save &amp; Continue</button>
            </div>
          </div>
        )}

        {step === 2 && (
          <div>
            <h3>Step 2 — Contact &amp; Address</h3>
            <div style={{ marginBottom: 14, fontSize: 13 }}>
              <strong>Saved Contacts:</strong>{" "}
              {contacts.length ? contacts.map((c) => `${c.contact_type}: ${c.contact_value}`).join(" | ") : "None yet (registration email linked automatically)."}
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: 10 }}>
              <div><label style={lbl}>Address Line 1</label><input style={inp} value={addrForm.address_line_1} onChange={(e) => setAddrForm({ ...addrForm, address_line_1: e.target.value })} /></div>
              <div><label style={lbl}>City</label><input style={inp} value={addrForm.city} onChange={(e) => setAddrForm({ ...addrForm, city: e.target.value })} /></div>
              <div><label style={lbl}>State</label><input style={inp} value={addrForm.state} onChange={(e) => setAddrForm({ ...addrForm, state: e.target.value })} /></div>
              <div><label style={lbl}>Country</label><input style={inp} value={addrForm.country} onChange={(e) => setAddrForm({ ...addrForm, country: e.target.value })} /></div>
              <div><label style={lbl}>Postal Code</label><input style={inp} value={addrForm.postal_code} onChange={(e) => setAddrForm({ ...addrForm, postal_code: e.target.value })} /></div>
            </div>
            <div style={{ marginTop: 16, display: "flex", gap: 8 }}>
              <button style={btnGhost} onClick={() => saveDraft(1)} disabled={saving}>Back</button>
              <button style={btnPrimary} onClick={saveContactAndNext} disabled={saving}>{saving ? "Saving..." : "Save & Next"}</button>
            </div>
          </div>
        )}

        {step === 3 && (
          <div>
            <h3>Step 3 — Education</h3>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))", gap: 10 }}>
              <div><label style={lbl}>Qualification</label><input style={inp} placeholder="e.g. B.E." value={eduForm.qualification} onChange={(e) => setEduForm({ ...eduForm, qualification: e.target.value })} /></div>
              <div><label style={lbl}>Degree</label><input style={inp} placeholder="Bachelor of Engineering" value={eduForm.degree} onChange={(e) => setEduForm({ ...eduForm, degree: e.target.value })} /></div>
              <div><label style={lbl}>Specialization</label><input style={inp} value={eduForm.specialization} onChange={(e) => setEduForm({ ...eduForm, specialization: e.target.value })} /></div>
              <div><label style={lbl}>Institution *</label><input style={inp} value={eduForm.institution} onChange={(e) => setEduForm({ ...eduForm, institution: e.target.value })} /></div>
              <div><label style={lbl}>Start Date</label><input style={inp} type="date" value={eduForm.start_date} onChange={(e) => setEduForm({ ...eduForm, start_date: e.target.value })} /></div>
              <div><label style={lbl}>End Date</label><input style={inp} type="date" value={eduForm.end_date} onChange={(e) => setEduForm({ ...eduForm, end_date: e.target.value })} /></div>
              <div><label style={lbl}>Grade Value</label><input style={inp} value={eduForm.grade_value} onChange={(e) => setEduForm({ ...eduForm, grade_value: e.target.value })} /></div>
            </div>
            <button style={{ ...btnPrimary, marginTop: 10 }} onClick={async () => { try { await api.addEducation(eduForm); setEducation((await api.getEducation()).items); setMsg("Education added."); } catch (e: any) { setErr(e.message); } }}>+ Add Education</button>
            <div style={{ marginTop: 12 }}>
              {education.map((ed) => (
                <div key={ed.record_id} style={{ display: "flex", justifyContent: "space-between", padding: 10, borderBottom: "1px solid #e2e8f0", fontSize: 13 }}>
                  <span><strong>{ed.degree || ed.qualification}</strong> — {ed.specialization} · {ed.university}</span>
                  <button style={btnGhost} onClick={async () => { await api.deleteEducation(ed.record_id); setEducation((await api.getEducation()).items); }}>Remove</button>
                </div>
              ))}
            </div>
          </div>
        )}

        {step === 4 && (
          <div>
            <h3>Step 4 — Employment &amp; Projects</h3>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))", gap: 10 }}>
              <div><label style={lbl}>Company *</label><input style={inp} value={empForm.employer_name} onChange={(e) => setEmpForm({ ...empForm, employer_name: e.target.value })} /></div>
              <div><label style={lbl}>Designation *</label><input style={inp} value={empForm.job_title} onChange={(e) => setEmpForm({ ...empForm, job_title: e.target.value })} /></div>
              <div><label style={lbl}>Start Date</label><input style={inp} type="date" value={empForm.start_date} onChange={(e) => setEmpForm({ ...empForm, start_date: e.target.value })} /></div>
              <div><label style={lbl}>End Date</label><input style={inp} type="date" disabled={empForm.is_current} value={empForm.end_date} onChange={(e) => setEmpForm({ ...empForm, end_date: e.target.value })} /></div>
              <div style={{ display: "flex", alignItems: "center", gap: 6, marginTop: 18 }}>
                <input type="checkbox" checked={empForm.is_current} onChange={(e) => setEmpForm({ ...empForm, is_current: e.target.checked })} /> <span style={{ fontSize: 13 }}>Current Role</span>
              </div>
            </div>
            <button style={{ ...btnPrimary, marginTop: 10 }} onClick={async () => { try { await api.addEmployment(empForm); setEmployment((await api.getEmployment()).items); setMsg("Employment added."); } catch (e: any) { setErr(e.message); } }}>+ Add Employment</button>
            <div style={{ marginTop: 12 }}>
              {employment.map((em) => (
                <div key={em.record_id} style={{ padding: 10, borderBottom: "1px solid #e2e8f0", fontSize: 13 }}>
                  <div style={{ display: "flex", justifyContent: "space-between" }}>
                    <span><strong>{em.job_title}</strong> at {em.company} ({em.start_date || "?"} – {em.currently_working ? "Present" : em.end_date || "?"})</span>
                    <button style={btnGhost} onClick={async () => { await api.deleteEmployment(em.record_id); setEmployment((await api.getEmployment()).items); }}>Remove</button>
                  </div>
                  {(em.projects || []).map((p: any) => <div key={p.project_id} style={{ marginLeft: 16, fontSize: 12, color: "#475569" }}>• Project: {p.project_name} ({p.client_name || "internal"})</div>)}
                  <div style={{ display: "flex", gap: 6, marginTop: 6 }}>
                    <input style={{ ...inp, maxWidth: 200 }} placeholder="Add project name" value={projForm[em.record_id]?.project_name || ""} onChange={(e) => setProjForm({ ...projForm, [em.record_id]: { ...(projForm[em.record_id] || { client_name: "", project_role: "", technologies: "" }), project_name: e.target.value } })} />
                    <button style={btnGhost} onClick={async () => {
                      const pf = projForm[em.record_id];
                      if (!pf?.project_name) return;
                      await api.addProject(em.record_id, { project_name: pf.project_name, client_name: pf.client_name || "", project_role: pf.project_role || "", technologies: [] });
                      setEmployment((await api.getEmployment()).items);
                    }}>+ Project</button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {step === 5 && (
          <div>
            <h3>Step 5 — Skills, Certifications &amp; Languages</h3>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 12 }}>
              <input style={{ ...inp, maxWidth: 200 }} placeholder="Skill (e.g. AWS)" value={skillForm.skill_name} onChange={(e) => setSkillForm({ ...skillForm, skill_name: e.target.value })} />
              <input style={{ ...inp, maxWidth: 120 }} placeholder="Years" type="number" value={skillForm.experience_years} onChange={(e) => setSkillForm({ ...skillForm, experience_years: e.target.value })} />
              <button style={btnPrimary} onClick={async () => { await api.addSkill({ skill_name: skillForm.skill_name, experience_years: skillForm.experience_years ? Number(skillForm.experience_years) : null }); setSkills((await api.getSkills()).items); setSkillForm({ skill_name: "", experience_years: "", proficiency_level: "" }); }}>+ Skill</button>
            </div>
            <div style={{ marginBottom: 12, fontSize: 13 }}>{skills.map((s) => <span key={s.evidence_id} style={{ display: "inline-block", marginRight: 6, marginBottom: 6, padding: "4px 8px", background: "#eff6ff", borderRadius: 6 }}>{s.skill} {s.experience_years != null ? `(${s.experience_years}y)` : ""} <button style={{ border: "none", background: "transparent", cursor: "pointer" }} onClick={async () => { await api.deleteSkill(s.evidence_id); setSkills((await api.getSkills()).items); }}>×</button></span>)}</div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 12 }}>
              <input style={{ ...inp, maxWidth: 240 }} placeholder="Certification" value={certForm.certification_name} onChange={(e) => setCertForm({ ...certForm, certification_name: e.target.value })} />
              <input style={{ ...inp, maxWidth: 180 }} placeholder="Issuer" value={certForm.issuing_organization} onChange={(e) => setCertForm({ ...certForm, issuing_organization: e.target.value })} />
              <button style={btnGhost} onClick={async () => { await api.addCertification(certForm); setCerts((await api.getCertifications()).items); setCertForm({ certification_name: "", issuing_organization: "", issue_date: "" }); }}>+ Certification</button>
            </div>
            <div style={{ marginBottom: 12, fontSize: 13 }}>{certs.map((c) => <div key={c.certification_id}>{c.name} — {c.issuer} <button onClick={async () => { await api.deleteCertification(c.certification_id); setCerts((await api.getCertifications()).items); }}>Remove</button></div>)}</div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <input style={{ ...inp, maxWidth: 200 }} placeholder="Language (e.g. English)" value={langForm.language_name} onChange={(e) => setLangForm({ ...langForm, language_name: e.target.value })} />
              <button style={btnGhost} onClick={async () => { await api.addLanguage(langForm); setLanguages((await api.getLanguages()).items); setLangForm({ language_name: "", proficiency: "Professional" }); }}>+ Language</button>
            </div>
            <div style={{ marginTop: 8, fontSize: 13 }}>{languages.map((l) => <span key={l.language_id} style={{ marginRight: 8 }}>{l.language_name} ({l.proficiency}) <button onClick={async () => { await api.deleteLanguage(l.language_id); setLanguages((await api.getLanguages()).items); }}>×</button></span>)}</div>
          </div>
        )}

        {step === 6 && (
          <div>
            <h3>Step 6 — Passport, Visa &amp; Work Authorization (Optional)</h3>
            <p style={{ fontSize: 12, color: "#475569" }}>Sensitive values are masked and never returned in plaintext.</p>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))", gap: 10 }}>
              <div><label style={lbl}>Passport Number</label><input style={inp} type="password" placeholder="Stored encrypted & masked" value={passForm.passport_number} onChange={(e) => setPassForm({ ...passForm, passport_number: e.target.value })} /></div>
              <div><label style={lbl}>Issuing Country</label><input style={inp} value={passForm.issuing_country} onChange={(e) => setPassForm({ ...passForm, issuing_country: e.target.value })} /></div>
              <div><label style={lbl}>Holder Name</label><input style={inp} value={passForm.holder_name} onChange={(e) => setPassForm({ ...passForm, holder_name: e.target.value })} /></div>
            </div>
            <button style={{ ...btnGhost, marginTop: 8 }} onClick={async () => { await api.addPassport(passForm); setPassports((await api.getCandidateMe()).passports || []); setPassForm({ ...passForm, passport_number: "" }); setMsg("Passport saved (masked)."); }}>Save Passport</button>
            <div style={{ fontSize: 13, marginTop: 6 }}>{passports.map((p) => <div key={p.passport_id}>Passport: {p.passport_number_masked} ({p.issuing_country})</div>)}</div>
            <hr style={{ margin: "14px 0", borderColor: "#e2e8f0" }} />
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <input style={{ ...inp, maxWidth: 160 }} placeholder="Visa Country" value={visaForm.visa_country} onChange={(e) => setVisaForm({ ...visaForm, visa_country: e.target.value })} />
              <input style={{ ...inp, maxWidth: 140 }} placeholder="Visa Type" value={visaForm.visa_type} onChange={(e) => setVisaForm({ ...visaForm, visa_type: e.target.value })} />
              <button style={btnGhost} onClick={async () => { await api.addVisa({ ...visaForm, has_visa: true }); setVisas((await api.getCandidateMe()).visas || []); }}>+ Visa</button>
            </div>
            <div style={{ fontSize: 13, marginTop: 6 }}>{visas.map((v) => <div key={v.visa_id}>Visa: {v.visa_country} — {v.visa_type}</div>)}</div>
            <hr style={{ margin: "14px 0", borderColor: "#e2e8f0" }} />
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <input style={{ ...inp, maxWidth: 160 }} placeholder="Country" value={waForm.country} onChange={(e) => setWaForm({ ...waForm, country: e.target.value })} />
              <input style={{ ...inp, maxWidth: 180 }} placeholder="Status (e.g. authorized)" value={waForm.authorization_status} onChange={(e) => setWaForm({ ...waForm, authorization_status: e.target.value })} />
              <button style={btnGhost} onClick={async () => { await api.upsertWorkAuth(waForm); setWorkAuths((await api.getCandidateMe()).work_authorizations || []); setMsg("Work authorization saved."); }}>Save Work Authorization</button>
            </div>
            <div style={{ fontSize: 13, marginTop: 6 }}>{workAuths.map((w) => <div key={w.auth_id}>{w.country}: {w.authorization_status}</div>)}</div>
          </div>
        )}

        {step === 7 && (
          <div>
            <h3>Step 7 — Job Preferences</h3>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))", gap: 10 }}>
              <div><label style={lbl}>Current Salary</label><input style={inp} type="number" value={compForm.current_amount} onChange={(e) => setCompForm({ ...compForm, current_amount: e.target.value })} /></div>
              <div><label style={lbl}>Expected Salary</label><input style={inp} type="number" value={compForm.expected_amount} onChange={(e) => setCompForm({ ...compForm, expected_amount: e.target.value })} /></div>
              <div><label style={lbl}>Currency (e.g. INR, USD)</label><input style={inp} value={compForm.currency} onChange={(e) => setCompForm({ ...compForm, currency: e.target.value })} /></div>
              <div><label style={lbl}>Period (annual/monthly)</label><input style={inp} value={compForm.period} onChange={(e) => setCompForm({ ...compForm, period: e.target.value })} /></div>
              <div><label style={lbl}>Notice Period</label><input style={inp} type="number" value={availForm.notice_period_value} onChange={(e) => setAvailForm({ ...availForm, notice_period_value: e.target.value })} /></div>
              <div><label style={lbl}>Unit</label><select style={inp} value={availForm.notice_period_unit} onChange={(e) => setAvailForm({ ...availForm, notice_period_unit: e.target.value })}><option value="days">days</option><option value="weeks">weeks</option><option value="months">months</option><option value="immediate">immediate</option></select></div>
              <div><label style={lbl}>Preferred Locations (comma-sep)</label><input style={inp} value={prefLocs} onChange={(e) => setPrefLocs(e.target.value)} /></div>
              <div><label style={lbl}>Work Mode (Remote/Hybrid/Onsite)</label><input style={inp} value={prefModes} onChange={(e) => setPrefModes(e.target.value)} /></div>
            </div>
            <button style={{ ...btnPrimary, marginTop: 12 }} onClick={savePreferences} disabled={saving}>Save Preferences &amp; Continue</button>
          </div>
        )}

        {step === 8 && (
          <div>
            <h3>Step 8 — Documents &amp; Resume Upload (Optional)</h3>
            <p style={{ fontSize: 12, color: "#475569" }}>Allowed: PDF, DOC, DOCX, PNG, JPG (max 10 MB). Stored privately per candidate.</p>
            <input type="file" accept=".pdf,.doc,.docx,.png,.jpg,.jpeg" onChange={async (e) => {
              const f = e.target.files?.[0];
              if (!f) return;
              try {
                await api.uploadDocument(f, "resume", "", replacePrimary);
                setDocuments((await api.getDocuments()).items);
                setMsg(`Uploaded ${f.name} securely.`);
              } catch (ex: any) {
                setErr(ex?.message || "Upload failed.");
              }
            }} />
            <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12, marginTop: 8 }}>
              <input type="checkbox" checked={replacePrimary} onChange={(e) => setReplacePrimary(e.target.checked)} /> Replace existing primary resume
            </label>
            <div style={{ marginTop: 12 }}>
              {documents.map((d) => (
                <div key={d.doc_id} style={{ display: "flex", justifyContent: "space-between", fontSize: 13, padding: 8, borderBottom: "1px solid #e2e8f0" }}>
                  <span>{d.original_filename || d.filename} {d.is_primary ? "(Primary)" : ""}</span>
                  <button style={btnGhost} onClick={async () => { await api.deleteDocument(d.doc_id); setDocuments((await api.getDocuments()).items); }}>Remove</button>
                </div>
              ))}
            </div>
          </div>
        )}

        {step === 9 && (
          <div>
            <h3>Step 9 — Review &amp; Confirm</h3>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 10, fontSize: 13, marginBottom: 14 }}>
              <div style={{ padding: 10, background: "#f8fafc", borderRadius: 8 }}><strong>Personal</strong><div>{profile.full_name || "—"}</div><button style={{ ...btnGhost, marginTop: 6, padding: "4px 8px", fontSize: 11 }} onClick={() => setStep(1)}>Edit</button></div>
              <div style={{ padding: 10, background: "#f8fafc", borderRadius: 8 }}><strong>Education</strong><div>{education.length} record(s)</div><button style={{ ...btnGhost, marginTop: 6, padding: "4px 8px", fontSize: 11 }} onClick={() => setStep(3)}>Edit</button></div>
              <div style={{ padding: 10, background: "#f8fafc", borderRadius: 8 }}><strong>Employment</strong><div>{employment.length} record(s)</div><button style={{ ...btnGhost, marginTop: 6, padding: "4px 8px", fontSize: 11 }} onClick={() => setStep(4)}>Edit</button></div>
              <div style={{ padding: 10, background: "#f8fafc", borderRadius: 8 }}><strong>Skills &amp; Certs</strong><div>{skills.length} skills, {certs.length} certs</div><button style={{ ...btnGhost, marginTop: 6, padding: "4px 8px", fontSize: 11 }} onClick={() => setStep(5)}>Edit</button></div>
              <div style={{ padding: 10, background: "#f8fafc", borderRadius: 8 }}><strong>Documents</strong><div>{documents.length} file(s)</div><button style={{ ...btnGhost, marginTop: 6, padding: "4px 8px", fontSize: 11 }} onClick={() => setStep(8)}>Edit</button></div>
            </div>
            <div style={{ padding: 12, background: "#f8fafc", borderRadius: 8, border: "1px solid #e2e8f0", marginBottom: 14 }}>
              <div style={{ fontWeight: 600, fontSize: 13 }}>Optional Self-Identification (EEO — Never Preselected)</div>
              <p style={{ fontSize: 12, color: "#64748b", margin: "4px 0 8px" }}>Leaving these unanswered never blocks onboarding or affects your profile.</p>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 10 }}>
                <div>
                  <label style={lbl}>Disability Declaration (optional)</label>
                  <select style={inp} value={eeo.disability || ""} onChange={(e) => setEeo({ ...eeo, disability: e.target.value })}>
                    <option value="">Prefer not to answer / Unanswered</option>
                    <option value="yes">Yes</option>
                    <option value="no">No</option>
                  </select>
                </div>
                <div>
                  <label style={lbl}>Protected Veteran Status (optional)</label>
                  <select style={inp} value={eeo.veteran || ""} onChange={(e) => setEeo({ ...eeo, veteran: e.target.value })}>
                    <option value="">Prefer not to answer / Unanswered</option>
                    <option value="yes">Yes</option>
                    <option value="no">No</option>
                  </select>
                </div>
              </div>
            </div>
            <button style={btnPrimary} onClick={handleConfirm} disabled={saving}>
              {status === "COMPLETED" ? "Re-confirm Profile" : "Confirm & Complete Onboarding"}
            </button>
            {status === "COMPLETED" && onConfirmed && (
              <button style={{ ...btnPrimary, marginLeft: 8, background: "#15803d" }} onClick={onConfirmed}>
                Proceed to 7-Day Free Trial →
              </button>
            )}
            {confirmedAt && <span style={{ marginLeft: 10, fontSize: 12, color: "#15803d" }}>Confirmed at {confirmedAt}</span>}
          </div>
        )}

        <div style={{ marginTop: 20, display: "flex", justifyContent: "space-between", borderTop: "1px solid #e2e8f0", paddingTop: 14 }}>
          <button style={btnGhost} disabled={step <= 1} onClick={() => saveDraft(step - 1)}>← Back</button>
          <button style={btnPrimary} disabled={step >= 9} onClick={() => saveDraft(step + 1, step)}>Save &amp; Next →</button>
        </div>
      </div>
    </div>
  );
};
