const API = (typeof localStorage !== "undefined" && localStorage.getItem("sja_backend_url")) || "http://127.0.0.1:8765";
const ENABLE_MANUAL_QA_UI = false;
let _extAccessToken = "";

function setExtConnUI(connected, labelText) {
  const badge = document.getElementById("extConnBadge");
  const info = document.getElementById("extConnInfo");
  const connControls = document.getElementById("extConnectControls");
  const discBtn = document.getElementById("extDisconnectBtn");
  if (badge) {
    badge.textContent = connected ? "CONNECTED" : "Not Connected";
    badge.style.color = connected ? "#16a34a" : "var(--muted)";
  }
  if (info) info.textContent = labelText || (connected ? "Connected to Smart Job Autopilot." : "Paste a one-time code from the Dashboard → Chrome Extension page.");
  if (connControls) connControls.style.display = connected ? "none" : "block";
  if (discBtn) discBtn.style.display = connected ? "block" : "none";
}

async function initExtensionConnection() {
  if (typeof chrome === "undefined" || !chrome.storage?.local) return;
  const stored = await chrome.storage.local.get(["sja_extension_token", "sja_extension_email"]);
  if (stored?.sja_extension_token) {
    _extAccessToken = stored.sja_extension_token;
    try {
      const res = await fetch(`${API}/api/extension/me`, { headers: getAuthHeaders() });
      if (res.ok) {
        const me = await res.json();
        setExtConnUI(true, `Connected as ${me.full_name || me.email} (${me.email})`);
      } else {
        _extAccessToken = "";
        await chrome.storage.local.remove(["sja_extension_token", "sja_extension_email"]);
        setExtConnUI(false, "Session expired or disconnected. Reconnect from Dashboard.");
      }
    } catch {
      setExtConnUI(false, "Backend offline at " + API);
    }
  }
  document.getElementById("extConnectBtn")?.addEventListener("click", async () => {
    const inp = document.getElementById("extHandoffInput");
    const code = (inp?.value || "").trim();
    if (!code) return;
    try {
      const res = await fetch(`${API}/api/extension/connect/complete`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ handoff_code: code, browser_info: "Chrome Extension Side Panel" }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data?.detail || `HTTP ${res.status}`);
      _extAccessToken = data.extension_token;
      await chrome.storage.local.set({ sja_extension_token: _extAccessToken, sja_extension_email: data.user?.email || "" });
      if (inp) inp.value = "";
      setExtConnUI(true, `Connected as ${data.user?.full_name || data.user?.email} (${data.user?.email})`);
    } catch (err) {
      setExtConnUI(false, `Connection failed: ${err?.message || err}`);
    }
  });
  document.getElementById("extDisconnectBtn")?.addEventListener("click", async () => {
    _extAccessToken = "";
    await chrome.storage.local.remove(["sja_extension_token", "sja_extension_email"]);
    setExtConnUI(false, "Disconnected locally. Revoke in Dashboard if needed.");
  });
}

if (typeof document !== "undefined") {
  document.addEventListener("DOMContentLoaded", () => { initExtensionConnection().catch(() => {}); });
}

function getAuthHeaders(extra = {}) {
  const h = { "Content-Type": "application/json", ...extra };
  if (_extAccessToken) h["Authorization"] = `Bearer ${_extAccessToken}`;
  return h;
}

async function runOutboundCopilotFlow(tab, snap) {
  if (!tab?.id || !snap || !Array.isArray(snap.fields) || !snap.fields.length) return null;
  const reqId = "req_" + Math.random().toString(16).slice(2, 12);
  const sessId = "sess_" + (tab.id || "0") + "_" + Date.now().toString(36);
  const appId = "app_" + Math.random().toString(16).slice(2, 10);
  const payload = {
    event_type: "PAGE_ANALYSIS",
    request_id: reqId,
    session_id: sessId,
    application_id: appId,
    portal: String(snap.portal || activePortal || "GENERIC").toUpperCase(),
    page_url: snap.url || tab.url || "",
    page_type: "APPLICATION_FORM",
    job_title: snap.job_title || tab.title || "",
    company: snap.company || "",
    fields: snap.fields.map((f, idx) => ({
      field_id: f.uid || f.question_id || `field_${idx + 1}`,
      question: f.question_text || f.field_label || "",
      label: f.field_label || f.question_text || "",
      help_text: f.nearby_context || "",
      control_type: String(f.field_type || "TEXT_INPUT").toUpperCase(),
      input_type: f.field_type || "text",
      answer_type: f.field_type === "number" ? "INTEGER" : "SHORT_TEXT",
      required: Boolean(f.required),
      options: Array.isArray(f.available_options) ? f.available_options : [],
      constraints: f.selector_metadata || {},
      current_value: f.current_value || "",
    })),
  };
  const analyzeRes = await fetch(`${API}/api/v1/copilot/analyze`, {
    method: "POST",
    headers: getAuthHeaders(),
    body: JSON.stringify(payload),
  });
  if (!analyzeRes.ok) throw new Error(`Analyze HTTP ${analyzeRes.status}`);
  const analyzed = await analyzeRes.json();

  const fillOut = await new Promise((resolve) => {
    chrome.tabs.sendMessage(
      tab.id,
      {
        action: "FILL_FIELDS_FROM_DECISIONS",
        request_id: analyzed.request_id,
        session_id: analyzed.session_id,
        application_id: analyzed.application_id,
        decisions: analyzed.decisions || [],
      },
      (resp) => resolve(resp || { ok: false, results: [] })
    );
  });

  for (const ev of fillOut.results || []) {
    await fetch(`${API}/api/v1/copilot/execution-result`, {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify(ev),
    }).catch(() => {});
  }
  return { analyzed, fillOut };
}

(function applyFeatureFlags() {
  const sec = document.getElementById("manualQaSection");
  if (sec) sec.style.display = ENABLE_MANUAL_QA_UI ? "block" : "none";
})();

function applyNightMode(enabled) {
  const isDark = Boolean(enabled);
  document.body.classList.toggle("dark", isDark);
  const btn = document.getElementById("themeToggleBtn");
  const moon = document.getElementById("themeIconMoon");
  const sun = document.getElementById("themeIconSun");
  if (moon) moon.style.display = isDark ? "none" : "block";
  if (sun) sun.style.display = isDark ? "block" : "none";
  if (btn) {
    btn.title = isDark ? "Switch to Light Mode" : "Switch to Night Mode";
    btn.setAttribute("aria-label", btn.title);
  }
}

if (typeof chrome !== "undefined" && chrome.storage?.local) {
  chrome.storage.local.get(["nightMode"], (res) => applyNightMode(Boolean(res?.nightMode)));
}
document.getElementById("themeToggleBtn")?.addEventListener("click", () => {
  const next = !document.body.classList.contains("dark");
  applyNightMode(next);
  if (typeof chrome !== "undefined" && chrome.storage?.local) {
    chrome.storage.local.set({ nightMode: next });
  }
});
const setStatus = (msg) => {
  const el = document.getElementById("status");
  if (el) el.innerText = msg;
};

const PORTAL_TITLES = {
  copilot: "Co-Pilot (All Career Portals)",
  workday: "Workday (Multi-Step Engine)",
  linkedin: "LinkedIn (Easy Apply + 24h)",
  board: "Indeed / Hirist / Instahyre",
  naukri: "Naukri Batch Engine",
  profile: "Profile JSON & Q&A Bank",
};

