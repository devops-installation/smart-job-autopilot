# ChatGPT Structured Prompt & Output Contract Specification

Implemented in `backend/engine/ai_engine.py` (`build_structured_ai_prompt()`) and validated by `backend/engine/ai_contract.py` (`StructuredAIResponse`, `validate_ai_response()`):

- **Input Payload:** Dynamic JSON containing `request_id`, `company`, `role`, `job` (`title`, `jd_summary`), `questions` (`field_id`, `question`, `semantic_context`, `answer_type`, `available_options`, `required`, `max_length`), and `candidate_context` (`verified_facts`, `relevant_experience`, `skills_and_knowledge`) with explicit `allowed_evidence_ids`.
- **Output Schema (`schema_version: "1.0"`):** Strict Pydantic `ConfigDict(extra="forbid")` rejecting prose/Markdown outside JSON, unknown `field_id`, ungrounded `evidence` IDs (including `profile_none` on `ANSWER`), invalid option selections, and incomplete status.
- **Allowed Decisions:** `ANSWER`, `REVIEW`, `UNRESOLVED`.
