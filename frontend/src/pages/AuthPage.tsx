import React, { useState } from "react";
import { api, setAuthSession } from "../services/api";

interface AuthPageProps {
  onAuthenticated: (user: any) => void;
}

export const AuthPage: React.FC<AuthPageProps> = ({ onAuthenticated }) => {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [username, setUsername] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      if (mode === "register") {
        await api.register({ email, username, password, full_name: fullName });
      }
      const res = await api.login({ identifier: email || username, password, device_name: "react-dashboard" });
      setAuthSession(res.access_token, res.refresh_token);
      onAuthenticated(res.user);
    } catch (err: any) {
      setError(err?.message || "Authentication failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ maxWidth: 420, margin: "48px auto", padding: 24, border: "1px solid #334155", borderRadius: 12, background: "#0f172a", color: "#f8fafc" }}>
      <h2 style={{ marginTop: 0 }}>{mode === "login" ? "Sign In" : "Create Account"}</h2>
      <form onSubmit={handleSubmit}>
        {mode === "register" && (
          <>
            <label style={{ display: "block", marginBottom: 6 }}>Full Name</label>
            <input value={fullName} onChange={(e) => setFullName(e.target.value)} style={{ width: "100%", padding: 8, marginBottom: 12 }} />
            <label style={{ display: "block", marginBottom: 6 }}>Username</label>
            <input value={username} onChange={(e) => setUsername(e.target.value)} required style={{ width: "100%", padding: 8, marginBottom: 12 }} />
          </>
        )}
        <label style={{ display: "block", marginBottom: 6 }}>{mode === "login" ? "Email or Username" : "Email"}</label>
        <input value={email} onChange={(e) => setEmail(e.target.value)} required style={{ width: "100%", padding: 8, marginBottom: 12 }} />
        <label style={{ display: "block", marginBottom: 6 }}>Password</label>
        <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required style={{ width: "100%", padding: 8, marginBottom: 12 }} />
        {error && <div style={{ color: "#f87171", marginBottom: 12 }}>{error}</div>}
        <button type="submit" disabled={busy} style={{ width: "100%", padding: 10, background: "#2563eb", color: "#fff", border: "none", borderRadius: 6, cursor: "pointer" }}>
          {busy ? "Please wait..." : mode === "login" ? "Sign In" : "Register & Sign In"}
        </button>
      </form>
      <button type="button" onClick={() => setMode(mode === "login" ? "register" : "login")} style={{ marginTop: 12, background: "transparent", color: "#93c5fd", border: "none", cursor: "pointer" }}>
        {mode === "login" ? "Need an account? Register" : "Already have an account? Sign In"}
      </button>
    </div>
  );
};