const SHARED_PREF_IDS = [
  "keywords",
  "locations",
  "experience",
  "freshness",
  "work_mode",
  "max_jobs",
  "aiProvider",
  "target_keywords",
  "excluded_keywords",
];

let activePortal = "copilot";
let currentActiveTabId = null;
let currentActiveTabUrl = "";
let lastMeta = { company: "", job_title: "", job_url: "", platform: "Portal", resume_used: "" };

function detectPortalFromUrl(url = "") {
  const u = (url || "").toLowerCase();
  if (u.includes("myworkdayjobs.com")) return "workday";
  if (u.includes("naukri.com")) return "naukri";
  if (u.includes("linkedin.com")) return "linkedin";
  if (u.includes("hirist.com") || u.includes("hirist.tech")) return "hirist";
  if (u.includes("indeed.com")) return "indeed";
  if (u.includes("instahyre.com") || u.includes("instahire")) return "instahire";
  if (u.includes("greenhouse.io")) return "greenhouse";
  if (u.includes("lever.co")) return "lever";
  return "generic";
}

function getSharedPrefsPayload() {
  return {
    keywords: document.getElementById("keywords")?.value || "Cloud Engineer, DevOps Engineer",
    locations: document.getElementById("locations")?.value || "Mumbai, Navi Mumbai, Thane, Pune, Remote",
    experience: document.getElementById("experience")?.value || "6",
    freshness: document.getElementById("freshness")?.value || "1",
    work_mode: document.getElementById("work_mode")?.value || "Hybrid",
    max_jobs: Math.max(1, parseInt(document.getElementById("max_jobs")?.value || "2", 10) || 2),
    aiProvider: document.getElementById("aiProvider")?.value || "chatgpt",
    semiAutoMode: document.getElementById("semiAutoMode")?.checked ?? true,
    wdAutoNext: document.getElementById("wdAutoNext")?.checked ?? false,
    target_keywords: document.getElementById("target_keywords")?.value || "",
    excluded_keywords: document.getElementById("excluded_keywords")?.value || "",
  };
}

function saveSharedPrefs() {
  chrome.storage.local.set({ sharedPrefs: getSharedPrefsPayload(), activePortal });
}

function updateSemiAutoHint() {
  const checked = document.getElementById("semiAutoMode")?.checked ?? true;
  const hint = document.getElementById("semiAutoHint");
  if (!hint) return;
  if (checked) {
    hint.innerText = "Safety active: Submit button is highlighted in green for your review and never clicked automatically.";
    hint.style.background = "#dcfce7";
    hint.style.color = "#166534";
    hint.style.borderColor = "#86efac";
  } else {
    hint.innerText = "Semi-Auto pause disabled for batch submission. Portal Submit remains protected.";
    hint.style.background = "#fef3c7";
    hint.style.color = "#92400e";
    hint.style.borderColor = "#fcd34d";
  }
}

function switchPortalTab(portal) {
  activePortal = portal || "copilot";
  const tabs = document.querySelectorAll(".portal-tab");
  let targetPanel = "portalActionPanel";

  tabs.forEach((t) => {
    const isMatch = t.dataset.portal === activePortal;
    t.classList.toggle("active", isMatch);
    if (isMatch && t.dataset.panel) targetPanel = t.dataset.panel;
  });

  document.querySelectorAll(".panel").forEach((p) => {
    p.classList.toggle("active", p.id === targetPanel);
  });

  const sharedCard = document.getElementById("sharedPrefsCard");
  if (sharedCard) {
    sharedCard.style.display = activePortal === "profile" ? "none" : "block";
  }

  const titleEl = document.getElementById("portalPanelTitle");
  if (titleEl) {
    titleEl.innerText = PORTAL_TITLES[activePortal] || "Co-Pilot (Unified Engine)";
  }

  const wdOpts = document.getElementById("workdayOptions");
  if (wdOpts) {
    wdOpts.style.display = activePortal === "workday" ? "block" : "none";
  }

  if (activePortal === "profile") {
    loadProfileAndQA();
  }
  saveSharedPrefs();
  refreshPageSnapshot();
}

function _snapTimeLabel(ts) {
  try {
    return new Date(ts || Date.now()).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  } catch (_) {
    return "";
  }
}

function _renderSnapSummary(snap, tabUrl) {
  const summaryEl = document.getElementById("snapSummary");
  if (!summaryEl || !snap) return;
  let host = snap.host || "";
  if (!host && (snap.url || tabUrl)) {
    try {
      host = new URL(snap.url || tabUrl).hostname;
    } catch (_) {}
  }
  const portal = (snap.platform || detectPortalFromUrl(snap.url || tabUrl)).toUpperCase();
  const ts = _snapTimeLabel(snap.timestamp);
  const prefix = `[${host || portal} | ${portal}${ts ? ` | ${ts}` : ""}]`;

  if (snap.scope === "overlay") {
    const turnQ = snap.fields?.[0]?.question || snap.fields?.[0]?.question_text || "";
    const scopeTxt = snap.scope_summary || "Scope: overlay";
    summaryEl.innerText = `${prefix} ${scopeTxt}${turnQ ? ` | "${turnQ.slice(0, 50)}"` : ""}`;
    return;
  }

  const qCount = (snap.fields || []).length;
  const submitBtn = snap.buttons?.submit?.[0]?.text || "none";
  const stepBtn = (snap.buttons?.continue?.[0] || snap.buttons?.next?.[0])?.text || "none";
  const errCount = (snap.page_errors || []).length;
  const errNote = errCount > 0 ? ` | Errors: ${errCount}` : "";
  summaryEl.innerText = `${prefix} Scope: page (${qCount} field(s)), Step: "${stepBtn}", Submit: "${submitBtn}"${errNote}`;
}

function _clearTabSnapshotUi(url = "") {
  const summaryEl = document.getElementById("snapSummary");
  const badgeEl = document.getElementById("detectedPortalBadge");
  const monErrEl = document.getElementById("monErrors");
  const detected = url ? detectPortalFromUrl(url) : "LOCAL";
  let host = "";
  if (url && /^https?:/i.test(url)) {
    try {
      host = new URL(url).hostname;
    } catch (_) {}
  }
  if (badgeEl) badgeEl.innerText = `TAB: ${detected.toUpperCase()}`;
  if (summaryEl) {
    summaryEl.innerText = host ? `[${host} | ${detected.toUpperCase()}] Scanning tab...` : "Open a job portal tab (Hirist, Naukri, LinkedIn, Workday, Indeed).";
  }
  if (monErrEl) {
    monErrEl.innerText = "";
    monErrEl.style.display = "none";
  }
}

async function getActiveHttpTab() {
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  return tabs?.[0] || null;
}

function isAiBridgeUrl(url = "") {
  const u = (url || "").toLowerCase();
  return u.includes("chatgpt.com") || u.includes("chat.openai.com") || u.includes("gemini.google.com");
}

function isInternalOrDashboardUrl(url = "") {
  const u = (url || "").toLowerCase();
  return (
    !u ||
    !/^https?:/i.test(u) ||
    u.includes("127.0.0.1:8765") ||
    u.includes("localhost:8765")
  );
}

