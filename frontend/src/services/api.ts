import type {
  ApplicationFieldResult,
  ApplicationRecord,
  BrowserHealthResponse,
  CandidateFact,
  DashboardResponse,
  DiagnosticEvent,
  DiagnosticRun,
  DiagnosticsOverviewResponse,
  EventItem,
  PendingQuestion,
  QAItem,
  ResumeItem,
  SnapshotDiagnostic,
} from "../types";

export const API_BASE =
  (typeof window !== "undefined" && (window as any).__SJA_API_BASE__) ||
  (import.meta as any).env?.VITE_API_BASE ||
  "http://127.0.0.1:8765";
export const WS_URL = API_BASE.replace(/^http/, "ws") + "/ws/dashboard";

export function getAuthToken(): string {
  try {
    return sessionStorage.getItem("sja_access_token") || "";
  } catch {
    return "";
  }
}

export function setAuthSession(accessToken: string, refreshToken: string) {
  try {
    if (accessToken) sessionStorage.setItem("sja_access_token", accessToken);
    else sessionStorage.removeItem("sja_access_token");
    if (refreshToken) sessionStorage.setItem("sja_refresh_token", refreshToken);
    else sessionStorage.removeItem("sja_refresh_token");
  } catch {
    // ignore storage errors
  }
}

export function getRefreshToken(): string {
  try {
    return sessionStorage.getItem("sja_refresh_token") || "";
  } catch {
    return "";
  }
}

export function clearAuthSession() {
  setAuthSession("", "");
}

export class ApiError extends Error {
  status: number;
  fieldErrors: Record<string, string>;
  constructor(message: string, status: number, fieldErrors: Record<string, string> = {}) {
    super(message);
    this.status = status;
    this.fieldErrors = fieldErrors;
  }
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const token = getAuthToken();
  const authHdr: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {};
  const isForm = init?.body instanceof FormData;
  const baseHeaders: Record<string, string> = isForm ? {} : { "Content-Type": "application/json" };
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { ...baseHeaders, ...authHdr, ...(init?.headers || {}) },
    ...init,
  });
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    let fieldErrors: Record<string, string> = {};
    try {
      const data = await res.json();
      if (data?.detail && typeof data.detail === "object") {
        msg = data.detail.message || msg;
        fieldErrors = data.detail.field_errors || {};
      } else if (typeof data?.detail === "string") {
        msg = data.detail;
      }
    } catch {
      const txt = await res.text().catch(() => "");
      if (txt) msg = txt;
    }
    throw new ApiError(msg, res.status, fieldErrors);
  }
  return res.json() as Promise<T>;
}

