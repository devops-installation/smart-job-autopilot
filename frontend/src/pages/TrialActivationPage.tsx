import React, { useEffect, useState } from "react";
import { CheckCircle2, Clock, ShieldAlert, Sparkles } from "lucide-react";
import { api } from "../services/api";

interface TrialActivationPageProps {
  onGoToOnboarding: () => void;
  onGoToDashboard: () => void;
  onTrialUpdated?: (trial: any) => void;
}

function formatLocal(isoUtc: string): string {
  if (!isoUtc) return "—";
  try {
    return new Date(isoUtc).toLocaleString();
  } catch {
    return isoUtc;
  }
}

export const TrialActivationPage: React.FC<TrialActivationPageProps> = ({
  onGoToOnboarding,
  onGoToDashboard,
  onTrialUpdated,
}) => {
  const [trial, setTrial] = useState<any | null>(null);
  const [loading, setLoading] = useState(true);
  const [activating, setActivating] = useState(false);
  const [error, setError] = useState("");

  async function loadStatus() {
    setLoading(true);
    setError("");
    try {
      const res = await api.getTrialStatus();
      setTrial(res);
      onTrialUpdated?.(res);
    } catch (e: any) {
      setError(e?.message || "Could not load trial status.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadStatus();
  }, []);

  async function handleActivate() {
    setActivating(true);
    setError("");
    try {
      const res = await api.activateTrial();
      setTrial(res);
      onTrialUpdated?.(res);
    } catch (e: any) {
      setError(e?.message || "Trial activation failed.");
    } finally {
      setActivating(false);
    }
  }

  if (loading) {
    return <div className="card">Checking your onboarding eligibility and trial status...</div>;
  }

  const status = trial?.trial_status || "NOT_STARTED";
  const elig = trial?.eligibility || {};

  return (
    <div style={{ maxWidth: 680, margin: "0 auto" }}>
      <div className="card" style={{ padding: 28 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 8 }}>
          <Sparkles size={22} color="#1d4ed8" />
          <h2 style={{ margin: 0 }}>7-Day Free Trial</h2>
        </div>
        <p style={{ color: "#475569", fontSize: 14, marginTop: 0 }}>
          Your trial begins only when you explicitly click <strong>Start 7-Day Free Trial</strong> after confirming your onboarding profile.
        </p>

        <div style={{ padding: 14, background: "#f8fafc", borderRadius: 8, border: "1px solid #e2e8f0", marginBottom: 16, fontSize: 13 }}>
          <div style={{ fontWeight: 700, marginBottom: 6 }}>What the 7-day trial includes:</div>
          <ul style={{ margin: 0, paddingLeft: 18, lineHeight: 1.7, color: "#334155" }}>
            <li>Unified canonical candidate profile &amp; private resume management</li>
            <li>Authenticated Chrome extension &amp; multi-portal form intelligence</li>
            <li>Application tracking, pending-question resolution &amp; diagnostics</li>
          </ul>
        </div>

        {error && (
          <div role="alert" style={{ padding: 12, marginBottom: 14, borderRadius: 8, background: "#fef2f2", border: "1px solid #fecaca", color: "#991b1b", fontSize: 13 }}>
            <div>{error}</div>
            <button type="button" onClick={loadStatus} style={{ marginTop: 8, padding: "6px 12px", borderRadius: 6, border: "1px solid #fca5a5", background: "#fff", cursor: "pointer", fontSize: 12 }}>
              Retry Status Check
            </button>
          </div>
        )}

        {status === "ACTIVE" && (
          <div style={{ padding: 16, borderRadius: 10, background: "#f0fdf4", border: "1px solid #bbf7d0", color: "#166534" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, fontWeight: 700, fontSize: 16 }}>
              <CheckCircle2 size={20} /> Your 7-Day Free Trial is ACTIVE
            </div>
            <div style={{ marginTop: 8, fontSize: 13, lineHeight: 1.6 }}>
              <div><strong>Remaining:</strong> {trial.remaining_days}d {trial.remaining_hours}h</div>
              <div><strong>Activated (Local Time):</strong> {formatLocal(trial.activated_at)}</div>
              <div><strong>Expires (Local Time):</strong> {formatLocal(trial.expires_at)}</div>
            </div>
            <button type="button" onClick={onGoToDashboard} style={{ marginTop: 14, padding: "10px 18px", background: "#15803d", color: "#fff", border: "none", borderRadius: 8, fontWeight: 600, cursor: "pointer" }}>
              Go to Dashboard →
            </button>
          </div>
        )}

        {status === "EXPIRED" && (
          <div style={{ padding: 16, borderRadius: 10, background: "#fef2f2", border: "1px solid #fecaca", color: "#991b1b" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, fontWeight: 700 }}>
              <Clock size={18} /> Your 7-Day Trial Has Expired
            </div>
            <div style={{ marginTop: 6, fontSize: 13 }}>
              Expired on {formatLocal(trial.expires_at)}. Expired trials cannot be restarted.
            </div>
          </div>
        )}

        {status === "NOT_STARTED" && !elig.onboarding_completed && (
          <div style={{ padding: 16, borderRadius: 10, background: "#fffbeb", border: "1px solid #fde68a", color: "#92400e" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, fontWeight: 700 }}>
              <ShieldAlert size={18} /> Onboarding Incomplete
            </div>
            <p style={{ fontSize: 13, margin: "6px 0 12px" }}>
              Please complete initial onboarding and confirm your profile before activating your 7-day free trial.
            </p>
            <button type="button" onClick={onGoToOnboarding} style={{ padding: "9px 16px", background: "#d97706", color: "#fff", border: "none", borderRadius: 8, fontWeight: 600, cursor: "pointer" }}>
              Resume Onboarding →
            </button>
          </div>
        )}

        {status === "NOT_STARTED" && elig.onboarding_completed && !elig.profile_confirmed && (
          <div style={{ padding: 16, borderRadius: 10, background: "#fffbeb", border: "1px solid #fde68a", color: "#92400e" }}>
            <div style={{ fontWeight: 700 }}>Profile Awaiting Confirmation</div>
            <p style={{ fontSize: 13, margin: "6px 0 12px" }}>
              Please confirm your profile in Step 9 of Onboarding before starting your trial.
            </p>
            <button type="button" onClick={onGoToOnboarding} style={{ padding: "9px 16px", background: "#d97706", color: "#fff", border: "none", borderRadius: 8, fontWeight: 600, cursor: "pointer" }}>
              Go to Review &amp; Confirm →
            </button>
          </div>
        )}

        {status === "NOT_STARTED" && elig.eligible && (
          <div style={{ padding: 16, borderRadius: 10, background: "#eff6ff", border: "1px solid #bfdbfe" }}>
            <div style={{ fontWeight: 700, color: "#1e40af", marginBottom: 6 }}>
              Profile Confirmed — Eligible to Activate
            </div>
            <p style={{ fontSize: 13, color: "#334155", margin: "0 0 14px" }}>
              Click below to activate your 7-day free trial. Your 7-day countdown starts immediately upon confirmation from the server.
            </p>
            <button
              type="button"
              onClick={handleActivate}
              disabled={activating}
              style={{ padding: "11px 22px", background: "#1d4ed8", color: "#fff", border: "none", borderRadius: 8, fontWeight: 700, cursor: activating ? "wait" : "pointer" }}
            >
              {activating ? "Activating 7-Day Trial..." : "Start 7-Day Free Trial"}
            </button>
          </div>
        )}
      </div>
    </div>
  );
};