async function listEligibleApplicationTabs() {
  const tabs = await chrome.tabs.query({ currentWindow: true });
  return (tabs || []).filter(
    (t) => t?.id && t?.url && !isInternalOrDashboardUrl(t.url) && !isAiBridgeUrl(t.url)
  );
}

function emitDiagnosticEvent(payload) {
  try {
    fetch(`${API}/diagnostics/events`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ component: "extension", ...payload }),
    }).catch(() => {});
  } catch (_) {}
}

function _sendSnapshotMessage(tabId, payload, timeoutMs = 4000) {
  return new Promise((resolve, reject) => {
    let settled = false;
    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      const err = new Error("Content script response timed out.");
      err.code = "SNAPSHOT_TIMEOUT";
      reject(err);
    }, timeoutMs);
    chrome.tabs.sendMessage(tabId, payload, (resp) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (chrome.runtime.lastError) {
        const err = new Error(chrome.runtime.lastError.message || "Content script unreachable.");
        err.code = "CONTENT_SCRIPT_MISSING";
        reject(err);
        return;
      }
      if (!resp || typeof resp !== "object") {
        const err = new Error("Empty or malformed snapshot response.");
        err.code = "INVALID_SNAPSHOT_RESPONSE";
        reject(err);
        return;
      }
      resolve(resp);
    });
  });
}

async function requestSnapshotWithHandshake(tab, snapshotId, correlationId) {
  const payload = {
    action: "GET_PAGE_SNAPSHOT",
    snapshot_id: snapshotId,
    correlation_id: correlationId,
    expected_tab_id: tab.id,
  };
  const portal = detectPortalFromUrl(tab.url || "");
  try {
    const resp = await _sendSnapshotMessage(tab.id, payload, 4000);
    if (resp.snapshot_id && resp.snapshot_id !== snapshotId) {
      const err = new Error("Snapshot response correlation ID mismatch.");
      err.code = "SNAPSHOT_CORRELATION_MISMATCH";
      throw err;
    }
    return { snap: resp, csStatus: "CONNECTED", recovered: false };
  } catch (firstErr) {
    emitDiagnosticEvent({
      snapshot_id: snapshotId,
      correlation_id: correlationId,
      feature: "snapshot",
      event_name: "CONTENT_SCRIPT_UNAVAILABLE",
      level: "WARNING",
      portal,
      tab_id: String(tab.id),
      tab_url: tab.url || "",
      step: "CONTENT_SCRIPT_HANDSHAKE",
      status: "RETRYING",
      error_code: firstErr.code || "CONTENT_SCRIPT_MISSING",
      message: firstErr.message,
      recovery_action: "Attempting safe content script reinjection via chrome.scripting.executeScript",
    });

    if (chrome.scripting?.executeScript) {
      try {
        await chrome.scripting.executeScript({
          target: { tabId: tab.id, allFrames: true },
          files: ["chat_turn.js", "content.js"],
        });
        const retryResp = await _sendSnapshotMessage(tab.id, payload, 4000);
        emitDiagnosticEvent({
          snapshot_id: snapshotId,
          correlation_id: correlationId,
          feature: "snapshot",
          event_name: "CONTENT_SCRIPT_REINJECTED",
          level: "SUCCESS",
          portal,
          tab_id: String(tab.id),
          tab_url: tab.url || "",
          step: "CONTENT_SCRIPT_HANDSHAKE",
          status: "RECOVERED",
          message: "Content script reinjected and snapshot handshake succeeded.",
          recovery_action: "chrome.scripting.executeScript",
          recovery_result: "SUCCESS",
        });
        return { snap: retryResp, csStatus: "REINJECTED", recovered: true };
      } catch (retryErr) {
        emitDiagnosticEvent({
          snapshot_id: snapshotId,
          correlation_id: correlationId,
          feature: "snapshot",
          event_name: "SNAPSHOT_HANDSHAKE_FAILED",
          level: "ERROR",
          portal,
          tab_id: String(tab.id),
          tab_url: tab.url || "",
          step: "CONTENT_SCRIPT_HANDSHAKE",
          status: "FAILED",
          error_code: retryErr.code || "CONTENT_SCRIPT_UNAVAILABLE",
          message: retryErr.message,
          recovery_action: "chrome.scripting.executeScript",
          recovery_result: "FAILED",
          user_action_required: "Reload the portal tab and verify extension host permissions.",
        });
        throw retryErr;
      }
    }
    throw firstErr;
  }
}

async function refreshPageSnapshot() {
  const summaryEl = document.getElementById("snapSummary");
  const badgeEl = document.getElementById("detectedPortalBadge");
  try {
    const tab = await getActiveHttpTab();
    currentActiveTabId = tab?.id ?? null;
    currentActiveTabUrl = tab?.url || "";
    if (!tab || !tab.id || !/^https?:/i.test(tab.url || "")) {
      if (badgeEl) badgeEl.innerText = "LOCAL";
      if (summaryEl) summaryEl.innerText = "Open a job portal tab (Hirist, Naukri, LinkedIn, Workday, Indeed).";
      return;
    }

    if (isAiBridgeUrl(tab.url)) {
      if (badgeEl) badgeEl.innerText = "AI BRIDGE";
      if (summaryEl) summaryEl.innerText = `[${new URL(tab.url).hostname} | AI BRIDGE] Switch to your job application tab to scan.`;
      return;
    }

    if (isInternalOrDashboardUrl(tab.url)) {
      if (badgeEl) badgeEl.innerText = "CONTROL ROOM";
      if (summaryEl) summaryEl.innerText = `[Control Room] Switch to your job application tab to scan.`;
      return;
    }

    const detected = detectPortalFromUrl(tab.url);
    if (badgeEl) badgeEl.innerText = `TAB: ${detected.toUpperCase()}`;

    chrome.tabs.sendMessage(tab.id, { action: "GET_PAGE_SNAPSHOT" }, (snap) => {
      if (chrome.runtime.lastError || !snap) {
        if (summaryEl) summaryEl.innerText = `[${new URL(tab.url).hostname} | ${detected.toUpperCase()}] Content script inactive; click Snapshot or reload tab.`;
        return;
      }
      if (tab.id !== currentActiveTabId) return;
      _renderSnapSummary(snap, tab.url);
    });
  } catch (_) {}
}

chrome.runtime.onMessage.addListener((msg, sender) => {
  if (msg?.type === "TAB_STATE_RESET") {
    currentActiveTabId = msg.tabId ?? currentActiveTabId;
    if (msg.url && msg.url !== currentActiveTabUrl) {
      currentActiveTabUrl = msg.url;
      _clearTabSnapshotUi(msg.url);
    } else if (!msg.url) {
      _clearTabSnapshotUi("");
    }
    refreshPageSnapshot();
    return;
  }

  if (msg?.type === "PAGE_SNAPSHOT_UPDATED" && msg.snapshot) {
    const senderTabId = sender?.tab?.id;
    if (!senderTabId || senderTabId !== currentActiveTabId) {
      return;
    }
    _renderSnapSummary(msg.snapshot, currentActiveTabUrl);
  }
});

chrome.tabs.onActivated?.addListener((activeInfo) => {
  currentActiveTabId = activeInfo?.tabId ?? null;
  _clearTabSnapshotUi("");
  refreshPageSnapshot();
});

