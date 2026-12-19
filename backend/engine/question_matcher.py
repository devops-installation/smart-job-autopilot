"""Hybrid question matching over SQLite qa_bank, canonical aliases/keywords, and candidate_facts."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date
import math
import re
from typing import Any

from db import (
    get_candidate_master_profile,
    get_candidate_preference,
    get_skill_evidence,
    is_sensitive_statutory_field,
    list_education_bundles,
    list_languages,
    match_company_in_employment_history,
)
from engine.experience_engine import ExperienceResolutionEngine
from .answer_formatter import FormattedAnswer, format_fact_for_field
from .models import NormalizedQuestion
from .question_analyzer import classify_semantic_intent, extract_skill_from_question


OPAQUE_ID_RE = re.compile(r"^(?:ca|q|field|input|ctrl|auto)[_-]?\d+$|^[a-f0-9-]{16,}$", re.IGNORECASE)

CANONICAL_CONCEPTS: dict[str, dict[str, Any]] = {
    "date_of_birth": {
        "canonical_question": "What is your date of birth?",
        "expected_answer_type": "date",
        "aliases": [
            "date of birth",
            "what is your date of birth",
            "dob",
            "what is your dob",
            "birth date",
            "when were you born",
            "what is your age",
            "how old are you",
            "current age in years",
        ],
        "positive_phrases": ["date of birth", "birth date", "dob", "born", "how old", "your age", "age in years"],
        "keywords": {"date", "birth", "dob", "born", "age", "old", "day", "month", "year"},
        "negative_keywords": {"working", "relieving", "resignation", "notice", "ctc", "salary", "graduation", "joining"},
    },
    "last_working_day": {
        "canonical_question": "What was your last working day?",
        "expected_answer_type": "date",
        "aliases": [
            "last working day",
            "what is your last working day",
            "what was your last working day",
            "what is your lwd",
            "lwd",
            "last working date",
            "when did you leave your last employer",
            "when did you leave your previous employer",
            "please provide your relieving date",
            "relieving date",
            "last day at previous company",
        ],
        "positive_phrases": [
            "last working day",
            "last working date",
            "lwd",
            "relieving date",
            "leave your previous",
            "leave your last",
            "last day at",
            "end date at previous",
        ],
        "keywords": {"last", "working", "day", "date", "lwd", "relieving", "leave", "previous", "employer", "relieved"},
        "negative_keywords": {"birth", "dob", "born", "age"},
    },
    "employment_status": {
        "canonical_question": "What is your current employment status?",
        "expected_answer_type": "text",
        "aliases": [
            "what is your current employment status",
            "current employment status",
            "employment status",
            "are you currently employed",
            "are you currently working",
            "are you presently working",
            "are you working right now",
            "current work status",
        ],
        "positive_phrases": [
            "employment status",
            "currently employed",
            "currently employed at",
            "presently employed",
            "currently working",
            "presently working",
            "work status",
        ],
        "keywords": {"employment", "status", "currently", "presently", "employed", "working"},
        "negative_keywords": {"authorization", "authorized", "sponsor", "sponsorship", "visa", "ctc", "salary", "notice", "relocate"},
    },
    "last_employer": {
        "canonical_question": "What was your last employer?",
        "expected_answer_type": "text",
        "aliases": [
            "last employer",
            "previous employer",
            "previous company",
            "current company",
            "most recent employer",
            "name of last company",
            "where did you last work",
            "most recent organization",
        ],
        "positive_phrases": [
            "last employer",
            "previous employer",
            "last company",
            "previous company",
            "most recent employer",
            "current company",
            "current organization",
            "last organization",
            "where did you last work",
        ],
        "keywords": {"employer", "company", "organization", "last", "previous", "recent", "current"},
        "negative_keywords": {"designation", "title", "role", "leave", "working", "day", "ctc", "salary"},
    },
    "last_designation": {
        "canonical_question": "What was your last designation?",
        "expected_answer_type": "text",
        "aliases": [
            "last designation",
            "previous designation",
            "current designation",
            "job title",
            "current title",
            "last role title",
            "most recent job title",
        ],
        "positive_phrases": [
            "last designation",
            "previous designation",
            "current designation",
            "last job title",
            "most recent job title",
            "current job title",
            "last role title",
            "your designation",
            "current title",
        ],
        "keywords": {"designation", "title", "role", "position", "last", "previous", "current", "recent"},
        "negative_keywords": {"employer", "company", "organization", "leave", "ctc", "salary"},
    },
    "last_drawn_ctc": {
        "canonical_question": "What was your last drawn CTC?",
        "expected_answer_type": "currency",
        "aliases": [
            "current ctc",
            "what is your current ctc",
            "what was your last drawn ctc",
            "last drawn ctc",
            "last ctc",
            "previous ctc",
            "present ctc",
            "current salary",
            "last drawn salary",
            "current annual compensation",
            "current ctc in lacs per annum",
            "current ctc in inr",
        ],
        "positive_phrases": [
            "last drawn ctc",
            "last drawn salary",
            "current ctc",
            "current gross salary",
            "present ctc",
            "previous ctc",
            "last ctc",
            "current salary",
            "current annual salary",
            "current annual ctc",
            "current compensation",
            "last compensation",
            "current package",
        ],
        "keywords": {"current", "last", "drawn", "present", "previous", "ctc", "salary", "compensation", "package", "annual", "lpa", "lacs", "lakhs", "inr"},
        "negative_keywords": {"expected", "target", "desired", "asking", "hike", "currency", "statement", "statements"},
    },
    "expected_ctc": {
        "canonical_question": "What is your expected CTC?",
        "expected_answer_type": "currency",
        "aliases": [
            "expected ctc",
            "what is your expected ctc",
            "expected salary",
            "salary expectations",
            "what are your salary expectations",
            "desired ctc",
            "desired salary",
            "expected compensation",
            "expected annual ctc",
            "expected annual compensation",
            "expected ctc in lacs per annum",
            "expected monthly salary",
            "expected annual salary in inr",
        ],
        "positive_phrases": [
            "expected ctc",
            "expected gross salary",
            "minimum expected gross salary",
            "salary expectations",
            "expected salary",
            "expected compensation",
            "expected annual compensation",
            "desired ctc",
            "desired salary",
            "target ctc",
            "target compensation",
            "expected package",
        ],
        "keywords": {"expected", "desired", "target", "asking", "ctc", "salary", "compensation", "package", "annual", "monthly", "lpa", "lacs", "lakhs", "inr"},
        "negative_keywords": {"current", "last", "drawn", "present", "previous"},
    },
    "notice_period_days": {
        "canonical_question": "What is your notice period?",
        "expected_answer_type": "integer",
        "aliases": [
            "what is your notice period",
            "notice period",
            "notice period days",
            "how soon can you join",
            "earliest joining availability",
            "are you serving notice period",
            "are you an immediate joiner",
            "availability to join",
            "available to join",
            "available to join days",
            "available to join in days",
        ],
        "positive_phrases": [
            "notice period",
            "notice availability",
            "availability for joining",
            "joining availability",
            "current joining availability",
            "available to join",
            "available to join in days",
            "immediate joiner",
            "available immediately",
            "available to join immediately",
            "how soon can you join",
            "earliest joining",
            "serving notice",
            "join immediately",
            "days to join",
        ],
        "keywords": {"notice", "period", "immediate", "immediately", "joiner", "join", "joining", "earliest", "availability", "serving", "days"},
        "required_and_groups": [("notice", "period"), ("joining", "availability"), ("available", "join"), ("immediate", "joiner"), ("days", "join"), ("soon", "join")],
        "negative_keywords": {"last working day", "lwd", "relieving date"},
    },
    "preferred_locations": {
        "canonical_question": "What are your preferred work locations?",
        "expected_answer_type": "text",
        "aliases": [
            "preferred locations",
            "preferred work location",
            "please mention your preferred locations",
            "preferred city",
            "preferred job location",
        ],
        "positive_phrases": ["preferred location", "preferred locations", "preferred city", "preferred work location"],
        "keywords": {"preferred", "location", "locations", "city", "cities", "workplace"},
        "negative_keywords": {"current location", "address", "postal", "pin", "relocate"},
    },
    "willing_to_relocate": {
        "canonical_question": "Are you willing to relocate?",
        "expected_answer_type": "boolean",
        "aliases": ["are you willing to relocate", "willing to relocate", "open to relocation", "relocation"],
        "positive_phrases": ["willing to relocate", "open to relocation", "open to relocate", "relocate for this role"],
        "keywords": {"willing", "relocate", "relocation", "open"},
        "negative_keywords": {"preferred location"},
    },
    "work_authorization": {
        "canonical_question": "Are you authorized to work in India?",
        "expected_answer_type": "boolean",
        "aliases": ["work authorization", "are you authorized to work", "legally authorized to work"],
        "positive_phrases": ["authorized to work", "work authorization", "legally authorized", "eligible to work"],
        "keywords": {"authorized", "authorization", "legally", "eligible", "work", "permit"},
        "negative_keywords": {"sponsor", "sponsorship"},
    },
    "require_sponsorship": {
        "canonical_question": "Do you require visa sponsorship?",
        "expected_answer_type": "boolean",
        "aliases": ["require sponsorship", "visa sponsorship", "do you require visa sponsorship", "need sponsorship"],
        "positive_phrases": ["require sponsorship", "need sponsorship", "visa sponsorship", "require visa"],
        "keywords": {"require", "need", "visa", "sponsorship", "sponsor"},
        "negative_keywords": set(),
    },
    "total_experience_years": {
        "canonical_question": "How many years of total experience do you have?",
        "expected_answer_type": "number",
        "aliases": [
            "total experience in years",
            "years of total experience",
            "total work experience",
            "overall experience in years",
            "how many years of overall experience",
            "total years of experience",
            "how many years have you worked professionally",
            "please mention your overall work experience",
        ],
        "positive_phrases": [
            "total experience",
            "total work experience",
            "overall work experience",
            "years of overall experience",
            "years of total experience",
            "total years of experience",
            "worked professionally",
            "overall experience",
        ],
        "keywords": {"total", "overall", "work", "professional", "professionally", "worked", "experience", "years", "yrs"},
        "required_and_groups": [("total", "experience"), ("overall", "experience"), ("professional", "experience"), ("work", "experience"), ("worked", "professionally"), ("years", "worked")],
        "negative_keywords": {"relevant", "applicable", "related", "kubernetes", "terraform", "aws", "azure", "gcp", "docker", "linux", "python", "ansible", "jenkins", "ai"},
    },
    "skills_summary": {
        "canonical_question": "What are your key technical skills?",
        "expected_answer_type": "text",
        "aliases": [
            "key skills",
            "technical skills",
            "mention your core technical competencies",
            "list technologies you have hands on experience with",
            "core technical competencies",
            "technical expertise",
        ],
        "positive_phrases": [
            "key skills",
            "technical skills",
            "core technical competencies",
            "core competencies",
            "technical competencies",
            "technical expertise",
            "technologies you have",
            "hands on experience with",
        ],
        "keywords": {"skills", "technical", "technologies", "competencies", "expertise", "key", "core", "hands"},
        "required_and_groups": [("key", "skills"), ("technical", "skills"), ("core", "competencies"), ("technical", "competencies"), ("technical", "expertise"), ("technologies", "experience")],
        "negative_keywords": {"how many years", "years of", "duration", "ctc", "salary", "notice"},
    },
    "gender": {
        "canonical_question": "What is your gender?",
        "expected_answer_type": "text",
        "aliases": ["gender", "sex", "gender identity"],
        "positive_phrases": ["gender", "gender identity"],
        "keywords": {"gender", "sex"},
        "negative_keywords": {"pronouns", "diversity", "veteran", "disability"},
    },
    "salary_currency": {
        "canonical_question": "What is your salary currency?",
        "expected_answer_type": "text",
        "aliases": ["currency", "salary currency", "ctc currency", "compensation currency"],
        "positive_phrases": ["salary currency", "ctc currency", "compensation currency"],
        "keywords": {"currency", "salary", "ctc"},
        "negative_keywords": {"amount", "lpa", "expected", "current"},
    },
    "salary_bank_statements_available": {
        "canonical_question": "Are salary bank statements available?",
        "expected_answer_type": "boolean",
        "aliases": ["salary bank statements", "bank statements available", "do you have salary bank statements"],
        "positive_phrases": ["salary bank statement", "salary bank statements", "bank statement"],
        "keywords": {"salary", "bank", "statement", "statements"},
        "negative_keywords": {"form 16", "uan", "pf"},
    },
    "form_16_available": {
        "canonical_question": "Is Form 16 available?",
        "expected_answer_type": "boolean",
        "aliases": ["form 16", "do you have form 16", "form 16 available"],
        "positive_phrases": ["form 16", "form16"],
        "keywords": {"form", "16", "form16"},
        "negative_keywords": {"bank statement", "payslip", "uan", "pf"},
    },
    "first_name": {
        "canonical_question": "What is your first name?",
        "expected_answer_type": "text",
        "aliases": ["first name", "given name", "legal first name"],
        "positive_phrases": ["first name", "given name"],
        "keywords": {"first", "given", "name"},
        "negative_keywords": {"last", "middle", "full", "company", "employer"},
    },
    "middle_name": {
        "canonical_question": "What is your middle name?",
        "expected_answer_type": "text",
        "aliases": ["middle name"],
        "positive_phrases": ["middle name"],
        "keywords": {"middle", "name"},
        "negative_keywords": {"first", "last", "full"},
    },
    "last_name": {
        "canonical_question": "What is your last name?",
        "expected_answer_type": "text",
        "aliases": ["last name", "surname", "family name", "legal last name"],
        "positive_phrases": ["last name", "family name", "surname"],
        "keywords": {"last", "family", "surname", "name"},
        "negative_keywords": {"first", "middle", "full", "employer", "company"},
    },
    "full_name": {
        "canonical_question": "What is your full name?",
        "expected_answer_type": "text",
        "aliases": ["full name", "your name", "candidate name"],
        "positive_phrases": ["full name", "candidate name", "your name"],
        "keywords": {"full", "candidate", "name"},
        "negative_keywords": {"first", "middle", "last", "company", "university", "employer"},
    },
    "email": {
        "canonical_question": "What is your email address?",
        "expected_answer_type": "text",
        "aliases": ["email", "email address", "e-mail", "your email", "primary email", "personal email"],
        "positive_phrases": ["email address", "e mail", "email id", "primary email", "personal email"],
        "keywords": {"email", "mail", "address", "primary", "personal"},
        "negative_keywords": {"alternate", "alternative", "secondary", "former", "work", "company"},
    },
    "alt_email": {
        "canonical_question": "What is your alternate personal email address?",
        "expected_answer_type": "text",
        "aliases": ["alternate email", "alternative email", "secondary email"],
        "positive_phrases": ["alternate email", "alternative email", "secondary email"],
        "keywords": {"alternate", "alternative", "secondary", "email"},
        "negative_keywords": {"former", "work"},
    },
    "nationality": {
        "canonical_question": "What is your nationality?",
        "expected_answer_type": "text",
        "aliases": ["nationality", "citizenship", "what is your nationality"],
        "positive_phrases": ["nationality", "citizenship"],
        "keywords": {"nationality", "citizenship", "citizen"},
        "negative_keywords": set(),
    },
    "place_of_birth": {
        "canonical_question": "What is your place of birth?",
        "expected_answer_type": "text",
        "aliases": ["place of birth", "birth place", "birthplace"],
        "positive_phrases": ["place of birth", "birth place", "birthplace"],
        "keywords": {"place", "birth", "birthplace"},
        "negative_keywords": {"date", "dob"},
    },
    "languages": {
        "canonical_question": "Which languages do you speak?",
        "expected_answer_type": "text",
        "aliases": ["languages", "languages known", "spoken languages"],
        "positive_phrases": ["languages known", "which languages", "spoken languages"],
        "keywords": {"languages", "language", "known", "spoken"},
        "negative_keywords": {"programming", "scripting"},
    },
    "phone": {
        "canonical_question": "What is your phone number?",
        "expected_answer_type": "text",
        "aliases": ["phone number", "mobile number", "contact number", "phone", "mobile"],
        "positive_phrases": ["phone number", "mobile number", "contact number", "telephone number"],
        "keywords": {"phone", "mobile", "contact", "telephone", "number"},
        "negative_keywords": set(),
    },
    "city": {
        "canonical_question": "Which city are you currently located in?",
        "expected_answer_type": "text",
        "aliases": ["city", "current city", "your city"],
        "positive_phrases": ["current city", "your city"],
        "keywords": {"city"},
        "negative_keywords": {"preferred", "school", "university"},
    },
    "country": {
        "canonical_question": "Which country are you currently located in?",
        "expected_answer_type": "text",
        "aliases": ["country", "which country are you currently located in", "country of residence", "current country"],
        "positive_phrases": ["which country", "country are you", "country of residence", "current country"],
        "keywords": {"country", "located", "residence"},
        "negative_keywords": {"code", "dial", "phone", "prefix", "authorized", "sponsor", "visa", "permitted"},
    },
    "current_location": {
        "canonical_question": "What is your current location?",
        "expected_answer_type": "text",
        "aliases": ["current location", "present location", "where are you located"],
        "positive_phrases": ["current location", "present location", "where are you located"],
        "keywords": {"current", "present", "location", "located"},
        "negative_keywords": {"preferred", "relocate", "workplace", "job location", "work location", "authorized"},
    },
    "postal_code": {
        "canonical_question": "What is your postal code?",
        "expected_answer_type": "text",
        "aliases": ["postal code", "zip code", "pin code", "pincode"],
        "positive_phrases": ["postal code", "zip code", "pin code", "pincode"],
        "keywords": {"postal", "zip", "pin", "pincode", "code"},
        "negative_keywords": set(),
    },
    "linkedin": {
        "canonical_question": "What is your LinkedIn profile URL?",
        "expected_answer_type": "text",
        "aliases": ["linkedin", "linkedin url", "linkedin profile"],
        "positive_phrases": ["linkedin profile", "linkedin url", "linkedin"],
        "keywords": {"linkedin", "profile", "url"},
        "negative_keywords": set(),
    },
    "github": {
        "canonical_question": "What is your GitHub profile URL?",
        "expected_answer_type": "text",
        "aliases": ["github", "github url", "github profile"],
        "positive_phrases": ["github profile", "github url", "github"],
        "keywords": {"github", "profile", "url"},
        "negative_keywords": set(),
    },
    "portfolio": {
        "canonical_question": "What is your portfolio or personal website URL?",
        "expected_answer_type": "text",
        "aliases": ["portfolio", "website", "personal website", "portfolio url"],
        "positive_phrases": ["portfolio url", "personal website", "portfolio"],
        "keywords": {"portfolio", "website", "personal", "url"},
        "negative_keywords": set(),
    },
    "highest_degree": {
        "canonical_question": "What is your highest educational degree?",
        "expected_answer_type": "text",
        "aliases": ["highest degree", "highest qualification", "education degree", "degree"],
        "positive_phrases": ["highest degree", "highest qualification", "educational qualification"],
        "keywords": {"highest", "degree", "qualification", "education"},
        "negative_keywords": {"graduation", "year", "university", "gpa", "cgpa"},
    },
    "university": {
        "canonical_question": "Which university did you graduate from?",
        "expected_answer_type": "text",
        "aliases": ["university", "college", "institution", "school"],
        "positive_phrases": ["university", "college name", "institution name"],
        "keywords": {"university", "college", "institution"},
        "negative_keywords": {"location"},
    },
    "graduation_year": {
        "canonical_question": "What year did you graduate?",
        "expected_answer_type": "integer",
        "aliases": ["graduation year", "year of graduation", "passing year"],
        "positive_phrases": ["graduation year", "year of graduation", "passing year", "year of passing"],
        "keywords": {"graduation", "passing", "year"},
        "negative_keywords": {"birth", "dob", "working"},
    },
    "gpa": {
        "canonical_question": "What was your GPA / CGPA?",
        "expected_answer_type": "decimal",
        "aliases": ["gpa", "cgpa"],
        "positive_phrases": ["gpa", "cgpa"],
        "keywords": {"gpa", "cgpa"},
        "negative_keywords": set(),
    },
}

STOPWORDS = {
    "a",
    "an",
    "the",
    "is",
    "are",
    "was",
    "were",
    "be",
    "been",
    "do",
    "does",
    "did",
    "you",
    "your",
    "please",
    "enter",
    "provide",
    "mention",
    "specify",
    "share",
    "tell",
    "me",
    "what",
    "when",
    "which",
    "where",
    "in",
    "on",
    "of",
    "to",
    "for",
    "with",
    "per",
    "any",
    "if",
    "can",
    "have",
    "currently",
}


@dataclass
class MatchResult:
    matched: bool = False
    status: str = "no_match"  # matched | ambiguous | conflict | low_confidence | incompatible_format | no_match
    canonical_fact_key: str = ""
    canonical_question: str = ""
    answer: str = ""
    expected_answer_type: str = "text"
    applied_format: str = ""
    match_stage: str = ""  # exact | keyword_bm25 | concept_alias | semantic
    source: str = ""
    confidence: float = 0.0
    reason: str = ""
    candidates: list[dict[str, Any]] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _tokens(text: str) -> list[str]:
    return [t for t in _norm(text).split() if len(t) > 1 and t not in STOPWORDS]


def _char_ngrams(text: str, n: int = 3) -> Counter:
    cleaned = f"  {_norm(text)}  "
    if len(cleaned) < n:
        return Counter([cleaned])
    return Counter(cleaned[i : i + n] for i in range(len(cleaned) - n + 1))


def _cosine_similarity(text_a: str, text_b: str) -> float:
    va = _char_ngrams(text_a, 3)
    vb = _char_ngrams(text_b, 3)
    if not va or not vb:
        return 0.0
    dot = sum(va[k] * vb[k] for k in va if k in vb)
    na = math.sqrt(sum(v * v for v in va.values()))
    nb = math.sqrt(sum(v * v for v in vb.values()))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _bm25_pair_score(query_tokens: list[str], doc_tokens: list[str], avg_dl: float = 6.0) -> float:
    if not query_tokens or not doc_tokens:
        return 0.0
    k1, b = 1.5, 0.75
    doc_counts = Counter(doc_tokens)
    dl = len(doc_tokens)
    score = 0.0
    for q in set(query_tokens):
        tf = doc_counts.get(q, 0)
        if tf == 0:
            continue
        denom = tf + k1 * (1.0 - b + b * (dl / max(avg_dl, 1.0)))
        score += (tf * (k1 + 1.0)) / denom
    max_possible = max(len(set(query_tokens)) * 1.4, 1.0)
    return min(score / max_possible, 1.0)


def _effective_prompt(question: NormalizedQuestion) -> str:
    """Build clean human prompt without blindly leaning on noisy opaque IDs."""
    q_text = (question.question_text or "").strip()
    label = (question.field_label or "").strip()
    placeholder = (question.placeholder or "").strip()
    nearby = (question.nearby_context or "").strip()

    if q_text and OPAQUE_ID_RE.match(q_text):
        q_text = ""
    if label and OPAQUE_ID_RE.match(label):
        label = ""

    parts = []
    if q_text:
        parts.append(q_text)
    if label and label.lower() != q_text.lower():
        parts.append(label)

    base = " ".join(parts).strip()
    # If base is empty or only a date part like "Day"/"Month"/"Year", include nearby_context/placeholder.
    low_base = _norm(base)
    if not low_base or low_base in {"day", "month", "year", "dd", "mm", "yyyy", "from", "to"}:
        extra = " ".join(x for x in (placeholder, nearby) if x and not OPAQUE_ID_RE.match(x))
        base = f"{base} {extra}".strip()
    elif placeholder and "write your answer" not in placeholder.lower():
        base = f"{base} {placeholder}".strip()

    return base.strip()


def _detect_ambiguous_prompt(prompt_norm: str, question: NormalizedQuestion) -> str:
    """Detect genuinely underspecified prompts that map to competing facts."""
    if not prompt_norm:
        return "Empty or opaque prompt without human question text"
    if OPAQUE_ID_RE.match(prompt_norm):
        return "Opaque internal ID without descriptive label"

    tokens = _tokens(prompt_norm)
    if not tokens:
        return "Insufficient semantic content in question"

    # Generic CTC/salary prompt with neither current/last nor expected/desired/target.
    if ("ctc" in tokens or "salary" in tokens or "compensation" in tokens or "package" in tokens) and not (
        set(tokens)
        & {"current", "last", "drawn", "present", "previous", "expected", "expectations", "expecting", "desired", "target", "asking", "hike", "currency", "statement", "statements"}
    ):
        return "Ambiguous salary prompt (unclear whether current or expected CTC)"

    # Bare date/working prompt with no clear DOB vs LWD vs joining cue.
    if prompt_norm in {"date", "enter date", "select date", "please enter date"}:
        return "Ambiguous bare date prompt"

    # Generic "experience" with neither overall/total nor specific skill/number cue.
    if prompt_norm in {"experience", "work experience", "your experience"}:
        return "Ambiguous generic experience prompt"

    # Bare "name" without first/middle/last/full/company qualifier.
    if prompt_norm == "name":
        return "Ambiguous bare name prompt"

    # Bare date-part without DOB/LWD context.
    if prompt_norm in {"day", "month", "year"}:
        return "Ambiguous date-part without DOB or LWD context"

    return ""


def _fact_lookup(
    fact_key: str,
    facts_by_key: dict[str, dict[str, Any]],
    profile: dict[str, Any],
) -> tuple[str, str, str, bool, bool]:
    """Return (canonical_value, unit, data_type, verified, conflict_flag) from SQLite facts or runtime profile."""
    # Map alias fact keys to their canonical storage key
    if fact_key == "age":
        fact_key = "date_of_birth"
    if fact_key in facts_by_key:
        row = facts_by_key[fact_key]
        return (
            str(row.get("fact_value") or ""),
            str(row.get("unit") or ""),
            str(row.get("data_type") or ""),
            bool(row.get("verified", True)),
            bool(row.get("conflict_flag") or str(row.get("conflict_status") or "").lower() == "review_conflict"),
        )

    personal = profile.get("personal", {}) if isinstance(profile, dict) else {}
    # Compatibility mapping when profile_path was injected cleanly in unit tests.
    aliases = {
        "last_drawn_ctc": ["last_drawn_ctc", "current_ctc"],
        "current_ctc": ["current_ctc", "last_drawn_ctc"],
        "expected_ctc": ["expected_ctc"],
        "preferred_locations": ["preferred_locations"],
        "last_employer": ["last_employer", "current_company"],
        "last_designation": ["last_designation", "current_title"],
    }
    for key_cand in aliases.get(fact_key, [fact_key]):
        if key_cand in personal and personal[key_cand] not in (None, ""):
            raw = personal[key_cand]
            if isinstance(raw, list):
                raw = ", ".join(str(x) for x in raw if str(x).strip())
            unit = "INR_LPA" if "ctc" in fact_key else ("years" if "years" in fact_key else "")
            dtype = "date" if fact_key in ("date_of_birth", "last_working_day") else ("currency" if "ctc" in fact_key else "text")
            return str(raw), unit, dtype, True, False

    return "", "", "", False, False


def _is_skill_verified(skill: str, facts_by_key: dict[str, dict[str, Any]], profile: dict[str, Any]) -> bool:
    s = (skill or "").strip().lower()
    if not s or len(s) < 2:
        return False
    val, _, _, verified, _ = _fact_lookup("skills_summary", facts_by_key, profile)
    if not verified or not val:
        return False
    hay = val.lower()
    if re.search(rf"\b{re.escape(s)}\b", hay):
        return True
    # Common cloud/DevOps skill equivalents directly supported in skills_summary
    synonyms = {
        "k8s": "kubernetes",
        "eks": "eks",
        "aks": "aks",
        "ci/cd": "github actions",
        "cicd": "github actions",
        "iac": "terraform",
        "shell": "bash",
        "scripting": "bash",
        "monitoring": "prometheus",
        "observability": "prometheus",
    }
    mapped = synonyms.get(s)
    return bool(mapped and re.search(rf"\b{re.escape(mapped)}\b", hay))


def _check_skill_question_specificity(prompt: str) -> str | None:
    """Detect whether the prompt specifically asks about a technology/skill rather than general experience."""
    low = re.sub(r"\s+", " ", (prompt or "").lower()).strip()
    # Check full multi-word "<topic> experience" phrase first so qualifiers like "azure migration" aren't truncated to "azure".
    m = re.search(
        r"(?:how\s+many\s+years\s+of|years?\s+of|experience\s+(?:in|with)|do\s+you\s+have(?:\s+any)?)\s+([a-z0-9.+#/\-\s]{2,45}?)\s+experience\b",
        low,
    )
    if m:
        topic = re.sub(r"[^a-z0-9.+#/\-\s]", "", m.group(1)).strip()
        # Strip leading filler adjectives only when not domain qualifiers
        topic = re.sub(r"^(?:relevant|hands[\s\-]?on|practical|prior)\s+", "", topic).strip()
        if topic and topic not in {"overall", "total", "relevant", "work", "professional", "industry", "it", "production", "lab", "theoretical", "development", "testing"}:
            return topic

    skill = extract_skill_from_question(prompt)
    if skill:
        if skill.lower() in {"overall", "total", "relevant", "work", "professional", "industry", "it", "experience", "production", "lab", "theoretical", "development", "testing"}:
            return None
        return skill
    return None


def _is_qa_row_compatible(row: dict[str, Any], prompt: str, question: NormalizedQuestion) -> bool:
    """Reject stale/corrupt/conflicting QA entries and skill<->overall cross-contamination."""
    if not row:
        return False
    ans = str(row.get("answer") or "").strip()
    if not ans or ans in {">>", "--", "..."}:
        return False
    if row.get("verification_status") in ("conflict", "rejected", "corrupt"):
        return False

    q_orig = str(row.get("original_question") or row.get("canonical_question") or "").lower()
    specific_skill = _check_skill_question_specificity(prompt)
    row_skill = _check_skill_question_specificity(q_orig)

    # Specific skill question must NEVER match overall/total experience QA row or a DIFFERENT skill QA row!
    if specific_skill:
        if "overall experience" in q_orig or "total experience" in q_orig:
            return False
        if row_skill and _norm(row_skill) != _norm(specific_skill):
            return False
    elif row_skill:
        # Non-skill question must not match a specific skill row unless identical
        if _norm(row_skill) not in _norm(prompt):
            return False

    # Do not match expected CTC row for current CTC question or vice versa
    pl = prompt.lower()
    if ("current ctc" in pl or "last drawn" in pl) and ("expected" in q_orig or "desired" in q_orig):
        return False
    if ("expected ctc" in pl or "desired ctc" in pl) and ("current" in q_orig or "last drawn" in q_orig):
        return False

    # Option compatibility check if question constrains choices
    if question.available_options and question.field_type in ("radio", "select", "custom_dropdown"):
        low_opts = [_norm(o) for o in question.available_options if (o or "").strip()]
        if low_opts and _norm(ans) not in low_opts:
            # Allow partial check via canonical fact formatter instead of stale hardcoded QA answer
            if not any(_norm(ans) in o or o in _norm(ans) for o in low_opts if len(o) >= 2):
                return False

    return True


def _format_dynamic_skills_answer(raw_skills: str, question: NormalizedQuestion) -> str:
    """Prioritize candidate's verified skills by overlap with job description and respect max_chars."""
    parts = [p.strip() for p in re.split(r"[,;\n]+", raw_skills or "") if p.strip()]
    if not parts:
        return ""
    jd_low = (question.job_description or "").lower()
    if jd_low:
        matched = [p for p in parts if p.lower() in jd_low or any(w in jd_low for w in re.split(r"[\s/()]+", p.lower()) if len(w) >= 3)]
        rest = [p for p in parts if p not in matched]
        ordered = matched + rest
    else:
        ordered = parts
    max_chars = int((question.constraints or {}).get("max_chars") or 0)
    out = ", ".join(ordered)
    if max_chars > 0 and len(out) > max_chars:
        acc: list[str] = []
        for item in ordered:
            cand = ", ".join(acc + [item])
            if len(cand) <= max_chars:
                acc.append(item)
            else:
                break
        out = ", ".join(acc) if acc else out[:max_chars]
    return out


