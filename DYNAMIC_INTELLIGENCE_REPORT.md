# Dynamic Form Intelligence & Direct Playwright Execution — Implementation Report

## 1. Root-Cause Findings
1. **Conflation of Total vs Relevant Experience:** `total_experience_years` in `backend/engine/question_matcher.py` previously included `"relevant"` in its keyword set, allowing `"How much experience do you have relevant to this position?"` to match `total_experience_years` without role-specific evidence.
2. **Missing AND-Group & Dynamic Skill Matching:** Stage 2 concept scoring lacked `required_and_groups` enforcement and lacked a `skills_summary` canonical concept with JD-overlap prioritization and `max_chars` trimming.
3. **Boolean Immediate-Joiner Option Formatting:** `"Are you available to join immediately?"` with `["Yes", "No"]` radio options was not matched by the immediate-joiner regex in `backend/engine/answer_formatter.py`, returning `incompatible_format`.
4. **Structured Action Contract:** `run_portal_autofill()` in `backend/workday_portal.py` did not return a standardized per-field `actions` + `action_results` contract with `evidence` references.

## 2. Architecture & Data Flow
```
Live DOM (Playwright/CDP) -> GenericAdapter.extract_form_fields()
  -> SharedAnswerEngine.decide_batch() + hybrid_match() [OR/AND/Negative/Evidence]
  -> FieldAction[] (run_id, field_id, semantic_type, control_type, value, evidence, status)
  -> BasePlatformAdapter.fill_single_field() + verify_single_field() [Direct Playwright Execution]
  -> ActionExecutionResult[] (field_id, attempted, filled, verified, actual_value, status)
  -> SQLite diagnostic_events & WebSocket /ws/dashboard
```

## 3. Modified Files & Functions
- [backend/engine/models.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/engine/models.py): Added `evidence` to `AnswerDecision`, plus `FieldAction` and `ActionExecutionResult` dataclasses.
- [backend/engine/question_matcher.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/engine/question_matcher.py):
  - Separated `relevant` / `applicable` / `related` from `total_experience_years` via `negative_keywords` and Guard 0b in `hybrid_match()`.
  - Added `required_and_groups` enforcement in Stage 2 scoring.
  - Added `skills_summary` concept and `_format_dynamic_skills_answer()` (prioritizes JD overlap and respects `constraints.max_chars`).
  - Populated `evidence` references on `MatchResult`.
- [backend/engine/answer_formatter.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/engine/answer_formatter.py): Extended immediate-joiner regex to match `"available to join immediately"`.
- [backend/engine/answer_engine.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/engine/answer_engine.py): Propagated `evidence` from `MatchResult` / personal profile to `AnswerDecision`.
- [backend/workday_portal.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/workday_portal.py): Built `actions` and `action_results` lists in `run_portal_autofill()` and emitted `PAGE_DISCOVERED` and `FIELD_VERIFIED` diagnostic events.
- [backend/tests/test_dynamic_form_intelligence.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/tests/test_dynamic_form_intelligence.py): Added dynamic wording, false-positive guard, and Playwright E2E DOM read-back verification tests.