chrome.tabs.onUpdated?.addListener((tabId, changeInfo, tab) => {
  if (tabId !== currentActiveTabId && !tab?.active) return;
  if (changeInfo.url || changeInfo.status === "loading" || changeInfo.status === "complete") {
    if (changeInfo.url) _clearTabSnapshotUi(changeInfo.url);
    refreshPageSnapshot();
  }
});

function updateChatgptBadge(bridge) {
  const badge = document.getElementById("chatgptConnBadge");
  if (!badge || !bridge) return;
  const st = bridge.status || "Disconnected";
  badge.innerText = st;
  if (st === "Connected") badge.style.color = "#059669";
  else if (st === "Busy") badge.style.color = "#2563eb";
  else if (st === "Authentication Required") badge.style.color = "#d97706";
  else if (st === "Error") badge.style.color = "#dc2626";
  else badge.style.color = "#64748b";
  if (bridge.last_error) badge.title = bridge.last_error;
}

async function refreshChatgptStatus() {
  try {
    const res = await fetch(`${API}/ai/chatgpt/status`);
    if (!res.ok) return;
    const bridge = await res.json();
    updateChatgptBadge(bridge);
  } catch (_) {}
}

document.getElementById("checkChatgptBtn")?.addEventListener("click", refreshChatgptStatus);
refreshChatgptStatus();

async function pollStatus() {
  try {
    const res = await fetch(`${API}/status`);
    if (!res.ok) return;
    const s = await res.json();
    document.getElementById("monStep").innerText = s.step || "IDLE";
    const monScope = document.getElementById("monScope");
    if (monScope) monScope.innerText = s.scope || "Scope: page";
    const monTurn = document.getElementById("monTurn");
    if (monTurn) monTurn.innerText = s.turn_number ?? 0;
    document.getElementById("monJob").innerText = s.current_job || "-";
    document.getElementById("monCompany").innerText = s.company || s.current_company || "-";
    document.getElementById("monLocation").innerText = s.location || s.current_location || "-";
    document.getElementById("monQNum").innerText = s.current_question_number ?? 0;
    document.getElementById("monReqId").innerText = s.request_id || "-";
    document.getElementById("monQuestion").innerText = s.current_question || s.last_question || "-";
    document.getElementById("monCategory").innerText = s.question_category || "-";
    document.getElementById("monChatgptReq").innerText = s.chatgpt_request_status || s.chatgpt_status || "IDLE";
    document.getElementById("monChatgptRes").innerText = s.chatgpt_response_status || s.chatgpt_status || "IDLE";
    document.getElementById("monAnswer").innerText = s.generated_answer || s.last_ai_answer || "-";
    document.getElementById("monTargetField").innerText = s.target_field || "-";
    document.getElementById("monInjectStatus").innerText = s.injection_status || "IDLE";
    document.getElementById("monVerifyStatus").innerText = s.verification_status || "IDLE";
    document.getElementById("monExecStatus").innerText = s.execution_status || s.step || "IDLE";
    document.getElementById("monQDetected").innerText = s.questions_detected ?? 0;
    document.getElementById("monAiSent").innerText = s.ai_requests_sent ?? 0;
    document.getElementById("monAiRecv").innerText = s.ai_responses_received ?? 0;
    document.getElementById("monFilled").innerText = s.fields_filled ?? 0;
    document.getElementById("monVerified").innerText = s.fields_verified ?? 0;
    document.getElementById("monCompleted").innerText = s.fields_completed ?? 0;
    document.getElementById("monFailed").innerText = s.fields_failed ?? 0;
    document.getElementById("monReview").innerText = s.fields_requiring_review ?? 0;
    document.getElementById("monApplied").innerText = s.applied_count ?? 0;
    document.getElementById("monSkipped").innerText = s.skipped_count ?? 0;

    const monErrEl = document.getElementById("monErrors");
    if (monErrEl) {
      const errs = s.page_errors || [];
      const failedCount = Number(s.fields_failed || 0);
      if (errs.length > 0 || failedCount > 0) {
        monErrEl.innerText = `Needs attention (${failedCount} failed, ${errs.length} error(s)): ${errs.slice(0, 3).join(" | ")}`;
        monErrEl.style.display = "block";
      } else {
        monErrEl.innerText = "";
        monErrEl.style.display = "none";
      }
    }

    const monDiagEl = document.getElementById("monDiagnostics");
    if (monDiagEl) {
      const d = s.diagnostics || null;
      const detCount = d ? (d.detected ?? d.total_detected ?? s.questions_detected ?? 0) : 0;
      if (d && (Number(detCount) > 0 || Number(d.classified || 0) > 0)) {
        const failedItems = Array.isArray(d.failed_details) ? d.failed_details : [];
        const failedText = failedItems.length
          ? `<div style="margin-top:2px; color:#fca5a5;">${failedItems.slice(0, 3).map(f => `[${f.detected_field_type || "field"}] ${(f.original_question || "").slice(0, 40)}: ${(f.failure_reason || "").slice(0, 60)}`).join("<br/>")}</div>`
          : "";
        const phoneItems = Array.isArray(d.phone_summary) ? d.phone_summary : [];
        const phoneText = phoneItems.length
          ? `<div style="margin-top:2px; color:#93c5fd;">${phoneItems.join("<br/>")}</div>`
          : "";
        const profCount = d.profile ?? d.answered_from_profile ?? 0;
        const sqlCount = d.sqlite ?? d.answered_from_sqlite ?? 0;
        const aiCount = d.chatgpt ?? d.sent_to_chatgpt ?? 0;
        const revCount = d.review ?? d.requiring_manual_review ?? 0;
        monDiagEl.innerHTML =
          `<strong>Diagnostics:</strong> det:${detCount} cls:${d.classified ?? 0} prof:${profCount} sql:${sqlCount} ai:${aiCount} rev:${revCount} ok:${d.verified_ok ?? 0} fail:${d.failed ?? 0} skip:${d.skipped ?? 0}` +
          phoneText +
          failedText;
        monDiagEl.style.display = "block";
      } else {
        monDiagEl.style.display = "none";
      }
    }

    if (s.ai_bridge) updateChatgptBadge(s.ai_bridge);
    const retryBtn = document.getElementById("retryPortalBtn");
    if (retryBtn) {
      const needRetry = Number(s.fields_failed || 0) > 0 || Number(s.fields_requiring_review || 0) > 0 || (s.ai_bridge && (s.ai_bridge.status === "Error" || s.ai_bridge.status === "Authentication Required"));
      retryBtn.style.display = needRetry ? "block" : "none";
    }

    const startBtn = document.getElementById("startNaukriBtn");
    if (startBtn) startBtn.disabled = Boolean(s.running);

    const nextBtn = document.getElementById("naukriNextBtn");
    if (nextBtn) {
      nextBtn.style.display = s.step === "PAUSED_FOR_REVIEW" ? "block" : "none";
    }
  } catch (_) {}
}

setInterval(pollStatus, 800);
pollStatus();