def _extract_company_from_prompt(prompt: str, fallback_company: str = "") -> str:
    m = re.search(
        r"\b(?:worked\s+(?:for|at|with)|employed\s+(?:by|at)|employee\s+of|relatives\s+(?:working\s+)?(?:at|with|in)|family\s+member\s+(?:at|with))\s+([A-Za-z0-9&.,' \-]{2,80}?)(?:\?|$|,|\s+in\s+the\s+past|\s+previously|\s+before)",
        prompt or "",
        re.IGNORECASE,
    )
    if m:
        cand = m.group(1).strip(" .?!")
        if cand.lower() not in {"this company", "our company", "the company", "us", "this organization"}:
            return cand
    return (fallback_company or "").strip()


def _format_yes_no_for_options(is_yes: bool, available_options: list[str] | None) -> str:
    raw = "Yes" if is_yes else "No"
    if not available_options:
        return raw
    for opt in available_options:
        ol = (opt or "").strip().lower()
        if is_yes and ol in {"yes", "y", "true", "1"}:
            return opt.strip()
        if not is_yes and ol in {"no", "n", "false", "0"}:
            return opt.strip()
    return raw


def _resolve_dynamic_company_question(
    prompt: str,
    question: NormalizedQuestion,
    facts_by_key: dict[str, dict[str, Any]],
) -> MatchResult | None:
    p = (prompt or "").lower()
    is_prev = bool(
        re.search(
            r"\b(?:previously\s+worked|worked\s+(?:for|at|with).*\b(?:before|past|previously)|former\s+employee|ever\s+worked\s+(?:for|at))\b",
            p,
        )
    )
    is_curr = bool(
        re.search(
            r"\b(?:currently\s+employed\s+(?:by|at)|currently\s+working\s+(?:at|for)|presently\s+employed\s+(?:by|at))\b",
            p,
        )
    )
    is_rel = bool(
        re.search(r"\b(?:relatives?|family\s+member|spouse|siblings?)\b.*\b(?:working|employed|work)\b", p)
    )
    if not (is_prev or is_curr or is_rel):
        return None

    company_name = _extract_company_from_prompt(prompt, question.company)
    if is_rel:
        rel_fact = facts_by_key.get("relatives_at_company") or {}
        rel_val = str(rel_fact.get("fact_value") or "").strip().lower()
        has_rel = rel_val in {"yes", "true", "1"}
        ans = _format_yes_no_for_options(has_rel, question.available_options)
        return MatchResult(
            matched=True,
            status="matched",
            canonical_fact_key="relatives_at_company",
            canonical_question=f"Do you have any relatives working at {company_name or 'this company'}?",
            answer=ans,
            expected_answer_type="boolean",
            applied_format="yes_no",
            match_stage="exact",
            source="relational_db",
            confidence=0.96,
            reason=f"Checked relatives_at_company for {company_name or 'target company'}",
            evidence=["fact:relatives_at_company"],
        )

    if not company_name:
        return None

    match = match_company_in_employment_history(company_name)
    if is_prev:
        ans = _format_yes_no_for_options(bool(match["previously_worked"]), question.available_options)
        return MatchResult(
            matched=True,
            status="matched",
            canonical_fact_key="previously_worked_for_company",
            canonical_question=f"Have you previously worked for {company_name}?",
            answer=ans,
            expected_answer_type="boolean",
            applied_format="yes_no",
            match_stage="exact",
            source="relational_employment_history",
            confidence=0.98,
            reason=f"Matched against employment_records + company_aliases for {company_name}",
            evidence=[f"employment:{match['employment_id']}" if match["employment_id"] else f"company_not_found:{company_name}"],
        )

    if is_curr:
        ans = _format_yes_no_for_options(bool(match["currently_employed"]), question.available_options)
        return MatchResult(
            matched=True,
            status="matched",
            canonical_fact_key="currently_employed_by_company",
            canonical_question=f"Are you currently employed by {company_name}?",
            answer=ans,
            expected_answer_type="boolean",
            applied_format="yes_no",
            match_stage="exact",
            source="relational_employment_history",
            confidence=0.98,
            reason=f"Checked current employment status for {company_name}",
            evidence=[f"employment:{match['employment_id']}" if match["employment_id"] else f"company_not_found:{company_name}"],
        )
    return None