export const api = {
  register: (payload: {
    email: string;
    username: string;
    password: string;
    confirm_password?: string;
    full_name?: string;
    mobile_number?: string;
  }) => req<{ status: string; user: any }>("/auth/register", { method: "POST", body: JSON.stringify(payload) }),
  login: (payload: { identifier: string; password: string; device_name?: string }) =>
    req<{ access_token: string; refresh_token: string; user: any }>("/auth/login", { method: "POST", body: JSON.stringify(payload) }),
  refresh: (refresh_token: string) =>
    req<{ access_token: string; refresh_token: string; user: any }>("/auth/refresh", { method: "POST", body: JSON.stringify({ refresh_token }) }),
  logout: (refresh_token: string) =>
    req<{ status: string }>("/auth/logout", { method: "POST", body: JSON.stringify({ refresh_token }) }),
  getMe: () => req<{ user: any }>("/auth/me"),

  // SJA-002 / SJA-003 Unified Candidate & Onboarding APIs (/api/candidates/me)
  getCandidateMe: () => req<any>("/api/candidates/me"),
  updateCandidateMe: (body: Record<string, any>) =>
    req<any>("/api/candidates/me", { method: "PUT", body: JSON.stringify(body) }),
  getOnboarding: () => req<any>("/api/candidates/me/onboarding"),
  saveOnboarding: (body: {
    current_step: number;
    completed_steps: number[];
    optional_steps?: number[];
    onboarding_status?: string;
    eeo_declarations?: Record<string, any>;
  }) => req<any>("/api/candidates/me/onboarding", { method: "PUT", body: JSON.stringify(body) }),
  confirmOnboarding: () => req<any>("/api/candidates/me/onboarding/confirm", { method: "POST" }),
  getTrialStatus: () => req<any>("/api/trial/status"),
  activateTrial: () => req<any>("/api/trial/activate", { method: "POST" }),
  getExtensionStatus: () => req<any>("/api/extension/status"),
  requestExtensionConnect: () => req<any>("/api/extension/connect/request", { method: "POST" }),
  disconnectExtension: (session_id?: string) =>
    req<any>("/api/extension/disconnect", { method: "POST", body: JSON.stringify(session_id ? { session_id } : {}) }),
  addContact: (body: { contact_type: string; contact_value: string; is_primary?: boolean; country_code?: string }) =>
    req<any>("/api/candidates/me/contacts", { method: "POST", body: JSON.stringify(body) }),
  addAddress: (body: Record<string, any>) =>
    req<any>("/api/candidates/me/addresses", { method: "POST", body: JSON.stringify(body) }),
  upsertPrimaryAddress: (body: Record<string, any>) =>
    req<any>("/api/candidates/me/addresses/primary", { method: "PUT", body: JSON.stringify(body) }),
  getEducation: () => req<{ items: any[] }>("/api/candidates/me/education"),
  addEducation: (body: Record<string, any>) =>
    req<any>("/api/candidates/me/education", { method: "POST", body: JSON.stringify(body) }),
  updateEducation: (id: string, body: Record<string, any>) =>
    req<any>(`/api/candidates/me/education/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify(body) }),
  deleteEducation: (id: string) =>
    req<any>(`/api/candidates/me/education/${encodeURIComponent(id)}`, { method: "DELETE" }),
  getEmployment: () => req<{ items: any[] }>("/api/candidates/me/employment"),
  addEmployment: (body: Record<string, any>) =>
    req<any>("/api/candidates/me/employment", { method: "POST", body: JSON.stringify(body) }),
  updateEmployment: (id: string, body: Record<string, any>) =>
    req<any>(`/api/candidates/me/employment/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify(body) }),
  deleteEmployment: (id: string) =>
    req<any>(`/api/candidates/me/employment/${encodeURIComponent(id)}`, { method: "DELETE" }),
  addProject: (employmentId: string, body: Record<string, any>) =>
    req<any>(`/api/candidates/me/employment/${encodeURIComponent(employmentId)}/projects`, { method: "POST", body: JSON.stringify(body) }),
  getSkills: () => req<{ items: any[] }>("/api/candidates/me/skills"),
  addSkill: (body: Record<string, any>) =>
    req<any>("/api/candidates/me/skills", { method: "POST", body: JSON.stringify(body) }),
  deleteSkill: (id: string) =>
    req<any>(`/api/candidates/me/skills/${encodeURIComponent(id)}`, { method: "DELETE" }),
  getCertifications: () => req<{ items: any[] }>("/api/candidates/me/certifications"),
  addCertification: (body: Record<string, any>) =>
    req<any>("/api/candidates/me/certifications", { method: "POST", body: JSON.stringify(body) }),
  deleteCertification: (id: string) =>
    req<any>(`/api/candidates/me/certifications/${encodeURIComponent(id)}`, { method: "DELETE" }),
  getLanguages: () => req<{ items: any[] }>("/api/candidates/me/languages"),
  addLanguage: (body: Record<string, any>) =>
    req<any>("/api/candidates/me/languages", { method: "POST", body: JSON.stringify(body) }),
  deleteLanguage: (id: string) =>
    req<any>(`/api/candidates/me/languages/${encodeURIComponent(id)}`, { method: "DELETE" }),
  addPassport: (body: Record<string, any>) =>
    req<any>("/api/candidates/me/passports", { method: "POST", body: JSON.stringify(body) }),
  addVisa: (body: Record<string, any>) =>
    req<any>("/api/candidates/me/visas", { method: "POST", body: JSON.stringify(body) }),
  upsertWorkAuth: (body: Record<string, any>) =>
    req<any>("/api/candidates/me/work-authorization", { method: "PUT", body: JSON.stringify(body) }),
  getPreferences: () => req<any>("/api/candidates/me/preferences"),
  savePreferenceDomain: (pref_domain: string, values: string[]) =>
    req<any>("/api/candidates/me/preferences", { method: "PUT", body: JSON.stringify({ pref_domain, values }) }),
  saveAvailability: (body: Record<string, any>) =>
    req<any>("/api/candidates/me/availability", { method: "PUT", body: JSON.stringify(body) }),
  saveCompensation: (body: Record<string, any>) =>
    req<any>("/api/candidates/me/compensation", { method: "PUT", body: JSON.stringify(body) }),
  getDocuments: () => req<{ items: any[] }>("/api/candidates/me/documents"),
  deleteDocument: (docId: string) =>
    req<any>(`/api/candidates/me/documents/${encodeURIComponent(docId)}`, { method: "DELETE" }),
  uploadDocument: (file: File, document_type = "resume", role_track = "", replace_primary = false) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("document_type", document_type);
    fd.append("role_track", role_track);
    fd.append("replace_primary", String(replace_primary));
    return req<any>("/api/candidates/me/documents/upload", { method: "POST", body: fd });
  },
  // SJA-004C2 Extended 9-Section Profile APIs
  updateExtendedProfile: (body: {
    timezone?: string;
    profile_photo_ref?: string;
    include_photo_in_applications?: boolean;
    headline?: string;
    about_you?: string;
    send_cover_letter?: boolean;
    cover_letter_template?: string;
  }) => req<any>("/api/candidates/me/extended", { method: "PUT", body: JSON.stringify(body) }),
  updateContact: (contactId: string, body: { contact_value?: string; link_label?: string; is_primary?: boolean }) =>
    req<any>(`/api/candidates/me/contacts/${encodeURIComponent(contactId)}`, { method: "PUT", body: JSON.stringify(body) }),
  deleteContact: (contactId: string) =>
    req<any>(`/api/candidates/me/contacts/${encodeURIComponent(contactId)}`, { method: "DELETE" }),
  getReferences: () => req<{ items: any[] }>("/api/candidates/me/references"),
  addReference: (body: Record<string, any>) =>
    req<any>("/api/candidates/me/references", { method: "POST", body: JSON.stringify(body) }),
  updateReference: (refId: string, body: Record<string, any>) =>
    req<any>(`/api/candidates/me/references/${encodeURIComponent(refId)}`, { method: "PUT", body: JSON.stringify(body) }),
  deleteReference: (refId: string) =>
    req<any>(`/api/candidates/me/references/${encodeURIComponent(refId)}`, { method: "DELETE" }),
  reorderEducation: (ordered_ids: string[]) =>
    req<any>("/api/candidates/me/education/reorder", { method: "PUT", body: JSON.stringify({ ordered_ids }) }),
  reorderEmployment: (ordered_ids: string[]) =>
    req<any>("/api/candidates/me/employment/reorder", { method: "PUT", body: JSON.stringify({ ordered_ids }) }),
  setPrimaryDocument: (docId: string) =>
    req<any>(`/api/candidates/me/documents/${encodeURIComponent(docId)}/primary`, { method: "PUT" }),
  uploadVideoDocument: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return req<any>("/api/candidates/me/documents/upload-video", { method: "POST", body: fd });
  },
  updateWorkPrefsExt: (body: Record<string, any>) =>
    req<any>("/api/candidates/me/work-preferences-ext", { method: "PUT", body: JSON.stringify(body) }),
  deleteDemographics: () =>
    req<any>("/api/candidates/me/demographics", { method: "DELETE" }),
  getProfileCompletion: () => req<any>("/api/candidates/me/completion"),

  getCopilotSessions: () => req<{ sessions: any[] }>("/api/v1/copilot/sessions"),
  getDashboard: () => req<DashboardResponse>("/dashboard"),
  getBrowserHealth: () => req<BrowserHealthResponse>("/browser/health"),
  getStatus: () => req<Record<string, any>>("/status"),
  getEvents: (limit = 60) => req<{ items: EventItem[] }>(`/events?limit=${limit}`),

  getApplications: (params: { search?: string; stage?: string; portal?: string; limit?: number; offset?: number } = {}) => {
    const q = new URLSearchParams();
    if (params.search) q.set("search", params.search);
    if (params.stage && params.stage !== "ALL") q.set("stage", params.stage);
    if (params.portal && params.portal !== "all") q.set("portal", params.portal);
    q.set("limit", String(params.limit ?? 150));
    q.set("offset", String(params.offset ?? 0));
    return req<{ total: number; items: ApplicationRecord[] }>(`/applications?${q.toString()}`);
  },
  getApplicationDetail: (id: number) => req<ApplicationRecord>(`/applications/${id}`),
  updateApplication: (id: number, body: { pipeline_stage?: string; notes?: string; resume_used?: string }) =>
    req<ApplicationRecord>(`/applications/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  createApplication: (body: Partial<ApplicationRecord>) =>
    req<ApplicationRecord>("/applications", { method: "POST", body: JSON.stringify(body) }),

  getQA: (params: { search?: string; category?: string; answer_source?: string; limit?: number } = {}) => {
    const q = new URLSearchParams();
    q.set("limit", String(params.limit ?? 150));
    if (params.search) q.set("search", params.search);
    if (params.category && params.category !== "all") q.set("category", params.category);
    if (params.answer_source && params.answer_source !== "all") q.set("answer_source", params.answer_source);
    return req<{ items: QAItem[] }>(`/qa?${q.toString()}`);
  },
  addQA: (
    question: string,
    answer: string,
    category = "custom_screening",
    extra?: {
      canonical_question?: string;
      canonical_fact_key?: string;
      keywords?: string[];
      alternative_phrasings?: string[];
      expected_answer_type?: string;
      verification_status?: string;
      confidence?: number;
    }
  ) =>
    req<{ status: string }>("/qa", {
      method: "POST",
      body: JSON.stringify({ question, answer, category, ...(extra || {}) }),
    }),
  patchQA: (id: number, body: Partial<QAItem>) =>
    req<QAItem>(`/qa/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteQA: (id: number) => req<{ status: string }>(`/qa/${id}`, { method: "DELETE" }),

  getFacts: (category = "", search = "") => {
    const q = new URLSearchParams();
    if (category) q.set("category", category);
    if (search) q.set("search", search);
    return req<{ items: CandidateFact[] }>(`/knowledge/facts?${q.toString()}`);
  },
  upsertFact: (body: {
    fact_key: string;
    fact_value: string;
    data_type?: string;
    unit?: string;
    category?: string;
    verified?: boolean;
    source?: string;
    resolve_conflict?: boolean;
  }) => req<CandidateFact>("/knowledge/facts", { method: "POST", body: JSON.stringify(body) }),
  deleteFact: (factKey: string) =>
    req<{ status: string }>(`/knowledge/facts/${encodeURIComponent(factKey)}`, { method: "DELETE" }),
  syncFacts: () => req<{ imported: number; conflicts: Array<Record<string, any>> }>("/knowledge/facts/sync", { method: "POST" }),
  importSkillFacts: () => req<{ imported: Array<Record<string, any>>; conflicts: Array<Record<string, any>> }>("/knowledge/facts/import-skill", { method: "POST" }),
  getFieldResults: (limit = 50) => req<{ items: ApplicationFieldResult[] }>(`/knowledge/field-results?limit=${limit}`),

  getPendingQuestions: () => req<{ items: PendingQuestion[] }>("/questions/pending?status=pending"),
  resolvePendingQuestion: (id: number, answer: string, category = "custom_screening") =>
    req<{ status: string }>(`/questions/pending/${id}/resolve`, {
      method: "POST",
      body: JSON.stringify({ answer, category }),
    }),
  dismissPendingQuestion: (id: number) =>
    req<{ status: string }>(`/questions/pending/${id}`, { method: "DELETE" }),

  getProfile: () => req<Record<string, any>>("/profile"),
  saveProfile: (profile: Record<string, any>) =>
    req<{ status: string }>("/profile", { method: "POST", body: JSON.stringify(profile) }),
  getResumes: (jobTitle = "", jdText = "") => {
    const q = new URLSearchParams();
    if (jobTitle) q.set("job_title", jobTitle);
    if (jdText) q.set("jd_text", jdText);
    return req<{ items: ResumeItem[]; recommendation: Record<string, any> }>(`/resumes?${q.toString()}`);
  },
  getPortalsConfig: () => req<{ engine_config: Record<string, any>; portals: Record<string, any> }>("/portals/config"),
  savePortalsConfig: (body: { engine_config?: Record<string, any>; portals?: Record<string, any> }) =>
    req<{ status: string }>("/portals/config", { method: "POST", body: JSON.stringify(body) }),

  fillActivePortal: (preferred_ai = "chatgpt", semi_auto = true) =>
    req<Record<string, any>>("/portal/auto-fill", {
      method: "POST",
      body: JSON.stringify({ url: "", auto_click_next: false, use_chatgpt_fallback: true, preferred_ai, semi_auto }),
    }),
  startNaukriBatch: (body: Record<string, any>) =>
    req<Record<string, any>>("/start-naukri", { method: "POST", body: JSON.stringify(body) }),
  stopAllAutomation: () => req<{ status: string }>("/automation/stop", { method: "POST" }),

  getDiagnosticsOverview: () => req<DiagnosticsOverviewResponse>("/diagnostics/overview"),
  getDiagnosticsRuns: (limit = 30) => req<{ items: DiagnosticRun[] }>(`/diagnostics/runs?limit=${limit}`),
  getDiagnosticsRunTimeline: (runId: string) =>
    req<{ application_run_id: string; timeline: DiagnosticEvent[] }>(`/diagnostics/runs/${encodeURIComponent(runId)}`),
  getDiagnosticsEvents: (params: {
    level?: string;
    component?: string;
    portal?: string;
    application_run_id?: string;
    search?: string;
    date_from?: string;
    date_to?: string;
    limit?: number;
  } = {}) => {
    const q = new URLSearchParams();
    if (params.level && params.level !== "ALL") q.set("level", params.level);
    if (params.component && params.component !== "all") q.set("component", params.component);
    if (params.portal && params.portal !== "all") q.set("portal", params.portal);
    if (params.application_run_id) q.set("application_run_id", params.application_run_id);
    if (params.search) q.set("search", params.search);
    if (params.date_from) q.set("date_from", params.date_from);
    if (params.date_to) q.set("date_to", params.date_to);
    q.set("limit", String(params.limit ?? 120));
    return req<{ items: DiagnosticEvent[]; count: number }>(`/diagnostics/events?${q.toString()}`);
  },
  getDiagnosticsSnapshots: (limit = 30) =>
    req<{ items: SnapshotDiagnostic[] }>(`/diagnostics/snapshots?limit=${limit}`),
  exportDiagnosticsBundle: () => req<Record<string, any>>("/diagnostics/export"),
  clearDiagnostics: () => req<{ status: string; deleted_events: number }>("/diagnostics/events", { method: "DELETE" }),
};
