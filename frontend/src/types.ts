export type NavTab = "overview" | "my-profile" | "onboarding" | "trial" | "extension" | "applications" | "knowledge" | "automation" | "diagnostics" | "profile";

export type PipelineStage =
  | "APPLIED"
  | "INTERVIEW"
  | "SHORTLISTED"
  | "OFFER"
  | "REJECTED"
  | "PENDING"
  | "SKIPPED";

export interface DashboardMetrics {
  total_records: number;
  applied_count: number;
  interview_count: number;
  shortlisted_count: number;
  offer_count: number;
  rejected_count: number;
  pending_count: number;
  skipped_count: number;
  qa_total: number;
  qa_verified: number;
  pending_questions: number;
  events_total: number;
}

export interface TimelinePoint {
  date: string;
  applied: number;
  skipped: number;
  pending: number;
  total: number;
}

export interface ApplicationRecord {
  id: number;
  job_title: string;
  company: string;
  location: string;
  job_url: string;
  status: string;
  pipeline_stage: PipelineStage;
  portal: string;
  resume_used: string;
  notes: string;
  applied_at: string;
  updated_at?: string;
  qa_pairs?: Array<{ q: string; a: string }>;
  events?: EventItem[];
}

export interface DashboardResponse {
  metrics: DashboardMetrics;
  stage_breakdown: Array<{ stage: string; count: number }>;
  portal_breakdown: Array<{ portal: string; count: number }>;
  activity_timeline: TimelinePoint[];
  recent_applications: ApplicationRecord[];
  automation: {
    running: boolean;
    portal_state: Record<string, any>;
    naukri_state: Record<string, any>;
  };
  health: {
    backend: string;
    cdp_connected: boolean;
    ai_tab_ready: boolean;
    active_tabs: number;
    ws_clients: number;
  };
}

export interface QAItem {
  id: number;
  question_id?: string;
  original_question: string;
  canonical_question?: string;
  canonical_fact_key?: string;
  keywords?: string[];
  alternative_phrasings?: string[];
  expected_answer_type?: string;
  confidence?: number;
  answer: string;
  category: string;
  company: string;
  job_title: string;
  answer_source: string;
  verification_status: string;
  usage_count: number;
  updated_at: string;
}

export interface CandidateFact {
  id: number;
  fact_key: string;
  fact_value: string;
  data_type: string;
  unit: string;
  category: string;
  verified: boolean | number;
  source: string;
  conflict_status?: string;
  conflict_note?: string;
  conflict_flag?: boolean | number;
  conflict_details?: string;
  updated_at: string;
}

export interface ApplicationFieldResult {
  id: number;
  application_id?: number;
  portal: string;
  company: string;
  job_title: string;
  job_url: string;
  question_id: string;
  request_id: string;
  original_question: string;
  canonical_fact_key: string;
  field_type: string;
  answer_value: string;
  dom_readback_value: string;
  applied_format: string;
  answer_source: string;
  verification_status: string;
  confidence: number;
  created_at: string;
}

export interface PendingQuestion {
  id: number;
  question_text: string;
  field_type: string;
  options: string[];
  portal: string;
  company: string;
  job_title: string;
  job_url: string;
  suggested_answer: string;
  reason: string;
  status: string;
  updated_at: string;
}

export interface EventItem {
  id: number;
  application_id?: number;
  event_type: string;
  portal: string;
  company: string;
  job_title: string;
  question_id?: string;
  request_id?: string;
  message: string;
  created_at: string;
}

export interface ResumeItem {
  filename: string;
  track: string;
  primary: boolean;
  role_mapped: boolean;
  size_kb: number;
  path: string;
}

export interface BrowserHealthResponse {
  connected: boolean;
  ai_tab_ready: boolean;
  tabs: Array<{ id: string; title: string; url: string }>;
  tab_count: number;
  ws_clients: number;
  error?: string;
}

export interface DiagnosticEvent {
  id?: number;
  event_id: string;
  correlation_id: string;
  application_run_id: string;
  request_id: string;
  snapshot_id: string;
  timestamp: string;
  level: "INFO" | "WARNING" | "ERROR" | "CRITICAL" | "SUCCESS" | string;
  component: string;
  feature: string;
  event_name: string;
  portal: string;
  company: string;
  job_title: string;
  tab_id: string;
  tab_url: string;
  question_id: string;
  field_id: string;
  step: string;
  status: string;
  error_code: string;
  message: string;
  technical_details: string;
  expected_value_safe: string;
  actual_value_safe: string;
  recovery_action: string;
  recovery_result: string;
  user_action_required: string;
}

export interface DiagnosticRun {
  application_run_id: string;
  portal: string;
  company: string;
  job_title: string;
  started_at: string;
  last_event_at: string;
  event_count: number;
  error_count: number;
  warning_count: number;
  last_event: string;
  last_status: string;
}

export interface SnapshotDiagnostic {
  snapshot_id: string;
  application_run_id: string;
  correlation_id: string;
  target_tab_id: string;
  target_tab_url: string;
  portal: string;
  request_time: string;
  content_script_status: string;
  capture_duration_ms: number;
  questions_detected: number;
  answered_questions: number;
  unanswered_questions: number;
  records_saved: number;
  duplicates_skipped: number;
  protected_records: number;
  failed_records: number;
  status: string;
  error_code: string;
  updated_at: string;
}

export interface ComponentHealthItem {
  name: string;
  status: "Connected" | "Disconnected" | "Degraded" | "Not tested" | "Unknown" | string;
  detail: string;
}

export interface DiagnosticsOverviewResponse {
  summary: {
    active_runs: number;
    total_events: number;
    successful_ops: number;
    warnings: number;
    errors: number;
    critical_errors: number;
    fields_verified: number;
    fields_requiring_review: number;
    fields_detected: number;
    fields_filled: number;
    application_submitted: boolean;
  };
  component_health: ComponentHealthItem[];
  portal_state: Record<string, any>;
}