def _resolve_relational_profile_question(
    prompt: str,
    question: NormalizedQuestion,
) -> MatchResult | None:
    p = (prompt or "").lower().strip()
    master = get_candidate_master_profile()
    if re.search(r"\bfather(?:'s|s)?\s+name\b", p):
        val = master.get("father_name") or "Dilip Kumar"
        return MatchResult(
            matched=True, status="matched", canonical_fact_key="father_name",
            canonical_question="Father's name", answer=val, expected_answer_type="text",
            applied_format="text", match_stage="exact", source="relational_candidate_profile",
            confidence=0.98, reason="Matched father_name from candidate_profile",
            evidence=["candidate_profile:father_name"],
        )
    if re.search(r"\bpreferred\s+name\b", p):
        return MatchResult(
            matched=True, status="matched", canonical_fact_key="preferred_name",
            canonical_question="Preferred name", answer="", expected_answer_type="text",
            applied_format="leave_blank", match_stage="exact", source="relational_candidate_profile",
            confidence=0.95, reason="Preferred name intentionally left untouched",
            evidence=["candidate_profile:preferred_name"],
        )
    if re.search(r"\b(?:primary\s+)?nationality\b", p) and not re.search(r"\bvisa|sponsor|authoriz", p):
        val = master.get("primary_nationality") or "India"
        return MatchResult(
            matched=True, status="matched", canonical_fact_key="primary_nationality",
            canonical_question="Primary nationality", answer=val, expected_answer_type="text",
            applied_format="text", match_stage="exact", source="relational_candidate_profile",
            confidence=0.97, reason="Matched primary_nationality from candidate_profile",
            evidence=["candidate_profile:primary_nationality"],
        )
    if re.search(r"\bphone\s+device\s+type\b|\bdevice\s+type\b", p):
        val = master.get("phone_device_type") or "Mobile"
        return MatchResult(
            matched=True, status="matched", canonical_fact_key="phone_device_type",
            canonical_question="Phone device type", answer=val, expected_answer_type="select",
            applied_format="select", match_stage="exact", source="relational_candidate_profile",
            confidence=0.97, reason="Matched phone_device_type from candidate_profile",
            evidence=["candidate_profile:phone_device_type"],
        )
    if re.search(r"\blanguage\s+proficiency\b|\b(?:reading|writing|speaking|overall)\s+proficiency\b", p):
        langs = list_languages()
        primary = next((l for l in langs if l.get("is_primary")), langs[0] if langs else {"proficiency": "Advanced"})
        return MatchResult(
            matched=True, status="matched", canonical_fact_key="language_proficiency",
            canonical_question="Language proficiency", answer=primary.get("proficiency", "Advanced"),
            expected_answer_type="select", applied_format="select", match_stage="exact",
            source="relational_languages", confidence=0.95, reason="Matched primary language proficiency",
            evidence=["languages:primary"],
        )
    if re.fullmatch(r"language(?:\s*\*)?", p) or re.search(r"\bselect\s+language\b|\bprimary\s+language\b", p):
        langs = list_languages()
        primary = next((l for l in langs if l.get("is_primary")), langs[0] if langs else {"language_name": "English"})
        return MatchResult(
            matched=True, status="matched", canonical_fact_key="language",
            canonical_question="Language", answer=primary.get("language_name", "English"),
            expected_answer_type="select", applied_format="select", match_stage="exact",
            source="relational_languages", confidence=0.95, reason="Matched primary language from languages table",
            evidence=["languages:primary"],
        )
    return None