async function loadQABank() {
  const listEl = document.getElementById("qaBankList");
  if (!listEl) return;
  try {
    const res = await fetch(`${API}/qa?limit=50`);
    if (!res.ok) return;
    const data = await res.json();
    const items = data.items || [];
    listEl.innerHTML = "";
    if (items.length === 0) {
      listEl.innerText = "No saved Q&A entries yet.";
      return;
    }
    for (const item of items) {
      const row = document.createElement("div");
      row.style.cssText = "border-bottom:1px solid #e5e7eb; padding:4px 0; display:flex; justify-content:space-between; gap:4px;";
      const txt = document.createElement("div");
      const srcLabel = item.source === "manual_snapshot" ? "Manual Snapshot" : (item.answer_source || "ai_generated");
      const metaBits = [
        item.portal ? `Portal: ${item.portal}` : "",
        item.control_type ? `Ctrl: ${item.control_type}` : "",
        item.verification_status ? `Status: ${item.verification_status}` : "",
        `Source: ${srcLabel}`,
        `Used: ${item.usage_count ?? 1}`,
      ].filter(Boolean).join(" | ");
      const kwText = (item.keywords || []).slice(0, 5).join(", ");
      txt.innerHTML = `<div><strong>${(item.original_question || "").replace(/</g, "&lt;")}</strong> =&gt; ${(item.answer || "").replace(/</g, "&lt;")}</div><div style="font-size:10px; color:#64748b;">${metaBits}${kwText ? ` | KW: ${kwText}` : ""}</div>`;
      const delBtn = document.createElement("button");
      delBtn.innerText = "X";
      delBtn.className = "red";
      delBtn.style.cssText = "width:auto; padding:2px 6px; margin:0; font-size:10px;";
      delBtn.onclick = async () => {
        await fetch(`${API}/qa/${item.id}`, { method: "DELETE" });
        loadQABank();
      };
      row.appendChild(txt);
      row.appendChild(delBtn);
      listEl.appendChild(row);
    }
  } catch (_) {}
}

async function loadProfileAndQA() {
  try {
    const res = await fetch(`${API}/profile`);
    if (!res.ok) throw new Error(await res.text());
    const data = await res.json();
    document.getElementById("profileJson").value = JSON.stringify(data, null, 2);
    loadQABank();
  } catch (err) {
    setStatus("Failed to load profile: " + err.message);
  }
}

document.querySelectorAll(".portal-tab").forEach((tab) => {
  tab.addEventListener("click", () => switchPortalTab(tab.dataset.portal));
});

chrome.storage.local.get(["sharedPrefs", "naukriPrefs", "activePortal"], (res) => {
  const prefs = res?.sharedPrefs || res?.naukriPrefs || {};
  for (const id of SHARED_PREF_IDS) {
    const el = document.getElementById(id);
    if (el && prefs[id] !== undefined && prefs[id] !== "") {
      el.value = prefs[id];
    }
  }
  const semiEl = document.getElementById("semiAutoMode");
  if (semiEl) {
    semiEl.checked = prefs.semiAutoMode !== undefined ? Boolean(prefs.semiAutoMode) : true;
  }
  const wdEl = document.getElementById("wdAutoNext");
  if (wdEl && prefs.wdAutoNext !== undefined) {
    wdEl.checked = Boolean(prefs.wdAutoNext);
  }
  updateSemiAutoHint();
  switchPortalTab(res?.activePortal || "copilot");
});

for (const id of SHARED_PREF_IDS) {
  const el = document.getElementById(id);
  if (el) el.addEventListener("change", saveSharedPrefs);
}
document.getElementById("semiAutoMode")?.addEventListener("change", () => {
  updateSemiAutoHint();
  saveSharedPrefs();
});
document.getElementById("wdAutoNext")?.addEventListener("change", saveSharedPrefs);

// Step 1: Apply shared preferences/filters on active portal tab via portal_adapters.py
document.getElementById("applyFiltersBtn")?.addEventListener("click", async () => {
  saveSharedPrefs();
  const prefs = getSharedPrefsPayload();
  const tab = await getActiveHttpTab();
  setStatus(`Applying ${activePortal} search & filters (${prefs.keywords})...`);
  try {
    const res = await fetch(`${API}/portal/apply-filters`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: tab?.url || "",
        portal: activePortal,
        keywords: prefs.keywords,
        locations: prefs.locations,
        experience: prefs.experience,
        freshness: prefs.freshness,
        work_mode: prefs.work_mode,
        target_keywords: prefs.target_keywords,
        excluded_keywords: prefs.excluded_keywords,
      }),
    });
    if (!res.ok) return setStatus(`Filter error (${res.status}): ${await res.text()}`);
    const out = await res.json();
    setStatus(out.message || `[${out.portal}] Filter step: ${out.status}`);
    refreshPageSnapshot();
  } catch (err) {
    setStatus("Filter request failed: " + err.message);
  }
});

