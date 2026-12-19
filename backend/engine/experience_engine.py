import re
from dataclasses import dataclass, field
from typing import Any

from db import get_skill_evidence

DEFAULT_EXPERIENCE_YEARS = 5


@dataclass
class ExperienceResolutionResult:
    resolved: bool
    status: str  # resolved | unresolved | lab_not_production
    category: str  # total_professional_experience | technology_specific_experience | production_experience | lab_experience | non_duration_experience
    technology: str = ""
    years: float | None = None
    months: int | None = None
    experience_type: str = "unknown"
    answer_value: str = ""
    source: str = "none"
    evidence_ids: list[str] = field(default_factory=list)
    requires_manual_review: bool = False
    reason: str = ""


class ExperienceResolutionEngine:
    """
    Dynamic experience resolution engine with configurable DEFAULT_EXPERIENCE_YEARS = 5.

    Rules:
    - Any experience-duration question (overall OR technology/platform/tool-specific,
      regardless of whether the technology is known or unfamiliar) resolves to an explicit
      verified override if present, or dynamically to DEFAULT_EXPERIENCE_YEARS (5).
    - Non-duration questions ("Have you used this tool?", "Have you deployed it in production?",
      "Are you an expert?", "Have you led a team?", "Do you have a certification?") NEVER
      receive the 5-year numeric default.
    """

    OVERALL_TERMS = {
        "overall",
        "total",
        "total work",
        "total professional",
        "overall professional",
        "professional",
        "it",
        "industry",
        "work",
        "relevant",
    }

    NON_DURATION_RE = re.compile(
        r"\b(?:"
        r"have\s+you\s+(?:used|worked\s+with|deployed|managed|led|certified)|"
        r"are\s+you\s+(?:an?\s+)?expert|"
        r"do\s+you\s+have\s+(?:a\s+)?certificat|"
        r"led\s+a\s+team|"
        r"team\s+lead"
        r")\b",
        re.I,
    )

    DURATION_RE = re.compile(
        r"\b(?:"
        r"how\s+many\s+years|"
        r"years?\s+of|"
        r"in\s+years|"
        r"\(years|"
        r"months?\s+of|"
        r"experience\s+in\s+years|"
        r"total\s+(?:work\s+|professional\s+)?experience|"
        r"overall\s+experience"
        r")\b",
        re.I,
    )

    @classmethod
    def get_default_experience_years(
        cls,
        facts_by_key: dict[str, dict[str, Any]] | None = None,
        profile: dict[str, Any] | None = None,
    ) -> float | None:
        for key in ("default_experience_years", "total_experience_years"):
            raw = str(((facts_by_key or {}).get(key) or {}).get("fact_value") or "").strip()
            if not raw:
                raw = str(((profile or {}).get("personal") or {}).get(key) or "").strip()
            if raw:
                m = re.search(r"(\d+(?:\.\d+)?)", raw)
                if m:
                    return float(m.group(1))
        if facts_by_key is not None or profile is not None:
            return None
        return float(DEFAULT_EXPERIENCE_YEARS)

    @classmethod
    def resolve(
        cls,
        question_text: str,
        *,
        technology: str = "",
        semantic_category: str = "",
        field_type: str = "text",
        facts_by_key: dict[str, dict[str, Any]] | None = None,
        profile: dict[str, Any] | None = None,
    ) -> ExperienceResolutionResult:
        q_low = re.sub(r"\s+", " ", (question_text or "").lower()).strip()
        tech = (technology or "").strip()
        ftype = (field_type or "").lower()

        asks_production = "production" in q_low or semantic_category == "production_experience"
        asks_lab = "lab" in q_low or semantic_category == "lab_experience"
        asks_duration = bool(cls.DURATION_RE.search(q_low) or (ftype == "number" and not cls.NON_DURATION_RE.search(q_low)))
        is_non_duration = bool(cls.NON_DURATION_RE.search(q_low) and not cls.DURATION_RE.search(q_low))

        default_yrs = cls.get_default_experience_years(facts_by_key=facts_by_key, profile=profile)
        default_yrs_str = (
            (str(int(default_yrs)) if abs(default_yrs - round(default_yrs)) < 1e-6 else str(default_yrs))
            if default_yrs is not None
            else ""
        )

        # 1. Non-duration questions MUST NOT blindly receive 5 years
        if is_non_duration or asks_production or asks_lab:
            ev = get_skill_evidence(tech) if tech else None
            if asks_production and ev and (ev.get("evidence_status") == "verified" or ev.get("candidate_approved")):
                ev_level = str(ev.get("experience_level") or "unknown").lower()
                ev_ids = list(ev.get("evidence_ids") or []) or [str(ev.get("evidence_id") or f"ev_{tech.lower()}")]
                if not asks_duration:
                    ans = "Yes" if ev_level == "production" else "No"
                    return ExperienceResolutionResult(
                        resolved=True,
                        status="resolved" if ev_level == "production" else "lab_not_production",
                        category="production_experience",
                        technology=tech,
                        experience_type=ev_level,
                        answer_value=ans,
                        source="verified_skill_evidence",
                        evidence_ids=ev_ids,
                        requires_manual_review=False,
                        reason=f"Production check for '{tech}' (level={ev_level} -> {ans})",
                    )
            if asks_lab and ev and (ev.get("evidence_status") == "verified" or ev.get("candidate_approved")) and not asks_duration:
                ev_level = str(ev.get("experience_level") or "unknown").lower()
                ev_ids = list(ev.get("evidence_ids") or []) or [str(ev.get("evidence_id") or f"ev_{tech.lower()}")]
                ans = "Yes" if ev_level in ("lab", "production", "development", "testing") else "No"
                return ExperienceResolutionResult(
                    resolved=True,
                    status="resolved",
                    category="lab_experience",
                    technology=tech,
                    experience_type=ev_level,
                    answer_value=ans,
                    source="verified_skill_evidence",
                    evidence_ids=ev_ids,
                    requires_manual_review=False,
                    reason=f"Lab check for '{tech}' (level={ev_level} -> {ans})",
                )
            if not asks_duration:
                return ExperienceResolutionResult(
                    resolved=False,
                    status="unresolved",
                    category="non_duration_experience",
                    technology=tech,
                    requires_manual_review=True,
                    reason="Non-duration question (usage/production/expert/leadership/certification) does not receive global numeric default",
                )

        # 2. Overall professional experience duration
        if (
            semantic_category == "total_professional_experience"
            or (not tech and re.search(r"\b(?:total|overall|it|work|professional)\s+(?:work\s+|professional\s+)?experience\b", q_low))
            or (tech.lower() in cls.OVERALL_TERMS)
        ):
            if default_yrs is None:
                return ExperienceResolutionResult(
                    resolved=False,
                    status="unresolved",
                    category="total_professional_experience",
                    requires_manual_review=True,
                    reason="No candidate profile/experience configured",
                )
            return ExperienceResolutionResult(
                resolved=True,
                status="resolved",
                category="total_professional_experience",
                years=default_yrs,
                months=int(round(default_yrs * 12)),
                experience_type="production",
                answer_value=default_yrs_str,
                source="global_default_experience",
                evidence_ids=["fact:total_experience_years"],
                requires_manual_review=False,
                reason=f"Resolved overall professional experience using DEFAULT_EXPERIENCE_YEARS={default_yrs_str}",
            )

        # 3. Technology-specific experience duration (explicit override if present, else global DEFAULT_EXPERIENCE_YEARS)
        if tech and asks_duration:
            ev = get_skill_evidence(tech)
            if ev and ((ev.get("evidence_status") == "verified") or bool(ev.get("candidate_approved"))):
                ev_years = ev.get("experience_years")
                ev_months = ev.get("experience_months")
                if ev_years is None and ev_months is not None:
                    ev_years = round(float(ev_months) / 12.0, 2)
                if ev_years is not None:
                    yrs_str = str(int(ev_years)) if abs(float(ev_years) - round(float(ev_years))) < 1e-6 else str(ev_years)
                    ev_ids = list(ev.get("evidence_ids") or []) or [str(ev.get("evidence_id") or f"ev_{tech.lower()}")]
                    return ExperienceResolutionResult(
                        resolved=True,
                        status="resolved",
                        category="technology_specific_experience",
                        technology=tech,
                        years=float(ev_years),
                        months=ev_months,
                        experience_type=str(ev.get("experience_level") or "production"),
                        answer_value=yrs_str,
                        source="candidate_approved_experience" if ev.get("candidate_approved") else "verified_skill_evidence",
                        evidence_ids=ev_ids,
                        requires_manual_review=False,
                        reason=f"Explicit verified duration for '{tech}': {yrs_str} yrs",
                    )

            return ExperienceResolutionResult(
                resolved=False,
                status="NEEDS_CANDIDATE_INPUT",
                category="technology_specific_experience",
                technology=tech,
                requires_manual_review=True,
                reason=f"No verified skill duration for '{tech}'; refusing to assume overall experience",
            )

        return ExperienceResolutionResult(
            resolved=False,
            status="unresolved",
            category=semantic_category or "technology_specific_experience",
            technology=tech,
            requires_manual_review=True,
            reason="Question does not clearly request an experience duration",
        )