def _resolve_education_completion_question(
    prompt: str,
    question: NormalizedQuestion,
) -> MatchResult | None:
    p = (prompt or "").lower()
    if not re.search(r"\b(?:completed|have\s+you\s+completed|do\s+you\s+have)\b.*\b(?:education|degree|bachelor|master|doctorate|phd|diploma)\b", p):
        return None
    edus = list_education_bundles()
    if not edus:
        return None
    levels = " ".join(
        f"{e.get('degree_level', '')} {e.get('course', '')} {e.get('branch', '')}".lower()
        for e in edus
    )
    if re.search(r"\b(?:bachelor|b\.e|b\.tech|undergraduate|graduate\s+degree)\b", p):
        has_bachelor = any(k in levels for k in ("bachelor", "b.e.", "b.tech", "engineering"))
        ans = _format_yes_no_for_options(has_bachelor, question.available_options)
        return MatchResult(
            matched=True, status="matched", canonical_fact_key="education_completion_bachelor",
            canonical_question="Have you completed a Bachelor's Degree?", answer=ans,
            expected_answer_type="boolean", applied_format="yes_no", match_stage="exact",
            source="relational_education_records", confidence=0.98,
            reason="Verified against candidate education_records",
            evidence=[f"education:{edus[0].get('education_id', 'EDU_001')}"],
        )
    if re.search(r"\b(?:master|m\.tech|m\.sc|mba|postgraduate|phd|doctorate)\b", p):
        has_pg = any(k in levels for k in ("master", "m.tech", "mba", "phd", "doctorate"))
        ans = _format_yes_no_for_options(has_pg, question.available_options)
        return MatchResult(
            matched=True, status="matched", canonical_fact_key="education_completion_postgrad",
            canonical_question="Have you completed a Postgraduate/Master's Degree?", answer=ans,
            expected_answer_type="boolean", applied_format="yes_no", match_stage="exact",
            source="relational_education_records", confidence=0.95,
            reason="Verified against candidate education_records",
            evidence=[f"education:{edus[0].get('education_id', 'EDU_001')}"],
        )
    return None