// Step 2: Unified Scan, Attach Resume & Fill + Highlight Submit Green (never auto-clicks Submit)
document.getElementById("fillPortalBtn")?.addEventListener("click", async () => {
  saveSharedPrefs();
  const prefs = getSharedPrefsPayload();
  const tab = await getActiveHttpTab();
  setStatus("Scanning form via Unified Engine, attaching resume & filling...");
  if (tab?.id && !isAiBridgeUrl(tab.url || "") && !isInternalOrDashboardUrl(tab.url || "")) {
    chrome.tabs.sendMessage(tab.id, { action: "UPDATE_FIELD_BADGES", status: "ANALYZING" }, () => {});
  }

  try {
    // 1. Prefer outbound Extension <-> Backend Copilot pipeline (works without CDP port 9222)
    if (tab?.id && !isAiBridgeUrl(tab.url || "") && !isInternalOrDashboardUrl(tab.url || "")) {
      const snap = await new Promise((resolve) => {
        chrome.tabs.sendMessage(tab.id, { action: "GET_PAGE_SNAPSHOT" }, (s) => {
          if (chrome.runtime.lastError) return resolve(null);
          resolve(s || null);
        });
      });
      if (snap && Array.isArray(snap.fields) && snap.fields.length > 0) {
        const out = await runOutboundCopilotFlow(tab, snap);
        if (out?.analyzed) {
          const results = out.fillOut?.results || [];
          const verified = results.filter((r) => r.verification_status === "VERIFIED").length;
          const failed = results.filter((r) => r.verification_status === "FAILED").length;
          const review = (out.analyzed.decisions || []).filter((d) => d.status === "NEEDS_REVIEW").length;
          chrome.tabs.sendMessage(
            tab.id,
            {
              action: "UPDATE_FIELD_BADGES",
              results: results.map((r) => ({ field_id: r.field_id, status: r.verification_status })),
            },
            () => {}
          );
          if (prefs.semiAutoMode) {
            chrome.tabs.sendMessage(
              tab.id,
              { action: "HIGHLIGHT_REVIEW_STATE", semiAuto: true, failedUids: results.filter((r) => r.verification_status === "FAILED").map((r) => r.field_id) },
              () => void chrome.runtime.lastError
            );
          }
          setStatus(`Copilot Outbound: ${verified}/${out.analyzed.decisions?.length || 0} verified, ${review} review, ${failed} failed (Submit protected).`);
          return;
        }
      }
    }

    // 2. Fallback to Playwright CDP (/portal/auto-fill) when content script snapshot is unavailable
    const res = await fetch(`${API}/portal/auto-fill`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: tab?.url || "",
        portal_hint: activePortal,
        auto_click_next: activePortal === "workday" ? prefs.wdAutoNext : false,
        semi_auto: prefs.semiAutoMode,
        use_chatgpt_fallback: true,
        preferred_ai: prefs.aiProvider,
      }),
    });
    if (!res.ok) return setStatus(`Backend error (${res.status}): ${await res.text()}`);
    const data = await res.json();
    if (data.status === "error") return setStatus(data.message || "Fill error.");

    lastMeta = {
      company: data.company || (tab?.url ? new URL(tab.url).hostname.replace("www.", "") : ""),
      job_title: data.page_title || tab?.title || "",
      job_url: data.url || tab?.url || "",
      platform: data.platform || activePortal,
      resume_used: data.resume_selected || "Shubham_Phanse_DevOps_Resume.pdf",
    };

    if (tab?.id && Array.isArray(data.action_results)) {
      chrome.tabs.sendMessage(
        tab.id,
        { action: "UPDATE_FIELD_BADGES", results: data.action_results },
        () => {}
      );
    }
    if (tab?.id && prefs.semiAutoMode) {
      chrome.tabs.sendMessage(
        tab.id,
        { action: "HIGHLIGHT_REVIEW_STATE", semiAuto: true, failedUids: data.failed_uids || [] },
        () => void chrome.runtime.lastError
      );
    }

    const resTxt = data.resume_uploaded ? `Attached ${data.resume_selected}` : `Selected ${data.resume_selected}`;
    const errList = data.page_errors || [];
    const failedCount = Number(data.failed_count || 0);
    let gateTxt = "";
    if (data.has_errors || failedCount > 0 || errList.length > 0) {
      const reasons = [...(data.failed_reasons || []), ...errList].slice(0, 3).join("; ");
      gateTxt = ` Needs attention (${failedCount} field(s) failed, ${errList.length} error(s)): ${reasons || "verify required fields"}.`;
    } else if (prefs.semiAutoMode && data.submit_highlighted) {
      const btnName = data.highlighted_button_text || "Submit";
      gateTxt = ` Paused before final '${btnName}' (highlighted green — 0 errors) for review.`;
    } else if (data.step_highlighted) {
      const btnName = data.highlighted_button_text || "Next";
      gateTxt = ` Highlighted step button '${btnName}' (not final Submit).`;
    }
    setStatus(
      `[${data.platform}] Verified ${data.filled_count}/${data.questions_detected}, Failed ${failedCount}, Review ${data.review_count}. ${resTxt}.${gateTxt}`
    );
    const summaryEl = document.getElementById("aiFieldSummary");
    if (summaryEl) {
      const lines = [];
      (data.filled_fields || []).slice(0, 12).forEach((f) => {
        lines.push(`OK [${f.source || "local"}]: ${f.field} -> ${f.value}`);
      });
      (data.review_fields || []).slice(0, 8).forEach((r) => {
        lines.push(`REVIEW/UNRESOLVED: ${r.question || r.question_id} (${r.reason || "needs input"})`);
      });
      summaryEl.innerText = lines.join("\n");
    }
    pollStatus();
    refreshPageSnapshot();
  } catch (err) {
    setStatus("Fill request failed: " + err.message);
  }
});

document.getElementById("retryPortalBtn")?.addEventListener("click", () => {
  document.getElementById("fillPortalBtn")?.click();
});

