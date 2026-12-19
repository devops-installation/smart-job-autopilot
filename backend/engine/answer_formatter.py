"""Format-aware answer conversion from canonical SQLite candidate facts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import re
from typing import Any

from .models import NormalizedQuestion


MONTH_NAMES = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]

MONTH_ABBR = [m[:3] for m in MONTH_NAMES]

FOREIGN_CURRENCY_RE = re.compile(
    r"\b(?:usd|us\s*dollars?|dollars?|eur|euros?|gbp|pounds?|sgd|aed|aud|cad|chf|jpy)\b|[$€£¥]",
    re.IGNORECASE,
)

LPA_UNIT_RE = re.compile(r"\b(?:lpa|lac|lacs|lakh|lakhs)\b", re.IGNORECASE)
RUPEE_UNIT_RE = re.compile(r"\b(?:rupees?|rs\.?|inr)\b|₹", re.IGNORECASE)
MONTHLY_RE = re.compile(r"\b(?:monthly|per\s*month|/month|p\.?\s*m\.?|in[\s-]*hand\s*per\s*month)\b", re.IGNORECASE)
ANNUAL_EXACT_RE = re.compile(
    r"\b(?:exact\s*annual|in\s*figures|full\s*amount|total\s*annual\s*(?:inr|rupees)|annual\s*(?:inr|rupees))\b",
    re.IGNORECASE,
)
NUMERIC_ONLY_RE = re.compile(
    r"\b(?:numeric\s*only|numbers?\s*only|digits?\s*only|only\s*numbers?|integer|whole\s*number|in\s*numbers)\b",
    re.IGNORECASE,
)


@dataclass
class FormattedAnswer:
    value: str
    expected_answer_type: str
    applied_format: str
    valid: bool = True
    rejection_reason: str = ""
    source_fact_key: str = ""


def _q_field(question: NormalizedQuestion | dict[str, Any], attr: str, default: Any = "") -> Any:
    if isinstance(question, dict):
        return question.get(attr, default)
    return getattr(question, attr, default)


def _combined_prompt(question: NormalizedQuestion | dict[str, Any]) -> str:
    parts = [
        str(_q_field(question, "question_text", "") or ""),
        str(_q_field(question, "field_label", "") or ""),
        str(_q_field(question, "placeholder", "") or ""),
        str(_q_field(question, "nearby_context", "") or ""),
    ]
    constraints = _q_field(question, "constraints", {}) or {}
    if isinstance(constraints, dict):
        parts.extend(f"{k} {v}" for k, v in constraints.items() if v is not None)
    return " ".join(p for p in parts if p).strip()


def _normalize_opt(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _parse_iso_date(raw: str) -> date | None:
    text = (raw or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d %B %Y", "%d %b %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _parse_numeric_salary_lpa(raw: str) -> float | None:
    text = (raw or "").strip()
    if not text:
        return None
    cleaned = re.sub(r"[₹,]", "", text)
    m = re.search(r"(\d+(?:\.\d+)?)", cleaned)
    if not m:
        return None
    val = float(m.group(1))
    # If stored as raw annual INR (>= 100,000), normalize back to LPA.
    if val >= 100000 and not LPA_UNIT_RE.search(text):
        return val / 100000.0
    return val


def _format_num(val: float) -> str:
    if abs(val - round(val)) < 1e-6:
        return str(int(round(val)))
    return f"{val:.2f}".rstrip("0").rstrip(".")


def compute_age_years(dob_iso: str, reference_date: date | None = None) -> int | None:
    dob = _parse_iso_date(dob_iso)
    if not dob:
        return None
    ref = reference_date or date.today()
    years = ref.year - dob.year - ((ref.month, ref.day) < (dob.month, dob.day))
    return max(years, 0)


def match_option_from_candidates(candidates: list[str], available_options: list[str]) -> str:
    """Match the first/best option in available_options given preference candidates."""
    if not available_options:
        return candidates[0] if candidates else ""

    norm_opts = [(_normalize_opt(opt), opt) for opt in available_options if (opt or "").strip()]
    for cand in candidates:
        nc = _normalize_opt(cand)
        if not nc:
            continue
        for norm_opt, orig_opt in norm_opts:
            if norm_opt == nc:
                return orig_opt
    for cand in candidates:
        nc = _normalize_opt(cand)
        if not nc or len(nc) < 2:
            continue
        for norm_opt, orig_opt in norm_opts:
            if re.search(rf"\b{re.escape(nc)}\b", norm_opt):
                return orig_opt
    for cand in candidates:
        nc = _normalize_opt(cand)
        if not nc or len(nc) < 3:
            continue
        for norm_opt, orig_opt in norm_opts:
            if nc in norm_opt or (len(norm_opt) >= 3 and norm_opt in nc):
                return orig_opt
    return ""


def _match_numeric_range_option(numeric_val: float, available_options: list[str]) -> str:
    """Match numeric values against range options such as '4-6 years', '30-35', '15-20 LPA'."""
    for opt in available_options:
        if not (opt or "").strip():
            continue
        nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", opt)]
        low_opt = opt.lower()
        if len(nums) >= 2 and ("-" in opt or "–" in opt or "—" in opt or "to" in low_opt):
            if nums[0] <= numeric_val <= nums[1]:
                return opt
        elif len(nums) == 1:
            if abs(nums[0] - numeric_val) < 1e-6:
                return opt
            if ("+" in opt or "above" in low_opt or "more than" in low_opt) and numeric_val >= nums[0]:
                return opt
            if ("less" in low_opt or "below" in low_opt or "under" in low_opt) and numeric_val <= nums[0]:
                return opt
    return ""


def _format_salary_fact(
    fact_key: str,
    canonical_value: str,
    unit: str,
    question: NormalizedQuestion | dict[str, Any],
) -> FormattedAnswer:
    prompt = _combined_prompt(question)
    lower_prompt = prompt.lower()
    field_type = str(_q_field(question, "field_type", "text") or "text").lower()
    placeholder = str(_q_field(question, "placeholder", "") or "").lower()
    options: list[str] = list(_q_field(question, "available_options", []) or [])
    constraints: dict[str, Any] = dict(_q_field(question, "constraints", {}) or {})

    # 1. Reject foreign currency requests cleanly instead of inventing FX math.
    if FOREIGN_CURRENCY_RE.search(prompt) and not RUPEE_UNIT_RE.search(prompt) and not LPA_UNIT_RE.search(prompt):
        return FormattedAnswer(
            value="",
            expected_answer_type="currency",
            applied_format="rejected_foreign_currency",
            valid=False,
            rejection_reason="Foreign currency requested for INR salary fact",
            source_fact_key=fact_key,
        )

    lpa = _parse_numeric_salary_lpa(canonical_value)
    if lpa is None:
        return FormattedAnswer(
            value="",
            expected_answer_type="currency",
            applied_format="missing_salary_value",
            valid=False,
            rejection_reason=f"Cannot parse numeric salary from '{canonical_value}'",
            source_fact_key=fact_key,
        )

    annual_inr = int(round(lpa * 100000))
    monthly_inr = int(round(annual_inr / 12))
    lpa_num_str = _format_num(lpa)

    # Reject impossible date-picker target for salary.
    if field_type == "date":
        return FormattedAnswer(
            value="",
            expected_answer_type="date_iso",
            applied_format="rejected_date_field_for_salary",
            valid=False,
            rejection_reason="Cannot format salary into a date field",
            source_fact_key=fact_key,
        )

    # 2. Option-based fields (select / radio / custom_dropdown).
    if options and field_type in ("radio", "select", "custom_dropdown", "checkbox"):
        candidates = [
            f"{lpa_num_str} LPA",
            f"INR {lpa_num_str} LPA",
            f"{lpa_num_str} Lacs",
            f"{lpa_num_str} Lakhs",
            lpa_num_str,
            str(annual_inr),
        ]
        matched = match_option_from_candidates(candidates, options) or _match_numeric_range_option(lpa, options)
        if not matched:
            return FormattedAnswer(
                value="",
                expected_answer_type="option",
                applied_format="no_matching_salary_option",
                valid=False,
                rejection_reason="No salary option matches canonical CTC",
                source_fact_key=fact_key,
            )
        return FormattedAnswer(
            value=matched,
            expected_answer_type="option",
            applied_format="option_salary_match",
            valid=True,
            source_fact_key=fact_key,
        )

    # 3. Monthly salary conversion if explicitly requested.
    if MONTHLY_RE.search(prompt) and not LPA_UNIT_RE.search(prompt):
        return FormattedAnswer(
            value=str(monthly_inr),
            expected_answer_type="monthly_salary",
            applied_format="monthly_inr_integer",
            valid=True,
            source_fact_key=fact_key,
        )

    sel_meta = _q_field(question, "selector_metadata", {}) or {}
    if str(sel_meta.get("name") or "").lower().endswith(".amount") and not LPA_UNIT_RE.search(prompt):
        return FormattedAnswer(
            value=str(annual_inr),
            expected_answer_type="annual_salary",
            applied_format="annual_inr_integer",
            valid=True,
            source_fact_key=fact_key,
        )

    # 4. Exact annual INR conversion when requested in full rupees / figures / large placeholder.
    min_val = constraints.get("min")
    try:
        large_min = min_val is not None and float(min_val) >= 10000
    except (TypeError, ValueError):
        large_min = False

    exact_annual_requested = bool(
        not LPA_UNIT_RE.search(prompt)
        and (
            ANNUAL_EXACT_RE.search(prompt)
            or (RUPEE_UNIT_RE.search(prompt) and ("per annum" in lower_prompt or "annual" in lower_prompt or "ctc" in lower_prompt or field_type == "number"))
            or re.search(r"\b\d{6,7}\b", placeholder)
            or large_min
        )
    )
    # Wait: "What is your current CTC in INR?" without "numeric" / "figures" vs "exact annual" -
    # Wait: if explicit "in INR" AND field_type == "number", or "in rupees", or "in figures" / "exact annual" / placeholder 1600000:
    if exact_annual_requested and (
        field_type == "number"
        or ANNUAL_EXACT_RE.search(prompt)
        or "rupee" in lower_prompt
        or " rs" in lower_prompt
        or "in inr" in lower_prompt
        or "inr)" in lower_prompt
        or large_min
        or re.search(r"\b\d{6,7}\b", placeholder)
    ):
        return FormattedAnswer(
            value=str(annual_inr),
            expected_answer_type="annual_salary",
            applied_format="annual_inr_integer",
            valid=True,
            source_fact_key=fact_key,
        )

    # 5. Numeric-only field (`<input type="number">`, integer constraint, or explicit numeric-only instruction).
    wants_numeric_only = bool(
        field_type in ("number", "integer", "decimal")
        or NUMERIC_ONLY_RE.search(prompt)
        or (re.search(r"\be\.?g\.?\s*1\d\b", placeholder) and "lpa" not in placeholder)
        or str(constraints.get("type", "")).lower() in ("integer", "number", "decimal")
    )
    if wants_numeric_only:
        return FormattedAnswer(
            value=lpa_num_str,
            expected_answer_type="decimal" if "." in lpa_num_str else "integer",
            applied_format="inr_lpa_numeric",
            valid=True,
            source_fact_key=fact_key,
        )

    # 6. Standard text / textarea representation.
    return FormattedAnswer(
        value=f"{lpa_num_str} LPA",
        expected_answer_type="currency",
        applied_format="inr_lpa_text",
        valid=True,
        source_fact_key=fact_key,
    )


def _format_date_fact(
    fact_key: str,
    canonical_value: str,
    question: NormalizedQuestion | dict[str, Any],
    reference_date: date | None = None,
) -> FormattedAnswer:
    parsed = _parse_iso_date(canonical_value)
    if not parsed:
        return FormattedAnswer(
            value="",
            expected_answer_type="date_text",
            applied_format="invalid_canonical_date",
            valid=False,
            rejection_reason=f"Invalid date value '{canonical_value}'",
            source_fact_key=fact_key,
        )

    field_type = str(_q_field(question, "field_type", "text") or "text").lower()
    field_label = str(_q_field(question, "field_label", "") or "").lower().strip()
    question_text = str(_q_field(question, "question_text", "") or "").lower().strip()
    placeholder = str(_q_field(question, "placeholder", "") or "").lower().strip()
    options: list[str] = list(_q_field(question, "available_options", []) or [])
    prompt = _combined_prompt(question)
    lower_prompt = prompt.lower()

    # Reject salary currency questions accidentally matched to a date.
    if FOREIGN_CURRENCY_RE.search(prompt) or LPA_UNIT_RE.search(prompt):
        return FormattedAnswer(
            value="",
            expected_answer_type="text",
            applied_format="rejected_currency_for_date",
            valid=False,
            rejection_reason="Cannot format a date as salary/currency",
            source_fact_key=fact_key,
        )

    # 1. Age derived dynamically from date_of_birth.
    if fact_key == "date_of_birth" and re.search(r"\b(?:age|how old)\b", lower_prompt):
        age = compute_age_years(canonical_value, reference_date=reference_date)
        if age is None:
            return FormattedAnswer("", "age_years", "age_error", False, "DOB parse failed", fact_key)
        if options:
            matched = _match_numeric_range_option(float(age), options) or match_option_from_candidates([str(age)], options)
            if not matched:
                return FormattedAnswer("", "option", "age_option_not_found", False, "No matching age option", fact_key)
            return FormattedAnswer(matched, "option", "age_option_match", True, source_fact_key=fact_key)
        return FormattedAnswer(str(age), "age_years", "computed_age_years", True, source_fact_key=fact_key)

    # 2. Separate Day / Month / Year subfields (inspect label/placeholder first, NOT nearby_context).
    sub_hint = f"{field_label} {placeholder} {question_text}".strip()
    has_full_date_pattern = bool(re.search(r"(?:dd|mm)[/\-](?:dd|mm)[/\-]yy|yyyy[/\-]mm[/\-]dd", sub_hint))
    is_day_sub = bool(
        not has_full_date_pattern
        and re.search(r"\b(?:day|dd)\b", sub_hint)
        and "working day" not in sub_hint
        and "date of birth" not in sub_hint
        and "birth date" not in sub_hint
    )
    is_month_sub = bool(
        not has_full_date_pattern
        and re.search(r"\b(?:month|mm)\b", sub_hint)
    )
    is_year_sub = bool(
        not has_full_date_pattern
        and re.search(r"\b(?:year|yyyy|birth year|year of birth)\b", sub_hint)
        and "experience" not in sub_hint
    )

    if is_day_sub:
        day_candidates = [f"{parsed.day:02d}", str(parsed.day)] if "dd" in sub_hint else [str(parsed.day), f"{parsed.day:02d}"]
        val = match_option_from_candidates(day_candidates, options) if options else day_candidates[0]
        if options and not val:
            return FormattedAnswer("", "date_day", "day_option_missing", False, "Day option missing", fact_key)
        return FormattedAnswer(val, "date_day", "date_part_day", True, source_fact_key=fact_key)

    if is_month_sub:
        m_full = MONTH_NAMES[parsed.month - 1]
        m_short = MONTH_ABBR[parsed.month - 1]
        m_pad = f"{parsed.month:02d}"
        m_plain = str(parsed.month)
        if options:
            val = match_option_from_candidates([m_full, m_short, m_pad, m_plain], options)
            if not val:
                return FormattedAnswer("", "date_month", "month_option_missing", False, "Month option missing", fact_key)
        elif field_type == "number" or re.search(r"\bmm\b", sub_hint):
            val = m_pad
        else:
            val = m_full
        return FormattedAnswer(val, "date_month", "date_part_month", True, source_fact_key=fact_key)

    if is_year_sub:
        yr = str(parsed.year)
        if options:
            val = match_option_from_candidates([yr], options)
            if not val:
                return FormattedAnswer("", "date_year", "year_option_missing", False, "Year option missing", fact_key)
        else:
            val = yr
        return FormattedAnswer(val, "date_year", "date_part_year", True, source_fact_key=fact_key)

    # 3. Native HTML5 <input type="date"> requires strict YYYY-MM-DD.
    if field_type == "date":
        return FormattedAnswer(
            value=parsed.strftime("%Y-%m-%d"),
            expected_answer_type="date_iso",
            applied_format="iso_yyyy_mm_dd",
            valid=True,
            source_fact_key=fact_key,
        )

    # 4. Reject pure <input type="number"> for a full date string unless it is a date part / age handled above.
    if field_type == "number":
        return FormattedAnswer(
            value="",
            expected_answer_type="integer",
            applied_format="rejected_number_field_for_full_date",
            valid=False,
            rejection_reason="Cannot write a calendar date into a numeric-only field",
            source_fact_key=fact_key,
        )

    # 5. Explicit date pattern hints in placeholder / prompt / constraints.
    if re.search(r"yyyy[-/]mm[-/]dd", lower_prompt):
        sep = "-" if "yyyy-mm-dd" in lower_prompt else "/"
        return FormattedAnswer(parsed.strftime(f"%Y{sep}%m{sep}%d"), "date_iso", "explicit_yyyy_mm_dd", True, source_fact_key=fact_key)
    if re.search(r"dd[-/]mm[-/]yyyy", lower_prompt):
        sep = "-" if "dd-mm-yyyy" in lower_prompt else "/"
        return FormattedAnswer(parsed.strftime(f"%d{sep}%m{sep}%Y"), "date_dmy", "explicit_dd_mm_yyyy", True, source_fact_key=fact_key)
    if re.search(r"dd[-/]mm[-/]yy\b", lower_prompt):
        sep = "-" if "dd-mm-yy" in lower_prompt else "/"
        return FormattedAnswer(parsed.strftime(f"%d{sep}%m{sep}%y"), "date_dmy", "explicit_dd_mm_yy", True, source_fact_key=fact_key)
    if re.search(r"mm[-/]dd[-/]yyyy", lower_prompt):
        sep = "-" if "mm-dd-yyyy" in lower_prompt else "/"
        return FormattedAnswer(parsed.strftime(f"%m{sep}%d{sep}%Y"), "date_mdy", "explicit_mm_dd_yyyy", True, source_fact_key=fact_key)
    if re.search(r"dd[-/]mmm[-/]yyyy", lower_prompt):
        return FormattedAnswer(f"{parsed.day:02d}-{MONTH_ABBR[parsed.month - 1]}-{parsed.year}", "date_text", "explicit_dd_mmm_yyyy", True, source_fact_key=fact_key)
    if re.search(r"mm[-/]yyyy", lower_prompt):
        sep = "-" if "mm-yyyy" in lower_prompt else "/"
        return FormattedAnswer(parsed.strftime(f"%m{sep}%Y"), "date_text", "explicit_mm_yyyy", True, source_fact_key=fact_key)

    # 6. Human-readable default format for text/textarea.
    if fact_key == "last_working_day":
        formatted = f"{parsed.day} {MONTH_NAMES[parsed.month - 1]} {parsed.year}"
        return FormattedAnswer(formatted, "date_text", "readable_d_month_yyyy", True, source_fact_key=fact_key)

    # For date_of_birth in free text without format placeholder, DD/MM/YYYY is universally expected in India.
    formatted_dob = parsed.strftime("%d/%m/%Y")
    return FormattedAnswer(formatted_dob, "date_dmy", "default_dd_mm_yyyy", True, source_fact_key=fact_key)


def _format_employment_status_fact(
    canonical_value: str,
    question: NormalizedQuestion | dict[str, Any],
) -> FormattedAnswer:
    prompt = _combined_prompt(question)
    lower = prompt.lower()
    field_type = str(_q_field(question, "field_type", "text") or "text").lower()
    options: list[str] = list(_q_field(question, "available_options", []) or [])
    status_norm = (canonical_value or "").strip()
    is_not_employed = "not employed" in status_norm.lower() or "unemployed" in status_norm.lower()

    # Check if the question is a Yes/No question ("Are you currently employed / working?").
    is_yes_no_employed = bool(
        re.search(r"\b(?:are\s+you\s+(?:currently|presently)?\s*(?:employed|working)|currently\s+(?:employed|working)\s*\?)\b", lower)
        and "status" not in lower
    )

    if field_type == "checkbox" and not options:
        # Single checkbox like "Currently employed" -> must NOT be checked if Not employed.
        if is_not_employed and "currently" in lower:
            return FormattedAnswer("", "boolean", "checkbox_false_not_employed", True, source_fact_key="employment_status")

    if options:
        if is_yes_no_employed:
            cands = ["No", "Not employed", "Unemployed", "Currently not working"] if is_not_employed else ["Yes", "Employed"]
        else:
            cands = (
                [status_norm, "Not currently employed", "Unemployed", "Currently not working", "Between jobs", "Immediate Joiner", "No"]
                if is_not_employed
                else [status_norm, "Employed", "Working", "Yes"]
            )
        matched = match_option_from_candidates(cands, options)
        if not matched:
            return FormattedAnswer("", "option", "employment_option_missing", False, "No matching employment option", "employment_status")
        return FormattedAnswer(matched, "option", "employment_option_match", True, source_fact_key="employment_status")

    if is_yes_no_employed:
        return FormattedAnswer("No" if is_not_employed else "Yes", "boolean", "employment_yes_no", True, source_fact_key="employment_status")

    return FormattedAnswer(status_norm, "text", "employment_status_text", True, source_fact_key="employment_status")


def _format_notice_fact(
    fact_key: str,
    canonical_value: str,
    question: NormalizedQuestion | dict[str, Any],
) -> FormattedAnswer:
    prompt = _combined_prompt(question)
    lower = prompt.lower()
    field_type = str(_q_field(question, "field_type", "text") or "text").lower()
    options: list[str] = list(_q_field(question, "available_options", []) or [])

    if field_type == "date":
        return FormattedAnswer("", "date_iso", "rejected_date_for_notice", False, "Notice period is not a calendar date", fact_key)

    days_match = re.search(r"(\d+)", str(canonical_value or "0"))
    notice_days = days_match.group(1) if days_match else "0"
    is_immediate = notice_days == "0" or str(canonical_value or "").strip().lower() in ("yes", "immediate", "0")

    # Serving notice period? (Note: candidate with LWD 2025-12-10 and Not employed is NOT serving notice period).
    if re.search(r"\b(?:serving\s+notice|currently\s+on\s+notice|on\s+notice\s+period)\b", lower) and "last working day" not in lower:
        val = "No"
        if options:
            matched = match_option_from_candidates(["No", "Not serving notice", "Immediate", "Immediate Joiner"], options)
            if not matched:
                return FormattedAnswer("", "option", "notice_option_missing", False, "No non-serving notice option", fact_key)
            return FormattedAnswer(matched, "option", "notice_serving_option", True, source_fact_key=fact_key)
        return FormattedAnswer(val, "boolean", "notice_serving_boolean", True, source_fact_key=fact_key)

    if re.search(r"\b(?:immediate\s+joiner|available\s+immediately|join\s+immediately)\b", lower):
        if options:
            cands = ["Yes", "Immediate", "0 days"] if is_immediate else ["No", f"{notice_days} days"]
            matched = match_option_from_candidates(cands, options)
            if not matched:
                return FormattedAnswer("", "option", "immediate_option_missing", False, "No matching immediate joiner option", fact_key)
            return FormattedAnswer(matched, "option", "immediate_joiner_option", True, source_fact_key=fact_key)
        return FormattedAnswer("Yes" if is_immediate else "No", "boolean", "immediate_joiner_boolean", True, source_fact_key=fact_key)

    if options and field_type in ("radio", "select", "custom_dropdown", "checkbox"):
        cands = (
            ["Immediate", "Immediate Joiner", "0", "0 Days", "0-15 days", "15 Days or less", "Less than 15 days", "Within 15 days", "1 Month"]
            if is_immediate
            else [f"{notice_days} days", f"{notice_days}"]
        )
        matched = match_option_from_candidates(cands, options)
        if not matched:
            return FormattedAnswer("", "option", "notice_option_missing", False, "No matching notice period option", fact_key)
        return FormattedAnswer(matched, "option", "notice_option_match", True, source_fact_key=fact_key)

    if field_type == "number" or "in days" in lower or "how many days" in lower:
        return FormattedAnswer(notice_days, "integer", "notice_days_integer", True, source_fact_key=fact_key)

    return FormattedAnswer("Immediate" if is_immediate else f"{notice_days} days", "text", "notice_text", True, source_fact_key=fact_key)


def _format_experience_fact(
    fact_key: str,
    canonical_value: str,
    question: NormalizedQuestion | dict[str, Any],
) -> FormattedAnswer:
    prompt = _combined_prompt(question)
    lower = prompt.lower()
    field_type = str(_q_field(question, "field_type", "text") or "text").lower()
    options: list[str] = list(_q_field(question, "available_options", []) or [])

    m = re.search(r"(\d+(?:\.\d+)?)", str(canonical_value or ""))
    if not m:
        return FormattedAnswer("", "number", "missing_numeric_experience", False, "No numeric experience", fact_key)
    yrs = float(m.group(1))
    yrs_str = _format_num(yrs)

    if "month" in lower and "year" not in lower and field_type == "number":
        months = int(round(yrs * 12))
        return FormattedAnswer(str(months), "integer", "experience_months_integer", True, source_fact_key=fact_key)

    if options and field_type in ("radio", "select", "searchable_select", "custom_dropdown", "combobox", "checkbox"):
        cands = [yrs_str, f"{yrs_str} years", f"{yrs_str} yrs", f"{yrs_str}+ years"]
        matched = match_option_from_candidates(cands, options) or _match_numeric_range_option(yrs, options)
        if not matched:
            return FormattedAnswer("", "option", "experience_option_missing", False, "No matching experience option", fact_key)
        return FormattedAnswer(matched, "option", "experience_option_match", True, source_fact_key=fact_key)

    meta = _q_field(question, "selector_metadata", {}) or {}
    platform = str(_q_field(question, "platform", "") or "").lower()
    inputmode = str(meta.get("inputmode") or "").lower()
    max_len = meta.get("max_length")
    val_msg = str(meta.get("validation_message") or "").lower()
    numeric_constraint = (
        field_type == "number"
        or bool(NUMERIC_ONLY_RE.search(prompt))
        or platform == "linkedin"
        or inputmode in ("numeric", "decimal")
        or (isinstance(max_len, int) and max_len <= 20)
        or "invalid input" in val_msg
    )
    if numeric_constraint:
        return FormattedAnswer(yrs_str, "decimal" if "." in yrs_str else "integer", "experience_years_numeric", True, source_fact_key=fact_key)

    placeholder = str(_q_field(question, "placeholder", "") or "").lower()
    if "years of experience" in placeholder:
        return FormattedAnswer(f"{yrs_str} years of experience", "text", "experience_years_phrase", True, source_fact_key=fact_key)
    if field_type in ("text", "textarea"):
        return FormattedAnswer(f"{yrs_str} years", "text", "experience_years_label", True, source_fact_key=fact_key)

    return FormattedAnswer(yrs_str, "integer", "experience_years_text", True, source_fact_key=fact_key)


def _format_boolean_fact(
    fact_key: str,
    canonical_value: str,
    question: NormalizedQuestion | dict[str, Any],
) -> FormattedAnswer:
    prompt = _combined_prompt(question)
    lower = prompt.lower()
    field_type = str(_q_field(question, "field_type", "text") or "text").lower()
    options: list[str] = list(_q_field(question, "available_options", []) or [])

    raw_low = (canonical_value or "").strip().lower()
    truthy = raw_low in ("yes", "true", "1", "authorized", "authorized to work in india")
    val = "Yes" if truthy else "No"

    # Work authorization nuance: authorized=Yes unless question asks "require sponsorship".
    if fact_key == "require_sponsorship" and "authorized" in lower and "sponsor" not in lower:
        val = "No" if truthy else "Yes"

    if field_type == "checkbox" and not options:
        # Strict checkbox rule: never check unless explicit Yes/True.
        return FormattedAnswer("Yes" if val == "Yes" else "", "boolean", "checkbox_boolean", True, source_fact_key=fact_key)

    if options:
        matched = match_option_from_candidates([val], options)
        if not matched:
            return FormattedAnswer("", "option", "boolean_option_missing", False, "No Yes/No option match", fact_key)
        return FormattedAnswer(matched, "option", "boolean_option_match", True, source_fact_key=fact_key)

    return FormattedAnswer(val, "boolean", "boolean_text", True, source_fact_key=fact_key)


def format_fact_for_field(
    fact_key: str,
    canonical_value: str,
    question: NormalizedQuestion | dict[str, Any],
    *,
    unit: str = "",
    data_type: str = "",
    reference_date: date | None = None,
) -> FormattedAnswer:
    """Convert a canonical candidate fact into the exact answer format required by the field."""
    key = (fact_key or "").strip().lower()
    val = (canonical_value or "").strip()
    if not val:
        return FormattedAnswer("", "text", "empty_fact", False, f"Fact '{fact_key}' is empty", key)

    field_type = str(_q_field(question, "field_type", "text") or "text").lower()
    options: list[str] = list(_q_field(question, "available_options", []) or [])

    if key in ("last_drawn_ctc", "current_ctc", "expected_ctc"):
        return _format_salary_fact(key, val, unit, question)

    if key == "age":
        key = "date_of_birth"

    if key in ("date_of_birth", "last_working_day") or data_type == "date":
        return _format_date_fact(key, val, question, reference_date=reference_date)

    if key == "employment_status":
        return _format_employment_status_fact(val, question)

    if key in ("notice_period_days", "immediate_joiner"):
        return _format_notice_fact(key, val, question)

    if key in ("total_experience_years", "default_tool_experience_years") or unit == "years":
        return _format_experience_fact(key, val, question)

    if key in ("willing_to_relocate", "require_sponsorship", "work_authorization") or data_type == "boolean":
        return _format_boolean_fact(key, val, question)

    if key == "preferred_locations":
        locs = [x.strip() for x in re.split(r"[,|]+", val) if x.strip()]
        if options:
            # For multi-select / checkbox groups or dropdowns, pick exact matching option(s).
            if field_type == "checkbox":
                matched_many = [opt for opt in options if any(_normalize_opt(loc) == _normalize_opt(opt) for loc in locs)]
                if matched_many:
                    return FormattedAnswer(", ".join(matched_many), "option", "checkbox_list_match", True, source_fact_key=key)
            matched = match_option_from_candidates(locs, options)
            if not matched:
                return FormattedAnswer("", "option", "location_option_missing", False, "No matching preferred location option", key)
            return FormattedAnswer(matched, "option", "location_option_match", True, source_fact_key=key)
        if len(locs) >= 2:
            joined = ", ".join(locs[:-1]) + " and " + locs[-1]
        else:
            joined = val
        return FormattedAnswer(joined, "text", "location_list_text", True, source_fact_key=key)

    if key in ("phone", "phone_number", "phone_with_code") or field_type == "tel":
        meta = _q_field(question, "selector_metadata", {}) or {}
        cc_raw = str(meta.get("country_code") or "").strip()
        if not cc_raw:
            try:
                from db import get_candidate_master_profile
                cc_raw = str((get_candidate_master_profile() or {}).get("phone_country_code") or "").strip()
            except Exception:
                cc_raw = ""
        cc_digits = re.sub(r"\D", "", cc_raw)
        raw_digits = re.sub(r"\D", "", val)
        if cc_digits and raw_digits.startswith(cc_digits) and len(raw_digits) > len(cc_digits) + 6:
            national = raw_digits[len(cc_digits):]
        else:
            national = raw_digits[-10:] if len(raw_digits) >= 10 else raw_digits
        if meta.get("has_separate_country_selector"):
            return FormattedAnswer(national, "phone", "phone_national", True, source_fact_key=key)
        if cc_digits:
            return FormattedAnswer(f"+{cc_digits}{national}", "phone", "phone_e164", True, source_fact_key=key)
        return FormattedAnswer(national, "phone", "phone_national", True, source_fact_key=key)

    # Generic text/phone/email/employer/designation/education facts.
    if field_type == "date":
        return FormattedAnswer("", "date_iso", "rejected_text_for_date", False, f"Fact '{key}' is not a date", key)
    if field_type == "number" and not re.fullmatch(r"\d+(?:\.\d+)?", val):
        return FormattedAnswer("", "number", "rejected_non_numeric_fact", False, f"Fact '{key}' is non-numeric", key)
    if options and field_type in ("radio", "select", "custom_dropdown", "checkbox"):
        matched = match_option_from_candidates([val], options)
        if not matched:
            return FormattedAnswer("", "option", "generic_option_missing", False, f"No option match for '{key}'", key)
        return FormattedAnswer(matched, "option", "generic_option_match", True, source_fact_key=key)

    return FormattedAnswer(val, "textarea" if field_type == "textarea" else "text", "plain_text", True, source_fact_key=key)
