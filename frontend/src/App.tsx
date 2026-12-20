import { useEffect, useState } from "react";
import { Activity, AlertTriangle, BookOpen, Briefcase, Chrome, ClipboardList, LayoutDashboard, LogOut, Sparkles, UserCheck, Wifi, WifiOff } from "lucide-react";
import { ApplicationDrawer } from "./components/ApplicationDrawer";
import { ApplicationsPage } from "./pages/ApplicationsPage";
import { AuthPage } from "./pages/AuthPage";
import { AutomationPage } from "./pages/AutomationPage";
import { DashboardPage } from "./pages/DashboardPage";
import { DiagnosticsPage } from "./pages/DiagnosticsPage";
import { ExtensionSetupPage } from "./pages/ExtensionSetupPage";
import { KnowledgeBasePage } from "./pages/KnowledgeBasePage";
import { LandingPage } from "./pages/LandingPage";
import { OnboardingPage } from "./pages/OnboardingPage";
import { ProfilePage } from "./pages/ProfilePage";
import { ProfileResumesPage } from "./pages/ProfileResumesPage";
import { TrialActivationPage } from "./pages/TrialActivationPage";
import { api, clearAuthSession, getAuthToken, getRefreshToken, WS_URL } from "./services/api";
import type { DashboardResponse, NavTab } from "./types";

const VALID_TABS: NavTab[] = ["overview", "my-profile", "onboarding", "trial", "extension", "applications", "knowledge", "automation", "diagnostics", "profile"];