// Step 3: Log manually submitted application to SQLite + Google Sheet
document.getElementById("markAppliedBtn")?.addEventListener("click", async () => {
  const tab = await getActiveHttpTab();
  const payload = {
    company: lastMeta.company || (tab?.url ? new URL(tab.url).hostname.replace("www.", "") : "Portal"),
    job_title: lastMeta.job_title || tab?.title || "Cloud/DevOps Role",
    location: getSharedPrefsPayload().locations,
    job_url: lastMeta.job_url || tab?.url || "",
    platform: lastMeta.platform || activePortal,
    notes: `Reviewed & submitted in Semi-Auto (${lastMeta.resume_used || "DevOps Resume"})`,
  };
  await fetch(`${API}/mark-applied`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  setStatus("Logged reviewed application to SQLite & synced Google Sheet!");
});

// Naukri Batch Controls (same shared prefs + max_jobs default 2 + semi_auto default ON)
document.getElementById("startNaukriBtn")?.addEventListener("click", async () => {
  saveSharedPrefs();
  const prefs = getSharedPrefsPayload();
  const safeLimit = 2;
  const effectiveMaxJobs = prefs.semiAutoMode ? Math.min(prefs.max_jobs, safeLimit) : prefs.max_jobs;
  const payload = {
    keywords: prefs.keywords,
    locations: prefs.locations,
    experience: prefs.experience,
    freshness: prefs.freshness,
    work_mode: prefs.work_mode,
    max_jobs: effectiveMaxJobs,
    safe_test_limit: safeLimit,
    semi_auto: prefs.semiAutoMode,
    target_keywords: prefs.target_keywords,
    excluded_keywords: prefs.excluded_keywords,
  };
  await fetch(`${API}/start-naukri`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  setStatus(`Naukri batch started (${payload.work_mode}, limit=${payload.max_jobs}, semiAuto=${payload.semi_auto})...`);
});

document.getElementById("naukriNextBtn")?.addEventListener("click", async () => {
  await fetch(`${API}/naukri/skip-next`, { method: "POST" });
  setStatus("Continuing to next Naukri job...");
});

document.getElementById("stopNaukriBtn")?.addEventListener("click", async () => {
  await fetch(`${API}/stop-naukri`, { method: "POST" });
  setStatus("Stop signal sent.");
});

document.getElementById("exportCsvBtn")?.addEventListener("click", () => {
  window.open(`${API}/export-csv`, "_blank");
});

document.getElementById("snapshotSaveBtn")?.addEventListener("click", async () => {
  const btn = document.getElementById("snapshotSaveBtn");
  const statEl = document.getElementById("snapshotSaveStatus");
  const reviewEl = document.getElementById("snapshotReviewBox");
  if (!btn || btn.disabled) return;

  const setBtnState = (label, disabled) => {
    btn.innerText = label;
    btn.disabled = disabled;
  };
  const esc = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  const badgeForStatus = (st) => {
    if (st === "saved") return { label: "New", bg: "#dcfce7", color: "#166534" };
    if (st === "alias_updated") return { label: "Alias", bg: "#dbeafe", color: "#1e40af" };
    if (st === "duplicate_skipped") return { label: "Duplicate", bg: "#f3f4f6", color: "#4b5563" };
    if (st === "protected_skipped") return { label: "Protected", bg: "#fee2e2", color: "#991b1b" };
    if (st === "review_required") return { label: "Review", bg: "#fef3c7", color: "#92400e" };
    return { label: "Unanswered", bg: "#f3f4f6", color: "#6b7280" };
  };

  setBtnState("Capturing...", true);
  if (reviewEl) {
    reviewEl.style.display = "none";
    reviewEl.innerHTML = "";
  }
  const t0 = performance.now();
  const correlationId = `corr_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
  let snapshotId = `snap_${Date.now()}`;
  try {
    let tab = await getActiveHttpTab();
    if (!tab || !tab.id || !/^https?:/i.test(tab.url || "")) {
      emitDiagnosticEvent({
        snapshot_id: snapshotId,
        correlation_id: correlationId,
        feature: "snapshot",
        event_name: "SNAPSHOT_NO_ACTIVE_TAB",
        level: "ERROR",
        step: "TAB_VALIDATION",
        status: "FAILED",
        error_code: "RESTRICTED_OR_MISSING_TAB",
        message: "No HTTP job portal tab is active.",
        user_action_required: "Open a supported job application tab and retry.",
      });
      throw new Error("Open a job portal tab first.");
    }

    if (isAiBridgeUrl(tab.url) || isInternalOrDashboardUrl(tab.url)) {
      const eligibleTabs = await listEligibleApplicationTabs();
      const activeRole = isAiBridgeUrl(tab.url) ? "AI Bridge (ChatGPT/Gemini)" : "Control Room";
      if (eligibleTabs.length === 1) {
        const chosen = eligibleTabs[0];
        emitDiagnosticEvent({
          snapshot_id: snapshotId,
          correlation_id: correlationId,
          feature: "snapshot",
          event_name: "SNAPSHOT_TARGET_MISMATCH",
          level: "WARNING",
          portal: detectPortalFromUrl(chosen.url),
          tab_id: String(chosen.id),
          tab_url: chosen.url || "",
          step: "TAB_VALIDATION",
          status: "REROUTED",
          error_code: "SNAPSHOT_TARGET_MISMATCH",
          message: `Active tab was ${activeRole} (${tab.url}); safely rerouted to sole open application tab.`,
          expected_value_safe: chosen.url || "",
          actual_value_safe: tab.url || "",
          recovery_action: "Selected sole open application tab in current window",
          recovery_result: "SUCCESS",
        });
        tab = chosen;
      } else {
        emitDiagnosticEvent({
          snapshot_id: snapshotId,
          correlation_id: correlationId,
          feature: "snapshot",
          event_name: "SNAPSHOT_TARGET_MISMATCH",
          level: "ERROR",
          tab_id: String(tab.id),
          tab_url: tab.url || "",
          step: "TAB_VALIDATION",
          status: "FAILED",
          error_code: "SNAPSHOT_TARGET_MISMATCH",
          message: `Active tab is ${activeRole}; ${eligibleTabs.length} eligible application tab(s) open.`,
          actual_value_safe: tab.url || "",
          user_action_required: "Switch to the exact job application tab you want to snapshot and retry.",
        });
        throw new Error(`Active tab is ${activeRole}. Switch to your job application tab and retry.`);
      }
    }

    const portal = detectPortalFromUrl(tab.url);
    snapshotId = `snap_${portal}_${Date.now()}`;
    emitDiagnosticEvent({
      snapshot_id: snapshotId,
      correlation_id: correlationId,
      feature: "snapshot",
      event_name: "SNAPSHOT_REQUESTED",
      level: "INFO",
      portal,
      tab_id: String(tab.id),
      tab_url: tab.url || "",
      step: "SNAPSHOT_REQUEST",
      status: "STARTED",
      message: `Initiated snapshot handshake on ${portal} tab.`,
    });

    const { snap, csStatus } = await requestSnapshotWithHandshake(tab, snapshotId, correlationId);
    const captureMs = Math.round(performance.now() - t0);

    setBtnState("Processing...", true);
    _renderSnapSummary(snap, tab.url);

    const fields = Array.isArray(snap.fields) ? snap.fields : [];
    const answeredCount = fields.filter((f) => String(f.current_value || "").trim().length > 0).length;
    emitDiagnosticEvent({
      snapshot_id: snapshotId,
      correlation_id: correlationId,
      feature: "snapshot",
      event_name: "SNAPSHOT_CAPTURED",
      level: fields.length > 0 ? "SUCCESS" : "WARNING",
      portal,
      company: snap.company || "",
      job_title: snap.job_title || snap.title || "",
      tab_id: String(tab.id),
      tab_url: snap.url || tab.url || "",
      step: "DOM_EXTRACTION",
      status: fields.length > 0 ? "CAPTURED" : "EMPTY",
      message: `Captured ${fields.length} field(s) (${answeredCount} answered) in ${captureMs}ms.`,
      snapshot_metrics: {
        content_script_status: csStatus,
        capture_duration_ms: captureMs,
        questions_detected: fields.length,
        answered_questions: answeredCount,
        unanswered_questions: Math.max(0, fields.length - answeredCount),
      },
    });
    const items = fields.map((f, idx) => ({
      field_id: f.id || `field_${idx + 1}`,
      question_id: f.question_id || f.id || `q_${idx + 1}`,
      original_question: f.question_text || f.label || f.question || "",
      answer: f.current_value || "",
      current_value: f.current_value || "",
      control_type: f.control_type || f.field_type || f.type || "short_text",
      available_options: (f.options || []).map((o) => (typeof o === "string" ? o : (o.text || o.value || ""))),
      required: Boolean(f.required),
      hidden: Boolean(f.hidden),
      disabled: Boolean(f.disabled),
      committed: f.committed !== false,
      dom_verified: true,
    }));

    const basePayload = {
      snapshot_id: snapshotId,
      portal,
      company: snap.company || "",
      job_title: snap.job_title || snap.title || "",
      job_url: snap.url || tab.url || "",
    };

    const previewRes = await fetch(`${API}/knowledge/snapshot/preview`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...basePayload, items }),
    });
    if (!previewRes.ok) throw new Error(await previewRes.text());
    const preview = await previewRes.json();
    const previewResults = Array.isArray(preview.results) ? preview.results : [];
    const pt = preview.totals || {};

    if (!reviewEl) {
      throw new Error("Review container missing.");
    }

    const eligibleCount = previewResults.filter(
      (r) => r.status === "saved" || r.status === "alias_updated"
    ).length;

    const rowsHtml = previewResults
      .map((r, idx) => {
        const eligible = r.status === "saved" || r.status === "alias_updated";
        const badge = badgeForStatus(r.status);
        const orig = items[idx] || {};
        const qText = r.question || orig.original_question || `Field ${idx + 1}`;
        const ansText = r.answer || orig.answer || "(empty)";
        return (
          `<label style="display:flex; align-items:flex-start; gap:6px; padding:4px 0; border-bottom:1px solid var(--border); font-size:10px; font-weight:normal; margin-top:0; cursor:${eligible ? "pointer" : "not-allowed"}; opacity:${eligible ? "1" : "0.75"};">` +
            `<input type="checkbox" class="snap-review-cb" data-idx="${idx}" ${eligible ? "checked" : "disabled"} style="width:auto; margin-top:2px;" />` +
            `<div style="flex:1; min-width:0;">` +
              `<div style="display:flex; align-items:center; justify-content:space-between; gap:4px;">` +
                `<span style="font-weight:bold; word-break:break-word;">${esc(qText)}</span>` +
                `<span style="flex-shrink:0; padding:1px 5px; border-radius:4px; font-size:9px; font-weight:bold; background:${badge.bg}; color:${badge.color};">${badge.label}</span>` +
              `</div>` +
              `<div style="color:var(--muted); margin-top:2px; word-break:break-word;">Ans: <strong>${esc(ansText)}</strong> · ${esc(orig.control_type || "short_text")}</div>` +
              (r.reason && !eligible ? `<div style="color:var(--muted); font-size:9px;">${esc(r.reason)}</div>` : "") +
            `</div>` +
          `</label>`
        );
      })
      .join("");

    reviewEl.innerHTML =
      `<div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:4px; font-size:10px;">` +
        `<strong>Review (${previewResults.length} detected, ${eligibleCount} eligible)</strong>` +
        `<label style="display:inline-flex; align-items:center; gap:4px; margin:0; font-size:10px; font-weight:normal; cursor:pointer;">` +
          `<input type="checkbox" id="snapshotSelectAll" ${eligibleCount > 0 ? "checked" : "disabled"} style="width:auto; margin:0;" /> Select all` +
        `</label>` +
      `</div>` +
      (rowsHtml || `<div style="font-size:10px; color:var(--muted);">No fields detected on this page.</div>`) +
      `<div style="display:flex; gap:6px; margin-top:6px;">` +
        `<button id="snapshotConfirmSaveBtn" type="button" class="green" style="margin-top:0; padding:5px 8px; font-size:10px;" ${eligibleCount === 0 ? "disabled" : ""}>Save eligible (${eligibleCount})</button>` +
        `<button id="snapshotCancelReviewBtn" type="button" class="gray" style="margin-top:0; padding:5px 8px; font-size:10px;">Cancel</button>` +
      `</div>`;
    reviewEl.style.display = "block";
    setBtnState("Reviewing...", false);
    setStatus(`Preview ready: ${eligibleCount} eligible, ${pt.duplicate_skipped ?? 0} dupes, ${pt.review_required ?? 0} review.`);

    const selectAllCb = document.getElementById("snapshotSelectAll");
    const confirmBtn = document.getElementById("snapshotConfirmSaveBtn");
    const cancelBtn = document.getElementById("snapshotCancelReviewBtn");

    const updateConfirmLabel = () => {
      const checkedCount = reviewEl.querySelectorAll(".snap-review-cb:checked:not(:disabled)").length;
      if (confirmBtn) {
        confirmBtn.innerText = `Save eligible (${checkedCount})`;
        confirmBtn.disabled = checkedCount === 0;
      }
    };

    reviewEl.querySelectorAll(".snap-review-cb").forEach((cb) => {
      cb.addEventListener("change", updateConfirmLabel);
    });

    selectAllCb?.addEventListener("change", () => {
      const on = Boolean(selectAllCb.checked);
      reviewEl.querySelectorAll(".snap-review-cb:not(:disabled)").forEach((cb) => {
        cb.checked = on;
      });
      updateConfirmLabel();
    });

    cancelBtn?.addEventListener("click", () => {
      reviewEl.style.display = "none";
      reviewEl.innerHTML = "";
      setBtnState("Snapshot & Save Answered Questions", false);
      setStatus("Snapshot review cancelled.");
    });

    confirmBtn?.addEventListener("click", async () => {
      const selectedItems = [];
      reviewEl.querySelectorAll(".snap-review-cb:checked:not(:disabled)").forEach((cb) => {
        const idx = Number(cb.getAttribute("data-idx"));
        if (!Number.isNaN(idx) && items[idx]) {
          selectedItems.push(items[idx]);
        }
      });
      if (selectedItems.length === 0) return;

      confirmBtn.disabled = true;
      setBtnState("Saving...", true);
      try {
        const saveRes = await fetch(`${API}/knowledge/snapshot/batch`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ...basePayload, items: selectedItems }),
        });
        if (!saveRes.ok) throw new Error(await saveRes.text());
        const data = await saveRes.json();
        const t = data.totals || {};

        reviewEl.style.display = "none";
        reviewEl.innerHTML = "";
        if (statEl) {
          statEl.style.display = "block";
          statEl.innerHTML =
            `<strong>Snapshot complete:</strong><br/>` +
            `- ${pt.detected ?? fields.length} fields detected<br/>` +
            `- ${pt.answered ?? selectedItems.length} answered<br/>` +
            `- ${t.saved ?? 0} new entries saved${t.alias_updated ? ` (+${t.alias_updated} alias updated)` : ""}<br/>` +
            `- ${pt.duplicate_skipped ?? 0} duplicates skipped<br/>` +
            `- ${pt.review_required ?? 0} needs review<br/>` +
            `- ${pt.protected_skipped ?? 0} protected skipped | ${pt.unanswered_skipped ?? 0} unanswered skipped`;
        }
        setStatus(`Snapshot saved: ${t.saved ?? 0} new, ${pt.duplicate_skipped ?? 0} dupes, ${pt.review_required ?? 0} review.`);
        setBtnState("Completed", true);
        loadQABank();
        setTimeout(() => setBtnState("Snapshot & Save Answered Questions", false), 1800);
      } catch (saveErr) {
        if (statEl) {
          statEl.style.display = "block";
          statEl.innerText = `Snapshot failed: ${saveErr.message}`;
        }
        setStatus("Snapshot failed: " + saveErr.message);
        setBtnState("Failed", false);
        setTimeout(() => setBtnState("Snapshot & Save Answered Questions", false), 2000);
      }
    });
  } catch (err) {
    if (statEl) {
      statEl.style.display = "block";
      statEl.innerText = `Snapshot failed: ${err.message}`;
    }
    setStatus("Snapshot failed: " + err.message);
    setBtnState("Failed", false);
    setTimeout(() => setBtnState("Snapshot & Save Answered Questions", false), 2000);
  }
});

