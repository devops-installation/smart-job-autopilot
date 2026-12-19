from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class CandidateFact:
    fact_id: str
    fact_key: str
    fact_value: str
    data_type: str = "text"  # text, integer, decimal, date, currency, boolean, structured
    unit: str = ""
    category: str = "personal"
    verified: bool = True
    source: str = "profile_import"
    conflict_status: str = ""
    conflict_note: str = ""
    updated_at: str = ""


@dataclass
class NormalizedQuestion:
    platform: str
    company: str
    job_title: str
    job_description: str
    question_id: str
    question_text: str
    field_label: str
    field_type: str  # text, number, textarea, select, radio, checkbox, file, date
    available_options: List[str] = field(default_factory=list)
    required: bool = False
    current_value: str = ""
    selector_metadata: Dict[str, Any] = field(default_factory=dict)
    nearby_context: str = ""
    question_number: int = 0
    request_id: str = ""
    target: Dict[str, Any] = field(default_factory=dict)
    canonical_question: str = ""
    canonical_fact_key: str = ""
    placeholder: str = ""
    constraints: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AnswerDecision:
    question_id: str
    question_text: str
    answer: str
    request_id: str = ""
    category: str = "custom_screening"
    selected_option: Optional[str] = None
    source: str = "unknown"
    answer_source: str = "ai_generated"  # profile_verified, user_approved, ai_generated, unresolved
    confidence: float = 0.0
    valid: bool = True
    unresolved: bool = False
    validation_note: str = ""
    error_message: str = ""
    ai_requested: bool = False
    ai_responded: bool = False
    target: Dict[str, Any] = field(default_factory=dict)
    canonical_question: str = ""
    canonical_fact_key: str = ""
    expected_answer_type: str = "text"
    verification_status: str = "verified"
    applied_format: str = ""
    evidence: List[str] = field(default_factory=list)


@dataclass
class FieldAction:
    run_id: str
    page_url: str
    field_id: str
    detected_label: str
    semantic_type: str
    control_type: str
    locator_info: Dict[str, Any] = field(default_factory=dict)
    value: str = ""
    answer_source: str = ""
    evidence: List[str] = field(default_factory=list)
    confidence: float = 0.0
    status: str = "READY"  # READY, REVIEW_REQUIRED, PREFILLED, SKIPPED
    verification_required: bool = True
    review_reason: str = ""


@dataclass
class ActionExecutionResult:
    field_id: str
    attempted: bool = False
    filled: bool = False
    verified: bool = False
    actual_value: str = ""
    status: str = "PENDING"  # VERIFIED, FAILED, REVIEW_REQUIRED, SKIPPED
    reason: str = ""


FIELD_EXECUTION_STATES = (
    "DISCOVERED",
    "CLASSIFIED",
    "FACT_LOOKUP_PENDING",
    "FACT_RESOLVED",
    "ANSWER_FORMATTED",
    "ANSWER_VALIDATED",
    "READY_TO_FILL",
    "FILLING",
    "FILLED",
    "READBACK_VERIFIED",
    "FORM_VALIDATED",
    "FAILED",
    "NEEDS_REVIEW",
)


@dataclass
class FieldExecutionRecord:
    session_id: str
    request_id: str
    field_id: str
    question_hash: str
    locator_uid: str = ""
    state: str = "DISCOVERED"
    expected_value: str = ""
    actual_value: str = ""
    fill_status: str = "PENDING"
    verification_status: str = "PENDING"
    failure_stage: str = ""
    failure_reason: str = ""
    timestamp: str = ""
