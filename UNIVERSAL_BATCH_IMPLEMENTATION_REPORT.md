# Smart Job Autopilot — Universal Question Detection, Batch AI Answering & Verified Field Injection Report

## Overview
Implemented universal DOM question extraction (including opaque HTML ID handling), single-batch ChatGPT structured answering, exact `field_id` mapping back to original DOM controls, and timing/state diagnostics across `Smart Job Autopilot` while preserving the existing local-first architecture, SQLite knowledge base, platform adapters, and semi-automatic submission gating.

## Modified Files
- [backend/adapters/generic_adapter.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/adapters/generic_adapter.py)
- [backend/adapters/base_adapter.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/adapters/base_adapter.py)
- [backend/engine/answer_engine.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/engine/answer_engine.py)
- [backend/engine/ai_engine.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/engine/ai_engine.py)
- [backend/workday_portal.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/workday_portal.py)
- [chrome-extension/popup.js](file:///d:/shubham/AiDevopsAgent/extensioncrome/chrome-extension/popup.js)
- [backend/tests/test_universal_batch_injection.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/tests/test_universal_batch_injection.py)
- [backend/tests/test_phone_country_code.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/tests/test_phone_country_code.py)

## Key Architectural Upgrades
1. **Opaque ID & Label Extraction (`generic_adapter.py`, `answer_engine.py`)**
   - `extractLabel(el)` resolves `aria-labelledby`, `<label for>`, enclosing `<label>`, `aria-label`, and single-field container headings while rejecting opaque IDs (`isOpaqueToken` for tokens like `spfzeux119bcm5w7askm5jnx`).
   - `_is_opaque_question()` in `SharedAnswerEngine` marks fields with no meaningful label as `UNRESOLVED` (`source="unresolved_no_label"`) and never sends opaque IDs to ChatGPT.
2. **Single-Batch ChatGPT Answering (`answer_engine.py`, `ai_engine.py`, `workday_portal.py`)**
   - `SharedAnswerEngine.decide_batch()` resolves all known facts locally first (`use_ai=False`), collects remaining valid unresolved questions, and sends **one** batched `query_structured_ai()` request.
   - `build_structured_ai_prompt()` includes `"technical_knowledge"` in `allowed_evidence_ids` so technical/conceptual questions (e.g. GCP Compute Engine VM + Cloud Storage IAM service accounts) can be answered concisely without inventing candidate experience.
   - Responses are mapped strictly by `field_id` (never array position), validated via `parse_and_validate_ai_response()`, and injected into the exact original DOM control (`fill_single_field` + `verify_single_field`).
3. **Timing & Execution Diagnostics (`workday_portal.py`)**
   - Tracks `ai_batch_requests`, `locally_resolved`, `sent_to_ai`, `ai_answered`, and `timing_ms` (`extraction_ms`, `local_resolution_ms`, `ai_batch_ms`, `browser_fill_ms`) inside `diagnostics`.

## Example Batch Request & Response
**Request (`Target Fields JSON` sent in one batch):**
```json
[
  {
    "field_id": "spfzeux119bcm5w7askm5jnx",
    "question": "A developer wants to give a Compute Engine VM access to a Cloud Storage bucket. They suggest creating a service account key and putting the JSON file on the VM. Is this a good approach? If not, what is the secure way to do this, and why is it better?",
    "answer_type": "textarea",
    "available_options": [],
    "required": true
  }
]
```
**Response:**
```json
{
  "schema_version": "1.0",
  "request_id": "REQ-BATCH-003",
  "status": "completed",
  "results": [
    {
      "field_id": "spfzeux119bcm5w7askm5jnx",
      "decision": "ANSWER",
      "answer_type": "textarea",
      "answer_value": "No, storing a service account JSON key on the VM creates a long-lived credential risk. Attach a dedicated IAM service account with least-privilege bucket permissions and use Application Default Credentials via the metadata server.",
      "confidence": 0.99,
      "evidence": ["technical_knowledge"],
      "requires_review": false,
      "reason": "GCP security best practice"
    }
  ]
}
```