document.getElementById("qaAddBtn")?.addEventListener("click", async () => {
  const q = document.getElementById("qaNewQ").value.trim();
  const a = document.getElementById("qaNewA").value.trim();
  if (!q || !a) return setStatus("Enter both question and answer.");
  await fetch(`${API}/qa`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question: q, answer: a }),
  });
  document.getElementById("qaNewQ").value = "";
  document.getElementById("qaNewA").value = "";
  loadQABank();
  setStatus("Saved Q&A entry to knowledge bank.");
});

document.getElementById("saveProfileBtn")?.addEventListener("click", async () => {
  try {
    const parsed = JSON.parse(document.getElementById("profileJson").value);
    await fetch(`${API}/profile`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(parsed),
    });
    setStatus("Personal profile updated in profile_data.json!");
  } catch (e) {
    setStatus("Invalid JSON format: " + e.message);
  }
});

document.getElementById("debugCaptureBtn")?.addEventListener("click", async () => {
  const tab = await getActiveHttpTab();
  setStatus("Capturing open pop-up snapshot & screenshot...");
  let contentCapture = null;
  if (tab?.id) {
    contentCapture = await new Promise((resolve) => {
      chrome.tabs.sendMessage(tab.id, { action: "CAPTURE_OVERLAY_DEBUG" }, (res) => {
        if (chrome.runtime.lastError) return resolve(null);
        resolve(res || null);
      });
    });
  }
  try {
    const res = await fetch(`${API}/debug/capture-popup`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: tab?.url || "",
        extension_capture: contentCapture,
      }),
    });
    const out = await res.json();
    setStatus(
      out.status === "ok"
        ? `Saved ${out.mode || "debug"} capture: ${out.file}`
        : (out.message || "Capture failed.")
    );
  } catch (e) {
    setStatus("Debug capture failed: " + e.message);
  }
});
