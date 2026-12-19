"""Strict Pydantic models and parser/validator for structured ChatGPT browser responses."""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


ALLOWED_ANSWER_TYPES = {
    "text",
    "textarea",
    "number",
    "integer",
    "decimal",
    "date",
    "boolean",
    "radio",
    "checkbox",
    "select",
    "custom_dropdown",
    "combobox",
    "option",
}


class StructuredAIResultItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_id: str = Field(min_length=1)
    decision: Literal["ANSWER", "REVIEW", "UNRESOLVED"]
    answer_type: str = Field(min_length=1)
    answer_value: str = ""
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: list[str] = Field(default_factory=list)
    requires_review: bool = False
    reason: str = Field(min_length=1)

    @field_validator("answer_type")
    @classmethod
    def _check_answer_type(cls, v: str) -> str:
        norm = (v or "").strip().lower()
        if norm not in ALLOWED_ANSWER_TYPES:
            raise ValueError(f"Unsupported answer_type '{v}'")
        return norm


class StructuredAIResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"]
    request_id: str = Field(min_length=1)
    status: Literal["completed", "partial", "unresolved", "error"]
    results: list[StructuredAIResultItem] = Field(min_length=1)


def extract_json_payload(raw_text: str) -> tuple[dict[str, Any] | None, str]:
    """Extract a single JSON object from raw text or ```json ... ``` markdown code fences."""
    text = (raw_text or "").strip()
    if not text:
        return None, "Empty AI response"

    # Strip optional request_id wrapper markers if present
    text = re.sub(r"^<<<\s*[A-Za-z0-9_-]+\s*", "", text).strip()
    text = re.sub(r"\s*[A-Za-z0-9_-]+\s*>>>$", "", text).strip()

    # Handle fenced code blocks (```json ... ``` or ``` ... ```)
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        candidate = fence_match.group(1).strip()
    else:
        first_brace = text.find("{")
        last_brace = text.rfind("}")
        if first_brace == -1 or last_brace == -1 or last_brace <= first_brace:
            return None, "No JSON object found in AI response"
        candidate = text[first_brace : last_brace + 1].strip()

    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError as exc:
        return None, f"Malformed JSON in AI response: {exc}"

    if not isinstance(parsed, dict):
        return None, "AI response JSON root must be an object"
    return parsed, ""


def _normalize_option(val: str) -> str:
    return re.sub(r"\s+", " ", (val or "").strip().lower())


FIELD_TYPE_COMPATIBILITY: dict[str, set[str]] = {
    "combobox": {"combobox", "select", "custom_dropdown", "option", "text"},
    "number": {"number", "integer", "decimal"},
    "integer": {"integer", "number"},
    "decimal": {"decimal", "number"},
    "date": {"date"},
    "boolean": {"boolean", "radio", "checkbox", "option"},
    "checkbox": {"checkbox", "boolean", "option"},
    "radio": {"radio", "option", "boolean"},
    "select": {"select", "custom_dropdown", "option"},
    "custom_dropdown": {"custom_dropdown", "select", "option"},
    "text": {"text", "number", "integer", "decimal", "boolean", "date"},
    "textarea": {"textarea", "text"},
}


def parse_and_validate_ai_response(
    raw_text: str,
    *,
    expected_request_id: str,
    expected_field_ids: list[str],
    allowed_evidence_ids: set[str],
    field_options_by_id: dict[str, list[str]] | None = None,
    field_types_by_id: dict[str, str] | None = None,
) -> tuple[StructuredAIResponse | None, str]:
    """
    Parse and strictly validate a structured ChatGPT JSON response against:
    - JSON syntax & Pydantic schema v1.0
    - Exact request_id match
    - Exact expected field_ids (no missing, duplicate, or unknown field_ids)
    - Supported & compatible answer_type vs actual field_type
    - status == 'completed' required for ANSWER decisions
    - Valid radio/select/checkbox option match when options exist
    - Supported evidence IDs (must belong to allowed_evidence_ids; never 'profile_none' for ANSWER)
    """
    payload, err = extract_json_payload(raw_text)
    if payload is None:
        return None, err

    try:
        model = StructuredAIResponse.model_validate(payload)
    except ValidationError as exc:
        return None, f"Schema validation failed: {exc.errors()[0].get('msg', str(exc))}"

    if model.request_id.strip() != expected_request_id.strip():
        return None, f"Wrong request_id '{model.request_id}' (expected '{expected_request_id}')"

    seen_ids: set[str] = set()
    expected_set = set(expected_field_ids)
    field_options_by_id = field_options_by_id or {}
    field_types_by_id = field_types_by_id or {}

    for item in model.results:
        fid = item.field_id.strip()
        if fid in seen_ids:
            return None, f"Duplicate field_id '{fid}' in AI response"
        if fid not in expected_set:
            return None, f"Unknown field_id '{fid}' in AI response"
        seen_ids.add(fid)

        # Validate evidence references against verified candidate_facts / profile keys
        bad_ev = [ev for ev in item.evidence if ev not in allowed_evidence_ids]
        if bad_ev:
            return None, f"Unsupported evidence reference(s) {bad_ev} for field '{fid}'"

        expected_ftype = (field_types_by_id.get(fid) or "").strip().lower()
        if expected_ftype:
            allowed_types = FIELD_TYPE_COMPATIBILITY.get(expected_ftype, {expected_ftype})
            if item.answer_type not in allowed_types:
                return None, f"Mismatched answer_type '{item.answer_type}' for field '{fid}' (expected {expected_ftype})"

        if item.decision == "ANSWER":
            if model.status != "completed":
                return None, f"Incomplete AI response status '{model.status}' cannot be auto-filled (requires 'completed')"
            if not item.answer_value.strip():
                return None, f"Decision ANSWER requires non-empty answer_value for field '{fid}'"
            if not item.evidence or any(ev == "profile_none" for ev in item.evidence):
                return None, f"Decision ANSWER requires verified evidence (profile_none is forbidden) for field '{fid}'"

            # Validate option match when field defines discrete options
            opts = field_options_by_id.get(fid) or []
            ftype = (expected_ftype or item.answer_type).lower()
            if opts and ftype in ("radio", "select", "checkbox", "custom_dropdown", "option"):
                norm_opts = {_normalize_option(o) for o in opts if (o or "").strip()}
                if ftype == "checkbox" and "," in item.answer_value:
                    parts = [_normalize_option(p) for p in item.answer_value.split(",") if p.strip()]
                    if not parts or any(p not in norm_opts for p in parts):
                        return None, f"Invalid checkbox option(s) '{item.answer_value}' for field '{fid}' (allowed: {opts})"
                else:
                    norm_ans = _normalize_option(item.answer_value)
                    if norm_ans not in norm_opts:
                        return None, f"Invalid option '{item.answer_value}' for field '{fid}' (allowed: {opts})"
            elif ftype == "checkbox" and not opts:
                if _normalize_option(item.answer_value) not in ("yes", "no", "true", "false"):
                    return None, f"Invalid checkbox value '{item.answer_value}' for single boolean checkbox '{fid}'"

    missing = expected_set - seen_ids
    if missing:
        return None, f"Missing expected field_id(s) in AI response: {sorted(missing)}"

    return model, ""
