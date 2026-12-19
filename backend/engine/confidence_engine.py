import json
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"


def get_confidence_threshold(default: float = 0.72) -> float:
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        val = float(data.get("confidence_threshold", default))
        return max(0.0, min(1.0, val))
    except Exception:
        return default


def score_confidence(source: str, answer: str, valid: bool) -> float:
    """Returns a 0.0-1.0 confidence score without blocking on manual approval."""
    if not answer or not valid:
        return 0.0
    if source in ("sqlite_db", "user_approved", "manual", "sqlite_fact_exact", "prefilled"):
        return 1.0
    if source in ("profile", "profile_verified", "profile_ctc", "profile_rule", "canonical_alias_exact", "candidate_fact"):
        return 0.95
    if source in ("rule_yes_no", "rule_notice", "verified_skill_fact", "sqlite_fact_hybrid"):
        return 0.90
    if source in ("chatgpt", "chatgpt_pitch", "chatgpt_radio", "ai_generated", "gemini"):
        return 0.85
    return 0.50
