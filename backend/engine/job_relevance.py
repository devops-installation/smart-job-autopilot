"""Configurable job relevance & allowlist/exclusion engine."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

DEFAULT_RELEVANCE_CONFIG: dict[str, Any] = {
    "target_role_keywords": [
        "cloud engineer",
        "devops engineer",
        "aws engineer",
        "platform engineer",
        "infrastructure engineer",
        "site reliability engineer",
        "sre",
        "cloud sre",
        "kubernetes engineer",
        "cloud platform engineer",
        "cloud architect",
        "devops",
        "cloud",
    ],
    "target_technical_keywords": [
        "aws",
        "azure",
        "gcp",
        "kubernetes",
        "terraform",
        "docker",
        "jenkins",
        "argo cd",
        "helm",
        "prometheus",
        "grafana",
    ],
    "excluded_role_keywords": [
        "manual tester",
        "automation tester",
        "automation test",
        "api tester",
        "pure java developer",
        "frontend developer",
        "react native developer",
        "sap bw",
        "data scientist",
    ],
    "min_relevance_score": 0.4,
}


def load_relevance_config(config_path: Path | None = None) -> dict[str, Any]:
    cfg = dict(DEFAULT_RELEVANCE_CONFIG)
    if config_path and config_path.exists():
        try:
            raw = json.loads(config_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k in ("target_role_keywords", "target_technical_keywords", "excluded_role_keywords", "min_relevance_score"):
                    if k in raw and raw[k] is not None:
                        cfg[k] = raw[k]
        except Exception:
            pass
    return cfg


def evaluate_job_relevance(
    *,
    title: str,
    description: str = "",
    skills: list[str] | None = None,
    location: str = "",
    work_mode: str = "",
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = config or DEFAULT_RELEVANCE_CONFIG
    t_low = (title or "").lower().strip()
    d_low = f"{description or ''} {' '.join(skills or [])}".lower()

    for excl in cfg.get("excluded_role_keywords") or []:
        ex_low = str(excl).strip().lower()
        if ex_low and re.search(rf"\b{re.escape(ex_low)}\b", t_low):
            return {
                "eligible": False,
                "score": 0.0,
                "reason": f"Excluded role keyword matched in title: '{excl}'",
                "matched_roles": [],
                "matched_skills": [],
            }

    matched_roles = [
        r for r in (cfg.get("target_role_keywords") or [])
        if str(r).strip() and re.search(rf"\b{re.escape(str(r).strip().lower())}\b", t_low)
    ]
    matched_skills = [
        s for s in (cfg.get("target_technical_keywords") or [])
        if str(s).strip() and re.search(rf"\b{re.escape(str(s).strip().lower())}\b", f"{t_low} {d_low}")
    ]

    role_score = 0.65 if matched_roles else 0.0
    tech_score = min(0.35, 0.08 * len(matched_skills))
    total_score = round(role_score + tech_score, 2)
    threshold = float(cfg.get("min_relevance_score", 0.4))
    eligible = total_score >= threshold and (bool(matched_roles) or len(matched_skills) >= 3)
    reason = (
        f"Eligible (score={total_score}, roles={matched_roles[:2]}, skills={matched_skills[:4]})"
        if eligible
        else f"Skipped (score={total_score} < {threshold}; missing target role/technical match)"
    )
    return {
        "eligible": eligible,
        "score": total_score,
        "reason": reason,
        "matched_roles": matched_roles,
        "matched_skills": matched_skills,
        "location": location,
        "work_mode": work_mode,
    }
