import re
from engine.models import NormalizedQuestion


def validate_ai_response(
    answer: str,
    field_type: str,
    available_options: list[str] | None = None,
    question_text: str = "",
    category: str = "",
    constraints: dict | None = None,
) -> tuple[bool, str, str]:
    """
    Validates an AI or rule response against field_type, available_options, constraints, and question category.
    Returns (is_valid, cleaned_answer, note).
    """
    ans = (answer or "").strip()
    c = constraints or {}
    if not ans:
        return False, "", "Empty response"

    if ans.upper() == "UNRESOLVED" or "cannot determine" in ans.lower() or "information is not available" in ans.lower():
        return False, "", "AI marked question unresolved due to missing verified evidence"

    q_low = (question_text or "").lower()
    # Never allow blind 'Yes' on non-boolean fields
    if ans.lower() == "yes" and any(k in q_low for k in ["ctc", "salary", "notice period", "how many year", "last working day", "lwd", "location", "overall experience"]):
        if field_type not in ("checkbox", "radio"):
            return False, "", "Rejected blind 'Yes' for non-boolean field"

    # Never allow Notice-period answer ('Immediate' / '15 Days or less') to leak into Q7/Q10/CTC/LWD/Skill fields
    if category and category != "notice_period":
        if ans.lower() in ("immediate", "15 days or less", "serving notice period"):
            return False, "", f"Rejected notice-period value '{ans}' for category '{category}'"

    if field_type == "date":
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", ans):
            return False, "", f"Expected YYYY-MM-DD date format, got '{ans}'"
        return True, ans, ""

    if field_type == "number":
        m = re.search(r"-?\d+(?:\.\d+)?", ans)
        if not m:
            return False, "", f"Expected numeric value, got '{ans}'"
        num_str = m.group(0)
        num_val = float(num_str)
        if c.get("min") is not None and num_val < float(c["min"]):
            return False, "", f"Value {num_val} below minimum {c['min']}"
        if c.get("max") is not None and num_val > float(c["max"]):
            return False, "", f"Value {num_val} exceeds maximum {c['max']}"
        if c.get("integer_only"):
            num_str = str(int(round(num_val)))
        return True, num_str, ""

    if field_type in ("radio", "checkbox", "select", "custom_dropdown") and available_options:
        ans_low = ans.lower()
        for opt in available_options:
            if ans_low == opt.strip().lower():
                return True, opt, ""
        for opt in available_options:
            opt_low = opt.strip().lower()
            if ans_low in opt_low or opt_low in ans_low:
                return True, opt, ""
        return False, "", f"Answer '{ans}' did not match any available option"

    if field_type == "checkbox" and not available_options:
        if ans.lower() not in ("yes", "no", "true", "false", "1", "0"):
            return False, "", f"Checkbox requires boolean value, got '{ans}'"

    max_chars = c.get("max_chars")
    if max_chars is not None and len(ans) > int(max_chars):
        ans = ans[: int(max_chars)].rstrip()

    return True, ans, ""


def validate_answer(q: NormalizedQuestion, answer: str, category: str = "") -> tuple[bool, str, str]:
    constraints = (q.selector_metadata or {}).get("constraints")
    return validate_ai_response(
        answer=answer,
        field_type=q.field_type,
        available_options=q.available_options,
        question_text=f"{q.question_text} {q.field_label}",
        category=category,
        constraints=constraints,
    )