function parseTabFromHash(): NavTab | null {
  const raw = window.location.hash.replace(/^#\/?/, "").split("?")[0] as NavTab;
  return VALID_TABS.includes(raw) ? raw : null;
}

export function App() {
  const [darkMode, setDarkMode] = useState<boolean>(() => {
    try {
      return localStorage.getItem("sja_theme") === "dark";
    } catch {
      return false;
    }
  });
  const [activeTab, setActiveTab] = useState<NavTab>(() => parseTabFromHash() || "overview");
  const [publicView, setPublicView] = useState<"landing" | "login" | "register">("landing");
  const [authUser, setAuthUser] = useState<any | null>(null);
  const [trialInfo, setTrialInfo] = useState<any | null>(null);
  const [dashboard, setDashboard] = useState<DashboardResponse | null>(null);
  const [liveStatus, setLiveStatus] = useState<Record<string, any>>({});
  const [wsConnected, setWsConnected] = useState(false);
  const [wsEvents, setWsEvents] = useState<Array<{ event: string; message?: string; timestamp?: string }>>([]);
  const [selectedAppId, setSelectedAppId] = useState<number | null>(null);
  const [refreshSignal, setRefreshSignal] = useState(0);
  const [apiError, setApiError] = useState("");

  async function refreshAll() {
    try {
      const [d, s] = await Promise.all([api.getDashboard(), api.getStatus()]);
      setDashboard(d);
      setLiveStatus(s);
      setApiError("");
    } catch (e: any) {
      setApiError(e.message || "Backend offline on 127.0.0.1:8765");
    }
  }

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", darkMode ? "dark" : "light");
    try {
      localStorage.setItem("sja_theme", darkMode ? "dark" : "light");
    } catch {}
  }, [darkMode]);

  useEffect(() => {
    refreshAll();
    const timer = setInterval(refreshAll, 5000);
    return () => clearInterval(timer);
  }, []);

  function navigateTo(tab: NavTab) {
    setActiveTab(tab);
    const targetHash = `#${tab}`;
    if (window.location.hash !== targetHash) {
      window.history.pushState({ tab }, "", targetHash);
    }
  }

  useEffect(() => {
    const onPopOrHash = () => {
      const parsed = parseTabFromHash();
      if (parsed) {
        setActiveTab(parsed);
      }
    };
    window.addEventListener("popstate", onPopOrHash);
    window.addEventListener("hashchange", onPopOrHash);
    return () => {
      window.removeEventListener("popstate", onPopOrHash);
      window.removeEventListener("hashchange", onPopOrHash);
    };
  }, []);

  async function syncUserPostAuth(user: any) {
    setAuthUser(user);
    const hashTab = parseTabFromHash();
    try {
      const [ob, tr] = await Promise.all([api.getOnboarding(), api.getTrialStatus()]);
      setTrialInfo(tr);
      if (hashTab) {
        setActiveTab(hashTab);
      } else if (ob?.onboarding_status === "NOT_STARTED" && tr?.trial_status === "NOT_STARTED") {
        navigateTo("onboarding");
      } else if (tr?.trial_status === "NOT_STARTED" && ob?.onboarding_status === "COMPLETED") {
        navigateTo("trial");
      } else {
        navigateTo("overview");
      }
    } catch {
      if (!hashTab) navigateTo("onboarding");
    }
  }

  useEffect(() => {
    if (getAuthToken()) {
      api.getMe().then((r) => syncUserPostAuth(r.user)).catch(() => {
        clearAuthSession();
        setAuthUser(null);
        setTrialInfo(null);
      });
    }
  }, []);

  async function handleLogout() {
    const rt = getRefreshToken();
    try {
      if (rt) await api.logout(rt);
    } catch {
      // ignore logout network errors
    }
    clearAuthSession();
    setAuthUser(null);
    setTrialInfo(null);
    setPublicView("landing");
    window.history.replaceState(null, "", "#landing");
  }

  useEffect(() => {
    let ws: WebSocket | null = null;
    let closed = false;
    function connect() {
      ws = new WebSocket(WS_URL);
      ws.onopen = () => setWsConnected(true);
      ws.onclose = () => {
        setWsConnected(false);
        if (!closed) setTimeout(connect, 2500);
      };
      ws.onmessage = (ev) => {
        try {
          const data = JSON.parse(ev.data);
          if (data.event && data.event !== "connected" && data.event !== "pong") {
            setWsEvents((prev) => [data, ...prev].slice(0, 40));
            setRefreshSignal((n) => n + 1);
            refreshAll();
          }
          if (data.state) {
            setLiveStatus((prev) => ({ ...prev, ...data.state }));
          }
        } catch (_) {}
      };
    }
    connect();
    return () => {
      closed = true;
      ws?.close();
    };
  }, []);

  const triggerRefresh = () => {
    setRefreshSignal((n) => n + 1);
    refreshAll();
  };

  const pendingBadge = dashboard?.metrics?.pending_questions || 0;

  if (!authUser) {
    if (publicView === "landing") {
      return (
        <LandingPage
          onStartTrial={() => setPublicView("register")}
          onSignIn={() => setPublicView("login")}
        />
      );
    }
    return (
      <div style={{ minHeight: "100vh", background: "#f8fafc", padding: "16px 24px" }}>
        <div style={{ maxWidth: 460, margin: "0 auto 8px" }}>
          <button
            type="button"
            onClick={() => setPublicView("landing")}
            style={{ background: "transparent", border: "none", color: "#1d4ed8", cursor: "pointer", fontSize: 13, padding: 0 }}
          >
            ← Back to Smart Job Autopilot
          </button>
        </div>
        <AuthPage
          key={publicView}
          initialMode={publicView === "register" ? "register" : "login"}
          onAuthenticated={(u) => syncUserPostAuth(u)}
        />
      </div>
    );
  }

  const trialLabel =
    trialInfo?.trial_status === "ACTIVE"
      ? `7-Day Trial: ${trialInfo.remaining_days}d ${trialInfo.remaining_hours}h left`
      : trialInfo?.trial_status === "EXPIRED"
        ? "Trial Expired"
        : "Trial: Not Started";
  const trialPillClass =
    trialInfo?.trial_status === "ACTIVE" ? "ok" : trialInfo?.trial_status === "EXPIRED" ? "err" : "warn";

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-title">SMART JOB AUTOPILOT</div>
          <div className="brand-sub">AI Career Command Center</div>
        </div>

        <button className={`nav-item ${activeTab === "overview" ? "active" : ""}`} onClick={() => navigateTo("overview")}>
          <LayoutDashboard size={17} /> Dashboard
        </button>
        <button className={`nav-item ${activeTab === "my-profile" ? "active" : ""}`} onClick={() => navigateTo("my-profile")}>
          <UserCheck size={17} /> My Profile
        </button>
        <button className={`nav-item ${activeTab === "onboarding" ? "active" : ""}`} onClick={() => navigateTo("onboarding")}>
          <ClipboardList size={17} /> Onboarding
        </button>
        <button className={`nav-item ${activeTab === "trial" ? "active" : ""}`} onClick={() => navigateTo("trial")}>
          <Sparkles size={17} /> 7-Day Trial
        </button>
        <button className={`nav-item ${activeTab === "extension" ? "active" : ""}`} onClick={() => navigateTo("extension")}>
          <Chrome size={17} /> Chrome Extension
        </button>
        <button className={`nav-item ${activeTab === "applications" ? "active" : ""}`} onClick={() => navigateTo("applications")}>
          <Briefcase size={17} /> Applications CRM
        </button>
        <button className={`nav-item ${activeTab === "knowledge" ? "active" : ""}`} onClick={() => navigateTo("knowledge")}>
          <BookOpen size={17} /> Knowledge Base
          {pendingBadge > 0 && <span className="nav-badge">{pendingBadge}</span>}
        </button>
        <button className={`nav-item ${activeTab === "automation" ? "active" : ""}`} onClick={() => navigateTo("automation")}>
          <Activity size={17} /> Live Automation
        </button>
        <button className={`nav-item ${activeTab === "diagnostics" ? "active" : ""}`} onClick={() => navigateTo("diagnostics")}>
          <AlertTriangle size={17} /> Diagnostics
        </button>
        <button className={`nav-item ${activeTab === "profile" ? "active" : ""}`} onClick={() => navigateTo("profile")}>
          <UserCheck size={17} /> Profile &amp; Resumes
        </button>

        <div className="sidebar-footer">
          <div>Backend: <strong>{apiError ? "Offline" : "127.0.0.1:8765"}</strong></div>
          <div style={{ marginTop: 4 }}>Step: <strong>{liveStatus?.step || "IDLE"}</strong></div>
        </div>
      </aside>

      <div className="main-col">
        <header className="topbar">
          <div style={{ fontSize: 13, color: "#475569" }}>
            {authUser ? (
              <>Signed in as <strong>{authUser.full_name || authUser.username}</strong> ({authUser.email})</>
            ) : (
              <>Welcome back · Canonical database: <code>backend/naukri_applier.db</code></>
            )}
          </div>
          <div className="health-pills">
            <button
              type="button"
              onClick={() => setDarkMode((d) => !d)}
              className="owl-toggle"
              title={darkMode ? "Switch to Light Mode" : "Switch to Night Mode"}
              aria-label="Toggle night mode"
              aria-pressed={darkMode}
            >
              <span className={`owl-icon ${darkMode ? "flipped" : ""}`} aria-hidden="true">
                <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M5 4l3 2.5h8L19 4v8a7 7 0 0 1-14 0V4z" />
                  <circle cx="9.5" cy="11" r="1.6" />
                  <circle cx="14.5" cy="11" r="1.6" />
                  <path d="M11 13.5l1 1.4 1-1.4" />
                  <path d="M9 19l1.2 1.8M15 19l-1.2 1.8" />
                </svg>
              </span>
              {darkMode ? "Night" : "Day"}
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("trial")}
              className={`pill ${trialPillClass}`}
              style={{ cursor: "pointer" }}
              title={trialInfo?.expires_at ? `Expires: ${new Date(trialInfo.expires_at).toLocaleString()}` : "Trial status"}
            >
              {trialLabel}
            </button>
            <button type="button" onClick={handleLogout} className="pill" style={{ cursor: "pointer", display: "inline-flex", alignItems: "center", gap: 4 }}>
              <LogOut size={12} /> Sign Out
            </button>
            <span className={`pill ${apiError ? "err" : "ok"}`}>
              {apiError ? "FastAPI Offline" : "FastAPI Online"}
            </span>
            <span className={`pill ${dashboard?.health?.cdp_connected ? "ok" : "warn"}`}>
              {dashboard?.health?.cdp_connected ? `Chrome CDP (${dashboard.health.active_tabs} tabs)` : "Chrome CDP Offline"}
            </span>
            <span className={`pill ${wsConnected ? "ok" : "warn"}`}>
              {wsConnected ? <Wifi size={12} /> : <WifiOff size={12} />}
              {wsConnected ? "WS Live" : "WS Reconnecting"}
            </span>
          </div>
        </header>

        <main className="workspace">
          {apiError && (
            <div className="card" style={{ marginBottom: 16, borderColor: "#fecaca", background: "#fef2f2", color: "#991b1b" }}>
              Cannot reach FastAPI backend ({apiError}). Ensure <code>uvicorn main:app --host 127.0.0.1 --port 8765</code> is running.
            </div>
          )}

          {activeTab === "overview" && (
            <DashboardPage data={dashboard} onSelectApp={setSelectedAppId} onNavigate={setActiveTab} />
          )}
          {activeTab === "my-profile" && <ProfilePage user={authUser} />}
          {activeTab === "onboarding" && (
            <OnboardingPage
              user={authUser}
              onConfirmed={async () => {
                try {
                  setTrialInfo(await api.getTrialStatus());
                } catch {}
                setActiveTab("trial");
              }}
            />
          )}
          {activeTab === "trial" && (
            <TrialActivationPage
              onGoToOnboarding={() => setActiveTab("onboarding")}
              onGoToDashboard={() => setActiveTab("overview")}
              onTrialUpdated={(tr) => setTrialInfo(tr)}
            />
          )}
          {activeTab === "extension" && <ExtensionSetupPage user={authUser} />}
          {activeTab === "applications" && (
            <ApplicationsPage onSelectApp={setSelectedAppId} refreshSignal={refreshSignal} onMutated={triggerRefresh} />
          )}
          {activeTab === "knowledge" && (
            <KnowledgeBasePage refreshSignal={refreshSignal} onMutated={triggerRefresh} />
          )}
          {activeTab === "automation" && (
            <AutomationPage status={liveStatus} wsEvents={wsEvents} onRefresh={triggerRefresh} />
          )}
          {activeTab === "diagnostics" && (
            <DiagnosticsPage status={liveStatus} wsEvents={wsEvents} apiOffline={Boolean(apiError)} />
          )}
          {activeTab === "profile" && <ProfileResumesPage />}
        </main>
      </div>

      <ApplicationDrawer
        appId={selectedAppId}
        onClose={() => setSelectedAppId(null)}
        onUpdated={triggerRefresh}
      />
    </div>
  );
}
export default App;