def _detect_job_country(prompt: str, question: NormalizedQuestion) -> str:
    meta = question.selector_metadata or {}
    loc_blob = " ".join([
        str(meta.get("job_location") or ""),
        str(question.job_description or "")[:800],
        str(prompt or ""),
    ]).lower()
    india_markers = ("india", "mumbai", "pune", "thane", "navi mumbai", "bengaluru", "bangalore", "hyderabad", "chennai", "delhi", "gurgaon", "noida", "kolkata")
    if any(re.search(rf"\b{re.escape(m)}\b", loc_blob) for m in india_markers):
        return "India"
    foreign_map = {
        "United States": ("united states", "usa", "u.s.", "new york", "san francisco", "california", "texas", "seattle"),
        "United Kingdom": ("united kingdom", "uk", "london", "manchester"),
        "Germany": ("germany", "berlin", "munich", "frankfurt"),
        "Canada": ("canada", "toronto", "vancouver"),
        "Singapore": ("singapore",),
        "Australia": ("australia", "sydney", "melbourne"),
    }
    for country, markers in foreign_map.items():
        if any(re.search(rf"\b{re.escape(m)}\b", loc_blob) for m in markers):
            return country
    return ""


def _resolve_contextual_visa_sponsorship_question(
    prompt: str,
    question: NormalizedQuestion,
    facts_by_key: dict[str, dict[str, Any]],
) -> MatchResult | None:
    p = (prompt or "").lower()
    if not re.search(r"\b(?:require\s+sponsorship|need\s+sponsorship|employment\s+visa\s+status|visa\s+sponsorship)\b", p):
        return None
    job_country = _detect_job_country(prompt, question)
    if not job_country:
        return MatchResult(
            matched=False, status="needs_candidate_input", canonical_fact_key="visa_sponsorship",
            confidence=0.3, reason="Job country could not be determined for contextual visa sponsorship check",
        )
    master = get_candidate_master_profile()
    nationality = str(master.get("primary_nationality") or "India").strip()
    if job_country.lower() == nationality.lower():
        ans = _format_yes_no_for_options(False, question.available_options)
        return MatchResult(
            matched=True, status="matched", canonical_fact_key="visa_sponsorship",
            canonical_question=f"Require sponsorship for employment visa in {job_country}?",
            answer=ans, expected_answer_type="boolean", applied_format="yes_no",
            match_stage="exact", source="contextual_work_authorization", confidence=0.97,
            reason=f"Job located in {job_country}; candidate nationality is {nationality} (authorized without sponsorship)",
            evidence=["candidate_profile:primary_nationality", f"job_country:{job_country}"],
        )
    # Foreign role: check if candidate has explicit foreign work authorization fact
    auth_fact = str((facts_by_key.get(f"work_authorization_{job_country.lower()}") or {}).get("fact_value") or "").lower()
    if auth_fact in {"yes", "true", "authorized"}:
        ans = _format_yes_no_for_options(False, question.available_options)
        return MatchResult(
            matched=True, status="matched", canonical_fact_key="visa_sponsorship",
            canonical_question=f"Require sponsorship for employment visa in {job_country}?",
            answer=ans, expected_answer_type="boolean", applied_format="yes_no",
            match_stage="exact", source="contextual_work_authorization", confidence=0.95,
            reason=f"Verified work authorization for {job_country}",
            evidence=[f"fact:work_authorization_{job_country.lower()}"],
        )
    ans = _format_yes_no_for_options(True, question.available_options)
    return MatchResult(
        matched=True, status="matched", canonical_fact_key="visa_sponsorship",
        canonical_question=f"Require sponsorship for employment visa in {job_country}?",
        answer=ans, expected_answer_type="boolean", applied_format="yes_no",
        match_stage="exact", source="contextual_work_authorization", confidence=0.90,
        reason=f"Job located in {job_country}; candidate nationality is {nationality} (employer sponsorship required)",
        evidence=["candidate_profile:primary_nationality", f"job_country:{job_country}"],
    )


