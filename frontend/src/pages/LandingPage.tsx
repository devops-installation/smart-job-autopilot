import React from "react";
import { CheckCircle2, Chrome, FileText, Lock, ShieldCheck, Sparkles, Workflow } from "lucide-react";

interface LandingPageProps {
  onStartTrial: () => void;
  onSignIn: () => void;
}

const PLATFORMS = ["Naukri", "LinkedIn", "Indeed", "Workday", "Greenhouse", "Lever", "Hirist", "Instahire", "Generic ATS"];

const FAQS = [
  {
    q: "When does the 7-day free trial begin?",
    a: "Your trial never starts on registration alone. It begins only after you complete initial onboarding, confirm your profile, and explicitly click Start 7-Day Free Trial.",
  },
  {
    q: "Does Smart Job Autopilot invent missing candidate answers?",
    a: "No. Canonical candidate facts stay strictly tied to your verified records, and missing or conflicting answers are flagged for your review rather than fabricated.",
  },
  {
    q: "How does the Chrome extension work with my browser?",
    a: "The local Chrome extension interacts directly with application forms in your own browser while fetching only your authenticated candidate data from the backend.",
  },
  {
    q: "Is my resume and identity data isolated?",
    a: "Yes. Every account has one unified candidate profile scoped by server-verified identity, private document storage, and masked sensitive fields.",
  },
];

