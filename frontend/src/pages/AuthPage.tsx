import React, { useState } from "react";
import { api, ApiError, setAuthSession } from "../services/api";

interface AuthPageProps {
  onAuthenticated: (user: any) => void;
  initialMode?: "login" | "register";
}

function checkPasswordRules(pw: string, confirm: string) {
  return [
    { label: "At least 12 characters", ok: pw.length >= 12 },
    { label: "Uppercase letter", ok: /[A-Z]/.test(pw) },
    { label: "Lowercase letter", ok: /[a-z]/.test(pw) },
    { label: "At least one number", ok: /\d/.test(pw) },
    { label: "Special character", ok: /[^A-Za-z0-9]/.test(pw) },
    { label: "Matches confirmation", ok: pw.length > 0 && pw === confirm },
  ];
}

export const AuthPage: React.FC<AuthPageProps> = ({ onAuthenticated, initialMode = "login" }) => {
  const [mode, setMode] = useState<"login" | "register">(initialMode);
  const [email, setEmail] = useState("");
  const [username, setUsername] = useState("");
  const [fullName, setFullName] = useState("");
  const [mobileNumber, setMobileNumber] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState("");
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  const rules = checkPasswordRules(password, confirmPassword);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setFieldErrors({});
    if (mode === "register") {
      if (password !== confirmPassword) {
        setFieldErrors({ confirm_password: "Password and confirmation do not match." });
        return;
      }
    }
    setBusy(true);
    try {
      if (mode === "register") {
        await api.register({
          email,
          username,
          full_name: fullName,
          mobile_number: mobileNumber,
          password,
          confirm_password: confirmPassword,
        });
      }
      const res = await api.login({
        identifier: email || username,
        password,
        device_name: "react-dashboard",
      });
      setAuthSession(res.access_token, res.refresh_token);
      onAuthenticated(res.user);
    } catch (err: any) {
      if (err instanceof ApiError) {
        setError(err.message);
        setFieldErrors(err.fieldErrors || {});
      } else {
        setError(err?.message || "Authentication failed");
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ maxWidth: 460, margin: "32px auto", padding: 28, border: "1px solid #cbd5e1", borderRadius: 14, background: "#ffffff", boxShadow: "0 10px 30px rgba(15,23,42,0.06)" }}>
      <h2 style={{ margin: "0 0 6px", color: "#0f172a" }}>
        {mode === "login" ? "Sign In to Smart Job Autopilot" : "Create Candidate Account"}
      </h2>
      <p style={{ margin: "0 0 20px", fontSize: 13, color: "#475569" }}>
        {mode === "login"
          ? "Access your unified candidate profile and saved onboarding draft."
          : "One account gives you one unified, private candidate profile."}
      </p>

      <form onSubmit={handleSubmit}>
        {mode === "register" && (
          <>
            <div style={{ marginBottom: 12 }}>
              <label style={{ display: "block", fontSize: 13, fontWeight: 600, marginBottom: 4 }}>Full Name *</label>
              <input value={fullName} onChange={(e) => setFullName(e.target.value)} required placeholder="e.g. Aarav Sharma" style={{ width: "100%", padding: 9, borderRadius: 6, border: "1px solid #cbd5e1" }} />
            </div>
            <div style={{ marginBottom: 12 }}>
              <label style={{ display: "block", fontSize: 13, fontWeight: 600, marginBottom: 4 }}>Username *</label>
              <input value={username} onChange={(e) => setUsername(e.target.value)} required placeholder="min 3 characters" style={{ width: "100%", padding: 9, borderRadius: 6, border: "1px solid #cbd5e1" }} />
              {fieldErrors.username && <div style={{ color: "#dc2626", fontSize: 12, marginTop: 3 }}>{fieldErrors.username}</div>}
            </div>
            <div style={{ marginBottom: 12 }}>
              <label style={{ display: "block", fontSize: 13, fontWeight: 600, marginBottom: 4 }}>Mobile Number</label>
              <input value={mobileNumber} onChange={(e) => setMobileNumber(e.target.value)} placeholder="+91 9876543210" style={{ width: "100%", padding: 9, borderRadius: 6, border: "1px solid #cbd5e1" }} />
            </div>
          </>
        )}

        <div style={{ marginBottom: 12 }}>
          <label style={{ display: "block", fontSize: 13, fontWeight: 600, marginBottom: 4 }}>
            {mode === "login" ? "Email or Username *" : "Email *"}
          </label>
          <input type={mode === "register" ? "email" : "text"} value={email} onChange={(e) => setEmail(e.target.value)} required placeholder="you@example.com" style={{ width: "100%", padding: 9, borderRadius: 6, border: "1px solid #cbd5e1" }} />
          {fieldErrors.email && <div style={{ color: "#dc2626", fontSize: 12, marginTop: 3 }}>{fieldErrors.email}</div>}
        </div>

        <div style={{ marginBottom: 12 }}>
          <label style={{ display: "block", fontSize: 13, fontWeight: 600, marginBottom: 4 }}>Password *</label>
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required style={{ width: "100%", padding: 9, borderRadius: 6, border: "1px solid #cbd5e1" }} />
          {fieldErrors.password && <div style={{ color: "#dc2626", fontSize: 12, marginTop: 3 }}>{fieldErrors.password}</div>}
        </div>

        {mode === "register" && (
          <>
            <div style={{ marginBottom: 12 }}>
              <label style={{ display: "block", fontSize: 13, fontWeight: 600, marginBottom: 4 }}>Confirm Password *</label>
              <input type="password" value={confirmPassword} onChange={(e) => setConfirmPassword(e.target.value)} required style={{ width: "100%", padding: 9, borderRadius: 6, border: "1px solid #cbd5e1" }} />
              {fieldErrors.confirm_password && <div style={{ color: "#dc2626", fontSize: 12, marginTop: 3 }}>{fieldErrors.confirm_password}</div>}
            </div>
            <div style={{ marginBottom: 14, padding: 10, borderRadius: 8, background: "#f8fafc", border: "1px solid #e2e8f0", fontSize: 12 }}>
              <div style={{ fontWeight: 600, marginBottom: 4, color: "#334155" }}>Password Requirements</div>
              {rules.map((r) => (
                <div key={r.label} style={{ color: r.ok ? "#15803d" : "#64748b" }}>
                  {r.ok ? "✓" : "○"} {r.label}
                </div>
              ))}
            </div>
          </>
        )}

        {error && (
          <div role="alert" style={{ padding: 10, marginBottom: 12, borderRadius: 6, background: "#fef2f2", border: "1px solid #fecaca", color: "#991b1b", fontSize: 13 }}>
            {error}
          </div>
        )}

        <button type="submit" disabled={busy} style={{ width: "100%", padding: 11, background: "#1d4ed8", color: "#fff", border: "none", borderRadius: 8, fontWeight: 600, cursor: busy ? "wait" : "pointer" }}>
          {busy ? "Please wait..." : mode === "login" ? "Sign In" : "Create Account & Start Onboarding"}
        </button>
      </form>

      <button
        type="button"
        onClick={() => {
          setMode(mode === "login" ? "register" : "login");
          setError("");
          setFieldErrors({});
        }}
        style={{ marginTop: 14, background: "transparent", color: "#1d4ed8", border: "none", cursor: "pointer", fontSize: 13, padding: 0 }}
      >
        {mode === "login" ? "New candidate? Create an account" : "Already registered? Sign in"}
      </button>
    </div>
  );
};
