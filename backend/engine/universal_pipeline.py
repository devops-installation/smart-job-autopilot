"""Universal Website-Independent 7-Layer Form Intelligence Pipeline.

Reuses existing db.py, question_analyzer.py, question_matcher.py, answer_formatter.py,
and answer_validator.py without introducing any duplicate engine, database, or paid AI API.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

import db
from engine.answer_formatter import FormattedAnswer, format_fact_for_field
from engine.models import NormalizedQuestion
from engine.question_analyzer import classify_v2_analysis
from engine.question_matcher import MatchResult, hybrid_match


UNIVERSAL_CONTROL_TAXONOMY: tuple[str, ...] = (
    "TEXT_INPUT",
    "EMAIL_INPUT",
    "PHONE_INPUT",
    "NUMBER_INPUT",
    "DATE_INPUT",
    "TEXTAREA",
    "SELECT",
    "CUSTOM_DROPDOWN",
    "RADIO_GROUP",
    "CHECKBOX",
    "MULTI_SELECT",
    "AUTOCOMPLETE",
    "FILE_UPLOAD",
    "CUSTOM_UPLOAD_WIDGET",
    "HIDDEN_INPUT",
    "DISABLED_INPUT",
    "CAPTCHA",
    "PASSWORD",
    "OTP",
    "DYNAMIC_WIDGET",
)

PROTECTED_CONTROLS: frozenset[str] = frozenset({
    "HIDDEN_INPUT",
    "DISABLED_INPUT",
    "CAPTCHA",
    "PASSWORD",
    "OTP",
})

_TAXONOMY_TO_FIELD_TYPE: dict[str, str] = {
    "TEXT_INPUT": "text",
    "EMAIL_INPUT": "email",
    "PHONE_INPUT": "tel",
    "NUMBER_INPUT": "number",
    "DATE_INPUT": "date",
    "TEXTAREA": "textarea",
    "SELECT": "select",
    "CUSTOM_DROPDOWN": "custom_dropdown",
    "RADIO_GROUP": "radio",
    "CHECKBOX": "checkbox",
    "MULTI_SELECT": "checkbox",
    "AUTOCOMPLETE": "combobox",
    "FILE_UPLOAD": "file",
    "CUSTOM_UPLOAD_WIDGET": "file",
    "DYNAMIC_WIDGET": "text",
}


@dataclass
class CanonicalFactRecord:
    fact_key: str
    value: str
    data_type: str = "text"
    unit: str = ""
    verified: bool = True
    conflict: bool = False
    source: str = ""
    confidence: float = 1.0


@dataclass
class UniversalFieldDescriptor:
    snapshot_id: str
    page_url: str
    field_id: str
    tag_name: str = "input"
    input_type: str = "text"
    role: str = ""
    visible_label: str = ""
    accessible_label: str = ""
    question_text: str = ""
    section_context: str = ""
    required: bool = False
    disabled: bool = False
    hidden: bool = False
    current_value: str = ""
    options: list[str] = field(default_factory=list)
    constraints: dict[str, Any] = field(default_factory=dict)
    selector_hint: str = ""
    portal: str = "generic"
    company: str = ""
    job_title: str = ""
    job_description: str = ""
    job_location: str = ""
    has_separate_country_selector: bool = False
    country_code: str = ""
    associated_upload_widget: bool = False
    is_react_controlled: bool = False


class CandidateFactRepository:
    """Layer A: Canonical single-source-of-truth fact lookup (never duplicates facts per representation)."""

    @staticmethod
    def load_facts(user_id: str = "user_owner") -> dict[str, dict[str, Any]]:
        if user_id != "user_owner":
            rows = db.list_user_candidate_facts(user_id)
            return {r["fact_key"].split(":", 1)[-1]: r for r in rows}
        rows = db.list_candidate_facts()
        return {r["fact_key"]: r for r in rows}

    @staticmethod
    def get_fact(fact_key: str, *, user_id: str = "user_owner") -> CanonicalFactRecord | None:
        facts = CandidateFactRepository.load_facts(user_id)
        row = facts.get(fact_key)
        if not row:
            return None
        return CanonicalFactRecord(
            fact_key=fact_key,
            value=str(row.get("fact_value") or ""),
            data_type=str(row.get("data_type") or "text"),
            unit=str(row.get("unit") or ""),
            verified=bool(int(row.get("verified") or 0)),
            conflict=bool(str(row.get("conflict_status") or "").strip()),
            source=str(row.get("source") or ""),
            confidence=1.0 if int(row.get("verified") or 0) == 1 else 0.5,
        )


class UniversalDOMIntelligence:
    """Layer D: Classify actual control taxonomy using DOM semantics (never CSS class/ID/position alone)."""

    @staticmethod
    def classify_control(desc: UniversalFieldDescriptor) -> str:
        tag = (desc.tag_name or "input").lower()
        itype = (desc.input_type or "text").lower()
        role = (desc.role or "").lower()
        label_blob = " ".join([
            desc.question_text,
            desc.accessible_label,
            desc.visible_label,
            desc.section_context,
        ]).lower()

        if desc.hidden or itype == "hidden":
            return "HIDDEN_INPUT"
        if desc.disabled:
            return "DISABLED_INPUT"
        if re.search(r"\b(?:captcha|recaptcha|hcaptcha|turnstile|verify you are human)\b", label_blob):
            return "CAPTCHA"
        if itype == "password":
            return "PASSWORD"
        if re.search(r"\b(?:otp|one[\s-]?time\s+password|verification\s+code|2fa\s+code)\b", label_blob) and itype in ("text", "number", "tel"):
            return "OTP"
        if itype == "file" or desc.associated_upload_widget:
            return "CUSTOM_UPLOAD_WIDGET" if desc.associated_upload_widget and itype != "file" else "FILE_UPLOAD"
        if tag == "textarea" or itype == "textarea":
            return "TEXTAREA"
        if tag == "select":
            return "MULTI_SELECT" if desc.constraints.get("multiple") else "SELECT"
        if role == "radiogroup" or itype == "radio":
            return "RADIO_GROUP"
        if itype == "checkbox" or role == "checkbox":
            return "MULTI_SELECT" if len(desc.options) > 1 and not re.search(r"\b(?:consent|agree|privacy|terms)\b", label_blob) else "CHECKBOX"
        if role == "combobox" or desc.constraints.get("autocomplete_list"):
            return "AUTOCOMPLETE"
        if role == "listbox" or itype == "custom_dropdown":
            return "CUSTOM_DROPDOWN"
        if itype == "email":
            return "EMAIL_INPUT"
        if itype == "tel":
            return "PHONE_INPUT"
        if itype == "number":
            return "NUMBER_INPUT"
        if itype == "date":
            return "DATE_INPUT"
        if re.search(r"\b(?:date of birth|dob|birth date|start date|end date|last working day)\b", label_blob) and itype == "text":
            return "DATE_INPUT"
        if re.search(r"\b(?:phone|mobile|contact number)\b", label_blob) and itype == "text":
            return "PHONE_INPUT"
        if desc.is_react_controlled and desc.options:
            return "CUSTOM_DROPDOWN"
        return "TEXT_INPUT"

    @staticmethod
    def capture_metadata(desc: UniversalFieldDescriptor, control_type: str, *, user_id: str = "user_owner") -> dict[str, Any]:
        return db.record_control_metadata_snapshot(
            user_id=user_id,
            snapshot_id=desc.snapshot_id,
            page_url=desc.page_url,
            field_id=desc.field_id,
            control_type=control_type,
            input_type=desc.input_type,
            accessible_label=desc.accessible_label or desc.visible_label,
            question_text=desc.question_text,
            section_context=desc.section_context,
            required=desc.required,
            options=desc.options,
            constraints=desc.constraints,
            selector_hint=desc.selector_hint,
        )


class AnswerRepresentationEngine:
    """Layer C: Check canonical answer <-> control compatibility & convert without mutating canonical fact."""

    @staticmethod
    def check_compatibility(
        *,
        answer_value: str,
        answer_type: str,
        control_type: str,
        options: list[str] | None = None,
        constraints: dict[str, Any] | None = None,
    ) -> tuple[bool, str]:
        ans = str(answer_value or "").strip()
        ans_low = ans.lower()
        at = (answer_type or "").lower()
        ct = (control_type or "").upper()
        constraints = constraints or {}

        if ct in PROTECTED_CONTROLS:
            return False, f"Control '{ct}' is protected from automated injection"
        if not ans:
            return False, "Empty answer cannot be injected"

        if ct in ("FILE_UPLOAD", "CUSTOM_UPLOAD_WIDGET"):
            if at not in ("file", "document"):
                return False, f"Cannot inject non-file answer type '{at}' into '{ct}'"
            return True, ""

        if ct in ("TEXT_INPUT", "TEXTAREA", "EMAIL_INPUT", "PHONE_INPUT", "NUMBER_INPUT", "DATE_INPUT"):
            if at in ("file", "document"):
                return False, "File path must not be typed into a text/input control"

        if ct == "NUMBER_INPUT":
            if ans_low in ("true", "false", "yes", "no"):
                return False, f"Boolean/text '{ans}' is incompatible with NUMBER_INPUT"
            if not re.fullmatch(r"-?\d+(?:\.\d+)?", ans):
                return False, f"Non-numeric value '{ans}' is incompatible with NUMBER_INPUT"
            if constraints.get("currency") and at in ("number", "integer", "decimal") and not constraints.get("unit_confirmed"):
                return False, f"Currency-qualified field ({constraints['currency']}) requires unit conversion review"
            num_val = float(ans)
            if constraints.get("min") is not None and num_val < float(constraints["min"]):
                return False, f"Value {ans} below min constraint {constraints['min']}"
            if constraints.get("max") is not None and num_val > float(constraints["max"]):
                return False, f"Value {ans} exceeds max constraint {constraints['max']}"
            return True, ""

        if ct in ("CHECKBOX",):
            if re.fullmatch(r"-?\d+(?:\.\d+)?", ans) and ans not in ("0", "1"):
                return False, f"Numeric value '{ans}' is incompatible with CHECKBOX"
            if ans_low not in ("yes", "no", "true", "false", "checked", "unchecked", "1", "0"):
                return False, f"Value '{ans}' is incompatible with CHECKBOX boolean state"
            return True, ""

        if ct in ("RADIO_GROUP", "SELECT", "CUSTOM_DROPDOWN"):
            if options:
                opt_norms = {re.sub(r"\s+", " ", o.strip().lower()) for o in options if o.strip()}
                ans_norm = re.sub(r"\s+", " ", ans_low)
                if not any(ans_norm == on or ans_norm in on or on in ans_norm for on in opt_norms):
                    return False, f"Answer '{ans}' does not match any available option in {options[:8]}"
            return True, ""

        if ct == "DATE_INPUT":
            digits = re.sub(r"\D", "", ans)
            if len(digits) < 6:
                return False, f"Value '{ans}' is not a valid date representation"
            return True, ""

        if ct == "EMAIL_INPUT":
            if "@" not in ans or "." not in ans.split("@")[-1]:
                return False, f"Value '{ans}' is not a valid email representation"
            return True, ""

        if constraints.get("currency") and at in ("number", "integer", "decimal") and not constraints.get("unit_confirmed"):
            return False, f"Currency-qualified field ({constraints['currency']}) requires unit conversion review"

        return True, ""

    @staticmethod
    def represent_fact(
        *,
        user_id: str,
        fact_key: str,
        canonical_value: str,
        data_type: str,
        unit: str,
        control_type: str,
        question: NormalizedQuestion,
        persist: bool = True,
    ) -> FormattedAnswer:
        fmt = format_fact_for_field(
            fact_key,
            canonical_value,
            question,
            unit=unit,
            data_type=data_type,
        )
        if fmt.valid and fmt.value and persist:
            repr_key = f"{control_type.lower()}:{fmt.applied_format}"
            if question.selector_metadata.get("has_separate_country_selector"):
                repr_key = f"{control_type.lower()}:separate_national"
            elif question.selector_metadata.get("date_format"):
                repr_key = f"{control_type.lower()}:{question.selector_metadata['date_format']}"
            db.upsert_fact_representation(
                user_id=user_id,
                fact_key=fact_key,
                representation_key=repr_key,
                control_type=control_type,
                formatted_value=fmt.value,
                format_spec=fmt.applied_format,
                verified=True,
                source="answer_representation_engine",
            )
        return fmt


class SemanticQuestionEngine:
    """Layer B: Website-independent semantic question resolution with cross-site mapping reuse."""

    @staticmethod
    def resolve(
        question: NormalizedQuestion,
        *,
        user_id: str = "user_owner",
        facts_by_key: dict[str, dict[str, Any]],
        qa_rows: list[dict[str, Any]] | None = None,
        profile: dict[str, Any] | None = None,
    ) -> tuple[MatchResult, dict[str, Any] | None, dict[str, Any]]:
        analysis = classify_v2_analysis(question)
        reused_mapping = db.lookup_semantic_mapping(question.question_text or question.field_label, user_id=user_id)

        # If a verified cross-site mapping exists, resolve against its canonical fact_key using CURRENT control!
        if reused_mapping and reused_mapping.get("fact_key"):
            fk = reused_mapping["fact_key"]
            fact = facts_by_key.get(fk)
            if fact:
                if str(fact.get("conflict_status") or "").strip():
                    return (
                        MatchResult(
                            matched=False,
                            status="conflict",
                            canonical_fact_key=fk,
                            confidence=0.0,
                            reason=f"Canonical fact '{fk}' has an unresolved conflict",
                        ),
                        reused_mapping,
                        analysis,
                    )
                val = str(fact.get("fact_value") or "").strip()
                if val and int(fact.get("verified") or 0) == 1:
                    return (
                        MatchResult(
                            matched=True,
                            status="matched",
                            canonical_fact_key=fk,
                            canonical_question=question.question_text or question.field_label,
                            answer=val,
                            expected_answer_type=str(reused_mapping.get("expected_answer_type") or "text").lower(),
                            applied_format="reused_semantic_mapping",
                            match_stage="semantic_mapping_reuse",
                            source="cross_site_semantic_mapping",
                            confidence=max(0.9, float(reused_mapping.get("confidence") or 0.9)),
                            reason=f"Reused verified semantic mapping '{fk}' (origin={reused_mapping.get('portal_first_seen') or 'unknown'})",
                            evidence=[f"mapping:{reused_mapping['id']}", f"fact:{fk}"],
                        ),
                        reused_mapping,
                        analysis,
                    )

        match = hybrid_match(
            question,
            facts_by_key=facts_by_key,
            qa_rows=qa_rows or [],
            profile=profile or {},
        )
        if match.canonical_fact_key:
            fact = facts_by_key.get(match.canonical_fact_key) or {}
            conflict_state = str(fact.get("conflict_status") or "").strip().lower()
            if conflict_state and conflict_state not in ("none", "resolved", "ok"):
                return (
                    MatchResult(
                        matched=False,
                        status="conflict",
                        canonical_fact_key=match.canonical_fact_key,
                        canonical_question=match.canonical_question,
                        confidence=0.0,
                        reason=f"Canonical fact '{match.canonical_fact_key}' has an unresolved conflict ({conflict_state})",
                        candidates=match.candidates,
                        evidence=match.evidence,
                    ),
                    reused_mapping,
                    analysis,
                )
        return match, reused_mapping, analysis


class ReviewAndLearningEngine:
    """Layer G: Learn semantic mappings strictly after verified DOM read-back; never store selectors."""

    @staticmethod
    def record_verification_outcome(
        *,
        user_id: str = "user_owner",
        question_text: str,
        semantic_intent: str,
        fact_key: str,
        expected_answer_type: str,
        control_type: str,
        verification_status: str,
        portal: str = "",
        confidence: float = 0.95,
    ) -> dict[str, Any]:
        return db.record_verified_semantic_mapping(
            user_id=user_id,
            question_text=question_text,
            semantic_intent=semantic_intent,
            fact_key=fact_key,
            expected_answer_type=expected_answer_type,
            compatible_controls=[control_type],
            confidence=confidence,
            verification_status=verification_status,
            portal=portal,
        )


class UniversalFormPipeline:
    """Coordinates Layers A–D and enforces compatibility before returning an injection instruction."""

    @staticmethod
    def analyze_field(
        desc: UniversalFieldDescriptor,
        *,
        user_id: str = "user_owner",
        qa_rows: list[dict[str, Any]] | None = None,
        profile: dict[str, Any] | None = None,
        persist_metadata: bool = True,
    ) -> dict[str, Any]:
        # Layer D: Control taxonomy & snapshot-scoped metadata
        control_type = UniversalDOMIntelligence.classify_control(desc)
        if persist_metadata:
            UniversalDOMIntelligence.capture_metadata(desc, control_type, user_id=user_id)

        if control_type in PROTECTED_CONTROLS:
            return {
                "field_id": desc.field_id,
                "snapshot_id": desc.snapshot_id,
                "page_url": desc.page_url,
                "control_type": control_type,
                "status": "PROTECTED_SKIP",
                "reason": f"Control '{control_type}' is protected; manual user interaction required",
                "requires_review": control_type in ("CAPTCHA", "OTP", "PASSWORD"),
                "selector_scoped_to_snapshot": True,
            }

        field_type = _TAXONOMY_TO_FIELD_TYPE.get(control_type, "text")
        q_text = desc.question_text or desc.accessible_label or desc.visible_label
        norm_q = NormalizedQuestion(
            platform=desc.portal,
            company=desc.company,
            job_title=desc.job_title,
            job_description=desc.job_description,
            question_id=desc.field_id,
            question_text=q_text,
            field_label=desc.visible_label or desc.accessible_label or q_text,
            field_type=field_type,
            available_options=desc.options,
            required=desc.required,
            current_value=desc.current_value,
            selector_metadata={
                **desc.constraints,
                "job_location": desc.job_location,
                "has_separate_country_selector": desc.has_separate_country_selector,
                "country_code": desc.country_code,
                "selector_hint": desc.selector_hint,
            },
        )

        # Layer A: Canonical facts
        facts_by_key = CandidateFactRepository.load_facts(user_id)

        # Layer B: Semantic resolution (with cross-site mapping reuse)
        match, reused_mapping, analysis = SemanticQuestionEngine.resolve(
            norm_q,
            user_id=user_id,
            facts_by_key=facts_by_key,
            qa_rows=qa_rows,
            profile=profile,
        )
        if match.status == "conflict":
            return {
                "field_id": desc.field_id,
                "control_type": control_type,
                "status": "CONFLICT_REVIEW",
                "fact_key": match.canonical_fact_key,
                "semantic_intent": analysis.get("intent", ""),
                "reason": match.reason,
                "requires_review": True,
            }
        if not match.matched:
            return {
                "field_id": desc.field_id,
                "control_type": control_type,
                "status": "REVIEW_REQUIRED",
                "fact_key": match.canonical_fact_key,
                "semantic_intent": analysis.get("intent", ""),
                "reason": match.reason or "No verified candidate fact matched",
                "requires_review": True,
            }

        # Layer C: Representation conversion (without mutating canonical fact)
        fact_row = facts_by_key.get(match.canonical_fact_key) or {}
        if match.source == "cross_site_semantic_mapping" and fact_row:
            fmt = AnswerRepresentationEngine.represent_fact(
                user_id=user_id,
                fact_key=match.canonical_fact_key,
                canonical_value=str(fact_row.get("fact_value") or match.answer),
                data_type=str(fact_row.get("data_type") or match.expected_answer_type or "text"),
                unit=str(fact_row.get("unit") or ""),
                control_type=control_type,
                question=norm_q,
                persist=persist_metadata,
            )
            if not fmt.valid:
                return {
                    "field_id": desc.field_id,
                    "control_type": control_type,
                    "status": "INCOMPATIBLE_CONTROL",
                    "fact_key": match.canonical_fact_key,
                    "semantic_intent": analysis.get("intent", ""),
                    "reason": fmt.note,
                    "requires_review": True,
                }
            out_val = fmt.value
            out_type = fmt.expected_answer_type
            out_format = fmt.applied_format
        else:
            out_val = match.answer
            out_type = match.expected_answer_type
            out_format = match.applied_format
            if persist_metadata and match.canonical_fact_key:
                db.upsert_fact_representation(
                    user_id=user_id,
                    fact_key=match.canonical_fact_key,
                    representation_key=f"{control_type.lower()}:{out_format or 'default'}",
                    control_type=control_type,
                    formatted_value=out_val,
                    format_spec=out_format or "",
                    verified=True,
                    source=match.source,
                )

        # Compatibility gate
        compat_ok, compat_err = AnswerRepresentationEngine.check_compatibility(
            answer_value=out_val,
            answer_type=out_type,
            control_type=control_type,
            options=desc.options,
            constraints=desc.constraints,
        )
        if not compat_ok:
            return {
                "field_id": desc.field_id,
                "control_type": control_type,
                "status": "INCOMPATIBLE_CONTROL",
                "fact_key": match.canonical_fact_key,
                "semantic_intent": analysis.get("intent", ""),
                "formatted_answer": "",
                "reason": compat_err,
                "requires_review": True,
            }

        return {
            "field_id": desc.field_id,
            "snapshot_id": desc.snapshot_id,
            "page_url": desc.page_url,
            "control_type": control_type,
            "status": "READY_TO_INJECT",
            "fact_key": match.canonical_fact_key,
            "semantic_intent": analysis.get("intent", ""),
            "answer_type": out_type,
            "formatted_answer": out_val,
            "applied_format": out_format,
            "source": match.source,
            "reused_cross_site_mapping": bool(reused_mapping),
            "confidence": match.confidence,
            "requires_review": False,
            "selector_scoped_to_snapshot": True,
        }