export const LandingPage: React.FC<LandingPageProps> = ({ onStartTrial, onSignIn }) => {
  return (
    <div style={{ minHeight: "100vh", background: "#f8fafc", color: "#0f172a", fontFamily: "system-ui, -apple-system, sans-serif" }}>
      <header style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "16px 32px", background: "#ffffff", borderBottom: "1px solid #e2e8f0", flexWrap: "wrap", gap: 12 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <div style={{ width: 32, height: 32, borderRadius: 8, background: "#1d4ed8", color: "#fff", display: "grid", placeItems: "center", fontWeight: 800 }}>S</div>
          <div>
            <div style={{ fontWeight: 800, fontSize: 16, letterSpacing: "-0.02em" }}>Smart Job Autopilot</div>
            <div style={{ fontSize: 11, color: "#64748b" }}>Candidate Intelligence &amp; Application Automation</div>
          </div>
        </div>
        <div style={{ display: "flex", gap: 10 }}>
          <button type="button" onClick={onSignIn} style={{ padding: "9px 16px", background: "#ffffff", color: "#0f172a", border: "1px solid #cbd5e1", borderRadius: 8, fontWeight: 600, cursor: "pointer" }}>
            Sign In
          </button>
          <button type="button" onClick={onStartTrial} style={{ padding: "9px 18px", background: "#1d4ed8", color: "#ffffff", border: "none", borderRadius: 8, fontWeight: 600, cursor: "pointer" }}>
            Start 7-Day Free Trial
          </button>
        </div>
      </header>

      <main style={{ maxWidth: 1100, margin: "0 auto", padding: "48px 24px" }}>
        <section style={{ textAlign: "center", maxWidth: 780, margin: "0 auto 56px" }}>
          <div style={{ display: "inline-flex", alignItems: "center", gap: 6, padding: "5px 12px", borderRadius: 999, background: "#dbeafe", color: "#1e40af", fontSize: 12, fontWeight: 600, marginBottom: 16 }}>
            <Sparkles size={14} /> One Unified Candidate Profile · Multi-Portal Form Intelligence
          </div>
          <h1 style={{ fontSize: "clamp(28px, 4vw, 44px)", lineHeight: 1.15, margin: "0 0 16px", fontWeight: 800 }}>
            One Verified Profile. Smarter Job Applications Across Every Portal.
          </h1>
          <p style={{ fontSize: 17, color: "#475569", lineHeight: 1.6, margin: "0 0 28px" }}>
            Build one structured, canonical candidate profile for your education, employment, projects, skills, and resumes — then pair it with our Chrome extension and semi-auto verification workflow.
          </p>
          <div style={{ display: "flex", justifyContent: "center", gap: 12, flexWrap: "wrap" }}>
            <button type="button" onClick={onStartTrial} style={{ padding: "13px 24px", background: "#1d4ed8", color: "#fff", border: "none", borderRadius: 10, fontSize: 15, fontWeight: 700, cursor: "pointer" }}>
              Start 7-Day Free Trial
            </button>
            <button type="button" onClick={onSignIn} style={{ padding: "13px 22px", background: "#fff", color: "#0f172a", border: "1px solid #cbd5e1", borderRadius: 10, fontSize: 15, fontWeight: 600, cursor: "pointer" }}>
              Sign In to Existing Account
            </button>
          </div>
          <div style={{ marginTop: 12, fontSize: 12, color: "#64748b" }}>
            7-day trial activates only after you complete and confirm onboarding.
          </div>
        </section>

        <section style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(230px, 1fr))", gap: 16, marginBottom: 48 }}>
          {[
            { icon: <Workflow size={20} color="#1d4ed8" />, title: "1. Register & Onboard", desc: "Create your account and complete your structured 9-step candidate profile at your own pace with saved drafts." },
            { icon: <CheckCircle2 size={20} color="#1d4ed8" />, title: "2. Confirm & Start Trial", desc: "Review your unified profile, confirm accuracy, and explicitly activate your 7-day trial." },
            { icon: <Chrome size={20} color="#1d4ed8" />, title: "3. Connect Extension", desc: "Use the local Chrome extension to inspect forms and fill fields in your own browser." },
            { icon: <FileText size={20} color="#1d4ed8" />, title: "4. Verified Tracking", desc: "Track applications, pending questions, and resume versions from one command center." },
          ].map((item) => (
            <div key={item.title} style={{ background: "#fff", padding: 20, borderRadius: 12, border: "1px solid #e2e8f0" }}>
              <div style={{ marginBottom: 10 }}>{item.icon}</div>
              <h3 style={{ margin: "0 0 6px", fontSize: 16 }}>{item.title}</h3>
              <p style={{ margin: 0, fontSize: 13, color: "#475569", lineHeight: 1.5 }}>{item.desc}</p>
            </div>
          ))}
        </section>

        <section style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))", gap: 20, marginBottom: 48 }}>
          <div style={{ background: "#fff", padding: 24, borderRadius: 12, border: "1px solid #e2e8f0" }}>
            <h3 style={{ marginTop: 0 }}>Supported Platforms</h3>
            <p style={{ fontSize: 13, color: "#475569", marginBottom: 12 }}>
              Built with dedicated adapters plus our website-independent universal form engine:
            </p>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
              {PLATFORMS.map((p) => (
                <span key={p} style={{ padding: "5px 10px", background: "#f1f5f9", borderRadius: 999, fontSize: 12, fontWeight: 600, color: "#334155" }}>{p}</span>
              ))}
            </div>
          </div>

          <div style={{ background: "#fff", padding: 24, borderRadius: 12, border: "1px solid #e2e8f0" }}>
            <h3 style={{ marginTop: 0, display: "flex", alignItems: "center", gap: 8 }}>
              <ShieldCheck size={18} color="#15803d" /> Privacy &amp; Data Control
            </h3>
            <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13, color: "#475569", lineHeight: 1.7 }}>
              <li>Strict per-candidate isolation — no cross-account access.</li>
              <li>Private resume storage — never exposed via public URLs.</li>
              <li>Optional demographics never preselected or inferred.</li>
              <li>Semi-auto review gates before final submission.</li>
            </ul>
          </div>
        </section>

        <section style={{ background: "#fff", padding: 24, borderRadius: 12, border: "1px solid #e2e8f0", marginBottom: 48 }}>
          <h3 style={{ marginTop: 0, display: "flex", alignItems: "center", gap: 8 }}>
            <Lock size={17} color="#1d4ed8" /> Frequently Asked Questions
          </h3>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: 16 }}>
            {FAQS.map((f) => (
              <div key={f.q}>
                <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 4 }}>{f.q}</div>
                <div style={{ fontSize: 13, color: "#475569", lineHeight: 1.5 }}>{f.a}</div>
              </div>
            ))}
          </div>
        </section>
      </main>
    </div>
  );
};