def hybrid_match(
    question: NormalizedQuestion,
    *,
    facts_by_key: dict[str, dict[str, Any]],
    qa_rows: list[dict[str, Any]],
    alias_rows: list[dict[str, Any]] | None = None,
    keyword_rows: list[dict[str, Any]] | None = None,
    profile: dict[str, Any] | None = None,
    confidence_threshold: float = 0.72,
    reference_date: date | None = None,
) -> MatchResult:
    """Resolve a normalized portal question using hybrid matching and format-aware conversion."""
    profile = profile or {}
    alias_rows = alias_rows or []
    keyword_rows = keyword_rows or []

    prompt = _effective_prompt(question)
    prompt_norm = _norm(prompt)
    prompt_lower = prompt.lower()
    prompt_tokens = _tokens(prompt)

    # Guard -1: Sensitive statutory identifiers (PAN, Aadhaar, EPFO UAN) are strictly excluded.
    if is_sensitive_statutory_field(prompt):
        return MatchResult(
            matched=False,
            status="sensitive_excluded",
            confidence=0.0,
            reason="Sensitive statutory identifier (PAN/Aadhaar/EPFO UAN) excluded; requires candidate input",
        )

    # Guard 0: Ambiguous/opaque noise check before attempting any match.
    ambiguity_reason = _detect_ambiguous_prompt(prompt_norm, question)
    if ambiguity_reason:
        return MatchResult(
            matched=False,
            status="ambiguous",
            confidence=0.35,
            reason=ambiguity_reason,
        )

    # Guard 0a: Dynamic company-specific employment & relatives checks (never hardcoded to a single company)
    company_rel = _resolve_dynamic_company_question(prompt, question, facts_by_key)
    if company_rel is not None:
        return company_rel

    # Guard 0b2: Relational Workday India & master profile fields (father_name, preferred_name, nationality, device_type, language)
    rel_prof = _resolve_relational_profile_question(prompt, question)
    if rel_prof is not None:
        return rel_prof

    # Guard 0b3: Education completion & contextual visa sponsorship
    edu_comp = _resolve_education_completion_question(prompt, question)
    if edu_comp is not None:
        return edu_comp

    visa_ctx = _resolve_contextual_visa_sponsorship_question(prompt, question, facts_by_key)
    if visa_ctx is not None:
        return visa_ctx

    specific_skill = _check_skill_question_specificity(prompt)

    # Guard 0b: Relevant experience (role/position-specific) must NOT silently equate to total_experience_years
    if (
        not specific_skill
        and re.search(r"\b(?:relevant|applicable|related)\b.*\bexperience\b|\bexperience\b.*\b(?:relevant|applicable|related)\b", prompt_lower)
        and not re.search(r"\b(?:total|overall)\b", prompt_lower)
    ):
        rel_val, rel_unit, rel_type, rel_ver, rel_conf = _fact_lookup("relevant_experience_years", facts_by_key, profile)
        if rel_conf:
            return MatchResult(matched=False, status="conflict", canonical_fact_key="relevant_experience_years", confidence=0.0, reason="Relevant experience fact flagged as conflicting")
        if rel_val and rel_ver:
            fmt = format_fact_for_field("relevant_experience_years", rel_val, question, unit=rel_unit, data_type=rel_type, reference_date=reference_date)
            if fmt.valid:
                return MatchResult(
                    matched=True,
                    status="matched",
                    canonical_fact_key="relevant_experience_years",
                    canonical_question="How many years of relevant experience do you have?",
                    answer=fmt.value,
                    expected_answer_type=fmt.expected_answer_type,
                    applied_format=fmt.applied_format,
                    match_stage="exact",
                    source="sqlite_fact_exact",
                    confidence=0.95,
                    reason="Matched verified relevant_experience_years fact",
                    evidence=["fact:relevant_experience_years"],
                )
        return MatchResult(
            matched=False,
            status="unverified_skill",
            confidence=0.25,
            reason="Role-specific relevant experience requires verified evidence; refusing to assume total experience",
        )

    # Guard 1: Bare open-ended textarea "What is your overall experience?" without explicit years unit
    # preserves AI narrative responses (such as Virtusa Q10) rather than forcing numeric "5".
    if (
        re.search(r"\boverall\s+experience\b", prompt_lower)
        and not re.search(r"\b(?:years?|yrs?|in\s+years)\b", prompt_lower)
        and question.field_type == "textarea"
        and not question.available_options
    ):
        # Check exact QA row only; do NOT map to numeric total_experience_years here.
        pass

    # ------------------------------------------------------------------
    # STAGE 1: EXACT MATCH (Verified qa_bank -> question_aliases -> exact concept aliases)
    # ------------------------------------------------------------------
    # 1a. Exact QA Bank lookup (verified entries win cleanly)
    exact_qa_hits: list[dict[str, Any]] = []
    for row in qa_rows:
        if not _is_qa_row_compatible(row, prompt, question):
            continue
        q_norm = str(row.get("normalized_question") or _norm(row.get("original_question") or ""))
        if q_norm and q_norm == prompt_norm:
            exact_qa_hits.append(row)

    if exact_qa_hits:
        # Sort by verified provenance -> usage_count
        exact_qa_hits.sort(
            key=lambda r: (
                1 if str(r.get("verification_status") or "").lower() in ("verified", "approved") else 0,
                1 if str(r.get("answer_source") or "").lower() in ("profile", "manual", "candidate_fact") else 0,
                int(r.get("usage_count") or 0),
            ),
            reverse=True,
        )
        best_qa = exact_qa_hits[0]
        fact_key = str(best_qa.get("canonical_fact_key") or "")
        # If backed by a canonical fact, ALWAYS format from live candidate_facts dynamically!
        if fact_key:
            fval, funit, ftype, fver, fconf = _fact_lookup(fact_key, facts_by_key, profile)
            if fconf:
                return MatchResult(matched=False, status="conflict", canonical_fact_key=fact_key, confidence=0.0, reason="Candidate fact flagged as conflicting")
            if fval and fver:
                fmt = format_fact_for_field(fact_key, fval, question, unit=funit, data_type=ftype, reference_date=reference_date)
                if not fmt.valid:
                    return MatchResult(matched=False, status="incompatible_format", canonical_fact_key=fact_key, expected_answer_type=fmt.expected_answer_type, confidence=0.0, reason=fmt.rejection_reason)
                return MatchResult(
                    matched=True,
                    status="matched",
                    canonical_fact_key=fact_key,
                    canonical_question=str(best_qa.get("canonical_question") or best_qa.get("original_question") or ""),
                    answer=fmt.value,
                    expected_answer_type=fmt.expected_answer_type,
                    applied_format=fmt.applied_format,
                    match_stage="exact",
                    source="sqlite_fact_exact",
                    confidence=0.99,
                    reason="Matched exact question linked to canonical candidate fact",
                )
        ans = str(best_qa.get("answer") or "").strip()
        src = str(best_qa.get("answer_source") or "sqlite_qa")
        conf = 0.98 if best_qa.get("verification_status") in ("verified", "approved") else 0.88
        if conf >= confidence_threshold:
            return MatchResult(
                matched=True,
                status="matched",
                canonical_fact_key=fact_key,
                canonical_question=str(best_qa.get("canonical_question") or best_qa.get("original_question") or ""),
                answer=ans,
                expected_answer_type=str(best_qa.get("expected_answer_type") or "text"),
                applied_format="exact_qa_bank",
                match_stage="exact",
                source=src,
                confidence=conf,
                reason="Exact match in SQLite qa_bank",
            )

    # 1b. Exact alias lookup against DB `question_aliases` + `CANONICAL_CONCEPTS`
    alias_to_key: dict[str, str] = {}
    for arow in alias_rows:
        an = _norm(str(arow.get("alias_normalized") or arow.get("alias_text") or ""))
        fk = str(arow.get("canonical_fact_key") or "").strip()
        if an and fk:
            alias_to_key[an] = fk
    for fk, meta in CANONICAL_CONCEPTS.items():
        for al in meta.get("aliases", []):
            an = _norm(al)
            if an:
                alias_to_key.setdefault(an, fk)

    if prompt_norm in alias_to_key:
        fk = alias_to_key[prompt_norm]
        # Respect open-ended overall experience guard
        if not (
            fk == "total_experience_years"
            and re.search(r"\boverall\s+experience\b", prompt_lower)
            and not re.search(r"\b(?:years?|yrs?)\b", prompt_lower)
            and question.field_type == "textarea"
        ):
            fval, funit, ftype, fver, fconf = _fact_lookup(fk, facts_by_key, profile)
            if fconf:
                return MatchResult(matched=False, status="conflict", canonical_fact_key=fk, confidence=0.0, reason="Candidate fact flagged as conflicting")
            if fval and fver:
                if fk == "skills_summary":
                    dyn_skills = _format_dynamic_skills_answer(fval, question)
                    return MatchResult(
                        matched=True,
                        status="matched",
                        canonical_fact_key=fk,
                        canonical_question=CANONICAL_CONCEPTS.get(fk, {}).get("canonical_question", ""),
                        answer=dyn_skills or fval,
                        expected_answer_type="text",
                        applied_format="dynamic_jd_skills",
                        match_stage="exact",
                        source="sqlite_fact_exact",
                        confidence=0.98,
                        reason="Dynamic JD-prioritized skills from verified skills_summary",
                        evidence=[f"fact:{fk}"],
                    )
                fmt = format_fact_for_field(fk, fval, question, unit=funit, data_type=ftype, reference_date=reference_date)
                if not fmt.valid:
                    return MatchResult(
                        matched=False,
                        status="incompatible_format",
                        canonical_fact_key=fk,
                        expected_answer_type=fmt.expected_answer_type,
                        confidence=0.0,
                        reason=fmt.rejection_reason,
                    )
                concept_q = CANONICAL_CONCEPTS.get(fk, {}).get("canonical_question", prompt)
                return MatchResult(
                    matched=True,
                    status="matched",
                    canonical_fact_key=fk,
                    canonical_question=concept_q,
                    answer=fmt.value,
                    expected_answer_type=fmt.expected_answer_type,
                    applied_format=fmt.applied_format,
                    match_stage="exact",
                    source="canonical_alias_exact",
                    confidence=0.98,
                    reason=f"Exact canonical alias match -> {fk}",
                )

    # Stage 1.45: Contextual Relocation Preference (international vs domestic; never guess Yes)
    if re.search(r"\b(?:willing\s+to\s+relocate|open\s+to\s+relocation|relocate)\b", prompt_lower):
        job_country = _detect_job_country(prompt, question)
        master = get_candidate_master_profile()
        cand_country = str(master.get("primary_nationality") or "India").strip()
        is_foreign = bool(job_country and job_country.lower() != cand_country.lower())
        if is_foreign:
            country_pref = get_candidate_preference(f"willing_to_relocate_{job_country.lower()}") or get_candidate_preference("willing_to_relocate_international")
            if country_pref and int(country_pref.get("confirmed") or 0) == 1 and str(country_pref.get("pref_value") or "").strip():
                fmt = format_fact_for_field("willing_to_relocate", str(country_pref["pref_value"]), question, data_type="boolean", reference_date=reference_date)
                if fmt.valid:
                    return MatchResult(
                        matched=True, status="matched", canonical_fact_key="willing_to_relocate",
                        canonical_question=prompt, answer=fmt.value, expected_answer_type=fmt.expected_answer_type,
                        applied_format=fmt.applied_format, match_stage="exact", source="candidate_preference",
                        confidence=0.96, reason=f"Confirmed relocation preference for {job_country}",
                    )
            return MatchResult(
                matched=False, status="needs_candidate_input", canonical_fact_key="willing_to_relocate",
                confidence=0.0, reason=f"Relocation preference for {job_country} is not established; requires candidate review",
            )

    # Stage 1.5: Explicit Candidate Preferences & Specifically Authorized Consent Scope
    if question.field_type == "checkbox" and any(
        k in prompt_lower for k in ("explicit consent", "collection, processing, and use", "collection, processing and use")
    ) and any(k in prompt_lower for k in ("job application", "communication and updates")) and not any(
        bad in prompt_lower for bad in ("marketing", "newsletter", "third party", "third-party", "promotional", "sell my")
    ):
        return MatchResult(
            matched=True,
            status="matched",
            canonical_fact_key="authorized_application_consent",
            canonical_question=prompt,
            answer="Yes",
            expected_answer_type="boolean",
            applied_format="checkbox",
            match_stage="exact",
            source="user_authorized_consent_policy",
            confidence=0.97,
            reason="Matches user-authorized job-application personal-information consent scope",
            evidence=["policy:authorized_application_consent"],
        )

    pref_triggers = [
        ("virtual_interview_availability", ("virtual interview", "video interview", "evening hours of ist")),
        ("evening_interview_availability", ("evening interview", "evening hours")),
        ("background_verification_consent", ("background verification", "background check", "bgv")),
        ("night_shift_willingness", ("night shift", "5 30 pm to 2 30 am")),
        ("weekend_availability", ("weekend", "saturday", "sunday")),
        ("data_processing_consent", ("data processing", "privacy policy", "consent to process", "handling of your data", "data handling", "agree with handling", "consent to", "privacy", "terms and conditions")),
    ]
    for pref_key, cues in pref_triggers:
        if any(c in prompt_lower for c in cues):
            pref = get_candidate_preference(pref_key)
            if pref and int(pref.get("confirmed") or 0) == 1 and str(pref.get("pref_value") or "").strip():
                fmt = format_fact_for_field(pref_key, str(pref["pref_value"]), question, data_type="boolean", reference_date=reference_date)
                if fmt.valid:
                    return MatchResult(
                        matched=True,
                        status="matched",
                        canonical_fact_key=pref_key,
                        canonical_question=prompt,
                        answer=fmt.value,
                        expected_answer_type=fmt.expected_answer_type,
                        applied_format=fmt.applied_format,
                        match_stage="exact",
                        source="candidate_preference",
                        confidence=0.96,
                        reason=f"Confirmed candidate preference '{pref_key}'",
                    )
            if pref_key != "data_processing_consent" and question.field_type != "checkbox":
                # Allow user_approved verified qa_bank entries (e.g. from Snapshot & Save) to answer non-checkbox preferences
                if any(r.get("answer_source") == "user_approved" and r.get("verification_status") == "verified" for r in qa_rows):
                    break
            return MatchResult(
                matched=False,
                status="low_confidence",
                canonical_fact_key=pref_key,
                confidence=0.0,
                reason=f"Candidate preference/consent '{pref_key}' requires explicit confirmation",
            )

    # ------------------------------------------------------------------
    # STAGE 2 & 3: SKILL GATE (EVIDENCE-BASED ONLY) + KEYWORD/BM25 + SEMANTIC
    # ------------------------------------------------------------------
    if specific_skill:
        # 1. Delegate to ExperienceResolutionEngine (never derive duration from total_experience_years or skills_summary!)
        exp_res = ExperienceResolutionEngine.resolve(
            prompt,
            technology=specific_skill,
            semantic_category=classify_semantic_intent(question),
            field_type=question.field_type,
            facts_by_key=facts_by_key,
            profile=profile,
        )
        if exp_res.resolved:
            opts_low = {o.strip().lower() for o in (question.available_options or []) if o.strip()}
            is_bool_opts = bool(opts_low) and opts_low <= {"yes", "no"}
            is_dur = (
                not is_bool_opts
                and exp_res.years is not None
                and (
                    re.search(r"\b(?:how\s+many\s+years|years?\s+of|in\s+years|\(years|months?\s+of)\b", prompt_lower)
                    or question.field_type == "number"
                )
            )
            if is_dur and exp_res.answer_value not in ("Yes", "No"):
                fmt = format_fact_for_field("skill_duration", exp_res.answer_value, question, unit="years", data_type="number", reference_date=reference_date)
                canonical_q = f"How many years of {specific_skill} experience do you have?"
            else:
                bool_ans = "Yes" if (exp_res.answer_value == "Yes" or (exp_res.years or 0) > 0) else "No"
                fmt = format_fact_for_field("skill_affirmation", bool_ans, question, data_type="boolean", reference_date=reference_date)
                canonical_q = prompt
            if fmt.valid:
                return MatchResult(
                    matched=True,
                    status="matched",
                    canonical_fact_key=(exp_res.evidence_ids[0] if exp_res.evidence_ids else f"ev_skill_{specific_skill}"),
                    canonical_question=canonical_q,
                    answer=fmt.value,
                    expected_answer_type=fmt.expected_answer_type,
                    applied_format=fmt.applied_format,
                    match_stage="exact",
                    source=exp_res.source,
                    confidence=0.95,
                    reason=exp_res.reason,
                )
            return MatchResult(
                matched=False,
                status="incompatible_format",
                canonical_fact_key=(exp_res.evidence_ids[0] if exp_res.evidence_ids else f"ev_skill_{specific_skill}"),
                confidence=0.0,
                reason=fmt.rejection_reason or "No compatible option for experience value; route to REVIEW",
            )
        elif exp_res.requires_manual_review:
            return MatchResult(
                matched=False,
                status="unverified_skill",
                canonical_fact_key=(exp_res.evidence_ids[0] if exp_res.evidence_ids else ""),
                confidence=0.25,
                reason=exp_res.reason,
            )

        # 2. Check verified QA entries specifically mentioning the same skill (only if not backed by global fallback)
        best_skill_qa: tuple[float, dict[str, Any]] | None = None
        norm_spec = _norm(specific_skill)
        for row in qa_rows:
            if not _is_qa_row_compatible(row, prompt, question):
                continue
            if str(row.get("canonical_fact_key") or "") == "default_tool_experience_years":
                continue
            q_str = str(row.get("original_question") or row.get("canonical_question") or "")
            if norm_spec not in _norm(q_str):
                continue
            bm25 = _bm25_pair_score(prompt_tokens, _tokens(q_str))
            cos = _cosine_similarity(prompt_norm, _norm(q_str))
            sc = 0.55 * bm25 + 0.45 * cos
            if row.get("verification_status") in ("verified", "approved"):
                sc = min(0.97, sc + 0.05)
            if sc >= confidence_threshold and (best_skill_qa is None or sc > best_skill_qa[0]):
                best_skill_qa = (sc, row)

        if best_skill_qa is not None:
            sc, row = best_skill_qa
            return MatchResult(
                matched=True,
                status="matched",
                canonical_fact_key=str(row.get("canonical_fact_key") or "skill_experience"),
                canonical_question=str(row.get("canonical_question") or row.get("original_question") or ""),
                answer=str(row.get("answer") or "").strip(),
                expected_answer_type=str(row.get("expected_answer_type") or "text"),
                applied_format="skill_qa_hybrid",
                match_stage="keyword_bm25",
                source=str(row.get("answer_source") or "sqlite_qa"),
                confidence=round(sc, 4),
                reason=f"Verified QA entry matched specific skill '{specific_skill}'",
            )

        # No verified duration/evidence -> UNRESOLVED (never derive 5 years from skills_summary or total_experience_years!)
        return MatchResult(
            matched=False,
            status="unverified_skill",
            confidence=0.20,
            reason=f"Specific skill '{specific_skill}' lacks verified duration/evidence; refusing global experience fallback",
        )

    # Candidate scoring across canonical concepts + verified QA bank rows
    scored_candidates: list[dict[str, Any]] = []

    # Merge DB keyword rows into canonical concept keywords dynamically
    db_kw_by_key: dict[str, set[str]] = {}
    for kw_row in keyword_rows:
        fk = str(kw_row.get("canonical_fact_key") or "").strip()
        kw = _norm(str(kw_row.get("keyword") or ""))
        if fk and kw:
            db_kw_by_key.setdefault(fk, set()).add(kw)

    prompt_token_set = set(prompt_tokens)
    for fk, meta in CANONICAL_CONCEPTS.items():
        # Respect Virtusa/Hirist overall experience textarea guard
        if (
            fk == "total_experience_years"
            and re.search(r"\boverall\s+experience\b", prompt_lower)
            and not re.search(r"\b(?:years?|yrs?|in\s+years)\b", prompt_lower)
            and question.field_type == "textarea"
            and not question.available_options
        ):
            continue

        neg_kws = meta.get("negative_keywords", set())
        if any(re.search(rf"\b{re.escape(nk)}\b", prompt_lower) for nk in neg_kws):
            continue
        if fk == "last_designation" and prompt_norm in {"title", "salutation", "prefix", "honorific"}:
            continue

        fval, funit, ftype, fver, fconf = _fact_lookup(fk, facts_by_key, profile)
        if not fval and not fconf:
            continue

        concept_kws = set(meta.get("keywords", set())) | db_kw_by_key.get(fk, set())
        best_phrase_hit = any(ph in prompt_norm for ph in meta.get("positive_phrases", []))
        and_groups = meta.get("required_and_groups", [])
        if and_groups and not best_phrase_hit:
            if not any(all(tok in prompt_token_set for tok in grp) for grp in and_groups):
                continue

        alias_scores = [_cosine_similarity(prompt_norm, _norm(al)) for al in meta.get("aliases", [])]
        max_cos = max(alias_scores) if alias_scores else 0.0

        kw_hits = len(prompt_token_set & concept_kws)
        kw_cov = kw_hits / max(min(len(prompt_token_set), 3), 1)
        bm25_scores = [_bm25_pair_score(prompt_tokens, _tokens(al)) for al in meta.get("aliases", [])]
        max_bm25 = max(bm25_scores) if bm25_scores else 0.0

        if best_phrase_hit:
            score = min(0.96, 0.84 + 0.12 * max(kw_cov, max_cos))
            stage = "concept_alias"
        else:
            score = 0.50 * max_bm25 + 0.30 * max_cos + 0.20 * min(kw_cov, 1.0)
            stage = "keyword_bm25" if max_bm25 >= max_cos else "semantic"

        # Bonus for explicit date-part subfields backed by nearby DOB/LWD context
        if fk in ("date_of_birth", "last_working_day"):
            if fk == "date_of_birth" and re.search(r"\b(?:dob|birth|age|how old)\b", prompt_lower):
                score = max(score, 0.93)
                stage = "concept_alias"
            elif fk == "last_working_day" and re.search(r"\b(?:lwd|last working|relieving|leave .* employer)\b", prompt_lower):
                score = max(score, 0.93)
                stage = "concept_alias"

        if score >= 0.45:
            scored_candidates.append(
                {
                    "kind": "fact",
                    "fact_key": fk,
                    "canonical_question": meta.get("canonical_question", ""),
                    "score": round(score, 4),
                    "stage": stage,
                    "conflict": fconf,
                    "verified": fver,
                }
            )

    # Also score QA bank rows using BM25 + char 3-gram cosine
    for row in qa_rows:
        if not _is_qa_row_compatible(row, prompt, question):
            continue
        q_str = str(row.get("original_question") or row.get("canonical_question") or "")
        q_tokens = _tokens(q_str)
        bm25 = _bm25_pair_score(prompt_tokens, q_tokens)
        cos = _cosine_similarity(prompt_norm, _norm(q_str))
        # Also test alternative phrasings in aliases_json if stored
        score = 0.55 * bm25 + 0.45 * cos
        if row.get("verification_status") in ("verified", "approved"):
            score = min(0.97, score + 0.04)
        if score >= 0.45:
            scored_candidates.append(
                {
                    "kind": "qa",
                    "fact_key": str(row.get("canonical_fact_key") or ""),
                    "canonical_question": str(row.get("canonical_question") or q_str),
                    "qa_row": row,
                    "score": round(score, 4),
                    "stage": "keyword_bm25" if bm25 >= cos else "semantic",
                    "conflict": False,
                    "verified": row.get("verification_status") in ("verified", "approved"),
                }
            )

    if not scored_candidates:
        return MatchResult(matched=False, status="no_match", confidence=0.0, reason="No matching fact or QA rule")

    # Deduplicate by target concept/fact_key keeping highest score per target
    best_per_target: dict[str, dict[str, Any]] = {}
    for cand in scored_candidates:
        target_id = cand["fact_key"] or _norm(cand["canonical_question"])
        prev = best_per_target.get(target_id)
        if not prev or cand["score"] > prev["score"] or (cand["score"] == prev["score"] and cand["kind"] == "fact"):
            best_per_target[target_id] = cand

    ranked = sorted(best_per_target.values(), key=lambda c: c["score"], reverse=True)
    top = ranked[0]

    # Ambiguity check between competing DIFFERENT facts (ignore equivalent alias pairs)
    def _concept_family(fk: str) -> str:
        if fk in ("age", "date_of_birth"):
            return "date_of_birth"
        if fk in ("current_ctc", "last_drawn_ctc"):
            return "last_drawn_ctc"
        return fk

    if len(ranked) >= 2:
        second = ranked[1]
        # Complementary link fields ("Portfolio or GitHub"): pick portfolio first if available, else github
        if {top["fact_key"], second["fact_key"]} == {"portfolio", "github"}:
            for pref_fk in ("portfolio", "github"):
                pv, _, _, pver, pconf = _fact_lookup(pref_fk, facts_by_key, profile)
                if pv and pver and not pconf:
                    top = next((c for c in ranked if c["fact_key"] == pref_fk), top)
                    break
        elif (
            top["fact_key"]
            and second["fact_key"]
            and _concept_family(top["fact_key"]) != _concept_family(second["fact_key"])
            and second["score"] >= 0.65
            and abs(top["score"] - second["score"]) < 0.08
        ):
            # First/middle/last/full name won't tie cleanly if one keyword matches; guard general ties
            return MatchResult(
                matched=False,
                status="ambiguous",
                confidence=top["score"],
                reason=f"Ambiguous tie between '{top['fact_key']}' ({top['score']}) and '{second['fact_key']}' ({second['score']})",
                candidates=ranked[:3],
            )

    if top["score"] < confidence_threshold:
        return MatchResult(
            matched=False,
            status="low_confidence",
            canonical_fact_key=top["fact_key"],
            confidence=top["score"],
            reason=f"Best match score {top['score']:.2f} below threshold {confidence_threshold:.2f}",
            candidates=ranked[:3],
        )

    # Resolve winner
    if top["kind"] == "fact" or top["fact_key"]:
        fk = top["fact_key"]
        if fk == "work_authorization":
            jd_ctx = f"{question.job_description or ''} {question.nearby_context or ''}".lower()
            _non_india = re.search(r"\b(?:united states|usa|u\.s\.|united kingdom|\buk\b|canada|germany|australia|singapore|london|new york|san francisco|berlin|dubai|uae|europe)\b", jd_ctx)
            if _non_india and "india" not in jd_ctx:
                return MatchResult(
                    matched=False,
                    status="unverified_skill",
                    canonical_fact_key=fk,
                    confidence=0.3,
                    reason="Job location appears outside India; India work authorization cannot be assumed",
                )
        fval, funit, ftype, fver, fconf = _fact_lookup(fk, facts_by_key, profile)
        if fconf:
            return MatchResult(matched=False, status="conflict", canonical_fact_key=fk, confidence=0.0, reason="Candidate fact flagged as conflicting")
        if fval and fver:
            if fk == "skills_summary":
                dyn_skills = _format_dynamic_skills_answer(fval, question)
                return MatchResult(
                    matched=True,
                    status="matched",
                    canonical_fact_key=fk,
                    canonical_question=top["canonical_question"],
                    answer=dyn_skills or fval,
                    expected_answer_type="text",
                    applied_format="dynamic_jd_skills",
                    match_stage=top["stage"],
                    source="sqlite_fact_hybrid",
                    confidence=top["score"],
                    reason="Dynamic JD-prioritized skills from verified skills_summary",
                    candidates=ranked[:3],
                    evidence=[f"fact:{fk}"],
                )
            fmt = format_fact_for_field(fk, fval, question, unit=funit, data_type=ftype, reference_date=reference_date)
            if not fmt.valid:
                return MatchResult(
                    matched=False,
                    status="incompatible_format",
                    canonical_fact_key=fk,
                    expected_answer_type=fmt.expected_answer_type,
                    confidence=top["score"],
                    reason=fmt.rejection_reason,
                )
            return MatchResult(
                matched=True,
                status="matched",
                canonical_fact_key=fk,
                canonical_question=top["canonical_question"],
                answer=fmt.value,
                expected_answer_type=fmt.expected_answer_type,
                applied_format=fmt.applied_format,
                match_stage=top["stage"],
                source="sqlite_fact_hybrid",
                confidence=top["score"],
                reason=f"Hybrid match ({top['stage']}) -> {fk}",
                candidates=ranked[:3],
                evidence=[f"fact:{fk}"],
            )

    # Pure verified QA bank winner without canonical_fact_key
    row = top["qa_row"]
    return MatchResult(
        matched=True,
        status="matched",
        canonical_fact_key=str(row.get("canonical_fact_key") or ""),
        canonical_question=str(row.get("canonical_question") or row.get("original_question") or ""),
        answer=str(row.get("answer") or "").strip(),
        expected_answer_type=str(row.get("expected_answer_type") or "text"),
        applied_format="qa_hybrid_match",
        match_stage=top["stage"],
        source=str(row.get("answer_source") or "sqlite_qa"),
        confidence=top["score"],
        reason=f"Hybrid QA match ({top['stage']})",
        candidates=ranked[:3],
        evidence=[f"qa_bank:{row.get('id', '')}"],
    )
